import 'dart:async';

import 'package:flutter/material.dart';

import '../../core/auth/auth_controller.dart';
import '../ios/ios_ui.dart';
import '../theme/ios_tokens.dart';
import 'auth_verification_widgets.dart';

/// Capsule frosted-glass button for sending email verification codes with a
/// wall-clock-accurate resend cooldown backed by [AuthController].
class VerificationCodeButton extends StatefulWidget {
  final AuthController authController;
  final String purpose;
  final String Function() emailProvider;
  final String Function()? usernameProvider;
  final String Function()? captchaTokenProvider;
  final String Function()? captchaCodeProvider;
  final bool requireCaptchaBeforeSend;
  final VoidCallback? onCaptchaInvalid;
  final String emptyEmailMessage;
  final String idleLabel;
  final String resendLabel;
  final VoidCallback? onBeforeSend;
  final ValueChanged<int>? onSent;
  final ValueChanged<String>? onError;

  const VerificationCodeButton({
    super.key,
    required this.authController,
    required this.purpose,
    required this.emailProvider,
    this.usernameProvider,
    this.captchaTokenProvider,
    this.captchaCodeProvider,
    this.requireCaptchaBeforeSend = false,
    this.onCaptchaInvalid,
    this.emptyEmailMessage = '请先输入邮箱地址',
    this.idleLabel = '发送验证码',
    this.resendLabel = '重新发送',
    this.onBeforeSend,
    this.onSent,
    this.onError,
  });

  @override
  State<VerificationCodeButton> createState() => _VerificationCodeButtonState();
}

class _VerificationCodeButtonState extends State<VerificationCodeButton> {
  Timer? _timer;
  bool _sending = false;
  final Set<String> _sentEmails = <String>{};
  String _lastNormalizedEmail = '';
  int _remaining = 0;

  String _currentNormalizedEmail() =>
      widget.emailProvider().trim().toLowerCase();

  @override
  void initState() {
    super.initState();
    widget.authController.addListener(_onAuthChanged);
    _syncCooldown(notify: false);
  }

  @override
  void didUpdateWidget(covariant VerificationCodeButton oldWidget) {
    super.didUpdateWidget(oldWidget);
    final normEmail = _currentNormalizedEmail();
    if (oldWidget.authController != widget.authController) {
      oldWidget.authController.removeListener(_onAuthChanged);
      widget.authController.addListener(_onAuthChanged);
      _syncCooldown(notify: true);
    } else if (oldWidget.purpose != widget.purpose ||
        normEmail != _lastNormalizedEmail) {
      _syncCooldown(notify: true);
    }
  }

  @override
  void dispose() {
    widget.authController.removeListener(_onAuthChanged);
    _timer?.cancel();
    super.dispose();
  }

  void _onAuthChanged() {
    if (!mounted) return;
    _syncCooldown(notify: true);
  }

  void _syncCooldown({required bool notify}) {
    final normEmail = _currentNormalizedEmail();
    _lastNormalizedEmail = normEmail;
    final left = widget.authController.emailCodeCooldownRemaining(
      widget.purpose,
      email: normEmail,
    );
    if (left > 0) {
      _sentEmails.add(normEmail);
      _ensureTimer();
    } else {
      _timer?.cancel();
      _timer = null;
    }
    if (notify && mounted) {
      if (left != _remaining) {
        setState(() => _remaining = left);
      }
    } else {
      _remaining = left;
    }
  }

  void _ensureTimer() {
    _timer?.cancel();
    _timer = Timer.periodic(const Duration(milliseconds: 250), (t) {
      if (!mounted) {
        t.cancel();
        return;
      }
      final normEmail = _currentNormalizedEmail();
      final left = widget.authController.emailCodeCooldownRemaining(
        widget.purpose,
        email: normEmail,
      );
      if (left <= 0) {
        t.cancel();
        _timer = null;
      }
      if (left != _remaining) {
        setState(() => _remaining = left);
      }
    });
  }

