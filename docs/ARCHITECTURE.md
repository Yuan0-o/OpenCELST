# OpenCELST · 开源版英语听说训练与全真模考系统方案 (v3.0 实战定稿)

> 项目名：**OpenCELST**（面向广东高考英语听说 CELST 及日常听说训练） ｜ 2026-12-25  
> 一套 Flutter 代码 + GitHub Actions 自动构建 **Windows EXE、网页版（绑定自有域名）、Android APK**

---

## 0. 核心决策与架构定稿

- **项目定位**：对标**广东高考英语听说考试（CELST）**全真机考流程（卷面 60 分 = Part A 模仿朗读 20 分 + Part B 角色扮演三问五答 16 分 + Part C 故事复述 24 分，按 `总分 ÷ 3` 四舍五入折算高考 20 分），兼顾日常单词/句子跟读纠音。不是玩具，是真能刷卷、回放对比、断网不丢题的实用工具。
- **多账号内嵌密钥池（GitHub Secrets + 自动轮换故障转移）**：
  - 源码仓库 **0 明文密钥**；你和朋友每人注册一份讯飞免费额度，汇总成 JSON 数组转 Base64 存入 **GitHub Secret (`XF_KEY_POOL_B64`)**，构建时通过 `--dart-define=XF_KEY_POOL_B64=...` 编译进客户端。
  - **语音与判分通道分离**：语音评测（ISE）与语音听写（IAT）走讯飞 WebSocket (`wss://`) 协议，共用 `{ name, appId, apiKey, apiSecret }`；开放题判分与 AI 出卷当前默认使用讯飞星辰 MaaS **Spark-X2.6-4B** OpenAI 兼容 HTTP 接口（`https://maas-api.cn-huabei-1.xf-yun.com/v2/chat/completions`，通过 VPS secrets / `server/.env` 注入 `SPARK_API_KEY`，零明文提交），同时保留 **Spark Lite**（`wss://spark-api.xf-yun.com/v1.1/chat` / `https://spark-api-open.xf-yun.com/v1`）作为备选兜底（供 12-31 冻结切换）。
  - **无感自动切换**：启动时随机均衡分配起始账号（把多人同时刷题的免费并发路数翻 N 倍）；当任一账号返回 `11200`（总额度用尽/过期）或 `11201`（当日额度用尽）或并发超限时，`XfKeyPool` 自动标记拉黑/冷却该账号，**在 100ms 内切到下一个朋友的账号并把内存刚录好的音频自动重推，界面零报错直接出分**。
- **低配电脑零重型编译器路线（Web 优先调试 + 云端自动出三端包）**：
  - 本地电脑**不装 Visual Studio C++（10GB+）、不装 Android Studio / Gradle**！
  - **第一顺位先在浏览器调通 `网页版`**：直接开 **GitHub Codespaces**（免费云端 4 核机器，自带 HTTPS 预览域名，本机只需开个浏览器就能写代码 + 测麦克风录音！），或本机只解压轻量 Flutter SDK 跑 `flutter run -d chrome`（`localhost` 免证书即可录音）。
  - 核心音频与题库链路全部基于**跨平台内存 `Uint8List`**（零 `dart:io File` 依赖），网页版调通后 `git push`，由 **GitHub Actions 云服务器全自动同时编译产出 `Android APK` + `Windows EXE` + 部署 `自有域名网页版`**。

```mermaid
flowchart LR
  Mic["麦克风 16kHz/16bit 单声道"] --> PreBuf["预缓冲队列\n(防握手吞首字 & iOS静音)"]
  PreBuf --> MemPcm["内存 PCM 缓存 + WAV 封装\n(支持原声回放 & 切号无感重推)"]
  PreBuf --> Framer["1280B / 40ms 切片器"]
  Pool["XfKeyPool 多账号密钥池\n(GitHub Secret 编译注入\n遇 11200/11201 自动切下一组)"] --> WS["讯飞三合一 WSS\nISE评测 / IAT听写 / Spark判分"]
  Framer --> WS
  MemPcm -. "某账号额度耗尽自动换号重推" .-> Framer
  WS --> Score["CELST 60分->20分折算\n红黄绿单词着色 + 错词切片回放"]
```

---

## 1. 技术栈选型（三端 100% 兼容）

