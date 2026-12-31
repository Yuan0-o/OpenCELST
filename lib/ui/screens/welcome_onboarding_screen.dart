import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';

/// Six-page horizontal swipeable onboarding shown once after registration:
/// 1. 品牌初衷  2. 开源条款 (Full MIT License)  3. 隐私政策  4. 账号邮箱与风险提示  5. 好友邀请  6. 用户协议
/// Swiping right past the sixth page enters the Home screen.
class WelcomeOnboardingScreen extends StatefulWidget {
  final String username;
  final VoidCallback onContinue;

  const WelcomeOnboardingScreen({
    super.key,
    required this.username,
    required this.onContinue,
  });

  @override
  State<WelcomeOnboardingScreen> createState() =>
      _WelcomeOnboardingScreenState();
}

class _WelcomeOnboardingScreenState extends State<WelcomeOnboardingScreen>
    with SingleTickerProviderStateMixin {
  static const int _kContentPages = 6;

  final PageController _pageController = PageController();
  late final AnimationController _animCtrl = AnimationController(
    vsync: this,
    duration: const Duration(seconds: 14),
  );
  int _pageIndex = 0;
  bool _completed = false;

  @override
  void initState() {
    super.initState();
    _animCtrl.repeat();
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final disableAnim = MediaQuery.maybeDisableAnimationsOf(context) ?? false;
    if (disableAnim && _animCtrl.isAnimating) {
      _animCtrl.stop();
    } else if (!disableAnim && !_animCtrl.isAnimating) {
      _animCtrl.repeat();
    }
  }

  @override
  void dispose() {
    _pageController.dispose();
    _animCtrl.dispose();
    super.dispose();
  }

  void _finish() {
    if (_completed) return;
    _completed = true;
    triggerIosHaptic(selection: true);
    widget.onContinue();
  }

  void _handlePageChanged(int index) {
    if (index >= _kContentPages) {
      _finish();
      return;
    }
    if (mounted && index != _pageIndex) {
      setState(() => _pageIndex = index);
      triggerIosHaptic(selection: true);
    }
  }

  void _goNext() {
    if (_pageIndex < _kContentPages - 1) {
      _pageController.animateToPage(
        _pageIndex + 1,
        duration: const Duration(milliseconds: 380),
        curve: Curves.easeOutCubic,
      );
    } else {
      _finish();
    }
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final disableAnim = MediaQuery.maybeDisableAnimationsOf(context) ?? false;
    final displayName =
        widget.username.trim().isNotEmpty ? widget.username.trim() : '同学';

    return Scaffold(
      backgroundColor: Colors.transparent,
      body: Stack(
        children: [
          Positioned.fill(
            child: IgnorePointer(
              child: AnimatedBuilder(
                animation: _animCtrl,
                builder: (_, __) => CustomPaint(
                  painter: _OnboardingMotionPainter(
                    progress: disableAnim ? 0.25 : _animCtrl.value,
                    pageIndex: _pageIndex,
                    palette: p,
                  ),
                ),
              ),
            ),
          ),
          SafeArea(
            child: Column(
              children: [
                Padding(
                  padding: const EdgeInsets.fromLTRB(20, 14, 20, 8),
                  child: Row(
                    children: [
                      Container(
                        width: 34,
                        height: 34,
                        decoration: CelstShape.squircleDecoration(
                          radius: 10,
                          color: p.accentSoft,
                          side: BorderSide(
                            color: p.accent.withValues(alpha: 0.25),
                            width: 0.8,
                          ),
                        ),
                        child: ClipRRect(
                          borderRadius: BorderRadius.circular(10),
                          child: Image.asset(
                            'assets/brand/logo.png',
                            fit: BoxFit.contain,
                            errorBuilder: (_, __, ___) => Icon(
                              Icons.graphic_eq_rounded,
                              size: 20,
                              color: p.accent,
                            ),
                          ),
                        ),
                      ),
                      const SizedBox(width: 10),
                      Expanded(
                        child: Text(
                          '欢迎加入 OpenCELST，$displayName',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: IosText.subheadline(color: p.label).copyWith(
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                      ),
                      Text(
                        '${_pageIndex + 1} / $_kContentPages',
                        style: IosText.caption1(color: p.secondaryLabel).copyWith(
                          fontFeatures: IosText.tabular,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                    ],
                  ),
                ),
                Expanded(
                  child: PageView.builder(
                    controller: _pageController,
                    physics: const BouncingScrollPhysics(),
                    itemCount: _kContentPages + 1,
                    onPageChanged: _handlePageChanged,
                    itemBuilder: (ctx, idx) {
                      if (idx >= _kContentPages) {
                        return const Center(
                          child: CircularProgressIndicator(),
                        );
                      }
                      return switch (idx) {
                        0 => _buildBrandPage(p, displayName, disableAnim),
                        1 => _buildLicensePage(p, disableAnim),
                        2 => _buildPrivacyPage(p, disableAnim),
                        3 => _buildRiskPage(p, disableAnim),
                        4 => _buildInvitePage(p, disableAnim),
                        _ => _buildAgreementPage(p, disableAnim),
                      };
                    },
                  ),
                ),
                Padding(
                  padding: const EdgeInsets.fromLTRB(24, 8, 24, 18),
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Row(
                        mainAxisAlignment: MainAxisAlignment.center,
                        children: List.generate(_kContentPages, (i) {
                          final active = i == _pageIndex;
                          return AnimatedContainer(
                            duration: const Duration(milliseconds: 260),
                            curve: Curves.easeOutCubic,
                            margin: const EdgeInsets.symmetric(horizontal: 4),
                            width: active ? 24 : 7,
                            height: 7,
                            decoration: BoxDecoration(
                              color: active
                                  ? p.accent
                                  : p.secondaryLabel.withValues(alpha: 0.28),
                              borderRadius:
                                  BorderRadius.circular(IosRadius.capsule),
                            ),
                          );
                        }),
                      ),
                      const SizedBox(height: 14),
                      GestureDetector(
                        onTap: _goNext,
                        child: GlassSurface(
                          material: GlassMaterial.thin,
                          shape: CelstShape.squircle(IosRadius.capsule),
                          elevated: false,
                          padding: const EdgeInsets.symmetric(
                            horizontal: 20,
                            vertical: 11,
                          ),
                          child: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              Text(
                                _pageIndex < _kContentPages - 1
                                    ? '向右滑动继续阅读'
                                    : '继续向右滑动，进入首页',
                                style: IosText.footnote(color: p.label).copyWith(
                                  fontWeight: FontWeight.w600,
                                ),
                              ),
                              const SizedBox(width: 6),
                              AnimatedBuilder(
                                animation: _animCtrl,
                                builder: (_, __) {
                                  final dx = disableAnim
                                      ? 0.0
                                      : math.sin(_animCtrl.value * math.pi * 8) *
                                          3.0;
                                  return Transform.translate(
                                    offset: Offset(dx, 0),
                                    child: Icon(
                                      Icons.arrow_forward_rounded,
                                      size: 16,
                                      color: p.accent,
                                    ),
                                  );
                                },
                              ),
                            ],
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }

  Widget _pageFrame({
    required CelstPalette p,
    required IconData icon,
    required List<Color> gradientColors,
    required String badge,
    required String title,
    required String subtitle,
    required List<Widget> sections,
  }) {
    return Align(
      alignment: Alignment.topCenter,
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 640),
        child: Padding(
          padding: const EdgeInsets.fromLTRB(20, 8, 20, 8),
          child: GlassSurface(
            material: GlassMaterial.regular,
            shape: CelstShape.squircle(
              IosRadius.xl,
              side: BorderSide(color: p.borderSubtle, width: 0.7),
            ),
            backdrop: true,
            sheen: true,
            padding: EdgeInsets.zero,
            child: ClipRRect(
              borderRadius: BorderRadius.circular(IosRadius.xl),
              child: SingleChildScrollView(
                physics: const BouncingScrollPhysics(),
                padding: const EdgeInsets.fromLTRB(24, 28, 24, 28),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Container(
                          width: 56,
                          height: 56,
                          decoration: CelstShape.squircleDecoration(
                            radius: 16,
                            gradient: LinearGradient(
                              begin: Alignment.topLeft,
                              end: Alignment.bottomRight,
                              colors: gradientColors,
                            ),
                            shadows: [
                              BoxShadow(
                                color: gradientColors.first
                                    .withValues(alpha: 0.30),
                                blurRadius: 18,
                                offset: const Offset(0, 8),
                              ),
                            ],
                          ),
                          child: Icon(icon, color: Colors.white, size: 28),
                        ),
                        const SizedBox(width: 14),
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                badge,
                                style: IosText.caption1(
                                  color: gradientColors.first,
                                ).copyWith(
                                  fontWeight: FontWeight.w700,
                                  letterSpacing: 0.6,
                                ),
                              ),
                              const SizedBox(height: 2),
                              Text(
                                title,
                                style: IosText.title1(color: p.label),
                              ),
                            ],
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 14),
                    Text(
                      subtitle,
                      style: IosText.callout(color: p.secondaryLabel).copyWith(
                        height: 1.5,
                      ),
                    ),
                    const SizedBox(height: 20),
                    Divider(color: p.separator, height: 1),
                    const SizedBox(height: 20),
                    ...sections,
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _paragraph(CelstPalette p, String heading, String body) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 18),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            heading,
            style: IosText.headline(color: p.label).copyWith(fontSize: 16),
          ),
          const SizedBox(height: 6),
          Text(
            body,
            style: IosText.subheadline(color: p.textBody).copyWith(height: 1.65),
          ),
        ],
      ),
    );
  }

  Widget _buildBrandPage(CelstPalette p, String displayName, bool disableAnim) {
    return _pageFrame(
      p: p,
      icon: Icons.favorite_rounded,
      gradientColors: [p.accent, p.indigo],
      badge: 'OUR STORY',
      title: '品牌初衷',
      subtitle: 'Hi，$displayName。每一次开口，都值得被认真、安静地对待。',
      sections: [
        _paragraph(
          p,
          '为什么做 OpenCELST？',
          '广东高考英语听说考试（CELST）真正考验的，从来不是刷题软件里的选择题技巧，而是在真实的倒计时、停顿与提示音里，稳定、清晰、自信地开口表达。但长期以来，高还原度的练习工具往往受限于平台、使用门槛或杂乱的广告界面。',
        ),
        _paragraph(
          p,
          '把完整体验做成开源工具',
          'OpenCELST 将 2016–2026 年历年真题结构、Part A 模仿朗读、Part B 角色扮演、Part C 故事复述以及 AI 实时出题与学习伙伴 Aure 融为一体，坚持跨平台一致、前卫优雅的 UI 设计——在考试界面保持绝对克制，让你的注意力只留在声音和文字本身。',
        ),
        _paragraph(
          p,
          '独立、纯粹、长期演进',
          '我们希望无论是教室电脑、个人笔记本还是手机浏览器，打开就能练习，记录和进步随账号安稳留存。无论你的起点在哪里，愿 OpenCELST 都能稳稳陪你走过备考的每一天。',
        ),
      ],
    );
  }

  Widget _buildLicensePage(CelstPalette p, bool disableAnim) {
    return _pageFrame(
      p: p,
      icon: Icons.code_rounded,
      gradientColors: [p.teal, p.accent],
      badge: 'OPEN SOURCE · MIT',
      title: '开源条款',
      subtitle: '本项目基于 MIT License 开源，属于独立运作的非公益项目，在线服务存在服务器与接口等实际运行成本，与任何官方考试机构无隶属关系。',
      sections: [
        _paragraph(
          p,
          '核心权利摘要',
          '在保留版权与许可声明的前提下，你可以自由使用、学习、复制、修改、合并、发布与分发 OpenCELST 源代码。所有核心客户端与后端逻辑均公开透明，接受社区审查。',
        ),
        Container(
          width: double.infinity,
          padding: const EdgeInsets.all(14),
          decoration: CelstShape.squircleDecoration(
            radius: IosRadius.md,
            color: p.tertiaryFill,
            side: BorderSide(color: p.borderSubtle, width: 0.6),
          ),
          child: SelectableText(
            'MIT License\n\n'
            'Copyright (c) 2027 Evander Y. Zhao\n\n'
            'Permission is hereby granted, free of charge, to any person obtaining a copy '
            'of this software and associated documentation files (the "Software"), to deal '
            'in the Software without restriction, including without limitation the rights '
            'to use, copy, modify, merge, publish, distribute, sublicense, and/or sell '
            'copies of the Software, and to permit persons to whom the Software is '
            'furnished to do so, subject to the following conditions:\n\n'
            'The above copyright notice and this permission notice shall be included in all '
            'copies or substantial portions of the Software.\n\n'
            'THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR '
            'IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, '
            'FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE '
            'AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER '
            'LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, '
            'OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE '
            'SOFTWARE.',
            style: IosText.caption1(color: p.secondaryLabel).copyWith(
              height: 1.55,
              fontFamily: 'monospace',
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildPrivacyPage(CelstPalette p, bool disableAnim) {
    return _pageFrame(
      p: p,
      icon: Icons.verified_user_rounded,
      gradientColors: [p.green, p.teal],
      badge: 'PRIVACY POLICY',
      title: '隐私政策',
      subtitle: '我们对每一份录音、成绩和账号信息坚持最小必要与严格隔离原则。',
      sections: [
        _paragraph(
          p,
          '1. 录音与语音评测数据',
          '试音、模考与专项特训期间产生的音频仅在本地内存与加密代理通道中临时流转，用于完成语音评测（ISE）、听写（IAT）与评分反馈。系统不会长期存储你的原始考试录音，不会用于模型训练，也不会出售或共享给无关第三方。',
        ),
        _paragraph(
          p,
          '2. 账号、邮箱与学习记录',
          '账号 ID、昵称、头像、绑定邮箱以及历史成绩均按用户维度严格隔离保存。邮箱仅用于注册验证、密码找回、换绑/解绑验证及注销确认，不会发送商业广告邮件。',
        ),
        _paragraph(
          p,
          '3. 自定义模型与 API Key',
          '若你在「设置 · 高级设置」中填写自定义大模型接口与 API Key，密钥仅保存在你的本地设备中。发起对话或拉取模型列表时，服务端仅在 HTTPS 加密链路内做临时转发，不会持久化留存你的自定义 Key。',
        ),
        _paragraph(
          p,
          '4. 登录态与基础安全',
          '为确保更新网站或客户端后保持登录状态，我们使用安全的 HttpOnly 会话 Cookie（Web 端）或本地加密存储令牌（客户端）。登录与敏感操作配备图形人机验证与频率限制，防止暴力尝试与恶意滥用。',
        ),
        _paragraph(
          p,
          '5. 你的控制权',
          '你可以随时在「账号」页面修改昵称、编辑头像、按周期换绑邮箱或修改密码、解绑邮箱、提交私密反馈工单，或随时永久注销账号（注销后账号资料与历史记录将被清除且不可恢复）。',
        ),
      ],
    );
  }

  Widget _buildRiskPage(CelstPalette p, bool disableAnim) {
    return _pageFrame(
      p: p,
      icon: Icons.shield_outlined,
      gradientColors: [p.orange, p.accent],
      badge: 'ACCOUNT & NOTICE',
      title: '账号与风险提示',
      subtitle: '开始使用前，请先了解邮箱绑定、会员开通与安全提示。',
      sections: [
        _paragraph(
          p,
          '绑定邮箱与开通会员提示',
          '建议尽快在「账号」中绑定个人常用邮箱。绑定邮箱是找回密码、接收安全通知及使用兑换码开通或续费 OpenCELST Premium 的必要前提；除特殊说明外，兑换码与好友邀请获赠的会员天数均可顺延叠加。',
        ),
        _paragraph(
          p,
          '一邮箱一用户 · 邮箱格式规范',
          '一个邮箱仅可对应一个账号与用户 ID（按归一化主邮箱判定，Gmail 点号与 googlemail.com、Outlook/Hotmail/Live、163/126/yeah.net 等同源别名视为同一邮箱）。系统不支持子域名邮箱、二级域名邮箱、批量/临时/转发邮箱、+ 号别名及 QQ 英文/Foxmail/手机号别名，QQ 邮箱请使用纯数字 QQ 号主邮箱。',
        ),
        _paragraph(
          p,
          '关于系统安全误报说明',
          'OpenCELST 由独立学生开发者维护，目前无力承担高昂的商业代码签名证书费用（如 Windows EV、Apple Developer 企业签名等）。因此安装 Windows、MacOS、Android 或 iOS 版本时，系统或杀毒软件可能弹出“未知开发者”或误报风险——这并非软件本身存在问题，全部源代码均公开在 GitHub 可随时查验。',
        ),
        _paragraph(
          p,
          '关于模拟评分参考',
          'AI 评分与出题结果仅用于日常听说诊断与练习参考，不代表广东省普通高考正式考试成绩。请从官方渠道 opencelst.cv/download 获取安装包。',
        ),
      ],
    );
  }

  Widget _buildInvitePage(CelstPalette p, bool disableAnim) {
    return _pageFrame(
      p: p,
      icon: Icons.card_giftcard_rounded,
      gradientColors: [p.pink, p.indigo],
      badge: 'INVITE FRIENDS',
      title: '好友邀请',
      subtitle: '把好用的听说备考工具分享给身边同学，一起解锁 Premium 体验。',
      sections: [
        _paragraph(
          p,
          '专属邀请码 · 最多可用 5 次',
          '绑定邮箱后，系统会在「账号 · 邀请码」中为你生成唯一的专属邀请码。每枚邀请码最多可成功邀请 5 位新朋友使用，每位受邀同学也可填写一次好友邀请码参与同行礼遇。',
        ),
        _paragraph(
          p,
          '双方绑定邮箱 · 各得 7 天 Premium 兑换券',
          '当好友在注册时或注册后使用你的邀请码，且邀请人与受邀人双方均已完成邮箱绑定时，系统将自动为双方各生成一张 7 天 OpenCELST Premium 专属兑换券。',
        ),
        _paragraph(
          p,
          '兑换券通过邮箱自动创建并发送',
          '条件达成后，两张独立的一次性兑换券会分别自动发送至你们各自绑定的邮箱。查收邮件后，前往「账号 · OpenCELST Premium」输入兑换码即可立即激活；除特殊说明外，会员天数均可自动叠加。',
        ),
      ],
    );
  }

  Widget _buildAgreementPage(CelstPalette p, bool disableAnim) {
    return _pageFrame(
      p: p,
      icon: Icons.gavel_rounded,
      gradientColors: [p.purple, p.indigo],
      badge: 'USER AGREEMENT',
      title: '用户协议',
      subtitle: '继续使用 OpenCELST 即代表你认同并遵守以下规范，共同维护稳定、公平的学习环境。',
      sections: [
        _paragraph(
          p,
          '一人一号 · 禁止共享与转借',
          '每个账号仅限本人独立注册与日常学习使用。请勿将个人账号出借、出租、出售或共享给他人，也不要通过批量注册或反复注册注销等方式滥用平台资源与活动权益。',
        ),
        _paragraph(
          p,
          '禁止逆向与未授权破解',
          '本项目虽以 MIT 协议开源代码，但严禁对 OpenCELST 在线服务、官方安装包、接口协议或安全校验逻辑进行恶意逆向分析、篡改绕过会员与配额校验，或窃取服务密钥。',
        ),
        _paragraph(
          p,
          '禁止攻击与破坏平台运行',
          '严禁使用自动化脚本、爬虫、批量压测、伪造请求、恶意接口调用或其他破坏性手段干扰服务器、题库存储、邮件通道及官网的正常运转，不得影响其他同学的学习体验。',
        ),
        _paragraph(
          p,
          '合规内容与合理使用',
          '在 AI 助手对话、自定义出题与社区反馈中，请遵守法律法规与公序良俗，不发布违法违规、侵权或垃圾内容，合理使用在线评测与出卷资源。',
        ),
        _paragraph(
          p,
          '违规处理与申诉说明',
          '若存在违反本协议的行为，平台有权视情况采取限制服务、终止访问或封禁账号等处理措施。如有异议，请通过官方支持邮箱 support@opencelst.cv 联系人工核查。',
        ),
        const SizedBox(height: 8),
        SizedBox(
          width: double.infinity,
          child: GlassButton(
            variant: GlassButtonVariant.filled,
            onPressed: _finish,
            child: const Text('同意协议，进入首页'),
          ),
        ),
      ],
    );
  }
}

class _OnboardingMotionPainter extends CustomPainter {
  final double progress;
  final int pageIndex;
  final CelstPalette palette;

  const _OnboardingMotionPainter({
    required this.progress,
    required this.pageIndex,
    required this.palette,
  });

  @override
  void paint(Canvas canvas, Size size) {
    final t = progress * math.pi * 2;
    final primary = switch (pageIndex) {
      0 => palette.accent,
      1 => palette.teal,
      2 => palette.green,
      3 => palette.orange,
      4 => palette.pink,
      _ => palette.purple,
    };
    final secondary = switch (pageIndex) {
      0 => palette.indigo,
      1 => palette.accent,
      2 => palette.teal,
      3 => palette.accent,
      4 => palette.indigo,
      _ => palette.indigo,
    };

    // Floating radial auras
    final c1 = Offset(
      size.width * (0.2 + 0.14 * math.sin(t)),
      size.height * (0.18 + 0.08 * math.cos(t * 0.8)),
    );
    final c2 = Offset(
      size.width * (0.82 + 0.10 * math.cos(t * 0.9)),
      size.height * (0.76 + 0.09 * math.sin(t * 1.1)),
    );
    canvas.drawCircle(
      c1,
      size.shortestSide * 0.48,
      Paint()
        ..shader = RadialGradient(
          colors: [
            primary.withValues(alpha: 0.20),
            primary.withValues(alpha: 0.0),
          ],
        ).createShader(Rect.fromCircle(center: c1, radius: size.shortestSide * 0.48)),
    );
    canvas.drawCircle(
      c2,
      size.shortestSide * 0.44,
      Paint()
        ..shader = RadialGradient(
          colors: [
            secondary.withValues(alpha: 0.16),
            secondary.withValues(alpha: 0.0),
          ],
        ).createShader(Rect.fromCircle(center: c2, radius: size.shortestSide * 0.44)),
    );

    // Subtle page-specific dynamic motif
    final stroke = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.2
      ..color = primary.withValues(alpha: 0.16);

    switch (pageIndex) {
      case 0:
        // Flowing acoustic wave ribbons
        for (var band = 0; band < 3; band++) {
          final path = Path();
          final baseY = size.height * (0.28 + band * 0.22);
          for (var x = 0.0; x <= size.width; x += 12) {
            final nx = x / math.max(1.0, size.width);
            final y = baseY +
                math.sin(nx * math.pi * 2.5 + t + band * 1.3) * (18 + band * 6);
            if (x == 0) {
              path.moveTo(x, y);
            } else {
              path.lineTo(x, y);
            }
          }
          canvas.drawPath(path, stroke);
        }
      case 1:
        // Orbiting open-source glass rings
        final center = Offset(size.width * 0.5, size.height * 0.48);
        for (var i = 0; i < 3; i++) {
          final r = size.shortestSide * (0.28 + i * 0.11);
          canvas.drawCircle(center, r, stroke);
          final angle = t * (i.isEven ? 1 : -1) + i * 2.1;
          final dot = center + Offset(math.cos(angle) * r, math.sin(angle) * r);
          canvas.drawCircle(
            dot,
            4.5,
            Paint()..color = primary.withValues(alpha: 0.35),
          );
        }
      case 2:
        // Expanding privacy shield pulse rings
        final center = Offset(size.width * 0.5, size.height * 0.46);
        for (var i = 0; i < 3; i++) {
          final phase = (progress + i / 3) % 1.0;
          final r = size.shortestSide * (0.14 + phase * 0.48);
          canvas.drawCircle(
            center,
            r,
            Paint()
              ..style = PaintingStyle.stroke
              ..strokeWidth = 1.4
              ..color = primary.withValues(alpha: (1 - phase) * 0.24),
          );
        }
      case 3:
        // Subtle diagonal trust shimmer rays
        final sweep = (progress * 2 - 0.5) * size.width;
        final paint = Paint()
          ..strokeWidth = 36
          ..color = primary.withValues(alpha: 0.08);
        canvas.drawLine(
          Offset(sweep - 120, 0),
          Offset(sweep + 120, size.height),
          paint,
        );
      case 4:
        // Twin orbiting circles connected by a gentle arc (friendship motif)
        final center = Offset(size.width * 0.5, size.height * 0.48);
        final spread = size.shortestSide * 0.19;
        final driftX = math.cos(t) * 14;
        final driftY = math.sin(t) * 12;
        final leftCenter = center + Offset(-spread + driftX, driftY);
        final rightCenter = center + Offset(spread - driftX, -driftY);
        final baseR = size.shortestSide * 0.18;
        final pulse = 1.0 + 0.06 * math.sin(t * 2);
        canvas.drawCircle(
          leftCenter,
          baseR * pulse,
          Paint()
            ..style = PaintingStyle.stroke
            ..strokeWidth = 1.5
            ..color = primary.withValues(alpha: 0.24),
        );
        canvas.drawCircle(
          rightCenter,
          baseR * (2.0 - pulse),
          Paint()
            ..style = PaintingStyle.stroke
            ..strokeWidth = 1.5
            ..color = secondary.withValues(alpha: 0.22),
        );
        final arcPath = Path()
          ..moveTo(leftCenter.dx, leftCenter.dy)
          ..quadraticBezierTo(
            center.dx,
            center.dy - size.shortestSide * 0.18 + math.sin(t) * 16,
            rightCenter.dx,
            rightCenter.dy,
          );
        canvas.drawPath(
          arcPath,
          Paint()
            ..style = PaintingStyle.stroke
            ..strokeWidth = 1.3
            ..color = primary.withValues(alpha: 0.18),
        );
        canvas.drawCircle(
          leftCenter,
          4.5,
          Paint()..color = primary.withValues(alpha: 0.28),
        );
        canvas.drawCircle(
          rightCenter,
          4.5,
          Paint()..color = secondary.withValues(alpha: 0.28),
        );
      default:
        // Balanced concentric geometric rings (agreement & fairness motif)
        final center = Offset(size.width * 0.5, size.height * 0.48);
        for (var i = 0; i < 4; i++) {
          final r = size.shortestSide * (0.18 + i * 0.10);
          final wobble = math.sin(t + i * 0.9) * 6;
          canvas.drawCircle(
            center + Offset(wobble, -wobble * 0.6),
            r,
            Paint()
              ..style = PaintingStyle.stroke
              ..strokeWidth = i == 0 ? 1.6 : 1.1
              ..color = (i.isEven ? primary : secondary).withValues(alpha: 0.22 - i * 0.03),
          );
        }
    }
  }

  @override
  bool shouldRepaint(covariant _OnboardingMotionPainter oldDelegate) {
    return oldDelegate.progress != progress ||
        oldDelegate.pageIndex != pageIndex ||
        oldDelegate.palette != palette;
  }
}