  Future<void> _handleTap({String? humanTokenOverride}) async {
    if ((_sending && humanTokenOverride == null) || _remaining > 0) return;
    final email = widget.emailProvider().trim();
    if (email.isEmpty) {
      widget.onError?.call(widget.emptyEmailMessage);
      return;
    }
    final capProof = widget.authController.lastCaptchaProof;
    final capTok = widget.captchaTokenProvider?.call().trim() ?? '';
    final capCode = widget.captchaCodeProvider?.call().trim().toUpperCase() ?? '';
    if (widget.requireCaptchaBeforeSend &&
        (capProof == null || capProof.isEmpty) &&
        !RegExp(r'^[A-Z0-9]{4}$').hasMatch(capCode)) {
      widget.onError?.call('请先通过 4 位图形验证码验证后再发送验证码邮件');
      return;
    }
    widget.onBeforeSend?.call();
    setState(() => _sending = true);
    try {
      final username = widget.usernameProvider?.call().trim();
      final cooldown = await widget.authController.sendEmailCode(
        email: email,
        purpose: widget.purpose,
        username: (username != null && username.isNotEmpty) ? username : null,
        captchaToken: (capProof == null || capProof.isEmpty) && capTok.isNotEmpty
            ? capTok
            : null,
        captchaCode: (capProof == null || capProof.isEmpty) && capCode.isNotEmpty
            ? capCode
            : null,
        captchaProof: (capProof != null && capProof.isNotEmpty) ? capProof : null,
        humanToken: humanTokenOverride,
      );
      if (!mounted) return;
      final normEmail = email.toLowerCase();
      _lastNormalizedEmail = normEmail;
      _sentEmails.add(normEmail);
      final left = widget.authController.emailCodeCooldownRemaining(
        widget.purpose,
        email: normEmail,
      );
      setState(() {
        _sending = false;
        _remaining = left > 0 ? left : cooldown;
      });
      if (_remaining > 0) _ensureTimer();
      widget.onSent?.call(cooldown);
    } on AuthApiException catch (e) {
      if (!mounted) return;
      if (e.code == 'human_verification_required' &&
          humanTokenOverride == null) {
        setState(() => _sending = false);
        final hvToken = await showHumanVerifyDialog(
          context,
          authController: widget.authController,
          purpose: 'send_code',
          riskSummary: e.riskSummary ?? e.message,
          initialChallenge: e.humanChallenge,
        );
        if (!mounted) return;
        if (hvToken != null && hvToken.isNotEmpty) {
          await _handleTap(humanTokenOverride: hvToken);
        } else {
          widget.onError?.call('已取消人机验证');
        }
        return;
      }
      final normEmail = email.toLowerCase();
      _lastNormalizedEmail = normEmail;
      final left = widget.authController.emailCodeCooldownRemaining(
        widget.purpose,
        email: normEmail,
      );
      if (left > 0) {
        _sentEmails.add(normEmail);
      } else {
        _sentEmails.remove(normEmail);
        _timer?.cancel();
        _timer = null;
      }
      setState(() {
        _sending = false;
        _remaining = left;
      });
      if (left > 0) _ensureTimer();
      if (e.isCaptchaError) {
        widget.authController.clearLastCaptchaProof();
        widget.onCaptchaInvalid?.call();
      }
      widget.onError?.call(e.message);
    } catch (_) {
      if (!mounted) return;
      setState(() => _sending = false);
      widget.onError?.call('发送失败，请稍后重试');
    }
  }

  @override
  Widget build(BuildContext context) {
    final normEmail = _currentNormalizedEmail();
    final String label;
    if (_sending) {
      label = '发送中…';
    } else if (_remaining > 0) {
      label = '${_remaining}s 后重发';
    } else if (normEmail.isNotEmpty && _sentEmails.contains(normEmail)) {
      label = widget.resendLabel;
    } else {
      label = widget.idleLabel;
    }

    return GlassButton(
      variant: GlassButtonVariant.glass,
      onPressed: (_sending || _remaining > 0) ? null : () => _handleTap(),
      child: Text(
        label,
        maxLines: 1,
        softWrap: false,
        style: IosText.footnote().copyWith(
          fontWeight: FontWeight.w600,
          fontFeatures: IosText.tabular,
        ),
      ),
    );
  }
}
