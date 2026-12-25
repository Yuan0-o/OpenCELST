import 'package:flutter/material.dart';

import 'core/auth/xf_key_pool.dart';
import 'core/models/exam_result.dart';
import 'core/papers/paper_repository.dart';
import 'core/xfyun/celst_evaluator.dart';
import 'ui/screens/exam_flow_screen.dart';
import 'ui/screens/login_test_screen.dart';
import 'ui/screens/score_report_screen.dart';
import 'ui/theme/celst_theme.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(const OpenCelstApp());
}

class OpenCelstApp extends StatefulWidget {
  const OpenCelstApp({super.key});

  @override
  State<OpenCelstApp> createState() => _OpenCelstAppState();
}

enum _AppRoute { loginTest, exam, report }

class _OpenCelstAppState extends State<OpenCelstApp> {
  final XfKeyPool _keyPool = XfKeyPool();
  final PaperRepository _paperRepo = PaperRepository();
  late final CelstEvaluator _evaluator = CelstEvaluator(_keyPool);

  _AppRoute _route = _AppRoute.loginTest;
  ExamStartConfig? _activeConfig;
  ExamRecord? _lastRecord;

  @override
  void initState() {
    super.initState();
    _keyPool.loadPersistedState().then((_) {
      if (mounted) setState(() {});
    });
  }

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'OpenCELST · 广东省普通高考英语听说模拟考试',
      debugShowCheckedModeBanner: false,
      theme: CelstColors.theme(),
      home: switch (_route) {
        _AppRoute.loginTest => LoginTestScreen(
            keyPool: _keyPool,
            paperRepository: _paperRepo,
            onStartExam: (cfg) {
              setState(() {
                _activeConfig = cfg;
                _route = _AppRoute.exam;
              });
            },
          ),
        _AppRoute.exam => ExamFlowScreen(
            config: _activeConfig!,
            evaluator: _evaluator,
            onFinished: (record) {
              setState(() {
                _lastRecord = record;
                _route = _AppRoute.report;
              });
            },
            onExit: () => setState(() => _route = _AppRoute.loginTest),
          ),
        _AppRoute.report => ScoreReportScreen(
            paper: _activeConfig!.paper,
            record: _lastRecord!,
            volume: _activeConfig!.volume,
            onRetry: () => setState(() => _route = _AppRoute.exam),
            onHome: () => setState(() => _route = _AppRoute.loginTest),
          ),
      },
    );
  }
}