| 模块 | 选型 | 关键职责 |
|---|---|---|
| 框架 & 状态管理 | Flutter (Dart 3) + `flutter_riverpod` | 三端同一套代码渲染；驱动机考严格倒计时状态机 |
| 录音采集 | `record` | Windows / Android / Web 均支持 `pcm16bits`、`16000Hz`、`mono` 流式采集 |
| 音频播放 & 会话 | `just_audio` + `audio_session` | 播放试卷原音、`滴`声提示、回放内存 WAV 录音、管理录音后音量路由恢复 |
| 讯飞通信与签名 | `web_socket_channel`、`crypto`、`http_parser` | 三合一 WebSocket 流式通信与 HMAC-SHA256 动态签名 |
| 评测结果解析 | `xml` | 解析讯飞 ISE 四层 XML（拒识拦截、四维百分制、单词起止帧、音素错音） |
| 题库导入与解压 | `file_picker`（`withData: true`）、`archive` | 直接在内存中解压 `.zip`，三端零差异运行 |
| 本地持久化 | `shared_preferences` + `drift`（`drift_flutter`） | 缓存已耗尽 Key 冷却状态、练习记录、错词本与已导入题库 |
| 开源许可 | MIT License | 源码公开不含任何私钥与受版权保护的商业真题 |

---

## 2. 多账号密钥池与自动切换设计

### 2.1 密钥池 JSON 结构（你和朋友一人一条）

本地准备一个**绝不提交进 Git** 的 `keys.json`：

```json
[
  {
    "name": "Yuan",
    "appId": "a1b2c3d4",
    "apiKey": "xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
    "apiSecret": "yyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyy"
  },
  {
    "name": "FriendA",
    "appId": "e5f6g7h8",
    "apiKey": "zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz",
    "apiSecret": "wwwwwwwwwwwwwwwwwwwwwwwwwwwwwwww"
  }
]
```

> **为什么转成 Base64 存进 GitHub Secret？**  
> 直接把带双引号和换行的 JSON 传给 `--dart-define` 在 Windows PowerShell / Linux Bash / GitHub Actions 里极易因引号转义报错。先转成单行 Base64 字符串存入 GitHub Secret **`XF_KEY_POOL_B64`**，三端构建 100% 稳如磐石：
> - macOS / Linux 生成命令：`base64 -w 0 keys.json`（macOS 用 `base64 -i keys.json | tr -d '\n'`）
> - Windows PowerShell 生成命令：`[Convert]::ToBase64String([IO.File]::ReadAllBytes("keys.json"))`

### 2.2 自动切换策略与额度倍增账本

| 讯飞返回码 / 异常 | 含义 | `XfKeyPool` 自动动作 |
|---|---|---|
| `code == 11200` | 该账号总免费额度耗尽 / 服务过期 / 未开通 | 标记该账号 **`exhausted`（持久化跳过）**，立即切下一账号并用内存 PCM 无感重推 |
| `code == 11201` | 该账号当日流控上限耗尽 | 标记该账号**冷却至次日 00:00**，立即切下一账号无感重推 |
| `10114 / 11202 / 11203` 或连接超时 | 当前账号并发路数已满（如朋友正好在同一秒评测） | 标记该账号**短暂冷却 20 秒**，立即切下一账号无感重推 |
| WebSocket `401 / 403` | 密钥填错或设备系统时钟偏差 >5 分钟 | 先触发一次自动时钟偏移校准重试；仍失败则禁用该组 Key 并切下一组 |

- **额度与并发收益**：假设你 + 3 位朋友共 4 组免费号塞进池子，不仅可用评测总量直接扩到 **4 万次+**（足够高三刷一整年），同时在线并发能力也扩为 **4 倍**，还支持在 App 设置页随时手动追加第 5 组临时 Key。

---

## 3. 广东高考 CELST 题型与全链路评分映射

| 模块 | 考纲流程与时间 | 卷面分 | 评分引擎与折算规则 |
|---|---|---|---|
| **Part A 模仿朗读** | 听两遍原音跟读 → 60s 准备 → 滴声后约 45~60s 正式朗读 | **20 分** | 讯飞 `/v2/open-ise` (`read_chapter`)：先拦截 `is_rejected` / `except_info`；综合 `accuracy_score`（准确度 50%）、`fluency_score`（流利度 30%）、`integrity_score`（完整度 20%）映射为 0~20 分 |
| **Part B 角色扮演** | 听情景对话 → **三问**（每题中文提示 20s 准备 + 10s 提问 + 电脑播回答）→ **五答**（电脑提问 + 10s 作答） | **16 分**<br>(三问6分+五答10分) | 讯飞 `/v2/iat` (`language: "en_us"`) 转写文本 → 星火 **Spark Lite** (`wss://spark-api.xf-yun.com/v1.1/chat`, `domain: "lite"`) 按 Rubric 判分：<br>• **三问**（每题 2 分）：疑问词/核心要点 1 分 + 疑问句语序与时态语法 1 分<br>• **五答**（每题 2 分）：关键信息点命中 1.5 分 + 语法人称正确 0.5 分 |
| **Part C 故事复述** | 听两遍独白（带梗概提示词记笔记）→ 60s 准备 → 滴声后 **90~120s 复述** | **24 分** | **45s 后遇 >250ms 句间静音自动平滑切段听写**（突破讯飞听写单次 60s 上限且不劈开单词）→ 星火核对 **8~10 个预设故事信息点覆盖率（18 分）+ 人称时态连贯度（6 分）** |
| **全卷折算** | 全程约 25~30 分钟不可暂停状态机 | **60 分** | **高考计分 = `round(卷面总分 / 3)`（满分 20 分）**，同步展示卷面明细与逐题音频诊断 |

