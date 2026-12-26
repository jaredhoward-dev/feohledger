import 'package:flutter/foundation.dart';

import 'package:feohledger_mobile/api/api_client.dart';
import 'package:feohledger_mobile/api/endpoints.dart';
import 'package:feohledger_mobile/models/email_change.dart';
import 'package:feohledger_mobile/utils/sequenced_fetch.dart';

/// A refused ask or cancel: the server's decoded `detail`, for the screen to
/// state in the reader's language (`l10n/email_change_messages.dart`), and
/// [message] for anything that carries no code this build knows.
class EmailChangeRefusal {
  final Object? detail;
  final String message;

  const EmailChangeRefusal({required this.detail, required this.message});

  String? get code {
    final d = detail;
    final c = d is Map ? d['code'] : null;
    return c is String ? c : null;
  }
}

/// The codes that say this account or session may not change its address at
/// all; `GET` reports the same ones as its `reason`.
const kEmailChangeLockCodes = {
  'account_proof_required',
  'email_change_managed',
  'email_change_ownership_open',
};

/// The signed-in person's own address change (`/api/auth/account/email`,
/// backend decisions §952; decisions §974): whether this session may ask, the
/// request that is waiting, asking and cancelling. Never cached offline: it
/// is the account's sign-in identity, and a stale answer would offer a
/// button the server refuses.
class AccountEmailStore extends ChangeNotifier with SequencedFetch {
  static final AccountEmailStore instance = AccountEmailStore._();
  AccountEmailStore._();

  EmailChangeStatus? _status;
  bool _loading = false;
  bool _cancelling = false;
  String? _loadError;

  EmailChangeStatus? get status => _status;
  bool get loading => _loading;
  bool get cancelling => _cancelling;

  /// The READ failed. A refused ask or cancel is returned to its caller and
  /// never lands here.
  String? get loadError => _loadError;

  /// Asks and cancels of one session. Only [reset] moves it on, so an answer
  /// that arrives after the session ended lands on nothing.
  final RequestSequence _actionSeq = RequestSequence();

  /// Drop all in-memory state (`SessionManager.endSession`).
  void reset() {
    _status = null;
    _loading = false;
    _cancelling = false;
    _loadError = null;
    debugResetSequence();
    _actionSeq.reset();
  }

  Future<void> fetch() async {
    final token = nextRequestToken();
    _loading = true;
    _loadError = null;
    notifyListeners();
    try {
      final status = await AccountEmailApi.status();
      if (!isCurrentRequest(token)) return;
      _status = status;
      _loading = false;
      notifyListeners();
    } catch (e) {
      if (!isCurrentRequest(token)) return;
      _loading = false;
      _loadError = describeApiError(e);
      notifyListeners();
    }
  }

  /// Ask for the change to [newEmail] with the account step-up proofs given.
  /// Null when the link was sent; otherwise the refusal. A refusal that locks
  /// the account ([kEmailChangeLockCodes]) also becomes the [status], so the
  /// profile stops offering what the server just refused.
  Future<EmailChangeRefusal?> ask(
    String newEmail, {
    String? password,
    String? code,
  }) async {
    final token = _actionSeq.current;
    try {
      final pending = await AccountEmailApi.request(
        newEmail,
        password: password,
        code: code,
      );
      if (!_actionSeq.isCurrent(token)) return null;
      if (pending == null) {
        // Sent, but the reply is not one this build reads: ask the server.
        await fetch();
        return null;
      }
      // Supersede a status read still in flight: it predates this request.
      nextRequestToken();
      _loading = false;
      _loadError = null;
      _status = EmailChangeStatus(canChange: true, pending: pending);
      notifyListeners();
      return null;
    } catch (e) {
      final refusal = _refusal(e);
      if (!_actionSeq.isCurrent(token)) return refusal;
      final code = refusal.code;
      if (code != null && kEmailChangeLockCodes.contains(code)) {
        nextRequestToken();
        _loading = false;
        _status = EmailChangeStatus(
          canChange: false,
          reason: code,
          pending: _status?.pending,
        );
        notifyListeners();
      }
      return refusal;
    }
  }

  /// Cancel the waiting request. Null when it is gone; otherwise the refusal.
  Future<EmailChangeRefusal?> cancel() async {
    if (_cancelling) return null;
    final token = _actionSeq.current;
    _cancelling = true;
    notifyListeners();
    try {
      await AccountEmailApi.cancel();
      if (!_actionSeq.isCurrent(token)) return null;
      final was = _status;
      nextRequestToken();
      _loading = false;
      _cancelling = false;
      if (was != null) {
        _status = EmailChangeStatus(
          canChange: was.canChange,
          reason: was.reason,
        );
      }
      notifyListeners();
      return null;
    } catch (e) {
      final refusal = _refusal(e);
      if (!_actionSeq.isCurrent(token)) return refusal;
      _cancelling = false;
      // A lock met on cancelling is the section's status too, as on asking.
      final code = refusal.code;
      if (code != null && kEmailChangeLockCodes.contains(code)) {
        nextRequestToken();
        _loading = false;
        _status = EmailChangeStatus(
          canChange: false,
          reason: code,
          pending: _status?.pending,
        );
      }
      notifyListeners();
      return refusal;
    }
  }

  EmailChangeRefusal _refusal(Object e) => EmailChangeRefusal(
    detail: e is ApiException ? e.detail : null,
    message: describeApiError(e),
  );
}
