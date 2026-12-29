import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';

import '../../core/auth/auth_controller.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import '../theme/theme_controller.dart';
import '../widgets/auth_verification_widgets.dart';
import '../widgets/verification_code_button.dart';

/// 原生端（Android/iOS/Windows/MacOS/Linux）全屏登录/注册门禁。
/// Web 端已由 `app.opencelst.cv/login` / `app.opencelst.cv/signup` 承担门禁，
/// 该页面同时作为退出登录后禁止返回上一个账户的隔离屏障。
class AuthGateScreen extends StatefulWidget {
  static const Key themeToggleKey = ValueKey('auth-gate-theme-toggle');

  final AuthController authController;

  const AuthGateScreen({super.key, required this.authController});

  @override
  State<AuthGateScreen> createState() => _AuthGateScreenState();
}

enum _AuthMode { login, signup }

class _AuthGateScreenState extends State<AuthGateScreen> {
  _AuthMode _mode = _AuthMode.login;
  bool _emailCodeLogin = false;

  final TextEditingController _identCtrl = TextEditingController();
  final TextEditingController _loginPwCtrl = TextEditingController();
  final TextEditingController _loginEmailCtrl = TextEditingController();
  final TextEditingController _loginEmailCodeCtrl = TextEditingController();
  final TextEditingController _loginCaptchaCtrl = TextEditingController();
  final GraphicCaptchaController _loginCaptchaController =
      GraphicCaptchaController();

  final TextEditingController _regNameCtrl = TextEditingController();
  final TextEditingController _regPwCtrl = TextEditingController();
  final TextEditingController _regPw2Ctrl = TextEditingController();
  final TextEditingController _regEmailCtrl = TextEditingController();
  final TextEditingController _regCodeCtrl = TextEditingController();
  final TextEditingController _regInviteCtrl = TextEditingController();
  final TextEditingController _captchaCtrl = TextEditingController();
  final GraphicCaptchaController _captchaController =
      GraphicCaptchaController();
  final HumanVerifySliderController _signupSliderController =
      HumanVerifySliderController();
  final HumanVerifySliderController _loginGateSliderController =
      HumanVerifySliderController();

