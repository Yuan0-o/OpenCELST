import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../../core/auth/auth_controller.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';

/// Controller for triggering graphic CAPTCHA refreshes from a parent form.
class GraphicCaptchaController extends ChangeNotifier {
  int _nonce = 0;
  String? _token;

  int get refreshNonce => _nonce;
  String? get token => _token;

  void setToken(String? nextToken) {
    _token = (nextToken != null && nextToken.isNotEmpty) ? nextToken : null;
  }

  void refresh() {
    _token = null;
    _nonce++;
    notifyListeners();
  }
}

/// Controller for resetting an embedded [HumanVerifySliderCard] from a parent form.
class HumanVerifySliderController extends ChangeNotifier {
  int _nonce = 0;
  HumanVerifyChallenge? _pendingChallenge;

  int get resetNonce => _nonce;

  HumanVerifyChallenge? consumePendingChallenge() {
    final ch = _pendingChallenge;
    _pendingChallenge = null;
    return ch;
  }

  void reset({HumanVerifyChallenge? nextChallenge}) {
    _pendingChallenge = nextChallenge;
    _nonce++;
    notifyListeners();
  }
}

/// Modern iOS Liquid Glass 4-character alphanumeric graphic CAPTCHA input + image.
class GraphicCaptchaField extends StatefulWidget {
  static const Key fieldKey = ValueKey('graphic-captcha-field');
  static const Key inputKey = ValueKey('graphic-captcha-input');
  static const Key refreshKey = ValueKey('graphic-captcha-refresh');

  final AuthController authController;
  final TextEditingController textController;
  final GraphicCaptchaController? captchaController;
  final ValueChanged<String?>? onTokenChanged;

  const GraphicCaptchaField({
    super.key = fieldKey,
    required this.authController,
    required this.textController,
    this.captchaController,
    this.onTokenChanged,
  });

  @override
  State<GraphicCaptchaField> createState() => _GraphicCaptchaFieldState();
}

class _GraphicCaptchaFieldState extends State<GraphicCaptchaField> {
  GraphicCaptchaChallenge? _challenge;
  bool _loading = false;
  String? _error;
  bool? _lastIsDark;
  int _lastNonce = -1;

  @override
  void initState() {
    super.initState();
    _lastNonce = widget.captchaController?.refreshNonce ?? -1;
    widget.captchaController?.addListener(_onExternalRefresh);
  }

