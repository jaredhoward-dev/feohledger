import 'package:flutter/foundation.dart';

import 'package:feohledger_mobile/api/api_client.dart';
import 'package:feohledger_mobile/api/endpoints.dart';
import 'package:feohledger_mobile/models/organization.dart';
import 'package:feohledger_mobile/utils/sequenced_fetch.dart';

/// Organization-settings state — loads the safe editable subset (company
/// profile + invoice defaults) and saves edits over `PATCH /api/organization`.
/// The read is open to any authed user, but the mobile edit surface is gated to
/// admins (the backend PATCH is admin-only). Not offline-cached — a privileged
/// configuration read where stale data would mislead an editor.
class OrgSettingsStore extends ChangeNotifier with SequencedFetch {
  static final OrgSettingsStore instance = OrgSettingsStore._();
  OrgSettingsStore._();

  OrgSettings? _settings;
  bool _loading = false;
  bool _saving = false;
  String? _error;

  OrgSettings? get settings => _settings;
  bool get loading => _loading;
  bool get saving => _saving;
  String? get error => _error;

  /// Drop all in-memory state. Called on logout / forced logout through
  /// `SessionManager.endSession` — these are process-lifetime singletons, so
  /// without this a signed-out user's data would still be in memory for the
  /// next account on the device. Tests use it to decouple from run order.
  void reset() {
    _settings = null;
    _loading = false;
    _saving = false;
    _error = null;
    // A read or save still in flight belongs to the session that just ended.
    debugResetSequence();
    _saveSeq.reset();
  }

  /// The session a save belongs to. A refresh neither cancels a save nor is
  /// cancelled by one, and one save does not cancel another (each is a write
  /// the server has taken); only [reset] moves this on, so a save answered
  /// after the session ended lands on nothing.
  final RequestSequence _saveSeq = RequestSequence();

  Future<void> fetch() async {
    final token = nextRequestToken();
    _loading = true;
    _error = null;
    notifyListeners();
    try {
      final settings = await OrganizationApi.get();
      if (!isCurrentRequest(token)) return;
      _settings = settings;
      _loading = false;
      notifyListeners();
    } catch (e) {
      if (!isCurrentRequest(token)) return;
      _loading = false;
      _error = describeApiError(e);
      notifyListeners();
    }
  }

  /// Persist [update]. On success refreshes [settings] from the server response
  /// and returns true; on failure records the error and returns false. A save
  /// whose session ended meanwhile returns false with no [error]: there is
  /// nothing to tell anyone.
  Future<bool> save(OrgSettingsUpdate update) async {
    final token = _saveSeq.current;
    _saving = true;
    _error = null;
    notifyListeners();
    try {
      final settings = await OrganizationApi.update(update);
      if (!_saveSeq.isCurrent(token)) return false;
      _settings = settings;
      _saving = false;
      notifyListeners();
      return true;
    } catch (e) {
      if (!_saveSeq.isCurrent(token)) return false;
      _saving = false;
      _error = describeApiError(e);
      notifyListeners();
      return false;
    }
  }
}