  String? _loginCaptchaToken;
  String? _captchaToken;
  String? _signupHumanToken;
  String? _loginHumanToken;
  bool _checkingLoginRisk = true;
  bool _requireLoginHvGate = false;
  bool _clientBannerDismissed = false;
  String? _loginHvSummary;
  String? _sessionNotice;
  bool _busy = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _regEmailCtrl.addListener(_onRegEmailChanged);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _checkInitialLoginRisk();
    });
  }

  void _onRegEmailChanged() {
    if (mounted) setState(() {});
  }

  @override
  void dispose() {
    _regEmailCtrl.removeListener(_onRegEmailChanged);
    _identCtrl.dispose();
    _loginPwCtrl.dispose();
    _loginEmailCtrl.dispose();
    _loginEmailCodeCtrl.dispose();
    _loginCaptchaCtrl.dispose();
    _loginCaptchaController.dispose();
    _regNameCtrl.dispose();
    _regPwCtrl.dispose();
    _regPw2Ctrl.dispose();
    _regEmailCtrl.dispose();
    _regCodeCtrl.dispose();
    _regInviteCtrl.dispose();
    _captchaCtrl.dispose();
    _captchaController.dispose();
    _signupSliderController.dispose();
    _loginGateSliderController.dispose();
    super.dispose();
  }

  Future<void> _checkInitialLoginRisk() async {
    final invalidNotice =
        widget.authController.consumePendingSessionInvalidNotice();
    final invalidMsg = invalidNotice.message?.trim();
    if (invalidMsg != null && invalidMsg.isNotEmpty) {
      setState(() => _sessionNotice = invalidMsg);
    }
    final pendingLogout = widget.authController.consumePendingLogoutRisk();
    if (pendingLogout.required) {
      setState(() {
        _checkingLoginRisk = false;
        _requireLoginHvGate = true;
        _loginHvSummary = pendingLogout.summary ?? '检测到短时间内多次退出登录，请先完成人机验证。';
      });
      return;
    }
    try {
      final status = await widget.authController.fetchRiskStatus(scene: 'login');
      if (!mounted) return;
      setState(() {
        _checkingLoginRisk = false;
        if (status.requireHumanVerify) {
          _requireLoginHvGate = true;
          _loginHvSummary = status.riskSummary;
        } else {
          _requireLoginHvGate = false;
        }
      });
    } catch (_) {
      // Quietly ignore offline/mock 401 responses on initial risk check.
      if (mounted) setState(() => _checkingLoginRisk = false);
    }
  }

  Future<void> _submitLogin({String? humanTokenOverride}) async {
    final capCode = _loginCaptchaCtrl.text.trim();
    if (_emailCodeLogin) {
      final email = _loginEmailCtrl.text.trim();
      final otp = _loginEmailCodeCtrl.text.trim();
      if (email.isEmpty || !RegExp(r'^\d{6}$').hasMatch(otp)) {
        setState(() => _error = '请输入已绑定邮箱与 6 位验证码');
        return;
      }
    } else {
      final ident = _identCtrl.text.trim();
      final pw = _loginPwCtrl.text;
      if (ident.isEmpty || pw.isEmpty) {
        setState(() => _error = '请输入用户名/ID/邮箱和密码');
        return;
      }
    }
    if (!RegExp(r'^[A-Za-z0-9]{4}$').hasMatch(capCode)) {
      setState(() => _error = '请输入 4 位图形数字字母验证码');
      return;
    }
    final tokenToUse = humanTokenOverride ?? _loginHumanToken;
    _loginHumanToken = null;
    setState(() {
      _busy = true;
      _error = null;
      _sessionNotice = null;
    });
    try {
      if (_emailCodeLogin) {
        await widget.authController.loginWithEmailCode(
          email: _loginEmailCtrl.text.trim(),
          code: _loginEmailCodeCtrl.text.trim(),
          captchaToken: _loginCaptchaToken ?? _loginCaptchaController.token,
          captchaCode: capCode.toUpperCase(),
          humanToken: tokenToUse,
        );
      } else {
        await widget.authController.login(
          _identCtrl.text.trim(),
          _loginPwCtrl.text,
          captchaToken: _loginCaptchaToken ?? _loginCaptchaController.token,
          captchaCode: capCode.toUpperCase(),
          humanToken: tokenToUse,
        );
      }
    } on AuthApiException catch (e) {
      if (!mounted) return;
      if (e.code == 'human_verification_required') {
        setState(() => _busy = false);
        final token = await showHumanVerifyDialog(
          context,
          authController: widget.authController,
          purpose: 'login',
          riskSummary: e.riskSummary ?? e.message,
          initialChallenge: e.humanChallenge,
        );
        if (!mounted) return;
        if (token != null && token.isNotEmpty) {
          await _submitLogin(humanTokenOverride: token);
        } else {
          setState(() => _error = '已取消人机验证');
        }
        return;
      }
      setState(() => _error = e.message);
      if (e.isCaptchaError) {
        _loginCaptchaController.refresh();
      }
    } catch (_) {
      if (mounted) {
        setState(() => _error = '登录失败，请稍后重试');
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _confirmUnboundEmailWarning() async {
    final proceed = await showDialog<bool>(
      context: context,
      barrierDismissible: false,
      builder: (ctx) {
        final p = CelstColors.of(ctx);
        return CelstAlertDialog(
          title: Text('未绑定邮箱提醒', style: IosText.headline(color: p.label)),
          content: Text(
            '注册时未绑定邮箱，如果将来忘记密码，你将永远失去该账号的访问权限，无法找回。确定暂不绑定并继续注册吗？',
            textAlign: TextAlign.center,
            style: IosText.footnote(color: p.secondaryLabel)
                .copyWith(height: 1.55),
          ),
          actions: [
            CelstAlertAction(
              label: const Text('去绑定邮箱'),
              onPressed: () => Navigator.of(ctx).pop(false),
            ),
            CelstAlertAction(
              label: const Text('仍要注册'),
              isDestructive: true,
              onPressed: () => Navigator.of(ctx).pop(true),
            ),
          ],
        );
      },
    );
    if (proceed == true) {
      await _doRegister();
    }
  }

  Future<void> _onTapRegister() async {
    final name = _regNameCtrl.text.trim();
    final pw = _regPwCtrl.text;
    final pw2 = _regPw2Ctrl.text;
    final email = _regEmailCtrl.text.trim();
    final code = _regCodeCtrl.text.trim();
    if (name.length < 2 || name.length > 24) {
      setState(() => _error = '用户名需为 2–24 个字符');
      return;
    }
    if (RegExp(r'^\d{8}$').hasMatch(name)) {
      setState(() => _error = '用户名不能为纯 8 位数字');
      return;
    }
    if (pw.length < 6 || pw.length > 72) {
      setState(() => _error = '密码长度需为 6–72 个字符');
      return;
    }
    if (pw != pw2) {
      setState(() => _error = '两次输入的密码不一致');
      return;
    }
    final capCode = _captchaCtrl.text.trim();
    if (!RegExp(r'^[A-Za-z0-9]{4}$').hasMatch(capCode)) {
      setState(() => _error = '请输入 4 位图形数字字母验证码');
      return;
    }
    if (_signupHumanToken == null || _signupHumanToken!.isEmpty) {
      setState(() => _error = '请先拖动滑块完成人机验证');
      return;
    }
    if (email.isNotEmpty) {
      if (!RegExp(r'^\d{6}$').hasMatch(code)) {
        setState(() => _error = '请输入邮箱收到的 6 位验证码');
        return;
      }
      await _doRegister();
    } else {
      await _confirmUnboundEmailWarning();
    }
  }

  Future<void> _doRegister() async {
    setState(() {
      _busy = true;
      _error = null;
      _sessionNotice = null;
    });
    try {
      await widget.authController.register(
        username: _regNameCtrl.text.trim(),
        password: _regPwCtrl.text,
        email: _regEmailCtrl.text.trim(),
        emailCode: _regCodeCtrl.text.trim(),
        inviteCode: _regInviteCtrl.text.trim(),
        captchaToken: _captchaToken ?? _captchaController.token,
        captchaCode: _captchaCtrl.text.trim().toUpperCase(),
        humanToken: _signupHumanToken,
      );
    } on AuthApiException catch (e) {
      if (mounted) {
        setState(() {
          _error = e.message;
          _signupHumanToken = null;
        });
        if (e.isCaptchaError) {
          _captchaController.refresh();
        }
        _signupSliderController.reset(nextChallenge: e.humanChallenge);
      }
    } catch (_) {
      if (mounted) {
        setState(() {
          _error = '注册失败，请稍后重试';
          _signupHumanToken = null;
        });
        _signupSliderController.reset();
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _openResetPasswordDialog() async {
    final emailCtrl = TextEditingController();
    final codeCtrl = TextEditingController();
    final pwCtrl = TextEditingController();
    final rsCaptchaCtrl = TextEditingController();
    final rsCaptchaController = GraphicCaptchaController();
    String? rsCaptchaToken;
    String? dialogErr;
    String? dialogInfo;
    bool submitting = false;

    await showDialog<void>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setLocal) {
          final p = CelstColors.of(ctx);
          return CelstAlertDialog(
            title: Text('重置密码', style: IosText.headline(color: p.label)),
            content: SingleChildScrollView(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text(
                    '仅限已绑定邮箱的账号通过 6 位验证码重置；重置后，所有设备（含网页端）的旧登录态将自动退出。',
                    textAlign: TextAlign.center,
                    style: IosText.caption1(color: p.secondaryLabel),
                  ),
                  const SizedBox(height: 12),
                  _iosField(p, emailCtrl, '已绑定邮箱', keyboardType: TextInputType.emailAddress),
                  const SizedBox(height: 8),
                  Row(
                    children: [
                      Expanded(
                        child: _iosField(p, codeCtrl, '6 位验证码', keyboardType: TextInputType.number),
                      ),
                      const SizedBox(width: 8),
                      VerificationCodeButton(
                        authController: widget.authController,
                        purpose: 'reset_password',
                        emailProvider: () => emailCtrl.text,
                        emptyEmailMessage: '请先输入已绑定邮箱',
                        onBeforeSend: () => setLocal(() {
                          dialogErr = null;
                          dialogInfo = null;
                        }),
                        onSent: (cooldown) => setLocal(() {
                          dialogErr = null;
                          dialogInfo = '验证码已发送，30 分钟内有效（${cooldown}s 后可重发）';
                        }),
                        onError: (msg) => setLocal(() {
                          dialogInfo = null;
                          dialogErr = msg;
                        }),
                      ),
                    ],
                  ),
                  const SizedBox(height: 8),
                  _iosField(p, pwCtrl, '新密码（6–72 位）', obscureText: true),
                  const SizedBox(height: 8),
                  GraphicCaptchaField(
                    authController: widget.authController,
                    textController: rsCaptchaCtrl,
                    captchaController: rsCaptchaController,
                    onTokenChanged: (tok) => rsCaptchaToken = tok,
                  ),
                  if (dialogInfo != null) ...[
                    const SizedBox(height: 8),
                    Text(
                      dialogInfo!,
                      textAlign: TextAlign.center,
                      style: IosText.caption1(color: p.greenText),
                    ),
                  ],
                  if (dialogErr != null) ...[
                    const SizedBox(height: 8),
                    Text(
                      dialogErr!,
                      textAlign: TextAlign.center,
                      style: IosText.caption1(color: p.red),
                    ),
                  ],
                ],
              ),
            ),
            actions: [
              CelstAlertAction(
                label: const Text('取消'),
                onPressed: () => Navigator.of(ctx).pop(),
              ),
              CelstAlertAction(
                label: Text(submitting ? '提交中...' : '确认重置'),
                isDefault: true,
                onPressed: submitting
                    ? () {}
                    : () async {
                        final capCode = rsCaptchaCtrl.text.trim();
                        if (!RegExp(r'^[A-Za-z0-9]{4}$').hasMatch(capCode)) {
                          setLocal(() {
                            dialogInfo = null;
                            dialogErr = '请输入 4 位图形数字字母验证码';
                          });
                          return;
                        }
                        setLocal(() {
                          submitting = true;
                          dialogErr = null;
                          dialogInfo = null;
                        });
                        try {
                          await widget.authController.resetPassword(
                            email: emailCtrl.text.trim(),
                            code: codeCtrl.text.trim(),
                            newPassword: pwCtrl.text,
                            captchaToken:
                                rsCaptchaToken ?? rsCaptchaController.token,
                            captchaCode: capCode.toUpperCase(),
                          );
                          if (ctx.mounted) Navigator.of(ctx).pop();
                          if (mounted) {
                            CelstToast.show(context, '密码已重置，所有设备（含网页端）的旧登录态已退出，请用新密码登录');
                          }
                        } on AuthApiException catch (e) {
                          if (e.code == 'human_verification_required' &&
                              ctx.mounted) {
                            setLocal(() => submitting = false);
                            final hvTok = await showHumanVerifyDialog(
                              ctx,
                              authController: widget.authController,
                              purpose: 'reset_password',
                              riskSummary: e.riskSummary ?? e.message,
                              initialChallenge: e.humanChallenge,
                            );
                            if (hvTok != null && hvTok.isNotEmpty) {
                              setLocal(() {
                                submitting = true;
                                dialogErr = null;
                              });
                              try {
                                await widget.authController.resetPassword(
                                  email: emailCtrl.text.trim(),
                                  code: codeCtrl.text.trim(),
                                  newPassword: pwCtrl.text,
                                  captchaToken: rsCaptchaToken ??
                                      rsCaptchaController.token,
                                  captchaCode: capCode.toUpperCase(),
                                  humanToken: hvTok,
                                );
                                if (ctx.mounted) Navigator.of(ctx).pop();
                                if (mounted) {
                                  CelstToast.show(context, '密码已重置，所有设备（含网页端）的旧登录态已退出，请用新密码登录');
                                }
                              } on AuthApiException catch (e2) {
                                setLocal(() {
                                  submitting = false;
                                  dialogErr = e2.message;
                                });
                                if (e2.isCaptchaError) {
                                  rsCaptchaController.refresh();
                                }
                              }
                            } else {
                              setLocal(() => dialogErr = '已取消人机验证');
                            }
                            return;
                          }
                          setLocal(() {
                            submitting = false;
                            dialogErr = e.message;
                          });
                          if (e.isCaptchaError) {
                            rsCaptchaController.refresh();
                          }
                        }
                      },
              ),
            ],
          );
        },
      ),
    );
    emailCtrl.dispose();
    codeCtrl.dispose();
    pwCtrl.dispose();
    rsCaptchaCtrl.dispose();
    rsCaptchaController.dispose();
  }

  Widget _iosField(
    CelstPalette p,
    TextEditingController controller,
    String hint, {
    bool obscureText = false,
    TextInputType? keyboardType,
    int? maxLength,
  }) {
    return Container(
      decoration: CelstShape.squircleDecoration(
        radius: IosRadius.sm,
        color: p.tertiaryFill,
        side: BorderSide(color: p.borderSubtle, width: 0.6),
      ),
      child: TextField(
        controller: controller,
        obscureText: obscureText,
        keyboardType: keyboardType,
        maxLength: maxLength,
        style: IosText.subheadline(color: p.label),
        decoration: InputDecoration(
          hintText: hint,
          hintStyle: IosText.subheadline(color: p.tertiaryLabel),
          border: InputBorder.none,
          counterText: '',
          contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 13),
        ),
      ),
    );
  }

  Widget _buildThemeToggle(BuildContext context, CelstPalette p) {
    final controller = ThemeControllerScope.maybeOf(context);
    final isDark = p.isDark;
    final disableAnim = MediaQuery.maybeDisableAnimationsOf(context) ?? false;
    final tooltip = isDark ? '切换到浅色模式' : '切换到深色模式';
    final icon = isDark ? Icons.light_mode_rounded : Icons.dark_mode_rounded;
    final iconColor = isDark ? p.orange : p.indigo;

    return PressableScale(
      enabled: controller != null,
      child: GlassSurface(
        material: GlassMaterial.thin,
        backdrop: false,
        elevated: false,
        shape: CircleBorder(
          side: BorderSide(color: p.borderSubtle, width: 0.7),
        ),
        child: SizedBox(
          width: IosSpacing.s44,
          height: IosSpacing.s44,
          child: Material(
            type: MaterialType.transparency,
            child: IconButton(
              key: AuthGateScreen.themeToggleKey,
              tooltip: tooltip,
              padding: EdgeInsets.zero,
              constraints: const BoxConstraints.tightFor(
                width: IosSpacing.s44,
                height: IosSpacing.s44,
              ),
              hoverColor: p.tertiaryFill,
              focusColor: Colors.transparent,
              highlightColor: Colors.transparent,
              splashColor: Colors.transparent,
              onPressed: controller == null
                  ? null
                  : () {
                      controller.setMode(
                        isDark ? ThemeMode.light : ThemeMode.dark,
                      );
                    },
              icon: AnimatedSwitcher(
                duration: disableAnim
                    ? Duration.zero
                    : const Duration(milliseconds: 220),
                transitionBuilder: (child, anim) => RotationTransition(
                  turns: Tween<double>(begin: 0.85, end: 1.0).animate(anim),
                  child: FadeTransition(opacity: anim, child: child),
                ),
                child: Icon(
                  icon,
                  key: ValueKey<bool>(isDark),
                  size: 20,
                  color: iconColor,
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final isAtRootLogin = _mode == _AuthMode.login;
    return PopScope(
      canPop: isAtRootLogin,
      onPopInvokedWithResult: (didPop, _) {
        if (didPop) return;
        if (_mode == _AuthMode.signup) {
          setState(() {
            _mode = _AuthMode.login;
            _error = null;
          });
        }
      },
      child: Scaffold(
        backgroundColor: Colors.transparent,
        body: SafeArea(
          child: Center(
            child: SingleChildScrollView(
              padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 24),
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 420),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    if (kIsWeb &&
                        !_clientBannerDismissed &&
                        !widget.authController.isAuthenticated) ...[
                      GlassSurface(
                        material: GlassMaterial.regular,
                        shape: CelstShape.squircle(
                          IosRadius.lg,
                          side: BorderSide(color: p.borderSubtle, width: 0.7),
                        ),
                        padding: const EdgeInsets.fromLTRB(14, 10, 6, 10),
                        child: Row(
                          children: [
                            Expanded(
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                mainAxisSize: MainAxisSize.min,
                                children: [
                                  Text(
                                    '推荐使用 OpenCELST 客户端',
                                    style: IosText.footnote(color: p.label)
                                        .copyWith(fontWeight: FontWeight.w700),
                                  ),
                                  const SizedBox(height: 2),
                                  Text(
                                    '原生录音评测与离线题包更稳定',
                                    style: IosText.caption2(
                                      color: p.secondaryLabel,
                                    ),
                                  ),
                                ],
                              ),
                            ),
                            GlassButton(
                              variant: GlassButtonVariant.filled,
                              onPressed: () {
                                launchUrl(
                                  Uri.parse('https://opencelst.cv/download'),
                                  mode: LaunchMode.externalApplication,
                                );
                              },
                              child: const Text('Download'),
                            ),
                            SizedBox(
                              width: IosSpacing.s44,
                              height: IosSpacing.s44,
                              child: IconButton(
                                tooltip: '关闭横幅',
                                onPressed: () => setState(
                                  () => _clientBannerDismissed = true,
                                ),
                                icon: Icon(
                                  Icons.close_rounded,
                                  size: 18,
                                  color: p.secondaryLabel,
                                ),
                              ),
                            ),
                          ],
                        ),
                      ),
                      const SizedBox(height: 12),
                    ],
                    GlassSurface(
                      material: GlassMaterial.modal,
                      shape: CelstShape.squircle(
                        IosRadius.xl,
                        side: BorderSide(color: p.borderSubtle, width: 0.7),
                      ),
                      child: Stack(
                    children: [
                      Padding(
                        padding: const EdgeInsets.all(24),
                        child: Column(
                          mainAxisSize: MainAxisSize.min,
                          crossAxisAlignment: CrossAxisAlignment.stretch,
                          children: [
                      Center(
                        child: Container(
                          width: 60,
                          height: 60,
                          padding: const EdgeInsets.all(8),
                          decoration: CelstShape.squircleDecoration(
                            radius: IosRadius.md,
                            color: p.secondaryGroupedBg,
                            side: BorderSide(color: p.borderSubtle, width: 0.6),
                          ),
                          child: Image.asset(
                            'assets/brand/logo.png',
                            fit: BoxFit.contain,
                            errorBuilder: (_, __, ___) =>
                                Icon(Icons.graphic_eq_rounded, color: p.accent, size: 30),
                          ),
                        ),
                      ),
                      const SizedBox(height: 14),
                      Text(
                        'OpenCELST',
                        textAlign: TextAlign.center,
                        style: IosText.title2(color: p.label),
                      ),
                      if (_mode == _AuthMode.login) ...[
                        const SizedBox(height: 4),
                        Text(
                          '登录后使用在线评测与问题反馈',
                          textAlign: TextAlign.center,
                          style: IosText.footnote(color: p.secondaryLabel),
                        ),
                      ],
                      const SizedBox(height: 18),
                      CelstSegmentedControl<_AuthMode>(
                        value: _mode,
                        onChanged: (m) => setState(() {
                          _mode = m;
                          _error = null;
                          _sessionNotice = null;
                        }),
                        segments: const [
                          CelstSegment(value: _AuthMode.login, label: '登录'),
                          CelstSegment(value: _AuthMode.signup, label: '注册'),
                        ],
                      ),
                      const SizedBox(height: 18),
                      if (_mode == _AuthMode.login) ...[
                        if (_sessionNotice != null) ...[
                          Container(
                            padding: const EdgeInsets.symmetric(
                              horizontal: 12,
                              vertical: 10,
                            ),
                            decoration: CelstShape.squircleDecoration(
                              radius: IosRadius.sm,
                              color: p.orange.withValues(alpha: 0.14),
                              side: BorderSide(
                                color: p.orange.withValues(alpha: 0.35),
                                width: 0.6,
                              ),
                            ),
                            child: Row(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Icon(
                                  Icons.info_outline_rounded,
                                  size: 16,
                                  color: p.orange,
                                ),
                                const SizedBox(width: 8),
                                Expanded(
                                  child: Text(
                                    _sessionNotice!,
                                    style: IosText.footnote(color: p.label),
                                  ),
                                ),
                              ],
                            ),
                          ),
                          const SizedBox(height: 12),
                        ],
                        if (_checkingLoginRisk) ...[
                          const SizedBox(height: 16),
                          const Center(
                            child: CircularProgressIndicator.adaptive(),
                          ),
                          const SizedBox(height: 12),
                          Text(
                            '正在进行安全风险评估…',
                            textAlign: TextAlign.center,
                            style: IosText.footnote(color: p.secondaryLabel),
                          ),
                          const SizedBox(height: 16),
                        ] else if (_requireLoginHvGate &&
                            (_loginHumanToken == null ||
                                _loginHumanToken!.isEmpty)) ...[
                          Text(
                            _loginHvSummary ?? '请先完成人机验证后再进入登录页面',
                            textAlign: TextAlign.center,
                            style: IosText.footnote(color: p.secondaryLabel),
                          ),
                          const SizedBox(height: 12),
                          HumanVerifySliderCard(
                            authController: widget.authController,
                            purpose: 'login',
                            controller: _loginGateSliderController,
                            onVerified: (tok) {
                              if (mounted) {
                                setState(() {
                                  _loginHumanToken = tok;
                                  _requireLoginHvGate = false;
                                  _error = null;
                                });
                              }
                            },
                            onReset: () {
                              _loginHumanToken = null;
                            },
                          ),
                        ] else ...[
                          CelstSegmentedControl<bool>(
                            value: _emailCodeLogin,
                            segments: const [
                              CelstSegment(value: false, label: '密码登录'),
                              CelstSegment(value: true, label: '邮箱验证码'),
                            ],
                            onChanged: (v) => setState(() {
                              _emailCodeLogin = v;
                              _error = null;
                            }),
                          ),
                          const SizedBox(height: 12),
                          if (!_emailCodeLogin) ...[
                            _iosField(p, _identCtrl, '用户名 / 8 位 ID / 邮箱'),
                            const SizedBox(height: 10),
                            _iosField(p, _loginPwCtrl, '密码', obscureText: true),
                          ] else ...[
                            _iosField(
                              p,
                              _loginEmailCtrl,
                              '已绑定邮箱',
                              keyboardType: TextInputType.emailAddress,
                            ),
                            const SizedBox(height: 10),
                            Row(
                              children: [
                                Expanded(
                                  child: _iosField(
                                    p,
                                    _loginEmailCodeCtrl,
                                    '6 位验证码',
                                    keyboardType: TextInputType.number,
                                    maxLength: 6,
                                  ),
                                ),
                                const SizedBox(width: 8),
                                VerificationCodeButton(
                                  authController: widget.authController,
                                  purpose: 'email_login',
                                  emailProvider: () => _loginEmailCtrl.text,
                                  onBeforeSend: () =>
                                      setState(() => _error = null),
                                  onSent: (cooldown) {
                                    if (!mounted) return;
                                    CelstToast.show(
                                      context,
                                      '登录验证码已发送（${cooldown}s 后可重发）',
                                    );
                                  },
                                  onError: (msg) {
                                    if (!mounted) return;
                                    setState(() => _error = msg);
                                  },
                                ),
                              ],
                            ),
                          ],
                          const SizedBox(height: 10),
                          GraphicCaptchaField(
                            authController: widget.authController,
                            textController: _loginCaptchaCtrl,
                            captchaController: _loginCaptchaController,
                            onTokenChanged: (tok) => _loginCaptchaToken = tok,
                          ),
                          if (_error != null) ...[
                            const SizedBox(height: 10),
                            Text(
                              _error!,
                              textAlign: TextAlign.center,
                              style: IosText.caption1(color: p.red),
                            ),
                          ],
                          const SizedBox(height: 16),
                          SizedBox(
                            height: 48,
                            child: GlassButton(
                              variant: GlassButtonVariant.filled,
                              onPressed: _busy ? null : _submitLogin,
                              child: Text(_busy ? '登录中...' : '登录'),
                            ),
                          ),
                          const SizedBox(height: 8),
                          Center(
                            child: TextButton(
                              onPressed: _openResetPasswordDialog,
                              child: Text(
                                '忘记密码？',
                                style: IosText.footnote(color: p.accent),
                              ),
                            ),
                          ),
                        ],
                      ] else if (_signupHumanToken == null ||
                          _signupHumanToken!.isEmpty) ...[
                        Text(
                          '请先完成人机验证后再进入注册页面',
                          textAlign: TextAlign.center,
                          style: IosText.footnote(color: p.secondaryLabel),
                        ),
                        const SizedBox(height: 12),
                        HumanVerifySliderCard(
                          authController: widget.authController,
                          purpose: 'register',
                          controller: _signupSliderController,
                          onVerified: (tok) {
                            if (mounted) {
                              setState(() {
                                _signupHumanToken = tok;
                                _error = null;
                              });
                            }
                          },
                          onReset: () {
                            _signupHumanToken = null;
                          },
                        ),
                      ] else ...[
                        _iosField(p, _regNameCtrl, '用户名（昵称，2–24 位，区分大小写）', maxLength: 24),
                        const SizedBox(height: 10),
                        _iosField(p, _regPwCtrl, '密码（6–72 位）', obscureText: true, maxLength: 72),
                        const SizedBox(height: 10),
                        _iosField(p, _regPw2Ctrl, '确认密码', obscureText: true, maxLength: 72),
                        const SizedBox(height: 12),
                        GraphicCaptchaField(
                          authController: widget.authController,
                          textController: _captchaCtrl,
                          captchaController: _captchaController,
                          onTokenChanged: (tok) {
                            _captchaToken = tok;
                            widget.authController.clearLastCaptchaProof();
                          },
                        ),
                        const SizedBox(height: 12),
                        Container(
                          padding: const EdgeInsets.all(12),
                          decoration: CelstShape.squircleDecoration(
                            radius: IosRadius.md,
                            color: p.secondaryFill,
                          ),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.stretch,
                            children: [
                              Text(
                                '绑定邮箱（可选，强烈建议）',
                                style: IosText.caption1(color: p.label)
                                    .copyWith(fontWeight: FontWeight.w600),
                              ),
                              const SizedBox(height: 4),
                              Text(
                                '每个邮箱仅可对应一个账号与 ID；未绑定邮箱忘记密码将无法找回。',
                                style: IosText.caption2(color: p.orange),
                              ),
                              const SizedBox(height: 8),
                              _iosField(
                                p,
                                _regEmailCtrl,
                                '邮箱地址（可选）',
                                keyboardType: TextInputType.emailAddress,
                              ),
                              const SizedBox(height: 8),
                              Row(
                                children: [
                                  Expanded(
                                    child: _iosField(
                                      p,
                                      _regCodeCtrl,
                                      '6 位验证码',
                                      keyboardType: TextInputType.number,
                                      maxLength: 6,
                                    ),
                                  ),
                                  const SizedBox(width: 8),
                                  VerificationCodeButton(
                                    authController: widget.authController,
                                    purpose: 'bind_signup',
                                    emailProvider: () => _regEmailCtrl.text,
                                    usernameProvider: () => _regNameCtrl.text,
                                    requireCaptchaBeforeSend: true,
                                    captchaTokenProvider: () =>
                                        _captchaToken ??
                                        _captchaController.token ??
                                        '',
                                    captchaCodeProvider: () =>
                                        _captchaCtrl.text,
                                    onCaptchaInvalid: () {
                                      _captchaCtrl.clear();
                                      _captchaController.refresh();
                                    },
                                    onBeforeSend: () =>
                                        setState(() => _error = null),
                                    onSent: (cooldown) {
                                      if (!mounted) return;
                                      CelstToast.show(
                                        context,
                                        '验证码已发送，30 分钟内有效（${cooldown}s 后可重发）',
                                      );
                                    },
                                    onError: (msg) {
                                      if (!mounted) return;
                                      setState(() => _error = msg);
                                    },
                                  ),
                                ],
                              ),
                            ],
                          ),
                        ),
                        if (_regEmailCtrl.text.trim().isNotEmpty) ...[
                          const SizedBox(height: 12),
                          _iosField(
                            p,
                            _regInviteCtrl,
                            '邀请码（可选）',
                            maxLength: 20,
                          ),
                        ],
                        if (_error != null) ...[
                          const SizedBox(height: 10),
                          Text(
                            _error!,
                            textAlign: TextAlign.center,
                            style: IosText.caption1(color: p.red),
                          ),
                        ],
                        const SizedBox(height: 16),
                        SizedBox(
                          height: 48,
                          child: GlassButton(
                            variant: GlassButtonVariant.filled,
                            onPressed: _busy ? null : _onTapRegister,
                            child: Text(_busy ? '注册中...' : '注册并登录'),
                          ),
                        ),
                      ],
                    ],
                        ),
                      ),
                      Positioned(
                        top: IosSpacing.s16,
                        right: IosSpacing.s16,
                        child: _buildThemeToggle(context, p),
                      ),
                    ],
                  ),
                ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}