  @override
  void didUpdateWidget(covariant GraphicCaptchaField oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.captchaController != widget.captchaController) {
      oldWidget.captchaController?.removeListener(_onExternalRefresh);
      _lastNonce = widget.captchaController?.refreshNonce ?? -1;
      widget.captchaController?.addListener(_onExternalRefresh);
    }
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final isDark = CelstColors.of(context).isDark;
    if (_lastIsDark == null || _lastIsDark != isDark) {
      _lastIsDark = isDark;
      unawaited(_loadCaptcha(isDark: isDark, clearInput: false));
    }
  }

  @override
  void dispose() {
    widget.captchaController?.removeListener(_onExternalRefresh);
    super.dispose();
  }

  void _onExternalRefresh() {
    final nonce = widget.captchaController?.refreshNonce ?? -1;
    if (nonce != _lastNonce) {
      _lastNonce = nonce;
      final isDark = _lastIsDark ?? false;
      unawaited(_loadCaptcha(isDark: isDark, clearInput: true));
    }
  }

  Future<void> _loadCaptcha({
    required bool isDark,
    required bool clearInput,
  }) async {
    if (clearInput) {
      widget.textController.clear();
    }
    if (mounted) {
      setState(() {
        _loading = true;
        _error = null;
      });
    }
    widget.captchaController?.setToken(null);
    widget.onTokenChanged?.call(null);
    try {
      final ch = await widget.authController.fetchGraphicCaptcha(isDark: isDark);
      if (!mounted) return;
      widget.captchaController?.setToken(ch.token);
      widget.onTokenChanged?.call(ch.token);
      setState(() {
        _challenge = ch;
        _loading = false;
      });
    } on AuthApiException catch (e) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = e.message;
      });
    } catch (_) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = '验证码加载失败';
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final imgBytes = _challenge?.imageBytes;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: [
        Row(
          children: [
            Expanded(
              child: Container(
                decoration: CelstShape.squircleDecoration(
                  radius: IosRadius.sm,
                  color: p.tertiaryFill,
                  side: BorderSide(color: p.borderSubtle, width: 0.6),
                ),
                child: TextField(
                  key: GraphicCaptchaField.inputKey,
                  controller: widget.textController,
                  textCapitalization: TextCapitalization.characters,
                  textAlign: TextAlign.center,
                  maxLength: 4,
                  autocorrect: false,
                  enableSuggestions: false,
                  style: IosText.subheadline(color: p.label).copyWith(
                    fontWeight: FontWeight.w600,
                    letterSpacing: 3.0,
                    fontFeatures: IosText.tabular,
                  ),
                  decoration: InputDecoration(
                    hintText: '4 位图形码',
                    hintStyle: IosText.subheadline(color: p.tertiaryLabel)
                        .copyWith(letterSpacing: 0.5),
                    border: InputBorder.none,
                    counterText: '',
                    contentPadding: const EdgeInsets.symmetric(
                      horizontal: IosSpacing.s12,
                      vertical: 13,
                    ),
                  ),
                ),
              ),
            ),
            const SizedBox(width: IosSpacing.s8),
            PressableScale(
              child: Semantics(
                button: true,
                label: '刷新图形验证码',
                child: GestureDetector(
                  key: GraphicCaptchaField.refreshKey,
                  onTap: () => unawaited(
                    _loadCaptcha(isDark: p.isDark, clearInput: true),
                  ),
                  child: Container(
                    width: 136,
                    height: 46,
                    decoration: CelstShape.squircleDecoration(
                      radius: IosRadius.sm,
                      color: p.secondaryGroupedBg,
                      side: BorderSide(color: p.borderSubtle, width: 0.7),
                    ),
                    clipBehavior: Clip.antiAlias,
                    child: Stack(
                      fit: StackFit.expand,
                      children: [
                        if (imgBytes != null && imgBytes.isNotEmpty)
                          Opacity(
                            opacity: _loading ? 0.35 : 1.0,
                            child: Image.memory(
                              imgBytes,
                              fit: BoxFit.cover,
                              gaplessPlayback: true,
                            ),
                          )
                        else if (_loading)
                          Center(
                            child: SizedBox(
                              width: 18,
                              height: 18,
                              child: CircularProgressIndicator(
                                strokeWidth: 2,
                                color: p.accent,
                              ),
                            ),
                          )
                        else
                          Center(
                            child: Row(
                              mainAxisSize: MainAxisSize.min,
                              children: [
                                Icon(
                                  Icons.refresh_rounded,
                                  size: 16,
                                  color: p.accent,
                                ),
                                const SizedBox(width: 4),
                                Text(
                                  '点击重试',
                                  style: IosText.caption2(color: p.accent),
                                ),
                              ],
                            ),
                          ),
                        Positioned(
                          right: 4,
                          bottom: 4,
                          child: Container(
                            padding: const EdgeInsets.symmetric(
                              horizontal: 6,
                              vertical: 1.5,
                            ),
                            decoration: ShapeDecoration(
                              shape: const StadiumBorder(),
                              color: p.isDark
                                  ? Colors.black.withValues(alpha: 0.56)
                                  : Colors.black.withValues(alpha: 0.44),
                            ),
                            child: Text(
                              '换一张',
                              style: IosText.caption2(color: Colors.white)
                                  .copyWith(fontSize: 10),
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            ),
          ],
        ),
        if (_error != null) ...[
          const SizedBox(height: IosSpacing.s4),
          Text(
            _error!,
            style: IosText.caption2(color: p.red),
          ),
        ],
      ],
    );
  }
}

/// Interactive iOS Liquid Glass target-aligned slider for human verification.
class HumanVerifySliderCard extends StatefulWidget {
  static const Key sliderKey = ValueKey('human-verify-slider');
  static const Key thumbKey = ValueKey('human-verify-thumb');

  final AuthController authController;
  final String purpose;
  final HumanVerifyChallenge? initialChallenge;
  final HumanVerifySliderController? controller;
  final ValueChanged<String>? onVerified;
  final VoidCallback? onReset;

  const HumanVerifySliderCard({
    super.key = sliderKey,
    required this.authController,
    required this.purpose,
    this.initialChallenge,
    this.controller,
    this.onVerified,
    this.onReset,
  });

  @override
  State<HumanVerifySliderCard> createState() => _HumanVerifySliderCardState();
}

class _HumanVerifySliderCardState extends State<HumanVerifySliderCard> {
  static const double _trackHeight = 46.0;
  static const double _thumbSize = 42.0;

  HumanVerifyChallenge? _challenge;
  String? _humanToken;
  bool _loading = false;
  bool _verifying = false;
  bool _dragging = false;
  double _ratio = 0.0;
  String? _message;
  bool _isError = false;
  DateTime? _dragStartAt;
  final List<List<num>> _trail = [];
  int _lastNonce = -1;

  @override
  void initState() {
    super.initState();
    _lastNonce = widget.controller?.resetNonce ?? -1;
    widget.controller?.addListener(_onExternalReset);
    if (widget.initialChallenge != null) {
      _challenge = widget.initialChallenge;
    } else {
      unawaited(_loadChallenge());
    }
  }

  @override
  void didUpdateWidget(covariant HumanVerifySliderCard oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.controller != widget.controller) {
      oldWidget.controller?.removeListener(_onExternalReset);
      _lastNonce = widget.controller?.resetNonce ?? -1;
      widget.controller?.addListener(_onExternalReset);
    }
  }

  @override
  void dispose() {
    widget.controller?.removeListener(_onExternalReset);
    super.dispose();
  }

  void _onExternalReset() {
    final nonce = widget.controller?.resetNonce ?? -1;
    if (nonce != _lastNonce) {
      _lastNonce = nonce;
      final pending = widget.controller?.consumePendingChallenge();
      unawaited(_loadChallenge(provided: pending));
    }
  }

  Future<void> _loadChallenge({HumanVerifyChallenge? provided}) async {
    widget.onReset?.call();
    if (mounted) {
      setState(() {
        _humanToken = null;
        _verifying = false;
        _dragging = false;
        _ratio = 0.0;
        _message = null;
        _isError = false;
        _loading = provided == null;
        _challenge = provided;
      });
    }
    if (provided != null) return;
    try {
      final ch = await widget.authController
          .fetchHumanVerifyChallenge(purpose: widget.purpose);
      if (!mounted) return;
      setState(() {
        _challenge = ch;
        _loading = false;
      });
    } on AuthApiException catch (e) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _message = e.message;
        _isError = true;
      });
    } catch (_) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _message = '验证加载失败，请点击刷新';
        _isError = true;
      });
    }
  }

  Future<void> _submitSlider() async {
    final ch = _challenge;
    if (ch == null) {
      await _loadChallenge();
      return;
    }
    final start = _dragStartAt;
    final durMs = start != null
        ? math.max(1, DateTime.now().difference(start).inMilliseconds)
        : 400;
    _trail.add([durMs, double.parse(_ratio.toStringAsFixed(4))]);
    final submittedTrail = List<List<num>>.from(_trail);
    final submittedPos = double.parse(_ratio.toStringAsFixed(4));

    setState(() {
      _dragging = false;
      _verifying = true;
      _message = null;
      _isError = false;
    });

    try {
      final result = await widget.authController.verifyHumanSlider(
        hvToken: ch.hvToken,
        position: submittedPos,
        durationMs: durMs,
        trail: submittedTrail,
        purpose: widget.purpose,
      );
      if (!mounted) return;
      triggerIosHaptic(medium: true);
      setState(() {
        _verifying = false;
        _humanToken = result.humanToken;
        _message = null;
        _isError = false;
      });
      widget.onVerified?.call(result.humanToken);
    } on AuthApiException catch (e) {
      if (!mounted) return;
      triggerIosHaptic(selection: true);
      setState(() {
        _verifying = false;
        _humanToken = null;
        _ratio = 0.0;
        _message = e.message;
        _isError = true;
        if (e.nextChallenge != null) {
          _challenge = e.nextChallenge;
        }
      });
      widget.onReset?.call();
      if (e.nextChallenge == null) {
        unawaited(_loadChallenge());
      }
    } catch (_) {
      if (!mounted) return;
      triggerIosHaptic(selection: true);
      setState(() {
        _verifying = false;
        _humanToken = null;
        _ratio = 0.0;
        _message = '验证失败，请重试';
        _isError = true;
      });
      widget.onReset?.call();
      unawaited(_loadChallenge());
    }
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final verified = _humanToken != null && _humanToken!.isNotEmpty;
    final statusLabel = verified
        ? '已通过'
        : _verifying
            ? '验证中'
            : _loading
                ? '加载中'
                : '待验证';
    final statusColor = verified ? p.greenText : p.accent;
    final borderColor = verified
        ? p.green.withValues(alpha: 0.55)
        : _isError
            ? p.red.withValues(alpha: 0.60)
            : p.borderSubtle;

    return Container(
      padding: const EdgeInsets.all(IosSpacing.s12),
      decoration: CelstShape.squircleDecoration(
        radius: IosRadius.md,
        color: verified ? p.green.withValues(alpha: 0.08) : p.secondaryFill,
        side: BorderSide(color: borderColor, width: 0.75),
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Icon(
                verified ? Icons.verified_user_rounded : Icons.shield_outlined,
                size: 16,
                color: statusColor,
              ),
              const SizedBox(width: 6),
              Text(
                '人机验证',
                style: IosText.caption1(color: p.label)
                    .copyWith(fontWeight: FontWeight.w600),
              ),
              const Spacer(),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                decoration: ShapeDecoration(
                  shape: const StadiumBorder(),
                  color: statusColor.withValues(alpha: 0.14),
                ),
                child: Text(
                  statusLabel,
                  style: IosText.caption2(color: statusColor)
                      .copyWith(fontWeight: FontWeight.w600),
                ),
              ),
              const SizedBox(width: 4),
              SizedBox(
                width: 32,
                height: 32,
                child: IconButton(
                  tooltip: '刷新人机验证',
                  padding: EdgeInsets.zero,
                  splashColor: Colors.transparent,
                  highlightColor: Colors.transparent,
                  icon: Icon(
                    Icons.refresh_rounded,
                    size: 18,
                    color: p.secondaryLabel,
                  ),
                  onPressed: _verifying ? null : () => unawaited(_loadChallenge()),
                ),
              ),
            ],
          ),
          const SizedBox(height: IosSpacing.s8),
          LayoutBuilder(
            builder: (context, constraints) {
              final trackW = math.max(160.0, constraints.maxWidth);
              final maxTravel = math.max(80.0, trackW - _thumbSize - 4.0);
              final thumbLeft = 2.0 + _ratio * maxTravel;
              final targetRatio = _challenge?.targetRatio ?? 0.72;
              final targetLeft = 2.0 + targetRatio * maxTravel;

              return SizedBox(
                height: _trackHeight,
                child: Stack(
                  alignment: Alignment.centerLeft,
                  children: [
                    Container(
                      decoration: ShapeDecoration(
                        shape: StadiumBorder(
                          side: BorderSide(color: p.borderSubtle, width: 0.7),
                        ),
                        color: p.secondaryGroupedBg,
                      ),
                    ),
                    Positioned(
                      left: 0,
                      top: 0,
                      bottom: 0,
                      width: thumbLeft + _thumbSize + 2.0,
                      child: DecoratedBox(
                        decoration: ShapeDecoration(
                          shape: const StadiumBorder(),
                          color: (verified ? p.green : p.accent)
                              .withValues(alpha: p.isDark ? 0.24 : 0.16),
                        ),
                      ),
                    ),
                    if (_challenge != null)
                      Positioned(
                        left: targetLeft,
                        top: 3,
                        bottom: 3,
                        width: _thumbSize,
                        child: IgnorePointer(
                          child: DecoratedBox(
                            decoration: ShapeDecoration(
                              shape: StadiumBorder(
                                side: BorderSide(
                                  color: (verified ? p.green : p.accent)
                                      .withValues(alpha: 0.72),
                                  width: 1.5,
                                ),
                              ),
                              color: (verified ? p.green : p.accent)
                                  .withValues(alpha: 0.14),
                            ),
                          ),
                        ),
                      ),
                    IgnorePointer(
                      child: Center(
                        child: Padding(
                          padding: const EdgeInsets.symmetric(horizontal: 50),
                          child: Text(
                            verified
                                ? '人机验证已通过'
                                : _verifying
                                    ? '正在校验...'
                                    : '拖动滑块至高亮缺口',
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: IosText.caption1(
                              color: verified ? p.greenText : p.secondaryLabel,
                            ).copyWith(
                              fontWeight:
                                  verified ? FontWeight.w600 : FontWeight.w500,
                            ),
                          ),
                        ),
                      ),
                    ),
                    Positioned(
                      left: thumbLeft,
                      top: 2,
                      child: GestureDetector(
                        key: HumanVerifySliderCard.thumbKey,
                        behavior: HitTestBehavior.opaque,
                        onHorizontalDragStart: (verified || _verifying)
                            ? null
                            : (_) {
                                if (_challenge == null) {
                                  unawaited(_loadChallenge());
                                  return;
                                }
                                triggerIosHaptic(selection: true);
                                setState(() {
                                  _dragging = true;
                                  _message = null;
                                  _isError = false;
                                  _dragStartAt = DateTime.now();
                                  _trail
                                    ..clear()
                                    ..add([0, 0]);
                                });
                              },
                        onHorizontalDragUpdate: (verified || _verifying)
                            ? null
                            : (details) {
                                if (!_dragging) return;
                                final nextRatio = (details.delta.dx / maxTravel +
                                        _ratio)
                                    .clamp(0.0, 1.0);
                                final elapsed = _dragStartAt != null
                                    ? math.max(
                                        0,
                                        DateTime.now()
                                            .difference(_dragStartAt!)
                                            .inMilliseconds,
                                      )
                                    : 0;
                                if (_trail.length < 180) {
                                  _trail.add([
                                    elapsed,
                                    double.parse(nextRatio.toStringAsFixed(4)),
                                  ]);
                                }
                                setState(() => _ratio = nextRatio);
                              },
                        onHorizontalDragEnd: (verified || _verifying)
                            ? null
                            : (_) {
                                if (!_dragging) return;
                                if (_ratio < 0.06) {
                                  setState(() {
                                    _dragging = false;
                                    _ratio = 0.0;
                                  });
                                  return;
                                }
                                unawaited(_submitSlider());
                              },
                        child: Container(
                          width: _thumbSize,
                          height: _thumbSize,
                          decoration: ShapeDecoration(
                            shape: CircleBorder(
                              side: BorderSide(
                                color: verified
                                    ? Colors.transparent
                                    : p.borderSubtle,
                                width: 0.8,
                              ),
                            ),
                            color: verified ? p.green : p.secondaryGroupedBg,
                            shadows: [
                              BoxShadow(
                                color: Colors.black.withValues(alpha: 0.16),
                                blurRadius: 8,
                                offset: const Offset(0, 3),
                              ),
                            ],
                          ),
                          child: Icon(
                            verified
                                ? Icons.check_rounded
                                : Icons.arrow_forward_rounded,
                            size: 19,
                            color: verified ? Colors.white : p.accent,
                          ),
                        ),
                      ),
                    ),
                  ],
                ),
              );
            },
          ),
          if (_message != null) ...[
            const SizedBox(height: 6),
            Text(
              _message!,
              style: IosText.caption2(
                color: _isError ? p.red : p.secondaryLabel,
              ),
            ),
          ],
        ],
      ),
    );
  }
}

