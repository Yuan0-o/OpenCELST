/// Immutable models for backend-configurable OpenCELST Premium plans.
///
/// Returned by `GET /api/pro/plans` with strict no-store headers so pricing,
/// validity labels, billing cycles, benefits, and contact info update live
/// across native clients and Web without shipping a new build.
class ProPlanOption {
  final String id;
  final String name;
  final String currency;
  final String price;
  final String originalPrice;
  final String validityLabel;
  final int? durationDays;
  final String billingCycle;
  final String badge;
  final String description;
  final String actionUrl;
  final bool recommended;
  final bool enabled;
  final int sortOrder;

  const ProPlanOption({
    required this.id,
    required this.name,
    this.currency = '¥',
    required this.price,
    this.originalPrice = '',
    required this.validityLabel,
    this.durationDays,
    this.billingCycle = 'custom',
    this.badge = '',
    this.description = '',
    this.actionUrl = '',
    this.recommended = false,
    this.enabled = true,
    this.sortOrder = 0,
  });

  factory ProPlanOption.fromJson(Map<String, dynamic> json, {int fallbackSort = 0}) {
    final id = (json['id'] ?? '').toString().trim();
    final name = (json['name'] ?? id).toString().trim();
    final currency = (json['currency'] ?? '¥').toString().trim();
    final price = (json['price'] ?? '0').toString().trim();
    final originalPrice = (json['original_price'] ?? '').toString().trim();
    final rawDays = json['duration_days'];
    final int? durationDays = rawDays is num ? rawDays.toInt() : int.tryParse('$rawDays');
    final rawValidity = (json['validity_label'] ?? '').toString().trim();
    final validityLabel = rawValidity.isNotEmpty
        ? rawValidity
        : (durationDays != null ? '$durationDays 天有效期' : '长期有效');
    final rawCycle = (json['billing_cycle'] ?? 'custom').toString().trim().toLowerCase();
    final sortOrder = (json['sort_order'] as num?)?.toInt() ?? fallbackSort;

    return ProPlanOption(
      id: id.isNotEmpty ? id : 'plan_$fallbackSort',
      name: name.isNotEmpty ? name : 'Premium',
      currency: currency.isNotEmpty ? currency : '¥',
      price: price.isNotEmpty ? price : '0',
      originalPrice: originalPrice,
      validityLabel: validityLabel,
      durationDays: durationDays,
      billingCycle: rawCycle.isNotEmpty ? rawCycle : 'custom',
      badge: (json['badge'] ?? '').toString().trim(),
      description: (json['description'] ?? '').toString().trim(),
      actionUrl: (json['action_url'] ?? '').toString().trim(),
      recommended: json['recommended'] == true,
      enabled: json['enabled'] != false,
      sortOrder: sortOrder,
    );
  }

  Map<String, dynamic> toJson() => {
        'id': id,
        'name': name,
        'currency': currency,
        'price': price,
        'original_price': originalPrice,
        'validity_label': validityLabel,
        'duration_days': durationDays,
        'billing_cycle': billingCycle,
        'badge': badge,
        'description': description,
        'action_url': actionUrl,
        'recommended': recommended,
        'enabled': enabled,
        'sort_order': sortOrder,
      };
}

class ProBenefitItem {
  final String icon;
  final String title;
  final String subtitle;

  const ProBenefitItem({
    required this.icon,
    required this.title,
    this.subtitle = '',
  });

  factory ProBenefitItem.fromJson(Map<String, dynamic> json) {
    return ProBenefitItem(
      icon: (json['icon'] ?? 'check').toString().trim().toLowerCase(),
      title: (json['title'] ?? '').toString().trim(),
      subtitle: (json['subtitle'] ?? '').toString().trim(),
    );
  }

  Map<String, dynamic> toJson() => {
        'icon': icon,
        'title': title,
        'subtitle': subtitle,
      };
}

class ProContactItem {
  final String icon;
  final String title;
  final String subtitle;
  final String copyLabel;
  final String copyValue;

  const ProContactItem({
    required this.icon,
    required this.title,
    required this.subtitle,
    required this.copyLabel,
    required this.copyValue,
  });

