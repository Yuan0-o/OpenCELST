import 'dart:async';
import 'dart:convert';
import 'dart:math';
import 'dart:typed_data';

import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';
import 'package:web_socket_channel/web_socket_channel.dart';

import '../auth/xf_key_pool.dart';
import '../models/celst_paper.dart';
import '../papers/paper_repository.dart';
import '../xfyun/xf_signer.dart';
import 'azure_tts_client.dart';
import 'gemini_client.dart';
import 'openai_compat_client.dart';

enum ExamDifficulty {
  basic(
    'basic',
    '基础入门',
    '常用核心词汇，句式简洁清晰，信息点直接明了，适合起步打底',
  ),
  standard(
    'standard',
    '标准实战',
    '贴合常规英语听说测试的语速、词频与设问节奏，兼顾基础与区分度',
  ),
  advanced(
    'advanced',
    '进阶突破',
    '融入复合长句、同义替换与数字时间干扰项，适合强化提分',
  ),
  challenge(
    'challenge',
    '极限挑战',
    '高信息密度语篇、复杂长难句与多重推理干扰，适合高阶极限训练',
  );

  final String code;
  final String label;
  final String description;

  const ExamDifficulty(this.code, this.label, this.description);

  String get promptInstruction => switch (this) {
        ExamDifficulty.basic =>
          '难度要求（基础入门）：保持英语听说三部分（Part A/B/C）标准题型结构不变，优先选用常用基础高频词，句子结构简明流畅，Part B 对话与五答线索直接明了，Part C 故事脉络清晰、便于抓点复述。',
        ExamDifficulty.standard =>
          '难度要求（标准实战）：严格对标标准英语听说测试的难度、语篇长度、词频与设问逻辑，句式自然规范，兼顾基础信息提取与区分度设问。',
        ExamDifficulty.advanced =>
          '难度要求（进阶突破）：在标准英语听说题型基础上适度提高挑战性，自然融入复合长句、同义替换、数字/时间干扰信息与轻微推理设问，强化细节抓取与精准表达能力。',
        ExamDifficulty.challenge =>
          '难度要求（极限挑战）：保持英语听说三部分题型结构与规定词数不变，显著提升语篇信息密度与词汇广度，灵活运用复杂长难句、多处同义改写、数字/时间/因果多重干扰项及深层推理设问，全面考验听力辨析与口语组织上限。',
      };
}

class AiPaperConfig {
  final String apiBaseUrl;
  final String apiToken;
  final String geminiApiKey;
  final String llmBaseUrl;
  final String llmApiKey;
  final String llmModel;
  final String azureSpeechKey;
  final String azureSpeechRegion;

  const AiPaperConfig({
    this.apiBaseUrl = '',
    this.apiToken = '',
    this.geminiApiKey = '',
    this.llmBaseUrl = '',
    this.llmApiKey = '',
    this.llmModel = '',
    this.azureSpeechKey = '',
    this.azureSpeechRegion = '',
  });

  bool get hasBackendServer => apiBaseUrl.trim().isNotEmpty;
  bool get hasGemini => geminiApiKey.trim().isNotEmpty;
  bool get hasOpenAiCompat =>
      llmBaseUrl.trim().isNotEmpty && llmApiKey.trim().isNotEmpty;
  bool get hasAzureTts => azureSpeechKey.trim().isNotEmpty;
  String get effectiveLlmModel =>
      llmModel.trim().isEmpty ? 'deepseek-chat' : llmModel.trim();
  String get effectiveAzureRegion =>
      azureSpeechRegion.trim().isEmpty ? 'eastasia' : azureSpeechRegion.trim();
}

/// Unified one-click AI paper generator supporting:
/// 1) Los Angeles VPS backend (`api.opencelst.cv`) returning full .celst.zip with 11 real edge-tts MP3s
/// 2) Embedded Google Gemini REST API (JSON paper)
/// 3) Embedded OpenAI-compatible LLM API (DeepSeek / GLM / SiliconFlow / proxy)
/// 4) Embedded iFlytek Spark Lite WebSocket (JSON paper, zero CORS, uses XfKeyPool failover)
class AiPaperService {
  static const String _envBaseUrl = String.fromEnvironment('AI_API_BASE_URL');
  static const String _envToken = String.fromEnvironment('AI_API_TOKEN');
  static const String _envGemini = String.fromEnvironment('GEMINI_API_KEY');

