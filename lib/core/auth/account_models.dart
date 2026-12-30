class AccountQuota {
  final List<String> freeRealPapers;
  final int aiGenUsed;
  final int? aiGenLimit;
  final int? aiGenRemaining;
  final int dailyExamUsed;
  final int? dailyExamLimit;
  final int? dailyExamRemaining;
  final String dailyExamDay;
  final Set<String> allowedAiPaperIds;

  const AccountQuota({
    this.freeRealPapers = const ['2026-A', '2026-B'],
    this.aiGenUsed = 0,
    this.aiGenLimit = 1,
    this.aiGenRemaining = 1,
    this.dailyExamUsed = 0,
    this.dailyExamLimit = 2,
    this.dailyExamRemaining = 2,
    this.dailyExamDay = '',
    this.allowedAiPaperIds = const {},
  });

  factory AccountQuota.defaultFree() => const AccountQuota();

  factory AccountQuota.fromJson(Map<String, dynamic>? json) {
    if (json == null) return AccountQuota.defaultFree();
    final rawFree = json['free_real_papers'];
    final freePapers = rawFree is List
        ? rawFree.map((e) => e.toString()).where((e) => e.isNotEmpty).toList()
        : const ['2026-A', '2026-B'];
    final rawAiIds = json['allowed_ai_paper_ids'];
    final aiIds = rawAiIds is List
        ? rawAiIds.map((e) => e.toString()).where((e) => e.isNotEmpty).toSet()
        : <String>{};
    return AccountQuota(
      freeRealPapers: freePapers.isEmpty ? const ['2026-A', '2026-B'] : freePapers,
      aiGenUsed: (json['ai_gen_used'] as num?)?.toInt() ?? 0,
      aiGenLimit: (json['ai_gen_limit'] as num?)?.toInt(),
      aiGenRemaining: (json['ai_gen_remaining'] as num?)?.toInt(),
      dailyExamUsed: (json['daily_exam_used'] as num?)?.toInt() ?? 0,
      dailyExamLimit: (json['daily_exam_limit'] as num?)?.toInt(),
      dailyExamRemaining: (json['daily_exam_remaining'] as num?)?.toInt(),
      dailyExamDay: (json['daily_exam_day'] ?? '').toString(),
      allowedAiPaperIds: aiIds,
    );
  }

  Map<String, dynamic> toJson() => {
        'free_real_papers': freeRealPapers,
        'ai_gen_used': aiGenUsed,
        'ai_gen_limit': aiGenLimit,
        'ai_gen_remaining': aiGenRemaining,
        'daily_exam_used': dailyExamUsed,
        'daily_exam_limit': dailyExamLimit,
        'daily_exam_remaining': dailyExamRemaining,
        'daily_exam_day': dailyExamDay,
        'allowed_ai_paper_ids': allowedAiPaperIds.toList(),
      };
}

class UserAccount {
  final String userId;
  final String username;
  final String? email;
  final int? emailBoundAt;
  final bool emailBoundAtSignup;
  final int? emailRebindAvailableAt;
  final int emailChangeCount;
  final int emailFreeChangesRemaining;
  final String? lastUnboundEmail;
  final int? passwordChangedAt;
  final int? passwordChangeAvailableAt;
  final int passwordChangeStreak;
  final String? avatarUrl;
  final String avatarInitial;
  final bool isPro;
  final bool proPermanent;
  final int? proExpiresAt;
  final String proStatus;
  final bool builtinSparkEnabled;
  final bool builtinSparkRestricted;
  final AccountQuota quota;
  final int createdAt;

  const UserAccount({
    required this.userId,
    required this.username,
    this.email,
    this.emailBoundAt,
    this.emailBoundAtSignup = false,
    this.emailRebindAvailableAt,
    this.emailChangeCount = 0,
    this.emailFreeChangesRemaining = 0,
    this.lastUnboundEmail,
    this.passwordChangedAt,
    this.passwordChangeAvailableAt,
    this.passwordChangeStreak = 0,
    this.avatarUrl,
    required this.avatarInitial,
    this.isPro = false,
    this.proPermanent = false,
    this.proExpiresAt,
    this.proStatus = 'free',
    this.builtinSparkEnabled = true,
    this.builtinSparkRestricted = false,
    this.quota = const AccountQuota(),
    required this.createdAt,
  });

  bool get hasEmail => email != null && email!.trim().isNotEmpty;

  bool get isProActive => proPermanent || isPro;

  bool get canGenerateAiPaper {
    if (isProActive) return true;
    if (quota.aiGenRemaining != null) return quota.aiGenRemaining! > 0;
    final limit = quota.aiGenLimit ?? 1;
    return quota.aiGenUsed < limit;
  }

  bool get hasDailyExamRemaining =>
      isProActive ||
      (quota.dailyExamRemaining == null || quota.dailyExamRemaining! > 0);