  factory ProContactItem.fromJson(Map<String, dynamic> json) {
    final title = (json['title'] ?? '').toString().trim();
    final subtitle = (json['subtitle'] ?? '').toString().trim();
    final copyValue = (json['copy_value'] ?? '').toString().trim();
    final copyLabel = (json['copy_label'] ?? '').toString().trim();
    return ProContactItem(
      icon: (json['icon'] ?? 'email').toString().trim().toLowerCase(),
      title: title.isNotEmpty ? title : '联系方式',
      subtitle: subtitle.isNotEmpty ? subtitle : copyValue,
      copyLabel: copyLabel.isNotEmpty ? copyLabel : (title.isNotEmpty ? title : '联系方式'),
      copyValue: copyValue.isNotEmpty ? copyValue : subtitle,
    );
  }

  Map<String, dynamic> toJson() => {
        'icon': icon,
        'title': title,
        'subtitle': subtitle,
        'copy_label': copyLabel,
        'copy_value': copyValue,
      };
}

class ProPlansConfig {
  final int version;
  final String? updatedAt;
  final String headline;
  final String expiredSubtitle;
  final String letterTitle;
  final List<String> letterParagraphs;
  final String letterSignature;
  final String letterRole;
  final String redeemNotice;
  final String selectionMode;
  final String selectionAction;
  final String selectionActionUrl;
  final String plansSubtitle;
  final String ctaLabel;
  final List<ProPlanOption> plans;
  final List<ProBenefitItem> benefits;
  final List<ProContactItem> contacts;

  const ProPlansConfig({
    this.version = 1,
    this.updatedAt,
    required this.headline,
    required this.expiredSubtitle,
    required this.letterTitle,
    required this.letterParagraphs,
    required this.letterSignature,
    required this.letterRole,
    required this.redeemNotice,
    this.selectionMode = 'display_only',
    this.selectionAction = 'redeem',
    this.selectionActionUrl = '',
    this.plansSubtitle = '',
    this.ctaLabel = '',
    required this.plans,
    required this.benefits,
    required this.contacts,
  });

  static ProPlansConfig fallback() => const ProPlansConfig(
        version: 1,
        updatedAt: null,
        headline: 'OpenCELST Premium',
        expiredSubtitle: '原权益已到期，欢迎继续同行',
        letterTitle: '致每一位并肩前行的备考者',
        letterParagraphs: [
          'OpenCELST 诞生于一个简单的念头：让每一位面对广东高考英语听说的同学，都能拥有一套顺手、安静、贴近考场的练习工具。本项目为独立运作的非公益项目，由开发者持续打磨与维护，与任何官方考试机构无隶属关系。',
          '系统的稳定运行离不开实打实的持续投入。云端服务器的日常运转、语音评测与大模型 API 的每一次调用、域名与带宽开销，以及长期的版本维护，都需要承担真实的运行成本。',
          '为了保障这方小小的考场稳定运转并持续更新，我们为希望开通 Premium 的同学提供 12 元权益方案，有效期延续至 2027 年 3 月 31 日（除特殊说明外，会员天数可自动叠加）；若你暂时只需使用基础免费额度，我们同样欢迎你安心练习。',
        ],
        letterSignature: 'Evander Y. Zhao & Kevin Lin',
        letterRole: 'OpenCELST 创始人',
        redeemNotice:
            '非公益项目，需承担服务器与 API 运行成本：¥12 / 有效期至 2027.3.31（除特殊说明外，会员天数可叠加）',
        selectionMode: 'display_only',
        selectionAction: 'redeem',
        selectionActionUrl: '',
        plansSubtitle: '',
        ctaLabel: '',
        plans: [
          ProPlanOption(
            id: 'exam_2027_season',
            name: '2027 备考季',
            currency: '¥',
            price: '12',
            originalPrice: '',
            validityLabel: '有效期至 2027.3.31',
            durationDays: null,
            billingCycle: 'season',
            badge: '',
            description: '',
            recommended: true,
            enabled: true,
            sortOrder: 0,
          ),
        ],
        benefits: [
          ProBenefitItem(
            icon: 'library',
            title: '全部 48 套历年真题与 .zip 导入',
            subtitle: '完整覆盖近年广东高考听说真题与自定义题包',
          ),
          ProBenefitItem(
            icon: 'sparkles',
            title: '无限次 AI 模拟卷与专项特训',
            subtitle: '随时按需生成贴合考纲的模拟卷与分题型练习',
          ),
          ProBenefitItem(
            icon: 'infinity',
            title: '每日无限次全真模考与练习',
            subtitle: '不限次数完整模拟人机对话全流程并保存记录',
          ),
        ],
        contacts: [
          ProContactItem(
            icon: 'email',
            title: '邮箱联系',
            subtitle: 'support@opencelst.cv',
            copyLabel: '邮箱',
            copyValue: 'support@opencelst.cv',
          ),
          ProContactItem(
            icon: 'wechat',
            title: '开发者微信',
            subtitle: '13417147621 (Evander Y. Zhao)',
            copyLabel: '微信号',
            copyValue: '13417147621',
          ),
          ProContactItem(
            icon: 'wechat_alt',
            title: '开发者微信',
            subtitle: '13417093336 (Kevin Lin)',
            copyLabel: '微信号',
            copyValue: '13417093336',
          ),
        ],
      );