  static const String _prefsKey = 'opencelst_ai_paper_cfg_v1';

  final XfKeyPool keyPool;
  AiPaperConfig _config = AiPaperConfig(
    apiBaseUrl: _envBaseUrl.trim(),
    apiToken: _envToken.trim(),
    geminiApiKey: _envGemini.trim(),
    llmBaseUrl: OpenAiCompatClient.envBaseUrl,
    llmApiKey: OpenAiCompatClient.envApiKey,
    llmModel: OpenAiCompatClient.envModel,
    azureSpeechKey: AzureTtsClient.envKey.trim(),
    azureSpeechRegion: AzureTtsClient.envRegion.trim(),
  );

  AiPaperService(this.keyPool);

  AiPaperConfig get config => _config;
  bool get hasAnyEngine =>
      _config.hasBackendServer ||
      _config.hasGemini ||
      _config.hasOpenAiCompat ||
      keyPool.hasKeys;

  String get activeEngineSummary {
    final parts = <String>[];
    if (_config.hasBackendServer) parts.add('配音出卷后端');
    if (_config.hasGemini) parts.add('Gemini');
    if (_config.hasOpenAiCompat) {
      parts.add('通用大模型 (${_config.effectiveLlmModel})');
    }
    if (keyPool.hasKeys) parts.add('星火 Lite');
    return parts.isEmpty ? '未配置出卷引擎' : parts.join(' / ');
  }

