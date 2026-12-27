/// `invoice.approve` — the permission `POST /api/invoices/{id}/approve` and
/// `/reject` are gated on (`PERM_INVOICE_APPROVE` in
/// `backend/app/api/permissions.py`).
const kPermInvoiceApprove = 'invoice.approve';

/// `payment.record_external` — the permission `POST /api/payments/record-outside`
/// and `POST /api/payments/runs/{id}/record-outside` are gated on
/// (`PERM_PAYMENT_RECORD_EXTERNAL`). Separate from `payment.execute` because
/// recording moves no money (backend decisions §251).
const kPermPaymentRecordExternal = 'payment.record_external';

class User {
  final String id;
  final String email;
  final String fullName;
  final String organizationId;
  final List<String> roles;

  /// The caller's effective granular permissions, as `GET /api/auth/me`
  /// computes them — the union over every role they hold, system roles via
  /// `ROLE_DEFAULT_PERMISSIONS` and custom roles via their stored list
  /// (`backend/app/api/permissions.py`). Gate a control on [can] wherever its
  /// endpoint is `require_permission(...)`: a role list cannot express a custom
  /// role, and re-deriving the system map here would drift from the server's.
  /// Absent from the payload ⇒ empty ⇒ every such control hidden (fail closed).
  final List<String> permissions;

  /// `GET /api/auth/me`'s `legal_acceptance_required`: the user has not
  /// accepted the Terms / Privacy versions in force (decisions §495). True
  /// routes the app to the blocking accept screen before the shell (§498).
  /// Absent from the payload (an older backend) ⇒ false: nothing to accept.
  final bool legalAcceptanceRequired;

  /// `/me`'s `has_password`, `password_sign_in_closed` and `mfa_enabled`: the
  /// first guess at what the account step-up will ask for (decisions §974).
  /// Absent ⇒ a password and no authenticator, which the server corrects.
  final bool passwordUsable;
  final bool mfaEnabled;

  User({
    required this.id,
    required this.email,
    required this.fullName,
    required this.organizationId,
    required this.roles,
    this.permissions = const [],
    this.legalAcceptanceRequired = false,
    this.passwordUsable = true,
    this.mfaEnabled = false,
  });

  factory User.fromJson(Map<String, dynamic> json) {
    return User(
      id: json['id'] as String,
      email: json['email'] as String,
      fullName: json['full_name'] as String,
      organizationId: json['organization_id'] as String,
      roles: (json['roles'] as List<dynamic>).cast<String>(),
      permissions:
          (json['permissions'] as List<dynamic>?)?.cast<String>() ?? const [],
      legalAcceptanceRequired: json['legal_acceptance_required'] == true,
      passwordUsable:
          json['has_password'] != false &&
          json['password_sign_in_closed'] != true,
      mfaEnabled: json['mfa_enabled'] == true,
    );
  }

  bool hasRole(String role) => roles.contains(role);
  bool can(String permission) => permissions.contains(permission);
  bool get isAdmin => hasRole('admin');
  bool get isManager => hasRole('ap_manager');
  bool get isCfo => hasRole('cfo');
  bool get isClerkOnly =>
      roles.length == 1 && roles.first == 'ap_clerk';
}