---

## 4. 核心可运行代码（已修复全部协议细节）

建工程与装包命令：

```bash
flutter create --platforms=windows,android,web --org org.opencelst opencelst
cd opencelst
flutter pub add flutter_riverpod record just_audio audio_session web_socket_channel \
  crypto http_parser xml file_picker archive shared_preferences
```

### 4.1 多账号密钥池与自动故障转移 (`lib/core/auth/xf_key_pool.dart`)

```dart
import 'dart:convert';
import 'dart:math';

class XfCredential {
  final String name;
  final String appId;
  final String apiKey;
  final String apiSecret;

  const XfCredential({
    required this.name,
    required this.appId,
    required this.apiKey,
    required this.apiSecret,
  });

  factory XfCredential.fromJson(Map<String, dynamic> j) => XfCredential(
        name: j['name'] as String? ?? 'Key',
        appId: (j['appId'] as String).trim(),
        apiKey: (j['apiKey'] as String).trim(),
        apiSecret: (j['apiSecret'] as String).trim(),
      );
}

class XfKeyPool {
  static const _envB64 = String.fromEnvironment('XF_KEY_POOL_B64');
  final List<XfCredential> _keys = [];
  final Map<String, DateTime> _cooldownUntil = {};
  int _cursor = 0;

  XfKeyPool({List<XfCredential> extraLocalKeys = const []}) {
    if (_envB64.isNotEmpty) {
      final jsonStr = utf8.decode(base64.decode(_envB64));
      final list = jsonDecode(jsonStr) as List<dynamic>;
      _keys.addAll(
        list.map((e) => XfCredential.fromJson(e as Map<String, dynamic>)),
      );
    }
    _keys.addAll(extraLocalKeys);
    if (_keys.isNotEmpty) {
      // 随机起始游标，避免你和朋友同一时间刷题都挤在第一个账号上撞并发限制
      _cursor = Random().nextInt(_keys.length);
    }
  }

  bool get hasKeys => _keys.isNotEmpty;
  List<XfCredential> get allKeys => List.unmodifiable(_keys);

  /// 按轮询顺序获取当前可用的下一个账号
  XfCredential nextAvailable() {
    if (_keys.isEmpty) {
      throw StateError('未配置任何讯飞密钥，请通过 XF_KEY_POOL_B64 注入或在设置中添加');
    }
    final now = DateTime.now();
    for (var i = 0; i < _keys.length; i++) {
      final idx = (_cursor + i) % _keys.length;
      final cred = _keys[idx];
      final until = _cooldownUntil[cred.appId];
      if (until == null || now.isAfter(until)) {
        _cursor = (idx + 1) % _keys.length;
        return cred;
      }
    }
    // 若全部处于短期冷却中，兜底取冷却最早结束的一个重试
    final sorted = _keys.toList()
      ..sort((a, b) => (_cooldownUntil[a.appId] ?? now)
          .compareTo(_cooldownUntil[b.appId] ?? now));
    return sorted.first;
  }

  /// 根据讯飞错误码自动熔断/切换该账号；返回 true 表示应立即换号重试
  bool reportErrorAndShouldFailover(XfCredential cred, int code) {
    final now = DateTime.now();
    if (code == 11200) {
      // 总额度用完 / 未授权：长久跳过（冷却 365 天）
      _cooldownUntil[cred.appId] = now.add(const Duration(days: 365));
      return _keys.length > 1;
    }
    if (code == 11201) {
      // 当日免费流控耗尽：冷却至次日凌晨
      final tomorrow = DateTime(now.year, now.month, now.day + 1, 0, 5);
      _cooldownUntil[cred.appId] = tomorrow;
      return _keys.length > 1;
    }
    if (code == 10114 || code == 11202 || code == 11203) {
      // 并发路数或 QPS 临时满载：冷却 20 秒换下一个号
      _cooldownUntil[cred.appId] = now.add(const Duration(seconds: 20));
      return _keys.length > 1;
    }
    return false;
  }

  /// 高阶封装：传入一次评测/听写/星火任务，遇额度耗尽自动换号无缝重跑
  Future<T> runWithFailover<T>(
    Future<T> Function(XfCredential cred) task,
  ) async {
    final maxAttempts = max(1, _keys.length);
    Object? lastError;
    for (var attempt = 0; attempt < maxAttempts; attempt++) {
      final cred = nextAvailable();
      try {
        return await task(cred);
      } on XfApiException catch (e) {
        lastError = e;
        final canRetry = reportErrorAndShouldFailover(cred, e.code);
        if (!canRetry) rethrow;
      }
    }
    throw lastError!;
  }
}

class XfApiException implements Exception {
  final int code;
  final String message;
  final String keyName;
  XfApiException(this.code, this.message, this.keyName);
  @override
  String toString() => '[$keyName] 讯飞接口错误($code): $message';
}
```