  /// Parses the response body of `GET /api/pro/plans`.
  ///
  /// Returns `null` when neither a valid `config` object nor a non-empty
  /// `plans` list is present so mock responses like `{"ok": true}` cleanly
  /// preserve the current fallback/cached configuration.
  static ProPlansConfig? tryFromResponse(Map<String, dynamic> decoded) {
    final rawConfig = decoded['config'];
    if (rawConfig is Map) {
      final cfgMap = Map<String, dynamic>.from(rawConfig);
      if (cfgMap['plans'] is! List && decoded['plans'] is List) {
        cfgMap['plans'] = decoded['plans'];
      }
      final parsed = ProPlansConfig.fromJson(cfgMap);
      return parsed.plans.isEmpty ? null : parsed;
    }
    final rawPlans = decoded['plans'];
    if (rawPlans is List && rawPlans.isNotEmpty) {
      final parsed = ProPlansConfig.fromJson({'plans': rawPlans});
      return parsed.plans.isEmpty ? null : parsed;
    }
    return null;
  }

  factory ProPlansConfig.fromJson(Map<String, dynamic> json) {
    final fb = ProPlansConfig.fallback();
    final version = (json['version'] as num?)?.toInt() ?? fb.version;
    final rawUpdated = json['updated_at']?.toString().trim();
    final updatedAt = (rawUpdated == null || rawUpdated.isEmpty) ? null : rawUpdated;

    final rawPlans = json['plans'];
    final plans = <ProPlanOption>[];
    if (rawPlans is List) {
      for (var i = 0; i < rawPlans.length; i++) {
        final item = rawPlans[i];
        if (item is Map) {
          final parsed = ProPlanOption.fromJson(
            Map<String, dynamic>.from(item),
            fallbackSort: i,
          );
          if (parsed.enabled) {
            plans.add(parsed);
          }
        }
      }
      plans.sort((a, b) {
        final cmp = a.sortOrder.compareTo(b.sortOrder);
        return cmp != 0 ? cmp : a.id.compareTo(b.id);
      });
    }
    final effectivePlans = plans.isNotEmpty ? plans : fb.plans;

    final rawBenefits = json['benefits'];
    final benefits = <ProBenefitItem>[];
    if (rawBenefits is List) {
      for (final item in rawBenefits) {
        if (item is Map) {
          final b = ProBenefitItem.fromJson(Map<String, dynamic>.from(item));
          if (b.title.isNotEmpty) benefits.add(b);
        }
      }
    }

    final rawContacts = json['contacts'];
    final contacts = <ProContactItem>[];
    if (rawContacts is List) {
      for (final item in rawContacts) {
        if (item is Map) {
          final c = ProContactItem.fromJson(Map<String, dynamic>.from(item));
          if (c.title.isNotEmpty || c.subtitle.isNotEmpty) contacts.add(c);
        }
      }
    }

    final rawParagraphs = json['letter_paragraphs'];
    final List<String> letterParagraphs;
    if (rawParagraphs is List) {
      letterParagraphs = rawParagraphs
          .map((e) => e?.toString().trim() ?? '')
          .where((e) => e.isNotEmpty)
          .toList(growable: false);
    } else {
      letterParagraphs = fb.letterParagraphs;
    }

    final headline = (json['headline']?.toString() ?? '').trim();
    final expiredSubtitle = json.containsKey('expired_subtitle')
        ? (json['expired_subtitle']?.toString() ?? '').trim()
        : fb.expiredSubtitle;
    final letterTitle = json.containsKey('letter_title')
        ? (json['letter_title']?.toString() ?? '').trim()
        : fb.letterTitle;
    final letterSignature = json.containsKey('letter_signature')
        ? (json['letter_signature']?.toString() ?? '').trim()
        : fb.letterSignature;
    final letterRole = json.containsKey('letter_role')
        ? (json['letter_role']?.toString() ?? '').trim()
        : fb.letterRole;
    final redeemNotice = json.containsKey('redeem_notice')
        ? (json['redeem_notice']?.toString() ?? '').trim()
        : '';
    final selectionMode = _parseSelectionMode(json);
    final rawAction =
        (json['selection_action']?.toString() ?? '').trim().toLowerCase();
    final selectionAction =
        (rawAction == 'redeem' || rawAction == 'contact' || rawAction == 'url')
            ? rawAction
            : 'redeem';
    final selectionActionUrl =
        (json['selection_action_url']?.toString() ?? '').trim();
    final plansSubtitle = (json['plans_subtitle']?.toString() ?? '').trim();
    final ctaLabel = (json['cta_label']?.toString() ?? '').trim();

    return ProPlansConfig(
      version: version < 1 ? 1 : version,
      updatedAt: updatedAt,
      headline: headline.isNotEmpty ? headline : fb.headline,
      expiredSubtitle: expiredSubtitle,
      letterTitle: letterTitle,
      letterParagraphs: letterParagraphs,
      letterSignature: letterSignature,
      letterRole: letterRole,
      redeemNotice: redeemNotice,
      selectionMode: selectionMode,
      selectionAction: selectionAction,
      selectionActionUrl: selectionActionUrl,
      plansSubtitle: plansSubtitle,
      ctaLabel: ctaLabel,
      plans: List<ProPlanOption>.unmodifiable(effectivePlans),
      benefits: List<ProBenefitItem>.unmodifiable(
        benefits.isNotEmpty ? benefits : fb.benefits,
      ),
      contacts: List<ProContactItem>.unmodifiable(
        contacts.isNotEmpty ? contacts : fb.contacts,
      ),
    );
  }