  bool canAccessPaperId(String paperId) =>
      isProActive ||
      paperId.startsWith('online-') ||
      paperId.startsWith('bank-') ||
      quota.freeRealPapers.contains(paperId) ||
      quota.allowedAiPaperIds.contains(paperId);

  bool get canRebindEmail {
    final avail = emailRebindAvailableAt;
    if (avail == null) return true;
    return DateTime.now().millisecondsSinceEpoch ~/ 1000 >= avail;
  }

  bool get isEmailInCooldown => !canRebindEmail;

  bool get canChangePassword => true;

  factory UserAccount.fromJson(Map<String, dynamic> json) {
    final username = (json['username'] ?? '').toString();
    final rawInitial = (json['avatar_initial'] ?? '').toString().trim();
    final fallbackInit = username.trim().isNotEmpty
        ? username.trim()[0].toUpperCase()
        : 'O';
    final rawQuota = json['quota'];
    final quotaMap = rawQuota is Map<String, dynamic>
        ? rawQuota
        : (rawQuota is Map ? Map<String, dynamic>.from(rawQuota) : null);
    final proPerm = json['pro_permanent'] == true;
    final proFlag = json['is_pro'] == true || proPerm;
    final rawStatus = (json['pro_status'] ?? '').toString().trim();
    final resolvedStatus = rawStatus.isNotEmpty
        ? rawStatus
        : (proPerm ? 'permanent' : (proFlag ? 'active' : 'free'));
    final boundAtSignup = json['email_bound_at_signup'] == true;
    return UserAccount(
      userId: (json['user_id'] ?? '').toString(),
      username: username,
      email: json['email']?.toString(),
      emailBoundAt: (json['email_bound_at'] as num?)?.toInt(),
      emailBoundAtSignup: boundAtSignup,
      emailRebindAvailableAt:
          (json['email_rebind_available_at'] as num?)?.toInt(),
      emailChangeCount: (json['email_change_count'] as num?)?.toInt() ?? 0,
      emailFreeChangesRemaining:
          (json['email_free_changes_remaining'] as num?)?.toInt() ??
              (boundAtSignup ? 1 : 0),
      lastUnboundEmail: json['last_unbound_email']?.toString(),
      passwordChangedAt: (json['password_changed_at'] as num?)?.toInt(),
      passwordChangeAvailableAt:
          (json['password_change_available_at'] as num?)?.toInt(),
      passwordChangeStreak:
          (json['password_change_streak'] as num?)?.toInt() ?? 0,
      avatarUrl: json['avatar_url']?.toString(),
      avatarInitial: rawInitial.isNotEmpty ? rawInitial : fallbackInit,
      isPro: proFlag,
      proPermanent: proPerm,
      proExpiresAt: (json['pro_expires_at'] as num?)?.toInt(),
      proStatus: resolvedStatus,
      builtinSparkEnabled: json['builtin_spark_enabled'] != false,
      builtinSparkRestricted: json['builtin_spark_restricted'] == true,
      quota: AccountQuota.fromJson(quotaMap),
      createdAt: (json['created_at'] as num?)?.toInt() ?? 0,
    );
  }

  Map<String, dynamic> toJson() => {
        'user_id': userId,
        'username': username,
        'email': email,
        'email_bound_at': emailBoundAt,
        'email_bound_at_signup': emailBoundAtSignup,
        'email_rebind_available_at': emailRebindAvailableAt,
        'email_change_count': emailChangeCount,
        'email_free_changes_remaining': emailFreeChangesRemaining,
        'last_unbound_email': lastUnboundEmail,
        'password_changed_at': passwordChangedAt,
        'password_change_available_at': passwordChangeAvailableAt,
        'password_change_streak': passwordChangeStreak,
        'avatar_url': avatarUrl,
        'avatar_initial': avatarInitial,
        'is_pro': isPro,
        'pro_permanent': proPermanent,
        'pro_expires_at': proExpiresAt,
        'pro_status': proStatus,
        'builtin_spark_enabled': builtinSparkEnabled,
        'builtin_spark_restricted': builtinSparkRestricted,
        'quota': quota.toJson(),
        'created_at': createdAt,
      };
}

class FeedbackTicketSummary {
  final String ticket;
  final String category;
  final String categoryLabel;
  final String title;
  final String status;
  final String createdAt;
  final String updatedAt;
  final int messageCount;

  const FeedbackTicketSummary({
    required this.ticket,
    required this.category,
    required this.categoryLabel,
    required this.title,
    required this.status,
    required this.createdAt,
    required this.updatedAt,
    required this.messageCount,
  });

  factory FeedbackTicketSummary.fromJson(Map<String, dynamic> json) {
    return FeedbackTicketSummary(
      ticket: (json['ticket'] ?? '').toString(),
      category: (json['category'] ?? 'other').toString(),
      categoryLabel: (json['category_label'] ?? '其他').toString(),
      title: (json['title'] ?? '').toString(),
      status: (json['status'] ?? 'received').toString(),
      createdAt: (json['created_at'] ?? '').toString(),
      updatedAt: (json['updated_at'] ?? '').toString(),
      messageCount: (json['message_count'] as num?)?.toInt() ?? 1,
    );
  }
}