### 4.2 三合一通用签名与评测报文（修复 `[word]` 节点、GBK 乱码与百分制开关）

```dart
import 'dart:convert';
import 'dart:typed_data';
import 'package:crypto/crypto.dart';
import 'package:http_parser/http_parser.dart';

/// 通用 WebSocket 签名（评测 ISE、听写 IAT、星火 Spark Lite 三者完全通用！）
/// - 语音评测: host='ise-api.xfyun.cn',   path='/v2/open-ise'
/// - 语音听写: host='iat-api.xfyun.cn',   path='/v2/iat'
/// - 星火Lite: host='spark-api.xf-yun.com', path='/v1.1/chat'
Uri buildXfSignedUri({
  required String host,
  required String path,
  required String apiKey,
  required String apiSecret,
  Duration clockOffset = Duration.zero,
}) {
  final date = formatHttpDate(DateTime.now().toUtc().add(clockOffset));
  final origin = 'host: $host\ndate: $date\nGET $path HTTP/1.1';
  final signature = base64.encode(
    Hmac(sha256, utf8.encode(apiSecret)).convert(utf8.encode(origin)).bytes,
  );
  final auth = 'api_key="$apiKey", algorithm="hmac-sha256", '
      'headers="host date request-line", signature="$signature"';

  return Uri(
    scheme: 'wss',
    host: host,
    path: path,
    queryParameters: {
      'authorization': base64.encode(utf8.encode(auth)),
      'date': date,
      'host': host,
    },
  );
}

/// 讯飞英文评测文本清洗：read_word 必须用 [word]，句/篇必须用 [content]，且剔除非法括号
String formatEnglishIseText(String category, String rawText) {
  var cleaned = rawText
      .replaceAll(RegExp(r'\([^)]*\)|\[[^\]]*\]'), ' ')
      .replaceAll(RegExp(r'[\(\)\[\]]'), ' ')
      .replaceAll('’', "'")
      .replaceAll(RegExp(r'\s+'), ' ')
      .trim();

  if (category == 'read_word') {
    cleaned = cleaned.replaceAll(RegExp(r"[^a-zA-Z0-9.\-'\s]"), '');
    return '\uFEFF[word]\n$cleaned';
  }
  return '\uFEFF[content]\n$cleaned';
}

/// ISE 首帧 (cmd=ssb, status=0)，开启 utf8 返回与英文百分制全维度音素诊断
String buildIseStartFrame({
  required String appId,
  required String category, // 'read_word' | 'read_sentence' | 'read_chapter'
  required String text,
}) {
  return jsonEncode({
    'common': {'app_id': appId},
    'business': {
      'sub': 'ise',
      'ent': 'en_vip',
      'category': category,
      'cmd': 'ssb',
      'text': formatEnglishIseText(category, text),
      'tte': 'utf-8',
      'ttp_skip': true,
      'aue': 'raw',
      'auf': 'audio/L16;rate=16000',
      'rstcd': 'utf8',
      'rst': 'entirety',
      'ise_unite': '1',
      'extra_ability': 'multi_dimension;syll_phone_err_msg',
    },
    'data': {'status': 0},
  });
}

/// ISE 音频帧 (cmd=auw)：首帧 aus=1/status=1，中间 aus=2/status=1，尾帧 aus=4/status=2
/// 注意：ISE 接口音频字段名为 data.data（而 IAT 听写接口为 data.audio）
String buildIseAudioFrame(int aus, int status, List<int> pcmChunk) {
  return jsonEncode({
    'business': {'cmd': 'auw', 'aus': aus, 'aue': 'raw'},
    'data': {'status': status, 'data': base64.encode(pcmChunk)},
  });
}

/// Spark Lite 开放题判分请求报文 (wss://spark-api.xf-yun.com/v1.1/chat)
/// 注意：temperature 取值范围为 (0, 1]，不可传 0，低随机性传 0.1
String buildSparkLiteGradePayload({
  required String appId,
  required String rubricPrompt,
}) {
  return jsonEncode({
    'header': {'app_id': appId},
    'parameter': {
      'chat': {'domain': 'lite', 'temperature': 0.1, 'max_tokens': 512},
    },
    'payload': {
      'message': {
        'text': [
          {'role': 'user', 'content': rubricPrompt},
        ],
      },
    },
  });
}
```