/// Presents a frosted iOS Liquid Glass human verification popup when triggered
/// by risk IP or behavioral anomaly (e.g. frequent logouts).
Future<String?> showHumanVerifyDialog(
  BuildContext context, {
  required AuthController authController,
  required String purpose,
  String? riskSummary,
  HumanVerifyChallenge? initialChallenge,
}) {
  return showDialog<String>(
    context: context,
    barrierDismissible: false,
    builder: (ctx) {
      final p = CelstColors.of(ctx);
      final disableAnim = MediaQuery.maybeDisableAnimationsOf(ctx) ?? false;
      var popped = false;

      return CelstAlertDialog(
        title: Text('安全人机验证', style: IosText.headline(color: p.label)),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(
              (riskSummary != null && riskSummary.trim().isNotEmpty)
                  ? riskSummary.trim()
                  : '检测到当前网络或操作存在异常，请完成人机验证以继续。',
              textAlign: TextAlign.center,
              style: IosText.footnote(color: p.secondaryLabel)
                  .copyWith(height: 1.5),
            ),
            const SizedBox(height: IosSpacing.s16),
            HumanVerifySliderCard(
              authController: authController,
              purpose: purpose,
              initialChallenge: initialChallenge,
              onVerified: (token) {
                if (popped) return;
                popped = true;
                final delay = disableAnim
                    ? Duration.zero
                    : const Duration(milliseconds: 280);
                Future<void>.delayed(delay, () {
                  if (ctx.mounted) {
                    Navigator.of(ctx).pop(token);
                  }
                });
              },
            ),
          ],
        ),
        actions: [
          CelstAlertAction(
            label: const Text('取消'),
            onPressed: () {
              if (popped) return;
              popped = true;
              Navigator.of(ctx).pop(null);
            },
          ),
        ],
      );
    },
  );
}