class FeedbackMessage {
  final String role; // 'user' | 'maintainer'
  final String text;
  final String at;
  final bool pending;

  const FeedbackMessage({
    required this.role,
    required this.text,
    required this.at,
    this.pending = false,
  });

  bool get isMaintainer => role == 'maintainer';

  factory FeedbackMessage.fromJson(Map<String, dynamic> json) {
    return FeedbackMessage(
      role: (json['role'] ?? 'user').toString(),
      text: (json['text'] ?? '').toString(),
      at: (json['at'] ?? '').toString(),
      pending: json['pending'] == true,
    );
  }
}

class FeedbackThread {
  final String ticket;
  final String category;
  final String categoryLabel;
  final String title;
  final String createdAt;
  final String status;
  final List<FeedbackMessage> messages;

  const FeedbackThread({
    required this.ticket,
    required this.category,
    required this.categoryLabel,
    required this.title,
    required this.createdAt,
    required this.status,
    required this.messages,
  });

  factory FeedbackThread.fromJson(Map<String, dynamic> json) {
    final rawMsgs = json['messages'];
    final msgs = <FeedbackMessage>[];
    if (rawMsgs is List) {
      for (final m in rawMsgs) {
        if (m is Map<String, dynamic>) {
          msgs.add(FeedbackMessage.fromJson(m));
        } else if (m is Map) {
          msgs.add(FeedbackMessage.fromJson(Map<String, dynamic>.from(m)));
        }
      }
    }
    return FeedbackThread(
      ticket: (json['ticket'] ?? '').toString(),
      category: (json['category'] ?? 'other').toString(),
      categoryLabel: (json['category_label'] ?? '其他').toString(),
      title: (json['title'] ?? '').toString(),
      createdAt: (json['created_at'] ?? '').toString(),
      status: (json['status'] ?? 'received').toString(),
      messages: msgs,
    );
  }
}

class InviteCodeItem {
  final String code;
  final int createdAt;
  final bool used;
  final String? usedBy;
  final String? usedByUsername;
  final int? usedAt;

  const InviteCodeItem({
    required this.code,
    this.createdAt = 0,
    this.used = false,
    this.usedBy,
    this.usedByUsername,
    this.usedAt,
  });

  factory InviteCodeItem.fromJson(Map<String, dynamic> json) => InviteCodeItem(
        code: (json['code'] ?? '').toString(),
        createdAt: (json['created_at'] as num?)?.toInt() ?? 0,
        used: json['used'] == true,
        usedBy: json['used_by']?.toString(),
        usedByUsername: json['used_by_username']?.toString(),
        usedAt: (json['used_at'] as num?)?.toInt(),
      );
}

class InviteSummary {
  final bool emailBound;
  final String inviteCode;
  final List<InviteCodeItem> codes;
  final int invitedCount;
  final int maxUses;
  final int remainingUses;
  final bool canApplyInvite;
  final String inviteCodeUsed;

  const InviteSummary({
    this.emailBound = false,
    this.inviteCode = '',
    this.codes = const [],
    this.invitedCount = 0,
    this.maxUses = 5,
    this.remainingUses = 5,
    this.canApplyInvite = false,
    this.inviteCodeUsed = '',
  });

  String get primaryCode {
    if (inviteCode.trim().isNotEmpty) return inviteCode.trim();
    if (codes.isNotEmpty) return codes.first.code.trim();
    return '';
  }

  factory InviteSummary.fromJson(Map<String, dynamic> json) {
    final raw = json['codes'];
    final items = raw is List
        ? raw
            .whereType<Map>()
            .map((m) => InviteCodeItem.fromJson(Map<String, dynamic>.from(m)))
            .toList()
        : const <InviteCodeItem>[];
    final singleCode = (json['invite_code'] ?? '').toString().trim();
    final invited = (json['invited_count'] as num?)?.toInt() ??
        items.where((e) => e.used).length;
    final maxU = (json['max_uses'] as num?)?.toInt() ?? 5;
    final remU = (json['remaining_uses'] as num?)?.toInt() ??
        (maxU - invited).clamp(0, maxU);
    final usedStr = (json['invite_code_used'] ?? '').toString().trim();
    final emailB = json['email_bound'] == true;
    return InviteSummary(
      emailBound: emailB,
      inviteCode: singleCode.isNotEmpty
          ? singleCode
          : (items.isNotEmpty ? items.first.code : ''),
      codes: items,
      invitedCount: invited,
      maxUses: maxU,
      remainingUses: remU,
      canApplyInvite: json['can_apply_invite'] == true ||
          (json.containsKey('can_apply_invite') ? false : (emailB && usedStr.isEmpty)),
      inviteCodeUsed: usedStr,
    );
  }
}