### 4.3 1280B 切片器与跨平台内存 WAV 封装（三端零 `dart:io` 依赖）

```dart
/// 将麦克风不固定大小的 PCM 数据块切为标准 1280 字节（40ms）帧
class PcmChunkFramer {
  static const int frameBytes = 1280;
  final BytesBuilder _stash = BytesBuilder(copy: false);

  List<Uint8List> push(Uint8List chunk) {
    _stash.add(chunk);
    if (_stash.length < frameBytes) return const [];
    final all = _stash.takeBytes();
    final out = <Uint8List>[];
    var offset = 0;
    while (offset + frameBytes <= all.length) {
      out.add(Uint8List.sublistView(all, offset, offset + frameBytes));
      offset += frameBytes;
    }
    if (offset < all.length) _stash.add(Uint8List.sublistView(all, offset));
    return out;
  }

  Uint8List flushRemainder() => _stash.takeBytes();
}

/// 内存中直接给 16k/16bit/单声道 PCM 套上 44 字节 WAV 头，Web/EXE/APK 均可直接喂给 just_audio 回放
Uint8List wrapPcm16kMonoAsWav(Uint8List pcmBytes) {
  final header = ByteData(44)
    ..setUint32(0, 0x52494646, Endian.big) // "RIFF"
    ..setUint32(4, 36 + pcmBytes.length, Endian.little)
    ..setUint32(8, 0x57415645, Endian.big) // "WAVE"
    ..setUint32(12, 0x666d7420, Endian.big) // "fmt "
    ..setUint32(16, 16, Endian.little)
    ..setUint16(20, 1, Endian.little)
    ..setUint16(22, 1, Endian.little)
    ..setUint32(24, 16000, Endian.little)
    ..setUint32(28, 32000, Endian.little)
    ..setUint16(32, 2, Endian.little)
    ..setUint16(34, 16, Endian.little)
    ..setUint32(36, 0x64617461, Endian.big) // "data"
    ..setUint32(40, pcmBytes.length, Endian.little);
  return Uint8List(44 + pcmBytes.length)
    ..setRange(0, 44, header.buffer.asUint8List())
    ..setRange(44, 44 + pcmBytes.length, pcmBytes);
}
```

---

## 5. 题库包格式 `.zip`（对齐广东听说真卷）

一套卷 = 一个 `.zip`（`manifest.json` + `audio/*.mp3`），朋友之间微信/网盘直接传 zip 导入：

```json
{
  "id": "celst-mock-01",
  "title": "广东高考英语听说全真模拟卷（一）",
  "partA": {
    "title": "Part A Reading Aloud",
    "fullScore": 20,
    "modelAudio": "audio/partA.mp3",
    "text": "Tea is one of the most popular drinks in China. It has a history of thousands of years.",
    "prepareSec": 60,
    "recordSec": 50
  },
  "partB": {
    "title": "Part B Role Play",
    "fullScore": 16,
    "scenarioZh": "角色：你是李华。任务：向外国朋友 Tom 了解他加入学校音乐社团的经历，并回答电脑提问。",
    "dialogueAudio": "audio/partB_dialogue.mp3",
    "threeQuestions": [
      {
        "promptZh": "你是什么时候加入这个社团的？",
        "prepareSec": 20,
        "recordSec": 10,
        "keyPoints": ["when", "join", "club"],
        "references": ["When did you join the club?"],
        "computerReplyAudio": "audio/partB_reply1.mp3",
        "computerReplyTranscript": "I joined the music club in 2023."
      }
    ],
    "fiveAnswers": [
      {
        "questionAudio": "audio/partB_q1.mp3",
        "questionEn": "When did Tom join the music club?",
        "recordSec": 10,
        "keyPoints": ["2023"],
        "references": ["In 2023.", "He joined it in 2023."]
      }
    ]
  },
  "partC": {
    "title": "Part C Retelling",
    "fullScore": 24,
    "storyHintZh": "梗概：Tom 去年参加校音乐节，起初紧张忘词，在队友鼓励下顺利完成演出并获奖。",
    "keywords": ["music festival (音乐节)", "nervous (紧张的)", "encourage (鼓励)", "prize (奖项)"],
    "storyAudio": "audio/partC_story.mp3",
    "playCount": 2,
    "prepareSec": 60,
    "recordSec": 110,
    "keyPoints": [
      "Tom took part in the school music festival last year",
      "He felt very nervous at first and forgot the lyrics",
      "His teammates encouraged him",
      "He finished the performance successfully and won a prize"
    ]
  }
}
```