  static String _parseSelectionMode(Map<String, dynamic> json) {
    final raw = json.containsKey('selection_mode')
        ? json['selection_mode']
        : json['selectable'];
    if (raw is bool) {
      return raw ? 'selectable' : 'display_only';
    }
    final key = (raw?.toString() ?? '').trim().toLowerCase();
    if (key == 'selectable' ||
        key == 'select' ||
        key == 'on' ||
        key == 'true') {
      return 'selectable';
    }
    return 'display_only';
  }

  static bool _isValidHttpsUrl(String raw) {
    final uri = Uri.tryParse(raw.trim());
    return uri != null && uri.scheme == 'https' && uri.host.isNotEmpty;
  }

  Map<String, dynamic> toJson() => {
        'version': version,
        'updated_at': updatedAt,
        'headline': headline,
        'expired_subtitle': expiredSubtitle,
        'letter_title': letterTitle,
        'letter_paragraphs': letterParagraphs,
        'letter_signature': letterSignature,
        'letter_role': letterRole,
        'redeem_notice': redeemNotice,
        'selection_mode': selectionMode,
        'selection_action': selectionAction,
        'selection_action_url': selectionActionUrl,
        'plans_subtitle': plansSubtitle,
        'cta_label': ctaLabel,
        'plans': plans.map((p) => p.toJson()).toList(),
        'benefits': benefits.map((b) => b.toJson()).toList(),
        'contacts': contacts.map((c) => c.toJson()).toList(),
      };

  bool get isSelectionEnabled => selectionMode == 'selectable';

  String resolvedActionUrlFor(ProPlanOption plan) {
    if (_isValidHttpsUrl(plan.actionUrl)) return plan.actionUrl.trim();
    if (_isValidHttpsUrl(selectionActionUrl)) return selectionActionUrl.trim();
    return '';
  }

