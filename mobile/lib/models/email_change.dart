/// The person changing their own account's address
/// (`/api/auth/account/email`, backend decisions §952; the phone's half is
/// decisions §974).
library;

/// The request that is waiting: the address the link was mailed to and when
/// that link stops working.
class EmailChangePending {
  final String newEmail;
  final DateTime expiresAt;

  const EmailChangePending({required this.newEmail, required this.expiresAt});

  /// Null when the reply is not the shape this build knows: a waiting request
  /// shown with a blank address or a made-up time is worse than none.
  static EmailChangePending? tryParse(Object? json) {
    if (json is! Map) return null;
    final email = json['new_email'];
    final raw = json['expires_at'];
    if (email is! String || email.isEmpty || raw is! String) return null;
    final expires = DateTime.tryParse(raw);
    if (expires == null) return null;
    return EmailChangePending(newEmail: email, expiresAt: expires);
  }
}

/// `GET /api/auth/account/email`: whether this session may ask, why not, and
/// the request that is waiting.
class EmailChangeStatus {
  final bool canChange;

  /// Why not: `account_proof_required`, `email_change_managed` or
  /// `email_change_ownership_open`.
  final String? reason;
  final EmailChangePending? pending;

  const EmailChangeStatus({required this.canChange, this.reason, this.pending});

  factory EmailChangeStatus.fromJson(Map<String, dynamic> json) {
    final reason = json['reason'];
    return EmailChangeStatus(
      // Anything but an explicit yes offers no button (fail closed).
      canChange: json['can_change'] == true,
      reason: reason is String ? reason : null,
      pending: EmailChangePending.tryParse(json['pending']),
    );
  }
}

/// One proof of the ACCOUNT step-up (`api/auth.require_account_step_up`): the
/// account's password, plus its second factor when it has one.
enum AccountProof { password, secondFactor }

const kAccountStepUpRequired = 'account_step_up_required';

/// What to ask for before the server has said, read off `/api/auth/me`: the
/// password when the account has one that signs in here, and a code when it
/// has an authenticator app or no usable password. A passkey-only second
/// factor is not on `/me`; the server's `needs` adds it on the first try.
List<AccountProof> initialAccountProofs({
  required bool passwordUsable,
  required bool mfaEnabled,
}) => [
  if (passwordUsable) AccountProof.password,
  if (mfaEnabled || !passwordUsable) AccountProof.secondFactor,
];

/// The proofs a `403 account_step_up_required` lists in `needs`, or null for
/// any other refusal or one naming no proof this build knows.
List<AccountProof>? accountProofsFromRefusal(Object? detail) {
  if (detail is! Map || detail['code'] != kAccountStepUpRequired) return null;
  Object? needs = detail['needs'];
  final params = detail['params'];
  if (needs is! List && params is Map) needs = params['needs'];
  if (needs is! List) return null;
  final out = <AccountProof>[
    if (needs.contains('password')) AccountProof.password,
    if (needs.contains('second_factor')) AccountProof.secondFactor,
  ];
  return out.isEmpty ? null : out;
}