### 5.1 AI 自动出卷与外部题源接入架构

无论题源来自 **AI 自动生成**、**手工导入**，还是**未来接入的其他合法合规外部题源转换**，内部全部统一输出为标准 `.zip`（`manifest.json` + `audio/*.mp3`）并登记到在线清单 `papers/index.json`。前端只需通过统一的 **`PaperSourceAdapter`** 读取（内置在线卷库 / 本地 `.zip` 导入 / 在线 AI 实时生成），后续扩展新题源**零前端代码返工**：

```mermaid
flowchart LR
  AI["AI 大模型出卷\n(DeepSeek / Gemini / GLM-4-Flash / 星火)"] --> Builder["统一转换与配音管道\nedge-tts 男女双音色 + ffmpeg 拼接"]
  Ext["未来外部合规题源\n(转换脚本)"] --> Builder
  Local["手动编写 / 分享"] --> Zip[".zip 标准包\nmanifest.json + audio/*.mp3"]
  Builder --> Zip
  Zip --> Index["在线卷库清单\nopencelst.cv/papers/index.json"]
  Index --> Adapter["前端统一接口\nPaperSourceAdapter"]
  Zip --> Adapter
```

1. **前期主力方案（0 成本全自动高质量，直接跑在 GitHub Actions）**：
   - 在仓库内置 **`tools/ai_paper_generator.py`** 与手动/定时工作流 **`.github/workflows/generate-paper.yml`**。
   - **一键剧本生成**：调用 OpenAI 兼容大模型（支持 DeepSeek、Gemini、免费 GLM-4-Flash 或讯飞星火）按严格 JSON Schema 输出一套完整广东高考 CELST 模拟卷：
     - **Part A**：120~140 词地道朗读短文（带意群断句参考）。
     - **Part B**：双人情景对话剧本 + 三问（中文提示、参考疑问句、电脑回复）+ 五答（盲听问句、要点与参考答案）。
     - **Part C**：中文故事梗概 + 4~5 个核心关键词 + 250~300 词记叙文独白 + 8~10 个精确踩分点。
   - **免费高仿真语音合成**：自动调用免费神经网络语音 **`edge-tts`**（英美男女双音色切换、`rate=-10%` 对齐高考语速），并用 `ffmpeg` / `pydub` 自动拼接 Part B 男女双人对话与考场指令提示音，输出全套 `.mp3`。
   - **自动发布**：打包成 `.zip` 自动上传发布到 **`opencelst.cv/papers/`** 并更新 `index.json`，朋友打开网页刷新就能刷到新卷。
2. **后期扩展（网页端实时“AI 现出一套新卷” + 外部题源）**：
   - 后期把同款脚本挂到你国外服务器 **`api.opencelst.cv`**（轻量 FastAPI + `edge-tts`），实现网页上点一下按钮 **15 秒实时生成带音频新卷**。
   - 若未来想接入其他合规来源题库，只需写一个几十行的解析脚本输出同款 `.zip` 即可无缝挂载。

---

## 6. 自有域名网页部署 + GitHub Actions 三端自动出包教程

### 6.1 网页版部署到你自己的域名 `opencelst.cv`（0 元 + 自动 HTTPS + 密码门禁防路人刷额度）

浏览器录音强制要求 **HTTPS**。最省心、国内也能直连的方案是 **Cloudflare Pages + Cloudflare Zero Trust Access（50 人以内永久免费）**；你的国外服务器二期可专门绑定 **`api.opencelst.cv`**，用来跑轻量账号系统（PocketBase）以及实时 AI 出卷 / TTS 接口。

1. **托管 `opencelst.cv` DNS 到 Cloudflare**（若已在 Cloudflare 则跳过）。
2. **创建 Pages 项目**：
   - 登录 Cloudflare 控制台 → **Workers & Pages** → **Create** → **Pages** → 选择 **Upload assets（或由下方 GitHub Actions 自动推送）**，项目名填 `opencelst`。
   - 进入该项目的 **Custom domains（自定义域）** → 填入 **`opencelst.cv`**（如需 `www` 可一并绑定），Cloudflare 会自动签发 HTTPS 证书并配好解析。
3. **加一道免费访问门禁（保护内嵌的密钥池不被外人或爬虫偷用）**：
   - 进入 Cloudflare **Zero Trust** → **Access** → **Applications** → **Add an application** → 选 **Self-hosted**。
   - Application Domain 填 **`opencelst.cv`**。
   - Policy 规则选 **Emails**（填入你和几个朋友的邮箱）或 **One-time PIN**：朋友在 iPhone Safari / 电脑浏览器第一次打开 `https://opencelst.cv` 时收一个验证码登录，有效期设 **1 个月（30 days）**。未登录的外人连 `main.dart.js` 静态文件都下载不到，内嵌密钥在公网也固若金汤！
