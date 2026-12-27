class UserAccount {
  final String userId;
  final String username;
  final String? email;
  final int? emailBoundAt;
  final int? emailRebindAvailableAt;
  final int? passwordChangedAt;
  final int? passwordChangeAvailableAt;
  final String? avatarUrl;
  final String avatarInitial;
  final int createdAt;

  const UserAccount({
    required this.userId,
    required this.username,
    this.email,
    this.emailBoundAt,
    this.emailRebindAvailableAt,
    this.passwordChangedAt,
    this.passwordChangeAvailableAt,
    this.avatarUrl,
    required this.avatarInitial,
    required this.createdAt,
  });

  bool get hasEmail => email != null && email!.trim().isNotEmpty;

  bool get canRebindEmail {
    final avail = emailRebindAvailableAt;
    if (avail == null) return true;
    return DateTime.now().millisecondsSinceEpoch ~/ 1000 >= avail;
  }

  bool get canChangePassword {
    final avail = passwordChangeAvailableAt;
    if (avail == null) return true;
    return DateTime.now().millisecondsSinceEpoch ~/ 1000 >= avail;
  }

  factory UserAccount.fromJson(Map<String, dynamic> json) {
    final username = (json['username'] ?? '').toString();
    final rawInitial = (json['avatar_initial'] ?? '').toString().trim();
    final fallbackInit = username.trim().isNotEmpty
        ? username.trim()[0].toUpperCase()
        : 'O';
    return UserAccount(
      userId: (json['user_id'] ?? '').toString(),
      username: username,
      email: json['email']?.toString(),
      emailBoundAt: (json['email_bound_at'] as num?)?.toInt(),
      emailRebindAvailableAt:
          (json['email_rebind_available_at'] as num?)?.toInt(),
      passwordChangedAt: (json['password_changed_at'] as num?)?.toInt(),
      passwordChangeAvailableAt:
          (json['password_change_available_at'] as num?)?.toInt(),
      avatarUrl: json['avatar_url']?.toString(),
      avatarInitial: rawInitial.isNotEmpty ? rawInitial : fallbackInit,
      createdAt: (json['created_at'] as num?)?.toInt() ?? 0,
    );
  }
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