  String resolvedMultiPlanSubtitle({required bool isExpired}) {
    if (isExpired) return expiredSubtitle;
    if (plansSubtitle.trim().isNotEmpty) return plansSubtitle.trim();
    return isSelectionEnabled ? '选择适合你的会员方案' : '当前会员方案';
  }

  String resolvedPrimaryCtaLabel({ProPlanOption? selectedPlan}) {
    final plan = selectedPlan ?? defaultSelectedPlan;
    final custom = ctaLabel.trim();
    if (custom.isNotEmpty) {
      if (isSelectionEnabled || plans.length == 1) {
        return custom
            .replaceAll('{plan}', plan.name)
            .replaceAll('{price}', '${plan.currency}${plan.price}')
            .replaceAll('{validity}', plan.validityLabel);
      }
      return custom;
    }
    if (isSelectionEnabled) {
      if (selectionAction == 'contact') {
        return plans.length > 1 ? '联系开通 ${plan.name}' : '联系开通 Premium';
      }
      if (selectionAction == 'url' && resolvedActionUrlFor(plan).isNotEmpty) {
        return plans.length > 1 ? '前往开通 ${plan.name}' : '前往开通 Premium';
      }
    }
    return '输入兑换码开通 Premium';
  }

  ProPlanOption get defaultSelectedPlan {
    for (final p in plans) {
      if (p.recommended) return p;
    }
    return plans.first;
  }

  String effectiveRedeemBannerText({ProPlanOption? selectedPlan}) {
    final lines = <String>[];
    if (isSelectionEnabled && plans.length > 1 && selectedPlan != null) {
      lines.add(
        '当前选择：${selectedPlan.name} ${selectedPlan.currency}${selectedPlan.price} / ${selectedPlan.validityLabel}（除特殊说明外，会员天数可叠加）',
      );
    } else if (redeemNotice.trim().isNotEmpty) {
      lines.add(redeemNotice.trim());
    } else if (plans.length > 1) {
      final summary = plans
          .map((p) => '${p.name} ${p.currency}${p.price} / ${p.validityLabel}')
          .join(' · ');
      lines.add('非公益项目，需承担服务器与 API 运行成本：$summary（除特殊说明外，会员天数可叠加）');
    } else {
      final p = selectedPlan ?? defaultSelectedPlan;
      lines.add(
        '非公益项目，需承担服务器与 API 运行成本：${p.currency}${p.price} / ${p.validityLabel}（除特殊说明外，会员天数可叠加）',
      );
    }

    final emailContacts =
        contacts.where((c) => c.icon == 'email').toList(growable: false);
    final otherContacts =
        contacts.where((c) => c.icon != 'email').toList(growable: false);
    if (emailContacts.isNotEmpty) {
      lines.add(
        '联系获取兑换码：${emailContacts.map((c) => c.subtitle).join(' / ')}',
      );
    }
    if (otherContacts.isNotEmpty) {
      lines.add(
        '开发者微信：${otherContacts.map((c) => c.subtitle).join(' / ')}',
      );
    }
    return lines.join('\n');
  }

  String get glyphSampleText {
    final buf = StringBuffer()
      ..writeln(headline)
      ..writeln(expiredSubtitle)
      ..writeln(letterTitle)
      ..writeln(letterParagraphs.join('\n'))
      ..writeln(letterSignature)
      ..writeln(letterRole)
      ..writeln(redeemNotice)
      ..writeln(plansSubtitle)
      ..writeln(ctaLabel);
    for (final p in plans) {
      buf
        ..writeln(p.name)
        ..writeln(p.currency)
        ..writeln(p.price)
        ..writeln(p.originalPrice)
        ..writeln(p.validityLabel)
        ..writeln(p.badge)
        ..writeln(p.description);
    }
    for (final b in benefits) {
      buf
        ..writeln(b.title)
        ..writeln(b.subtitle);
    }
    for (final c in contacts) {
      buf
        ..writeln(c.title)
        ..writeln(c.subtitle)
        ..writeln(c.copyLabel);
    }
    return buf.toString();
  }
}