4. **解决国内加载 Flutter Web 字体/引擎慢的问题**：
   - 打包命令必须加 **`--no-web-resources-cdn`**（让 CanvasKit / WASM 与字体全部从你自己的域名同源加载，绝不请求被墙的 `gstatic.com`），并在 `pubspec.yaml` 内置一份精简中文字体。
5. **二期扩展（国外服务器挂载 `api.opencelst.cv`）**：
   - 将你的国外服务器 IP 通过 A 记录解析到 **`api.opencelst.cv`**（可开启小橙云代理 + Full Strict SSL），后期部署 **PocketBase**（账号与成绩同步）和 **FastAPI + edge-tts**（网页端实时 AI 出卷），前端控制流与出卷走 `api.opencelst.cv`，实时录音评测流依旧直连讯飞国内节点。

### 6.2 GitHub Secrets + GitHub Actions 一键构建 EXE / APK / Web

1. 打开你的 GitHub 仓库 `Yuan0-o/OpenCELST` → **Settings** → **Secrets and variables** → **Actions** → **New repository secret**：
   - `XF_KEY_POOL_B64`：填入你和朋友密钥池 `keys.json` 的 Base64 字符串。
   - （可选自动部署网页）`CF_API_TOKEN` 与 `CF_ACCOUNT_ID`：填入 Cloudflare API 令牌。
2. 新建 `.github/workflows/release.yml`（每次 `git push` 或打 `v*` 标签，云端自动帮你编译三端，本地甚至不需要装 Android Studio 也能拿 APK！）：

```yaml
name: Build & Deploy OpenCELST (EXE + APK + Web)

on:
  push:
    branches: [main]
  workflow_dispatch:

jobs:
  lint-check:
    name: 20秒极速语法预检 (防等半天编译才发现拼写错误)
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: subosito/flutter-action@v2
        with:
          channel: stable
          cache: true
      - run: flutter pub get && flutter analyze

  build-web-and-deploy:
    needs: lint-check
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: subosito/flutter-action@v2
        with:
          channel: stable
          cache: true
      - run: flutter pub get
      - name: Build Web with Embedded KeyPool
        run: |
          flutter build web --release --no-web-resources-cdn \
            --dart-define=XF_KEY_POOL_B64=${{ secrets.XF_KEY_POOL_B64 }}
      - name: Deploy to Cloudflare Pages (绑定你的域名)
        if: ${{ secrets.CF_API_TOKEN != '' }}
        uses: cloudflare/wrangler-action@v3
        with:
          apiToken: ${{ secrets.CF_API_TOKEN }}
          accountId: ${{ secrets.CF_ACCOUNT_ID }}
          command: pages deploy build/web --project-name=opencelst

  build-android-apk:
    needs: lint-check
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-java@v4
        with:
          distribution: temurin
          java-version: '17'
      - uses: subosito/flutter-action@v2
        with:
          channel: stable
          cache: true
      - run: flutter pub get
      - name: Build Release APK with Embedded KeyPool
        run: |
          flutter build apk --release --split-per-abi \
            --dart-define=XF_KEY_POOL_B64=${{ secrets.XF_KEY_POOL_B64 }}
      - uses: actions/upload-artifact@v4
        with:
          name: OpenCELST-Android-APK
          path: build/app/outputs/flutter-apk/*.apk

  build-windows-exe:
    needs: lint-check
    runs-on: windows-latest
    steps:
      - uses: actions/checkout@v4
      - uses: subosito/flutter-action@v2
        with:
          channel: stable
          cache: true
      - run: flutter pub get
      - name: Build Windows Release EXE with Embedded KeyPool
        run: |
          flutter build windows --release `
            --dart-define=XF_KEY_POOL_B64="${{ secrets.XF_KEY_POOL_B64 }}"
      - uses: actions/upload-artifact@v4
        with:
          name: OpenCELST-Windows-x64
          path: build/windows/x64/runner/Release/
