import 'package:flutter/foundation.dart';

import 'package:feohledger_mobile/api/api_client.dart';
import 'package:feohledger_mobile/api/endpoints.dart';
import 'package:feohledger_mobile/l10n/ambient_localizations.dart';
import 'package:feohledger_mobile/models/admin_user.dart';
import 'package:feohledger_mobile/utils/sensitive_step_up.dart';
import 'package:feohledger_mobile/utils/sequenced_fetch.dart';

/// Admin user-management state — the org's users + the available roles, plus
/// role-assignment and activate/deactivate mutators. Admin-only (mirrors the
/// backend `require_roles(ROLE_ADMIN)` on `/api/admin/*`). Not offline-cached:
/// a privileged control-plane read where stale data would be misleading
/// (mirrors `CashFlowStore`).
class AdminUserStore extends ChangeNotifier with SequencedFetch {
  static final AdminUserStore instance = AdminUserStore._();
  AdminUserStore._();

  List<AdminUser> _users = [];
  List<AdminRole> _roles = [];
  bool _loading = false;
  String? _error;
  Object? _errorDetail;
  bool _stepUpCancelled = false;
  String? _searchQuery;

  List<AdminUser> get users => _users;
  List<AdminRole> get roles => _roles;
  bool get loading => _loading;
  String? get error => _error;

  /// The last refused mutation's decoded `detail`, for the screen to state a
  /// coded refusal (`user_roles_required`, `sensitive_step_up_*`) in the
  /// reader's language through `localizeCodedRefusal`, with [error] as the
  /// fallback. `null` when the last failure carried no structured detail.
  Object? get errorDetail => _errorDetail;

  /// The last mutation stopped because the reader cancelled the second-factor
  /// prompt — nothing was sent with a proof and nothing was saved.
  bool get stepUpCancelled => _stepUpCancelled;
  String? get searchQuery => _searchQuery;

  /// The four system role names (admin/ap_manager/ap_clerk/cfo). The role
  /// editor offers only these — custom roles confer no access today, so
  /// assigning them on mobile would mislead (see backend admin.py note).
  List<String> get systemRoleNames =>
      _roles.where((r) => r.isSystem).map((r) => r.name).toList();

  /// Drop all in-memory state. Called on logout / forced logout through
  /// `SessionManager.endSession` — these are process-lifetime singletons, so
  /// without this a signed-out user's data would still be in memory for the
  /// next account on the device. Tests use it to decouple from run order.
  void reset() {
    _users = [];
    _roles = [];
    _loading = false;
    _error = null;
    _errorDetail = null;
    _stepUpCancelled = false;
    _searchQuery = null;
    debugResetSequence();
  }

  void setSearch(String? query) {
    _searchQuery = (query == null || query.isEmpty) ? null : query;
    fetch();
  }

  Future<void> fetch() async {
    // See SequencedFetch — discards a response superseded by a newer fetch()
    // (e.g. a stale search result resolving after a later keystroke's).
    final token = nextRequestToken();
    _loading = true;
    _error = null;
    notifyListeners();

    try {
      // Roles rarely change; fetch them alongside the users so the role editor
      // always has the current list. Both are small admin reads.
      final results = await Future.wait([
        AdminApi.listUsers(search: _searchQuery),
        AdminApi.listRoles(),
      ]);
      if (!isCurrentRequest(token)) return;
      _users = results[0] as List<AdminUser>;
      _roles = results[1] as List<AdminRole>;
      _loading = false;
      notifyListeners();
    } catch (e) {
      if (!isCurrentRequest(token)) return;
      _users = [];
      _loading = false;
      _error = describeApiError(e);
      notifyListeners();
    }
  }

  /// Replace [user]'s role set, then refetch. Returns true on success; records
  /// the error and returns false otherwise. Adding a role the server gates on
  /// a second factor asks [askStepUp] for a code (decisions §678); without
  /// one, that refusal is recorded like any other.
  Future<bool> setRoles(
    String userId,
    List<String> roleNames, {
    StepUpAsk? askStepUp,
  }) =>
      _act(
        () => _withStepUp(
          (code) => AdminApi.setRoles(userId, roleNames, stepUpCode: code),
          askStepUp,
        ),
      );

  /// Activate / deactivate [user], then refetch.
  Future<bool> setActive(String userId, bool active) =>
      _act(() => AdminApi.setActive(userId, active));

  /// Create a user, then refetch the list. Returns the [CreateUserResult]
  /// (the user, and when their emailed set-password link expires) on success, or null on
  /// failure — in which case [error] holds the reason (e.g. a 409 for an
  /// email already in use).
  ///
  /// Granting `admin`, `ap_manager` or `cfo` asks [askStepUp] for an
  /// authenticator code (decisions §678).
  Future<CreateUserResult?> createUser({
    required String email,
    required String fullName,
    required List<String> roleNames,
    StepUpAsk? askStepUp,
  }) async {
    _clearActionError();
    try {
      final result = await _withStepUp(
        (code) => AdminApi.createUser(
          email: email,
          fullName: fullName,
          roleNames: roleNames,
          stepUpCode: code,
        ),
        askStepUp,
      );
      await fetch();
      return result;
    } catch (e) {
      _recordActionError(e);
      return null;
    }
  }

  /// Delete [userId], then refetch. Returns true on success; records the
  /// backend's error (self-delete / still-referenced 409) and returns false
  /// otherwise.
  Future<bool> deleteUser(String userId) async {
    _clearActionError();
    try {
      await AdminApi.deleteUser(userId);
      await fetch();
      return true;
    } catch (e) {
      _recordActionError(e);
      return false;
    }
  }

  Future<bool> _act(Future<AdminUser> Function() action) async {
    _clearActionError();
    try {
      await action();
      await fetch();
      return true;
    } catch (e) {
      _recordActionError(e);
      return false;
    }
  }

  /// [action] through the second-factor retry loop when the screen can ask
  /// for a code, else once as is.
  Future<T> _withStepUp<T>(
    Future<T> Function(String? code) action,
    StepUpAsk? askStepUp,
  ) =>
      askStepUp == null ? action(null) : runWithStepUp(action, askStepUp);

  void _clearActionError() {
    _errorDetail = null;
    _stepUpCancelled = false;
  }

  void _recordActionError(Object e) {
    if (e is StepUpCancelled) {
      _stepUpCancelled = true;
      _errorDetail = null;
      _error = ambientLocalizations().stepUpCancelled;
    } else {
      _errorDetail = e is ApiException ? e.detail : null;
      _error = describeApiError(e);
    }
    notifyListeners();
  }
}