  Future<void> loadConfig() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final raw = prefs.getString(_prefsKey);
      if (raw == null || raw.isEmpty) return;
      final obj = jsonDecode(raw) as Map<String, dynamic>;
      String pick(String key, String fallback) =>
          obj.containsKey(key) ? ((obj[key] as String?) ?? fallback).trim() : fallback.trim();
      _config = AiPaperConfig(
        apiBaseUrl: pick('apiBaseUrl', _envBaseUrl),
        apiToken: pick('apiToken', _envToken),
        geminiApiKey: pick('geminiApiKey', _envGemini),
        llmBaseUrl: pick('llmBaseUrl', OpenAiCompatClient.envBaseUrl),
        llmApiKey: pick('llmApiKey', OpenAiCompatClient.envApiKey),
        llmModel: pick('llmModel', OpenAiCompatClient.envModel),
        azureSpeechKey: pick('azureSpeechKey', AzureTtsClient.envKey),
        azureSpeechRegion: pick('azureSpeechRegion', AzureTtsClient.envRegion),
      );
    } catch (_) {}
  }

  Future<void> saveConfig(AiPaperConfig next) async {
    _config = AiPaperConfig(
      apiBaseUrl: next.apiBaseUrl.trim(),
      apiToken: next.apiToken.trim(),
      geminiApiKey: next.geminiApiKey.trim(),
      llmBaseUrl: next.llmBaseUrl.trim(),
      llmApiKey: next.llmApiKey.trim(),
      llmModel: next.llmModel.trim(),
      azureSpeechKey: next.azureSpeechKey.trim(),
      azureSpeechRegion: next.azureSpeechRegion.trim(),
    );
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(
        _prefsKey,
        jsonEncode({
          'apiBaseUrl': _config.apiBaseUrl,
          'apiToken': _config.apiToken,
          'geminiApiKey': _config.geminiApiKey,
          'llmBaseUrl': _config.llmBaseUrl,
          'llmApiKey': _config.llmApiKey,
          'llmModel': _config.llmModel,
          'azureSpeechKey': _config.azureSpeechKey,
          'azureSpeechRegion': _config.azureSpeechRegion,
        }),
      );
    } catch (_) {}
  }

  static const List<String> _randomTopics = [
    '舞狮传承',
    '维修咖啡馆',
    '古扇展览',
    '老年时装模特',
    '生态办公楼',
    '校园马拉松',
    '夜间学习夜校',
    '乡村墙画',
    '年轻人租住养老院',
    '学校图书馆改造',
    '拍摄自然摄影',
    '行走丝绸之路',
    '中国茶文化讲座',
    '乌镇戏剧节',
    '慢旅行',
    '打工度假',
    '电子作业系统',
    '植树造林',
    '野生动物保护',
    '校园园艺',
    '垃圾分类志愿活动',
    '智能机器人',
    '手工陶瓷作坊',
    '科学实验室开放日',
  ];

  static final Random _rng = Random();

  static String pickRandomTopic() {
    return _randomTopics[_rng.nextInt(_randomTopics.length)];
  }

  static const String paperSystemPrompt = '''
你是一名资深广东省高考英语听说考试（CELST）命题专家。请严格参照 2016–2025 年 40 套广东高考真题实测规律，按给定主题命制一套完整模拟卷，只输出一个合法 JSON 对象，禁止输出任何解释或 Markdown 标记。

严格遵循以下字段名：
{
  "schemaVersion": 1,
  "id": "celst-ai-gen",
  "title": "AI 模拟卷 · <主题>",
  "description": "由 OpenCELST 内嵌大模型实时生成（对标 40 套广东高考真题规律）",
  "partA": {
    "title": "Part A Reading Aloud（模仿朗读）",
    "fullScore": 20,
    "modelAudio": "audio/partA.mp3",
    "text": "95-110词（中位数101词，6-8句）科普/自然/人文纪录片旁白短文，严禁出现括号或方括号",
    "highlightSentence": "从text中原样截取的一句代表性长句",
    "speakerHint": "British English",
    "prepareSec": 60,
    "recordSec": 58
  },
  "partB": {
    "title": "Part B Role Play（角色扮演）",
    "fullScore": 16,
    "scenarioZh": "角色：你是Mary。\n任务：(1) 与朋友Tom谈论<具体话题>的话题；\n(2) 根据谈话内容回答另一朋友的提问。",
    "vocabHints": ["word（中文）", "word（中文）"],
    "dialogueAudio": "audio/partB_dialogue.mp3",
    "dialogueTranscript": "双人英文对话全文（85-115词，6-8轮），每句标注 W: 或 M:",
    "threeQuestions": [
      {
        "promptZh": "10-18字直接中文问句",
        "prepareSec": 20,
        "recordSec": 10,
        "keyPoints": ["关键词"],
        "references": ["参考问句1", "参考问句2"],
        "computerReplyAudio": "audio/partB_reply1.mp3",
        "computerReplyTranscript": "45-70词（4-5句）口语回答，埋设具体时间/地点/数字/原因细节"
      }
    ],
    "fiveAnswers": [
      {
        "questionAudio": "audio/partB_q1.mp3",
        "questionEn": "具体事实细节英文提问（What/How/When/Why/Where/Who）",
        "prepareSec": 10,
        "recordSec": 10,
        "keyPoints": ["答案要点"],
        "references": ["简短答", "完整句参考答案"]
      }
    ]
  },
  "partC": {
    "title": "Part C Retelling（故事复述）",
    "fullScore": 24,
    "storyHintZh": "梗概：1句精炼中文（25-45字）交代主角、核心冲突与结局。",
    "keywords": [{"en": "word", "zh": "中文"}],
    "storyAudio": "audio/partC_story.mp3",
    "storyTranscript": "185-210词（中位数198词，约90-100秒）第三人称过去时记叙文独白，严禁出现括号或方括号",
    "playCount": 2,
    "prepareSec": 60,
    "recordSec": 120,
    "keyPoints": ["按时间顺序排列的9条简洁英文核心踩分点"],
    "sampleAnswer": "130-165词第三人称转述范文"
  }
}

基于 40 套真题的硬性要求：
1. Part A 严格 95-110 词、6-8 句，纪录片旁白体（引入→展开→升华），禁括号。
2. Part B 固定 Mary 与 Tom，话题具体鲜活；对话严格 85-115 词（6-8 轮）；threeQuestions 正好 3 题（What/How/Why 约 70%，Do/Did/Is/Are 约 30%，第 2/3 问必须链式追问上一问回答的细节，电脑回答 45-70 词）；fiveAnswers 正好 5 题（第 1-2 题考对话，第 3-5 题依次考三问第 1/2/3 题回答，每题 2 条参考答案）。
3. Part C 主角用 Tom/Mary，第三人称过去时，严格 185-210 词（起因→转折→行动→结局），梗概 1 句中文，keywords 正好 5 个按时间序排列，keyPoints 9 条按时间序排列，禁括号；全卷人名与事实前后一致。
''';

  /// One-click generation with random topic & automatic fallback:
  /// Backend (random video-first Part A + real MP3s) -> Gemini -> OpenAI-compatible LLM -> Spark Lite.
  Future<CelstPaper> generatePaper({
    String topic = '',
    ExamDifficulty difficulty = ExamDifficulty.standard,
    void Function(String status)? onStatus,
  }) async {
    final trimmed = topic.trim();
    final effectiveTopic = (trimmed.isEmpty || trimmed == '随机')
        ? pickRandomTopic()
        : trimmed;
    final paperId = 'celst-ai-${DateTime.now().millisecondsSinceEpoch}';
    final errors = <String>[];
    final promptText =
        '主题：$effectiveTopic\n难度档位：${difficulty.label}\n${difficulty.promptInstruction}\n试卷ID：$paperId\n请生成完整模拟卷 JSON。严格遵循 40 套真题实测词数：partA.text 95-110 词（6-8句），partB.dialogueTranscript 85-115 词（6-8轮），每题电脑回答 45-70 词，partC.storyTranscript 185-210 词（约90-100秒），五答按信息出现顺序（第1-2题考对话，第3-5题考三问回答）。';

    // 1. Prefer backend VPS returning full .celst.zip with random Part A video & real MP3s
    if (_config.hasBackendServer) {
      try {
        onStatus?.call(
          '正在随机抓取视频并生成「${difficulty.label}」模拟卷（约 20~40 秒）...',
        );
        return await _generateViaBackend(paperId, difficulty);
      } catch (e) {
        errors.add('出卷后端: $e');
      }
    }

    // 2. Embedded Gemini fallback
    if (_config.hasGemini) {
      try {
        onStatus?.call('正在调用 Gemini 实时命制「${difficulty.label}」模拟卷...');
        final gemini = GeminiClient(apiKey: _config.geminiApiKey);
        final raw = await gemini.generateJsonText(
          systemInstruction: paperSystemPrompt,
          prompt: promptText,
          temperature: 0.7,
        );
        final paper = parseAndValidateAiPaperJson(
          raw,
          fallbackId: paperId,
          topic: effectiveTopic,
          difficulty: difficulty,
        );
        return await _attachAzureAudioIfConfigured(paper, raw, onStatus);
      } catch (e) {
        errors.add('Gemini: $e');
      }
    }

    // 3. Embedded OpenAI-compatible LLM fallback (DeepSeek / GLM / SiliconFlow / proxy)
    if (_config.hasOpenAiCompat) {
      try {
        onStatus?.call(
          '正在调用 ${_config.effectiveLlmModel} 实时命制「${difficulty.label}」模拟卷...',
        );
        final client = OpenAiCompatClient(
          baseUrl: _config.llmBaseUrl,
          apiKey: _config.llmApiKey,
          model: _config.effectiveLlmModel,
        );
        final raw = await client.generateJsonText(
          systemInstruction: paperSystemPrompt,
          prompt: promptText,
          temperature: 0.7,
        );
        final paper = parseAndValidateAiPaperJson(
          raw,
          fallbackId: paperId,
          topic: effectiveTopic,
          difficulty: difficulty,
        );
        return await _attachAzureAudioIfConfigured(paper, raw, onStatus);
      } catch (e) {
        errors.add('${_config.effectiveLlmModel}: $e');
      }
    }

    // 4. Embedded Spark Lite WSS fallback (zero CORS, uses XfKeyPool failover)
    if (keyPool.hasKeys) {
      try {
        onStatus?.call('正在调用讯飞星火 Lite 实时命制「${difficulty.label}」模拟卷...');
        final raw = await keyPool.runWithFailover(
          (cred) => _generateViaSparkLite(cred, effectiveTopic, paperId, difficulty),
        );
        final paper = parseAndValidateAiPaperJson(
          raw,
          fallbackId: paperId,
          topic: effectiveTopic,
          difficulty: difficulty,
        );
        return await _attachAzureAudioIfConfigured(paper, raw, onStatus);
      } catch (e) {
        errors.add('星火 Lite: $e');
      }
    }

    if (errors.isEmpty) {
      throw StateError(
        'AI 出卷服务暂不可用，请稍后重试',
      );
    }
    throw StateError('所有出卷引擎均失败：${errors.join("；")}');
  }

  Future<CelstPaper> _generateViaBackend(
    String paperId,
    ExamDifficulty difficulty,
  ) async {
    final base = _config.apiBaseUrl.endsWith('/')
        ? _config.apiBaseUrl.substring(0, _config.apiBaseUrl.length - 1)
        : _config.apiBaseUrl;
    final uri = Uri.parse('$base/api/generate-paper');
    final headers = <String, String>{
      'Content-Type': 'application/json',
      if (_config.apiToken.isNotEmpty) 'X-Access-Token': _config.apiToken,
    };
    final resp = await http
        .post(
          uri,
          headers: headers,
          body: jsonEncode({
            'paper_id': paperId,
            'difficulty': difficulty.code,
          }),
        )
        .timeout(const Duration(seconds: 180));

    if (resp.statusCode != 200) {
      final msg = utf8.decode(resp.bodyBytes, allowMalformed: true);
      throw StateError('HTTP ${resp.statusCode}: $msg');
    }
    final paper = PaperRepository.importFromZipBytes(resp.bodyBytes);
    final rawVideoUrl = paper.partA.videoUrl;
    if (rawVideoUrl != null &&
        rawVideoUrl.startsWith('/') &&
        !rawVideoUrl.startsWith('//')) {
      final resolved = '$base$rawVideoUrl';
      return CelstPaper(
        schemaVersion: paper.schemaVersion,
        id: paper.id,
        title: paper.title,
        description: paper.description,
        partA: PartAData(
          title: paper.partA.title,
          fullScore: paper.partA.fullScore,
          modelAudio: paper.partA.modelAudio,
          videoAsset: paper.partA.videoAsset,
          videoUrl: resolved,
          burnedInSubtitles: paper.partA.burnedInSubtitles,
          subtitles: paper.partA.subtitles,
          text: paper.partA.text,
          highlightSentence: paper.partA.highlightSentence,
          speakerHint: paper.partA.speakerHint,
          prepareSec: paper.partA.prepareSec,
          recordSec: paper.partA.recordSec,
        ),
        partB: paper.partB,
        partC: paper.partC,
        audioAssets: paper.audioAssets,
      );
    }
    return paper;
  }

  Future<String> _generateViaSparkLite(
    XfCredential cred,
    String topic,
    String paperId,
    ExamDifficulty difficulty,
  ) async {
    final uri = buildXfSignedUri(
      host: 'spark-api.xf-yun.com',
      path: '/v1.1/chat',
      apiKey: cred.apiKey,
      apiSecret: cred.apiSecret,
    );
    final channel = WebSocketChannel.connect(uri);
    await channel.ready;

    final completer = Completer<String>();
    final buf = StringBuffer();
    final sub = channel.stream.listen(
      (event) {
        try {
          final json = jsonDecode(event.toString()) as Map<String, dynamic>;
          final header = json['header'] as Map<String, dynamic>? ?? const {};
          final code = (header['code'] as num?)?.toInt() ?? 0;
          if (code != 0) {
            if (!completer.isCompleted) {
              completer.completeError(
                XfApiException(code, header['message']?.toString() ?? 'Spark error', cred.name),
              );
            }
            return;
          }
          final choices = (json['payload'] as Map<String, dynamic>?)?['choices']
              as Map<String, dynamic>?;
          final texts = choices?['text'] as List<dynamic>? ?? const [];
          for (final t in texts) {
            buf.write((t as Map<String, dynamic>)['content']?.toString() ?? '');
          }
          if ((header['status'] as num?)?.toInt() == 2 &&
              !completer.isCompleted) {
            completer.complete(buf.toString().trim());
          }
        } catch (e) {
          if (!completer.isCompleted) completer.completeError(e);
        }
      },
      onError: (Object e) {
        if (!completer.isCompleted) completer.completeError(e);
      },
      onDone: () {
        if (!completer.isCompleted) completer.complete(buf.toString().trim());
      },
    );

    try {
      channel.sink.add(jsonEncode({
        'header': {'app_id': cred.appId},
        'parameter': {
          'chat': {
            'domain': 'lite',
            'temperature': 0.6,
            'max_tokens': 4096,
          },
        },
        'payload': {
          'message': {
            'text': [
              {'role': 'system', 'content': paperSystemPrompt},
              {
                'role': 'user',
                'content':
                    '主题：$topic\n难度档位：${difficulty.label}\n${difficulty.promptInstruction}\n试卷ID：$paperId\n只输出合法 JSON 对象。',
              },
            ],
          },
        },
      }));
      return await completer.future.timeout(const Duration(seconds: 75));
    } finally {
      await sub.cancel();
      await channel.sink.close(1000);
    }
  }

  Future<CelstPaper> _attachAzureAudioIfConfigured(
    CelstPaper paper,
    String rawJson,
    void Function(String status)? onStatus,
  ) async {
    if (!_config.hasAzureTts) return paper;
    try {
      final extracted = extractDialogueLines(rawJson);
      final dialogueLines = extracted.isNotEmpty
          ? extracted
          : parseDialogueTranscript(paper.partB.dialogueTranscript);
      final tts = AzureTtsClient(
        subscriptionKey: _config.azureSpeechKey,
        region: _config.effectiveAzureRegion,
      );
      final audioAssets = await tts.synthesizePaperAudio(
        paper,
        dialogueLines: dialogueLines,
        onStatus: onStatus,
      );
      if (audioAssets.isEmpty) return paper;
      return CelstPaper(
        schemaVersion: paper.schemaVersion,
        id: paper.id,
        title: paper.title,
        description: paper.description,
        partA: paper.partA,
        partB: paper.partB,
        partC: paper.partC,
        audioAssets: Map<String, Uint8List>.from(audioAssets),
      );
    } catch (_) {
      return paper;
    }
  }

  /// Extracts optional `dialogueLines` / `dialogue_lines` array from raw LLM JSON when provided.
  static List<Map<String, String>> extractDialogueLines(String raw) {
    try {
      var cleaned = raw.trim();
      cleaned = cleaned.replaceAll(RegExp(r'^```(?:json)?\s*'), '');
      cleaned = cleaned.replaceAll(RegExp(r'\s*```$'), '');
      final start = cleaned.indexOf('{');
      final end = cleaned.lastIndexOf('}');
      if (start == -1 || end <= start) return const [];
      final decoded = jsonDecode(cleaned.substring(start, end + 1));
      if (decoded is! Map<String, dynamic>) return const [];
      final rawLines = decoded['dialogueLines'] ?? decoded['dialogue_lines'];
      if (rawLines is! List<dynamic>) return const [];
      return rawLines
          .whereType<Map<String, dynamic>>()
          .map((m) => {
                'speaker': (m['speaker'] ?? 'F').toString(),
                'text': (m['text'] ?? '').toString(),
              })
          .where((m) => m['text']!.trim().isNotEmpty)
          .toList();
    } catch (_) {
      return const [];
    }
  }

  /// Parses speaker-prefixed lines (`M:` / `F:` / `Man:` / `Woman:`) from `partB.dialogueTranscript`
  /// so Azure TTS can synthesize two distinct voices without reading labels aloud.
  static List<Map<String, String>> parseDialogueTranscript(String? transcript) {
    final raw = (transcript ?? '').trim();
    if (raw.isEmpty) return const [];
    final linePattern = RegExp(
      r'^(M|F|Man|Woman|Male|Female|Boy|Girl)\s*[:：]\s*(.+)$',
      caseSensitive: false,
    );
    final out = <Map<String, String>>[];
    for (final rawLine in raw.split(RegExp(r'\r?\n'))) {
      final line = rawLine.trim();
      if (line.isEmpty) continue;
      final m = linePattern.firstMatch(line);
      if (m == null) continue;
      final tag = m.group(1)!.toLowerCase();
      final text = m.group(2)!.trim();
      if (text.isEmpty) continue;
      final isMale = tag == 'm' || tag == 'man' || tag == 'male' || tag == 'boy';
      out.add({'speaker': isMale ? 'M' : 'F', 'text': text});
    }
    return out;
  }

  /// Extracts, sanitizes (removes forbidden brackets from Part A/C), and validates AI JSON into a CelstPaper.
  static CelstPaper parseAndValidateAiPaperJson(
    String raw, {
    required String fallbackId,
    required String topic,
    ExamDifficulty difficulty = ExamDifficulty.standard,
  }) {
    var cleaned = raw.trim();
    cleaned = cleaned.replaceAll(RegExp(r'^```(?:json)?\s*'), '');
    cleaned = cleaned.replaceAll(RegExp(r'\s*```$'), '');
    final start = cleaned.indexOf('{');
    final end = cleaned.lastIndexOf('}');
    if (start == -1 || end <= start) {
      throw const FormatException('大模型返回中未找到有效 JSON 对象');
    }
    final decoded = jsonDecode(cleaned.substring(start, end + 1)) as Map<String, dynamic>;
    final manifest = (decoded['manifest'] is Map<String, dynamic>)
        ? Map<String, dynamic>.from(decoded['manifest'] as Map<String, dynamic>)
        : Map<String, dynamic>.from(decoded);

    manifest['id'] = (manifest['id'] as String?)?.trim().isNotEmpty == true
        ? manifest['id']
        : fallbackId;
    manifest['title'] = (manifest['title'] as String?)?.trim().isNotEmpty == true
        ? manifest['title']
        : 'AI 模拟卷 · $topic';

    String stripBrackets(String s) => s
        .replaceAll(RegExp(r'\([^)]*\)|\[[^\]]*\]'), ' ')
        .replaceAll(RegExp(r'[\(\)\[\]]'), ' ')
        .replaceAll(RegExp(r'\s+'), ' ')
        .trim();

    final partA = Map<String, dynamic>.from(manifest['partA'] as Map<String, dynamic>);
    partA['text'] = stripBrackets(partA['text']?.toString() ?? '');
    partA['modelAudio'] = 'audio/partA.mp3';
    manifest['partA'] = partA;

    final partB = Map<String, dynamic>.from(manifest['partB'] as Map<String, dynamic>);
    partB['dialogueAudio'] = 'audio/partB_dialogue.mp3';
    final askList = (partB['threeQuestions'] as List<dynamic>? ?? []);
    final ansList = (partB['fiveAnswers'] as List<dynamic>? ?? []);
    if (askList.length != 3) {
      throw FormatException('生成的三问数量应为 3 题，实际为 ${askList.length} 题');
    }
    if (ansList.length != 5) {
      throw FormatException('生成的五答数量应为 5 题，实际为 ${ansList.length} 题');
    }
    partB['threeQuestions'] = List.generate(askList.length, (i) {
      final q = Map<String, dynamic>.from(askList[i] as Map<String, dynamic>);
      q['computerReplyAudio'] = 'audio/partB_reply${i + 1}.mp3';
      return q;
    });
    partB['fiveAnswers'] = List.generate(ansList.length, (i) {
      final q = Map<String, dynamic>.from(ansList[i] as Map<String, dynamic>);
      q['questionAudio'] = 'audio/partB_q${i + 1}.mp3';
      return q;
    });
    manifest['partB'] = partB;

    final partC = Map<String, dynamic>.from(manifest['partC'] as Map<String, dynamic>);
    partC['storyTranscript'] = stripBrackets(partC['storyTranscript']?.toString() ?? '');
    partC['storyAudio'] = 'audio/partC_story.mp3';
    partC['recordSec'] ??= 120;
    manifest['partC'] = partC;

    if ((partA['text'] as String).isEmpty || (partC['storyTranscript'] as String).isEmpty) {
      throw const FormatException('生成的 Part A 或 Part C 正文为空');
    }

    return CelstPaper.fromJson(manifest);
  }
}