```

---

## 7. 账号系统与国外服务器方案（前期预留、后期挂载）

### 7.1 三个关键结论
1. **不需要专门买云服务器**：
   - **0 元 Serverless 首选**：直接用 **Cloudflare Workers + D1（云端 SQLite 数据库）**，和你的前端网页绑在同一个自定义域名下（`celst.你的域名.com/api/*`），免运维、零跨域、每天免费 10 万次请求；或者用 **Supabase（选新加坡节点）**，官方自带 `supabase_flutter` 注册登录与 PostgreSQL 数据库。
   - **若你已有国外小 VPS**：直接丢一个 **PocketBase**（仅 15MB 的单文件程序，512MB 内存即可跑，自带完整账号系统、SQLite 与可视化后台）。
2. **国外的服务在国内完全可用（且免去 20 天 ICP 备案），但必须“控制流与音频流分离”**：
   - **控制流走国外**（登录、拉配置、交卷存成绩 JSON，每次不到 2KB，200ms 延迟毫无感知；注意**务必绑定你自己的域名**，不要裸用国外平台默认的 `*.pages.dev` / `*.workers.dev` 三级域名以免被个别运营商阻断）。
   - **实时音频流直连国内**（评测、听写每 40ms 一帧音频，依然由客户端直连讯飞国内节点 `*.xfyun.cn`，延迟 <30ms，绝不能让音频绕道国外服务器中转！）。
3. **实施时机：前 3 天坚决不做登录，第 2 周无缝加上！**
   - 前 3 天把全部精力放在“录音不吞字 + ABC 三大题型评测判分 + 三端云构建跑通”上；
   - **第 1 天写本地成绩单数据结构时只需预留两个字段**：`userId: "local"` 与 `synced: false`。第 2 周接上账号系统后，用户一登录即可把本地 `synced == false` 的历史成绩和错词一键同步上云，**核心评测与机考页面零返工**。

---

## 8. 三天极速打通作战表（低配电脑零本地重编译版）

| 时间节点 | 核心任务 | 验收标志（跑通即过关） |
|---|---|---|
| **今晚（Day 0，2小时）** | 1. GitHub 仓库改名 `OpenCELST`，在仓库页直接点 **Code → Codespaces → Create codespace**（免费开启云端开发环境，本机零安装）<br>2. 讯飞控制台开好第 1 组号（评测+听写+Spark Lite，关 IP 白名单）<br>3. 在 Codespaces 跑起 `flutter run -d web-server --web-port 8080`，点开它自动生成的 HTTPS 预览网址测通**录一句英文 → 出百分制分** | 本机只开一个浏览器窗口，对着麦克风读一句英文，页面跳出讯飞总分、准确度、流利度与单词分 |
| **Day 1（明天）** | 1. 接入 `XfKeyPool` 多账号池（测通 `11200/11201` 自动切下一个号无感重推）<br>2. 接入内存 WAV 封装 + `just_audio` 原声回放 + 红黄绿单词着色与拒识拦截<br>3. 完成 **CELST Part A 模仿朗读 (20分)** + 本地历史存储（预留 `userId` / `synced` 字段） | 浏览器里能完整跑完 Part A 并回放自己的录音；推一次 GitHub Actions 首次拿到云端编译的 APK 与 EXE |
| **Day 2（后天）** | 1. 接通 `/v2/iat` 英文听写（含 45s 静音平滑切段）+ `/v1.1/chat` 星火 Lite 判分<br>2. 完成 **Part B 三问五答 (16分)** + **Part C 故事复述 (24分)** + 全卷 `÷3` 成绩单<br>3. 接入 `.zip` 内存解压导入 + 用 Edge-TTS 做第 1 套完整模拟卷 | 从头到尾做完一套 ABC 三部分模拟卷，交卷立刻出 20 分制高考折算总分与逐题解析 |
| **Day 3（大后天）** | 1. 收集齐朋友们的讯飞 Key 生成 `XF_KEY_POOL_B64` 填入 GitHub Secret<br>2. 检查 `AndroidManifest.xml` 权限与 iPhone Safari 录音释放细节<br>3. `git push` 触发 GitHub Actions：自动把 **Web 版部署到你的域名**，同时下载 Actions 编好的 **APK 和 EXE** 发给朋友实测！ | **本机没装任何重型编译器，三端全部交付**：网页绑好域名能考、安卓装 APK 能考、电脑打开 EXE 能考！ |

---

## 9. 必查防翻车清单（发包前过一遍）

- [ ] `android/app/src/main/AndroidManifest.xml` 已加 `<uses-permission android:name="android.permission.INTERNET"/>` 和 `RECORD_AUDIO`。
- [ ] 每个朋友的讯飞控制台里，**语音评测（流式版）、语音听写（流式版）、Spark Lite** 三个服务都点开了，且 **IP 白名单处于关闭状态**。
- [ ] `keys.json` 已加入 `.gitignore`，绝不 `git add` 明文密钥。
- [ ] 录音点击/滴声触发瞬间**先同步调 `recorder.startStream()` 写入内存缓冲，同时并行连 WebSocket**（既防吞掉开头第一个单词，又防 iPhone Safari 网页版录出全静音）。
- [ ] 每题录音结束必须调 `await recorder.stop()` 释放麦克风，否则手机/网页下一题播听力时音量会被系统压低 70%。
