import 'package:flutter/foundation.dart';

import 'package:feohledger_mobile/api/api_client.dart';
import 'package:feohledger_mobile/api/endpoints.dart';
import 'package:feohledger_mobile/models/workspace.dart';
import 'package:feohledger_mobile/utils/sequenced_fetch.dart';

/// The workspaces the signed-in account belongs to
/// (`GET /api/auth/memberships`), for the switcher behind the workspace
/// title.
///
/// Read once per session by the home shell ([ensureLoaded]), which is what
/// tells the workspace bar whether its title is a button at all, and again
/// each time the switcher opens ([refresh]). Never read per screen.
///
/// Not offline-cached: the list names every workspace a person works in, and
/// it is only useful with a connection, since choosing one is a sign-in.
class WorkspaceStore extends ChangeNotifier with SequencedFetch {
  static final WorkspaceStore instance = WorkspaceStore._();
  WorkspaceStore._();

  List<Workspace> _workspaces = [];
  bool _loading = false;
  bool _loaded = false;
  String? _loadError;
  Future<void>? _inflight;

  /// The current workspace first, as the server orders them.
  List<Workspace> get workspaces => _workspaces;
  bool get loading => _loading;

  /// A read has landed this session.
  bool get loaded => _loaded;
  String? get loadError => _loadError;

  /// There is another workspace to go to. False until a read lands, so the
  /// workspace title offers nothing it cannot deliver.
  bool get canSwitch => _loaded && _workspaces.length > 1;

  /// The session-start read. A no-op once the session has the list;
  /// concurrent callers share one request. A failure leaves the store
  /// unloaded, so the next caller tries again.
  Future<void> ensureLoaded() {
    if (_loaded) return Future.value();
    return _inflight ?? refresh();
  }

  /// Read the list again, keeping the rows already shown until it lands.
  Future<void> refresh() => _inflight = _read();

  Future<void> _read() async {
    final token = nextRequestToken();
    _loading = true;
    _loadError = null;
    notifyListeners();
    List<Workspace>? workspaces;
    Object? failure;
    try {
      workspaces = await AuthApi.memberships();
    } catch (e) {
      failure = e;
    }
    // A newer read took over (it now owns [_inflight]), or the session ended
    // (nothing does). Whoever awaited this read resumes when the newer one
    // has landed, not before.
    if (!isCurrentRequest(token)) return _inflight ?? Future<void>.value();
    if (workspaces != null) {
      _workspaces = workspaces;
      _loaded = true;
    } else {
      _loadError = describeApiError(failure!);
    }
    _inflight = null;
    _loading = false;
    notifyListeners();
  }

  /// Drop all in-memory state. Called through `SessionManager.endSession` on
  /// sign-out, a forced logout and a workspace switch: the list belongs to
  /// the account that just left, and a read still in flight lands on nothing.
  void reset() {
    _workspaces = [];
    _loading = false;
    _loaded = false;
    _loadError = null;
    _inflight = null;
    debugResetSequence();
    notifyListeners();
  }
}
