import 'dart:async';
import 'dart:convert';
import 'dart:io' show IOException;
import 'dart:ui' show AppLifecycleState;

import 'package:flutter/foundation.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:http/http.dart' as http;

import 'package:feohledger_mobile/config.dart';
import 'package:feohledger_mobile/l10n/ambient_localizations.dart';
import 'package:feohledger_mobile/models/push_device.dart';
import 'package:feohledger_mobile/services/session.dart';
import 'package:feohledger_mobile/utils/session_clock.dart';

class ApiException implements Exception {
  final int statusCode;
  final String message;

  /// The response's raw decoded `detail`, when a caller needs its structure —
  /// a structured refusal carries a stable `code` the client localizes from
  /// (`lib/l10n/gl_chart_refusal_messages.dart`), with [message] as the
  /// English fallback.
  final Object? detail;

  ApiException(this.statusCode, this.message, {this.detail});

  @override
  String toString() => 'ApiException($statusCode): $message';
}

/// User-facing text for anything thrown out of [ApiClient] — the one way a
/// store turns a caught error into its `error` string.
///
/// [ApiException.toString] prefixes the status code (`ApiException(403): ...`)
/// and any other exception's `toString` names its Dart type
/// (`ClientException: ...`); both belong in a log, not in a snackbar. So:
///
/// * a refusal that carried the server's own `detail` → that sentence
///   ([ApiException.message], see [ApiClient.errorMessage]); a screen that can
///   state a coded refusal in the reader's language reads
///   [ApiException.detail] instead;
/// * a refusal with no `detail` (a bare 500, an HTML error page) → a localized
///   "the server couldn't complete the request (HTTP n)";
/// * the request never got an answer (offline, DNS, timeout, TLS) → a
///   localized "couldn't reach the server";
/// * anything else (an unreadable reply) → a localized generic failure.
///
/// Stores have no `BuildContext`, so the localized sentences come from
/// [ambientLocalizations]. `test/stores/store_error_text_guard_test.dart` bans
/// `e.toString()` / `$e` into a store's error field.
String describeApiError(Object error) {
  if (error is ApiException) {
    final session = sessionRefusalMessage(error.detail);
    if (session != null) return session;
    if (error.detail != null) return error.message;
    return ambientLocalizations().errorRequestFailed(error.statusCode);
  }
  if (error is IOException ||
      error is http.ClientException ||
      error is TimeoutException) {
    return ambientLocalizations().errorNetworkUnreachable;
  }
  return ambientLocalizations().errorUnexpected;
}

/// The two refusals that are about the session itself, in the reader's
/// language, or `null` for any other `detail`:
///
/// * `membership_ended` (409): the person was removed from the workspace
///   while this session stayed open;
/// * `account_proof_required` (403): the action needs a session signed in
///   with the account's own password, and this one came through the
///   workspace's single sign-on.
///
/// Any request can meet them, so they are stated here, where every store's
/// error text is built, instead of per screen.
String? sessionRefusalMessage(Object? detail) {
  if (detail is! Map) return null;
  return switch (detail['code']) {
    'membership_ended' => ambientLocalizations().sessionMembershipEnded,
    'account_proof_required' =>
      ambientLocalizations().sessionAccountProofRequired,
    _ => null,
  };
}

/// One page of a list read: its [items] and the server's [total] count of
/// every row the request matches (at least `items.length`).
class PagedResult<T> {
  final List<T> items;
  final int total;

  const PagedResult(this.items, this.total);

  PagedResult<R> map<R>(R Function(T item) convert) =>
      PagedResult(items.map(convert).toList(), total);
}

class ApiClient {
  static final ApiClient _instance = ApiClient._();
  factory ApiClient() => _instance;
  ApiClient._();

  final _storage = const FlutterSecureStorage();
  http.Client _http = http.Client();

  static const _tokenKey = 'auth_token';
  static const _tenantKey = 'tenant_slug';

  /// The device credential of a device session (decisions §796): traded at
  /// [deviceSessionPath] for a fresh access token once the idle window has
  /// passed. Session state, so [clearSession] deletes it with the token.
  static const _deviceTokenKey = 'device_session_token';

  /// Local clock minus server clock, in seconds, measured when the token
  /// arrived (`utils/session_clock.dart::clockOffsetFor`). Kept beside the
  /// token so a restored session still times its deadlines on the server's
  /// clock, not a phone's that may be minutes off.
  static const _clockKey = 'auth_token_clock';

  /// Request timeout applied by [get], [post], [getList], [patch] and
  /// [delete] (the JSON/no-body calls — [getBytes]/[postBytes] set their own
  /// longer timeout for file transfers, and a [post] whose server is known to
  /// take longer passes its own). Overridable for all of them only via
  /// [debugConfigure] so tests can shrink it instead of waiting out the real
  /// 10s in a hanging-request test.
  static const _defaultTimeout = Duration(seconds: 10);
  Duration _timeout = _defaultTimeout;

  String? _token;
  String? _tenantSlug;
  String? _deviceToken;

  int _clockOffsetSeconds = 0;

  /// The local clock the renewal reads. Replaceable through [debugConfigure]
  /// so a test can age a token without waiting five real minutes.
  static int _systemNowMs() => DateTime.now().millisecondsSinceEpoch;
  int Function() _nowMs = _systemNowMs;

  /// Local epoch ms the current token arrived (or was restored): its mint
  /// time when it carries no `rat`.
  int _tokenSeenAtMs = 0;

  /// The token whose session the server refused to renew
  /// (`session_renewal_refused`): it is left to expire, never asked again.
  String? _refusedToken;

  /// When the last renewal failed for another reason (the network, a 5xx),
  /// or null; the next is sent no sooner than [renewalRetryAfter] later.
  int? _lastRenewalFailureMs;

  /// The one renewal in flight, if any.
  Future<void>? _renewal;

  // Called on app start to restore session
  Future<void> init() async {
    _token = await _storage.read(key: _tokenKey);
    _tenantSlug = await _storage.read(key: _tenantKey);
    _deviceToken = await _storage.read(key: _deviceTokenKey);
    _clockOffsetSeconds =
        int.tryParse(await _storage.read(key: _clockKey) ?? '') ?? 0;
    _tokenSeenAtMs = _nowMs();
    if (_tenantSlug != null) {
      AppConfig.tenantSlug = _tenantSlug;
    }
  }

  bool get hasToken => _token != null;

  /// Whether this sign-in holds a device session (decisions §796): it can
  /// outlive its access token, which [tradeDeviceSession] replaces.
  bool get hasDeviceSession => _token != null && _deviceToken != null;

  /// Test seam: swap the underlying HTTP client for a fake, optionally shrink
  /// the request [timeout] (defaults back to the real 10s when omitted so
  /// tests don't leak a short timeout into each other), and reset the
  /// in-memory session so each test starts from a clean singleton. Not used
  /// by production code — guarded by [visibleForTesting]. [nowMs] replaces
  /// the local clock the session renewal reads (decisions §779).
  @visibleForTesting
  void debugConfigure({
    http.Client? client,
    Duration? timeout,
    int Function()? nowMs,
  }) {
    if (client != null) _http = client;
    _timeout = timeout ?? _defaultTimeout;
    _nowMs = nowMs ?? _systemNowMs;
    _token = null;
    _tenantSlug = null;
    _deviceToken = null;
    AppConfig.tenantSlug = null;
    _lifecycleState = null;
    _tradeHeld = false;
    _resetRenewal();
  }

  /// Store [token] as the session's credential. Every token the session
  /// holds comes through here — sign-in, the post-MFA verify, and each
  /// renewal — so this is where its arrival is timed for the renewal clock.
  Future<void> setToken(String token) async {
    final now = _nowMs();
    _token = token;
    _tokenSeenAtMs = now;
    _clockOffsetSeconds = clockOffsetFor(token, now);
    _refusedToken = null;
    _lastRenewalFailureMs = null;
    await _storage.write(key: _tokenKey, value: token);
    await _storage.write(key: _clockKey, value: '$_clockOffsetSeconds');
  }

  /// Store the device credential a sign-in or a trade answered. Every
  /// trade rotates it, so the one held is always the newest. Null deletes it:
  /// a sign-in that was granted none must not keep the credential of the
  /// session before it, whose trade would answer with that session's token.
  Future<void> setDeviceToken(String? deviceToken) async {
    _deviceToken = deviceToken;
    if (deviceToken == null) {
      await _storage.delete(key: _deviceTokenKey);
    } else {
      await _storage.write(key: _deviceTokenKey, value: deviceToken);
    }
  }

  void _resetRenewal() {
    _clockOffsetSeconds = 0;
    _tokenSeenAtMs = 0;
    _refusedToken = null;
    _lastRenewalFailureMs = null;
    // A renewal still on its way finds a different token when it lands and
    // stores nothing ([_renew]); the next session may start its own.
    _renewal = null;
    _trade = null;
  }

  Future<void> setTenant(String slug) async {
    _tenantSlug = slug;
    AppConfig.tenantSlug = slug;
    await _storage.write(key: _tenantKey, value: slug);
  }

  /// End the session everywhere it exists on the device: credentials, the
  /// offline SQLite cache, and the store singletons. This is the single exit
  /// path — explicit logout, a 401 on a request that CARRIED a token (expired /
  /// revoked), and a failed session restore all land here — so no forced-logout
  /// route can leave one user's financial data readable by the next one.
  ///
  /// Only the two **session** keys are deleted, never `deleteAll()`: the same
  /// [FlutterSecureStorage] also holds device preferences that outlive any
  /// account — the biometric-unlock toggle (`BiometricService`) and the display
  /// language (`LocaleStore`). Wiping those on sign-out silently turned Face ID
  /// off and reset the UI language, which is not what ending a session means.
  Future<void> clearSession() async {
    _token = null;
    _tenantSlug = null;
    _deviceToken = null;
    AppConfig.tenantSlug = null;
    _resetRenewal();
    await _storage.delete(key: _tokenKey);
    await _storage.delete(key: _tenantKey);
    await _storage.delete(key: _clockKey);
    await _storage.delete(key: _deviceTokenKey);
    await SessionManager.endSession();
  }

  // ---------------------------------------------------------------------
  // Session renewal (decisions §681, §779)
  // ---------------------------------------------------------------------

  /// `POST /api/auth/session/renew`: re-mints the same session for another
  /// idle window, never past its absolute deadline.
  static const sessionRenewPath = '/auth/session/renew';

  /// `backend/app/api/refusals.py::SESSION_RENEWAL_REFUSED`: a sign-in now
  /// would not grant this session, so it is left to run out its own `exp`.
  static const sessionRenewalRefusedCode = 'session_renewal_refused';

  /// A renewal that failed for another reason (the network, a 5xx) is tried
  /// again no sooner than this, on the next foreground request.
  static const renewalRetryAfter = Duration(seconds: 30);

  /// The app's lifecycle as `AuthGate`'s [WidgetsBindingObserver] last
  /// reported it ([noteLifecycleState]), or null before the first report.
  AppLifecycleState? _lifecycleState;

  /// `AuthGate.didChangeAppLifecycleState` reports every lifecycle change
  /// here, so the renewal can tell the user working from a request answered
  /// in the background. Kept on the client rather than read from the binding,
  /// so the client stays usable (and testable) without one.
  void noteLifecycleState(AppLifecycleState state) => _lifecycleState = state;

  /// Whether the app is in front of its user. The phone's activity signal is
  /// a request made while it is: one made from the background (a push
  /// handler, a fetch finishing after the screen locked) is not the user
  /// working, and must not stretch the idle lock. Before the first lifecycle
  /// event the state is unknown and the request itself is the evidence.
  bool get _inForeground {
    final state = _lifecycleState;
    return state == null ||
        state == AppLifecycleState.resumed ||
        state == AppLifecycleState.inactive;
  }

  /// A request carrying [sent] has just been answered (not with a 401):
  /// renew the session if that token is still the one held, the app is in
  /// the foreground and the token is old enough
  /// (`utils/session_clock.dart::sessionState`). Fire-and-forget, after the
  /// response: the request that triggered it is not made to wait, and one
  /// renewal at a time — a burst of requests costs one call.
  void _renewAfter(String? sent) {
    final token = _token;
    if (token == null || sent != token || _renewal != null) return;
    final times = readTokenTimes(token);
    if (times == null || !_inForeground) return;
    final now = _nowMs();
    final failedAt = _lastRenewalFailureMs;
    if (failedAt != null && now - failedAt < renewalRetryAfter.inMilliseconds) {
      return;
    }
    final state = sessionState(
      times: times,
      offsetSeconds: _clockOffsetSeconds,
      nowMs: now,
      tokenSeenAtMs: _tokenSeenAtMs,
      refused: _refusedToken == token,
    );
    if (!state.renew) return;
    final renewal = _renew(token);
    _renewal = renewal;
    unawaited(
      renewal.whenComplete(() {
        if (identical(_renewal, renewal)) _renewal = null;
      }),
    );
  }

  /// Renew now. A new token is stored through [setToken]; a 403
  /// [sessionRenewalRefusedCode] marks THIS token's session as not renewable
  /// (it expires on its own, and nothing here signs the person out); a 401
  /// is the session already over, ended by [post]'s own handling; anything
  /// else is retried after [renewalRetryAfter].
  Future<void> _renew(String presented) async {
    try {
      final data = await post(sessionRenewPath, const {});
      // Signed out (or in again) while the renewal was on its way.
      if (_token != presented) return;
      final fresh = data['access_token'];
      if (fresh is! String || fresh.isEmpty) {
        _lastRenewalFailureMs = _nowMs();
        return;
      }
      await setToken(fresh);
    } on ApiException catch (e) {
      if (_token != presented) return;
      final detail = e.detail;
      if (e.statusCode == 403 &&
          detail is Map &&
          detail['code'] == sessionRenewalRefusedCode) {
        _refusedToken = presented;
      } else if (e.statusCode != 401) {
        _lastRenewalFailureMs = _nowMs();
      }
    } catch (e) {
      if (_token != presented) return;
      _lastRenewalFailureMs = _nowMs();
      debugPrint('[API] Session renewal failed: ${e.runtimeType}');
    }
  }

  /// Whether the held access token is past its `exp` on the phone's clock
  /// (shifted to the server's). False with no token, or one that carries no
  /// `exp`.
  bool get tokenExpired {
    final token = _token;
    final times = readTokenTimes(token);
    if (token == null || times == null) return false;
    return sessionState(
      times: times,
      offsetSeconds: _clockOffsetSeconds,
      nowMs: _nowMs(),
      tokenSeenAtMs: _tokenSeenAtMs,
      refused: _refusedToken == token,
    ).expired;
  }

  /// Back in the foreground: a token past its `exp` ends the session here
  /// and now, with no renewal attempt and no request — a phone that sat in
  /// the background past the idle window goes straight to sign-in instead of
  /// showing stale screens until the next 401. Returns whether it did.
  ///
  /// A device session is not ended here: `AuthGate` unlocks it and trades
  /// its credential instead ([tradeDeviceSession], decisions §796).
  ///
  /// The expired token names no push registration to the server: an expired
  /// token's sign-out is refused anyway ([_nameDeviceOfRefusedSession]).
  Future<bool> endExpiredSession() async {
    if (!tokenExpired || _deviceToken != null) return false;
    await clearSession();
    return true;
  }

  // ---------------------------------------------------------------------
  // Device session (decisions §796)
  // ---------------------------------------------------------------------

  /// `POST /api/auth/session/device`: trade the device credential for a
  /// fresh access token and a rotated credential.
  static const deviceSessionPath = '/auth/session/device';

  /// The one trade in flight, if any.
  Future<DeviceTrade>? _trade;

  /// While true, nothing trades the credential on its own: `AuthGate` holds
  /// it while the device check (Face ID, fingerprint, PIN) is up, so a
  /// screen's request cannot unlock the session behind the prompt.
  bool _tradeHeld = false;

  /// Hold or release [tradeDeviceSession]'s automatic callers ([_send]).
  void holdDeviceTrade(bool held) => _tradeHeld = held;

  /// Trade the device credential for a fresh access token. One at a time: a
  /// second caller while a trade is in flight gets the same answer.
  ///
  /// [DeviceTrade.renewed]: the new token and credential are stored.
  /// [DeviceTrade.ended]: the server refused the credential (401, or 403
  /// `session_renewal_refused`) — the session is over and the caller signs
  /// the person out. [DeviceTrade.unavailable]: no answer, or not now
  /// (offline, a 429, a 503 while a renewal writes the record, any 5xx);
  /// nothing changes and a later trade may succeed. Only [DeviceTrade.ended]
  /// ever signs a device session out.
  Future<DeviceTrade> tradeDeviceSession() {
    final pending = _trade;
    if (pending != null) return pending;
    final presented = _deviceToken;
    if (presented == null || _token == null) {
      return Future.value(DeviceTrade.ended);
    }
    final trade = _tradeDevice(presented);
    _trade = trade;
    unawaited(
      trade.whenComplete(() {
        if (identical(_trade, trade)) _trade = null;
      }),
    );
    return trade;
  }

  Future<DeviceTrade> _tradeDevice(String presented) async {
    try {
      // No Authorization header: the access token has expired, and the
      // credential in the body is what authenticates the trade.
      final response = await _http
          .post(
            _uri(deviceSessionPath),
            headers: {
              'Content-Type': 'application/json',
              'X-Tenant-Slug': ?_tenantSlug,
            },
            body: jsonEncode({'device_token': presented}),
          )
          .timeout(_timeout);
      // Signed out (or in again) while the trade was on its way: the answer
      // belongs to a session this phone no longer holds. A renewal that
      // replaced only the access token meanwhile is the same session, and the
      // rotated credential must be kept: the server has already retired the
      // one presented.
      if (_deviceToken != presented || _token == null) {
        return DeviceTrade.unavailable;
      }
      if (response.statusCode == 401 || response.statusCode == 403) {
        return DeviceTrade.ended;
      }
      if (response.statusCode != 200) return DeviceTrade.unavailable;
      final data = jsonDecode(response.body);
      final token = data is Map ? data['access_token'] : null;
      final rotated = data is Map ? data['device_token'] : null;
      if (token is! String || token.isEmpty || rotated is! String) {
        return DeviceTrade.unavailable;
      }
      await setDeviceToken(rotated);
      await setToken(token);
      return DeviceTrade.renewed;
    } catch (e) {
      debugPrint('[API] Device session trade failed: ${e.runtimeType}');
      return DeviceTrade.unavailable;
    }
  }

  /// Send a request through the device session: before it, trade an expired
  /// token for a fresh one; after a 401 on the token still held, trade and
  /// send it once more (a 401 means the server refused the credential before
  /// doing anything, so the retry repeats nothing). Only in the foreground
  /// and never while `AuthGate` holds trades for the device check. Without a
  /// device session it is a plain send.
  ///
  /// A device session's 401 is decided here, never by [_handleUnauthorized]:
  /// it ends only on [DeviceTrade.ended], or when a freshly traded token is
  /// refused too. A trade with no answer leaves the session alone, as does
  /// a 401 from the background or behind the device check, which the unlock
  /// in front of the person decides.
  ///
  /// Returns the response and the token it was sent with, for the 401
  /// handling that follows.
  Future<(http.Response, String?)> _send(
    Future<http.Response> Function() send, {
    bool retry = true,
  }) async {
    if (_mayTrade && tokenExpired) {
      if (await tradeDeviceSession() == DeviceTrade.ended) {
        await clearSession();
      }
    }
    var sent = _token;
    var response = await send();
    if (response.statusCode == 401 &&
        retry &&
        sent != null &&
        sent == _token &&
        _mayTrade) {
      switch (await tradeDeviceSession()) {
        case DeviceTrade.renewed:
          sent = _token;
          response = await send();
          // The session's own fresh token was refused: nothing a trade can
          // fix, so the session is over.
          if (response.statusCode == 401 && sent == _token) {
            await clearSession();
          }
        case DeviceTrade.ended:
          await clearSession();
        case DeviceTrade.unavailable:
          break;
      }
    }
    return (response, sent);
  }

  bool get _mayTrade => _deviceToken != null && _inForeground && !_tradeHeld;

  /// Whether a renewal is in flight. Test seam.
  @visibleForTesting
  bool get debugRenewing => _renewal != null;

  /// Handle a 401 uniformly across every verb.
  ///
  /// A 401 only ends the session when a credential was actually **presented**.
  /// `/auth/login`, `/auth/mfa/verify` and `/auth/mfa/challenge/email` return
  /// 401 for a wrong password / mistyped code while no token exists yet — and
  /// tearing the session down there deleted the `tenant_slug` the half-finished
  /// login still needs. The user would then retype the code, authenticate
  /// against the (control-plane-only) auth routes, land on the home screen, and
  /// have every tenant-scoped request go out with no `X-Tenant-Slug`.
  ///
  /// And only when the credential it refused is the one still held
  /// ([sentToken], captured when the request was sent). A request in flight
  /// when the session ended (sign-out, a workspace switch) is answered 401
  /// once the server has revoked its token; by then the person may have
  /// signed in again, and that late answer must not end the new session.
  ///
  /// A session ended this way still tells the server which push registration
  /// to remove ([_nameDeviceOfRefusedSession]).
  Future<void> _handleUnauthorized(
    String? sentToken, {
    bool wasSignOut = false,
  }) async {
    if (_token == null || _token != sentToken) return;
    // A device session's 401 is decided in [_send] (decisions §796): only a
    // refused credential ends it, never a trade that got no answer, a push
    // handler's request in the background, or one behind the device check.
    if (!wasSignOut && _deviceToken != null) return;
    final device = wasSignOut ? null : SessionManager.signOutDevice();
    if (device != null) {
      // Started before the teardown, which clears the credentials it is
      // sent with, and never awaited: the teardown is what callers wait for.
      final sent = _nameDeviceOfRefusedSession(_headers, device);
      _refusedSessionSignOut = sent;
      unawaited(
        sent.whenComplete(() {
          if (identical(_refusedSessionSignOut, sent)) {
            _refusedSessionSignOut = null;
          }
        }),
      );
    }
    await clearSession();
  }

  Future<void>? _refusedSessionSignOut;

  /// Completes once the sign-out sent for a refused session, if one is
  /// still on its way, has been answered or given up on. The next device
  /// registration waits for it: the server removes whichever registration
  /// carries this phone's id, so one that overtook it would be removed by
  /// it when the person signed straight back in to the same workspace.
  Future<void> refusedSessionSignOutSettled() async =>
      _refusedSessionSignOut;

  /// How long that sign-out is given. Short, like the unregistration an
  /// asked-for sign-out sends: a registration may be waiting on it.
  static const _refusedSessionSignOutTimeout = Duration(seconds: 3);

  /// `POST /api/auth/logout`, the path of the one request a 401 must not
  /// answer with another sign-out.
  static const logoutPath = '/auth/logout';

  /// Tell the server which push registration belonged to a session it has
  /// just refused, so the workspace stops sending this phone notification
  /// text nobody is signed in to read.
  ///
  /// The person did not sign out, so `AuthStore.logout`'s unregistration
  /// never ran; and the refused token can no longer remove the registration
  /// through `DELETE /notifications/device-token`. Sign-out is the one route
  /// that still acts on a token whose session was revoked (from another
  /// device, by an admin, by a password change) while the token itself has
  /// not expired, and it removes only the registration that still carries
  /// this id, from the membership the token names. An expired token is
  /// refused here too; that registration stays until the next one replaces
  /// it.
  ///
  /// Best effort, sent with the refused session's own [headers] and outside
  /// the 401 handling, so its answer cannot touch whatever session exists by
  /// then. The id goes in the body only, and nothing about the attempt is
  /// logged but its failure's type.
  Future<void> _nameDeviceOfRefusedSession(
    Map<String, String> headers,
    PushDevice device,
  ) async {
    try {
      await _http
          .post(
            _uri(logoutPath),
            headers: headers,
            body: jsonEncode({'device': device.toJson()}),
          )
          .timeout(_refusedSessionSignOutTimeout);
    } catch (e) {
      debugPrint('[API] Refused-session sign-out not sent: ${e.runtimeType}');
    }
  }

  /// Human-readable text for a non-2xx response.
  ///
  /// FastAPI errors arrive as `{"detail": "..."}`; pasting that raw JSON into a
  /// snackbar is how a legitimate refusal (e.g. the payment-run CFO gate) shows
  /// up as `{"detail":"This run exceeds..."}` in the UI. Falls back to a plain
  /// status line rather than echoing an un-decodable body (an HTML error page
  /// is worse than saying nothing).
  ///
  /// A structured refusal (`{code, …, message}` — the GL-chart refusal) yields
  /// its English `message` here; a screen that can state it in the reader's
  /// language reads [ApiException.detail] instead (see
  /// `lib/l10n/gl_chart_refusal_messages.dart`).
  static String errorMessage(http.Response response) {
    final body = response.body;
    if (body.isNotEmpty) {
      try {
        final decoded = jsonDecode(body);
        if (decoded is Map<String, dynamic>) {
          final detail = decoded['detail'];
          if (detail is String && detail.trim().isNotEmpty) return detail;
          if (detail is Map<String, dynamic>) {
            final message = detail['message'];
            if (message is String && message.trim().isNotEmpty) return message;
          }
          // 422 validation errors: `detail` is a list of {loc, msg, type}.
          if (detail is List) {
            final messages = detail
                .whereType<Map<String, dynamic>>()
                .map((e) => e['msg'])
                .whereType<String>()
                .toList();
            if (messages.isNotEmpty) return messages.join('; ');
          }
        }
      } catch (_) {
        // Not JSON — fall through to the status line.
      }
    }
    return 'Request failed (${response.statusCode})';
  }

  /// The response's raw `detail`, decoded — for a caller that needs its
  /// STRUCTURE rather than [errorMessage]'s sentence. `null` when the body is
  /// empty, not JSON, or carries no `detail`.
  static Object? errorDetail(http.Response response) {
    if (response.body.isEmpty) return null;
    try {
      final decoded = jsonDecode(response.body);
      return decoded is Map<String, dynamic> ? decoded['detail'] : null;
    } catch (_) {
      return null;
    }
  }

  /// The server-side Terms / Privacy gate's refusal (decisions §505):
  /// `backend/app/services/legal_acceptance.py::LEGAL_ACCEPTANCE_REQUIRED`.
  static const legalAcceptanceRequiredCode = 'legal_acceptance_required';

  /// Every refused JSON call is built here, so this is where a 403 coded
  /// [legalAcceptanceRequiredCode] — the documents changed while the session
  /// stayed open — is handed to the session, which re-reads the profile so
  /// `AuthGate` shows `LegalAcceptScreen`. The caller still gets the
  /// exception; the gate replaces the screen it was on.
  static ApiException _failure(http.Response response) {
    final detail = errorDetail(response);
    if (response.statusCode == 403 &&
        detail is Map<String, dynamic> &&
        detail['code'] == legalAcceptanceRequiredCode) {
      SessionManager.legalAcceptanceRefused();
    }
    return ApiException(
      response.statusCode,
      errorMessage(response),
      detail: detail,
    );
  }

  /// Auth + tenant headers for JSON requests.
  Map<String, String> get _headers {
    final headers = <String, String>{
      'Content-Type': 'application/json',
    };
    if (_token != null) {
      headers['Authorization'] = 'Bearer $_token';
    }
    if (_tenantSlug != null) {
      headers['X-Tenant-Slug'] = _tenantSlug!;
    }
    return headers;
  }

  /// Auth + tenant headers without Content-Type (for multipart uploads).
  Map<String, String> get authHeaders {
    final headers = <String, String>{};
    if (_token != null) {
      headers['Authorization'] = 'Bearer $_token';
    }
    if (_tenantSlug != null) {
      headers['X-Tenant-Slug'] = _tenantSlug!;
    }
    return headers;
  }

  Uri _uri(String path, [Map<String, String>? params]) {
    return Uri.parse('${AppConfig.apiUrl}$path').replace(
      queryParameters: params,
    );
  }

  Future<Map<String, dynamic>> get(
    String path, [
    Map<String, String>? params,
  ]) async {
    final uri = _uri(path, params);
    debugPrint('[API] GET $uri');
    try {
      final (response, sent) = await _send(
        () => _http.get(uri, headers: _headers).timeout(_timeout),
      );
      debugPrint('[API] GET $path → ${response.statusCode}');
      // `await` inside the try, not a bare `return` of the future: returning
      // it unawaited hands the future to the caller and unwinds the try
      // first, so the catch below never saw an ApiException / decode failure
      // — i.e. the failure log was dead for exactly the responses it exists
      // for. (Dart's `unawaited_return_in_try_block` lint flags this.)
      return await _handleResponse(response, sent);
    } catch (e) {
      debugPrint('[API] GET $path FAILED: $e');
      rethrow;
    }
  }

  Future<List<dynamic>> getList(
    String path, [
    Map<String, String>? params,
  ]) async => (await getPage(path, params)).items;

  /// One page of a paginated list, with the server's `total` — the count of
  /// every row matching the request, not just this page. A list read that
  /// keeps only the items cannot say "57 pending" when it holds 20, nor know
  /// whether a next page exists (`app/api/pagination.py` is the envelope).
  Future<PagedResult<dynamic>> getPage(
    String path, [
    Map<String, String>? params,
  ]) async {
    final (response, sent) = await _send(
      () => _http.get(_uri(path, params), headers: _headers).timeout(_timeout),
    );
    return _handleListResponse(response, sent);
  }

  /// [headers] carries the few per-request headers a write needs of its own —
  /// today the `Idempotency-Key` on recording a goods receipt. They are added
  /// to, never replace, the auth + tenant headers.
  Future<Map<String, dynamic>> post(
    String path, [
    Map<String, dynamic>? body,
    Map<String, String>? headers,
    Duration? timeout,
  ]) async {
    final uri = _uri(path);
    debugPrint('[API] POST $uri');
    try {
      final (response, sent) = await _send(
        () => _http
            .post(
              uri,
              headers: headers == null ? _headers : {...headers, ..._headers},
              body: body != null ? jsonEncode(body) : null,
            )
            .timeout(timeout ?? _timeout),
        // The sign-out's 401 is the session already over; nothing to trade.
        retry: path != logoutPath,
      );
      debugPrint('[API] POST $path → ${response.statusCode}');
      // Awaited for the same reason as [get] — see the note there.
      return await _handleResponse(
        response,
        sent,
        wasSignOut: path == logoutPath,
        // The sign-out's own answer, and the renewal's, are not activity.
        renewable: path != logoutPath && path != sessionRenewPath,
      );
    } catch (e) {
      debugPrint('[API] POST $path FAILED: $e');
      rethrow;
    }
  }

  /// POST one file as `multipart/form-data`. [file] builds the part and is
  /// called once per attempt: a multipart request can be sent only once, and
  /// a device session's 401 is traded and sent again ([_send], decisions
  /// §796), so an upload never signs the person out over an expired token.
  Future<Map<String, dynamic>> postFile(
    String path,
    Future<http.MultipartFile> Function() file,
  ) async {
    final uri = _uri(path);
    debugPrint('[API] POST(file) $uri');
    final (response, sent) = await _send(() async {
      final part = await file();
      final request = http.MultipartRequest('POST', uri)
        ..headers.addAll(authHeaders)
        ..files.add(part);
      final streamed = await _http
          .send(request)
          .timeout(const Duration(seconds: 30));
      return http.Response.fromStream(streamed);
    });
    debugPrint('[API] POST(file) $path → ${response.statusCode}');
    return _handleResponse(response, sent);
  }

  Future<Map<String, dynamic>> patch(
    String path, [
    Map<String, dynamic>? body,
  ]) async {
    final (response, sent) = await _send(
      () => _http
          .patch(
            _uri(path),
            headers: _headers,
            body: body != null ? jsonEncode(body) : null,
          )
          .timeout(_timeout),
    );
    return _handleResponse(response, sent);
  }

  /// `PUT` [body] as JSON: the same session handling as every other verb
  /// ([_send], then [_handleResponse]).
  Future<Map<String, dynamic>> put(
    String path, [
    Map<String, dynamic>? body,
  ]) async {
    final (response, sent) = await _send(
      () => _http
          .put(
            _uri(path),
            headers: _headers,
            body: body != null ? jsonEncode(body) : null,
          )
          .timeout(_timeout),
    );
    return _handleResponse(response, sent);
  }

  /// Fetch a file's raw bytes (auth + tenant headers attached) via the
  /// swappable HTTP client. [path] is API-relative (e.g.
  /// `/api/invoices/file/{key}`). Used by the invoice file viewer to load a PDF
  /// the native engine can't fetch with custom headers. A 401 clears the
  /// session; any other non-2xx throws an [ApiException].
  Future<Uint8List> getBytes(String path) async {
    final uri = Uri.parse('${AppConfig.apiBaseUrl}$path');
    final (response, sent) = await _send(
      () => _http
          .get(uri, headers: authHeaders)
          .timeout(const Duration(seconds: 30)),
    );
    if (response.statusCode == 401) {
      await _handleUnauthorized(sent);
      throw ApiException(401, 'Unauthorized');
    }
    _renewAfter(sent);
    if (response.statusCode >= 400) {
      // Through [_failure] for its legal-gate hand-off; the message stays
      // this file viewer's own.
      final failure = _failure(response);
      throw ApiException(
        response.statusCode,
        'Failed to load file',
        detail: failure.detail,
      );
    }
    return response.bodyBytes;
  }

  /// POST [body] (JSON) and return the raw response bytes (auth + tenant
  /// headers attached) via the swappable HTTP client. [path] is API-relative
  /// (e.g. `/invoices/bulk/export`). Used by the bulk-export action, whose
  /// endpoint streams a CSV/XML file rather than JSON. A 401 clears the
  /// session; any other non-2xx throws an [ApiException]. Returns the body
  /// bytes plus the server-suggested filename parsed from `Content-Disposition`
  /// (null when absent).
  Future<({Uint8List bytes, String? filename})> postBytes(
    String path, [
    Map<String, dynamic>? body,
  ]) async {
    final uri = _uri(path);
    debugPrint('[API] POST(bytes) $uri');
    final (response, sent) = await _send(
      () => _http
          .post(
            uri,
            headers: _headers,
            body: body != null ? jsonEncode(body) : null,
          )
          .timeout(const Duration(seconds: 30)),
    );
    debugPrint('[API] POST(bytes) $path → ${response.statusCode}');
    if (response.statusCode == 401) {
      await _handleUnauthorized(sent);
      throw ApiException(401, 'Unauthorized');
    }
    _renewAfter(sent);
    if (response.statusCode >= 400) {
      throw _failure(response);
    }
    return (
      bytes: response.bodyBytes,
      filename: _filenameFromDisposition(response.headers['content-disposition']),
    );
  }

  /// Pull a `filename="..."` token out of a `Content-Disposition` header.
  /// Returns null when the header is absent or has no filename.
  static String? _filenameFromDisposition(String? disposition) {
    if (disposition == null) return null;
    final match = RegExp(r'filename\*?=(?:UTF-8'
            "''"
            r')?"?([^";]+)"?')
        .firstMatch(disposition);
    return match?.group(1)?.trim();
  }

  Future<void> delete(String path, [Map<String, String>? params]) async {
    final (response, sent) = await _send(
      () =>
          _http.delete(_uri(path, params), headers: _headers).timeout(_timeout),
    );
    // Same forced-logout treatment as every other verb — clearSession()'s
    // "a 401 on any request lands here" is only true if this path honours it.
    if (response.statusCode == 401) {
      await _handleUnauthorized(sent);
      throw ApiException(401, 'Unauthorized');
    }
    _renewAfter(sent);
    if (response.statusCode >= 400) {
      throw _failure(response);
    }
  }

  /// Forced logout on a 401 is **awaited before the throw** so the local
  /// teardown (cache + stores) has finished by the time a caller's `catch`
  /// runs — otherwise an offline-fallback `catch` could still read the cache
  /// of the session being torn down.
  ///
  /// Every answer that is not a 401 counts as the user's activity for the
  /// session renewal ([_renewAfter]) unless [renewable] says otherwise: a
  /// refused request was still the person working.
  Future<Map<String, dynamic>> _handleResponse(
    http.Response response,
    String? sent, {
    bool wasSignOut = false,
    bool renewable = true,
  }) async {
    if (response.statusCode == 401) {
      await _handleUnauthorized(sent, wasSignOut: wasSignOut);
      throw ApiException(401, 'Unauthorized');
    }
    if (renewable) _renewAfter(sent);
    if (response.statusCode >= 400) {
      throw _failure(response);
    }
    if (response.body.isEmpty) return {};
    return jsonDecode(response.body) as Map<String, dynamic>;
  }

  Future<PagedResult<dynamic>> _handleListResponse(
    http.Response response,
    String? sent,
  ) async {
    if (response.statusCode == 401) {
      await _handleUnauthorized(sent);
      throw ApiException(401, 'Unauthorized');
    }
    _renewAfter(sent);
    if (response.statusCode >= 400) {
      throw _failure(response);
    }
    if (response.body.isEmpty) return const PagedResult([], 0);
    final decoded = jsonDecode(response.body);
    if (decoded is List) return PagedResult(decoded, decoded.length);
    // Backend wraps lists in { "items": [...], "total": N } (the canonical
    // envelope, `app/api/pagination.py`). A list under any other name is not
    // read: it is an error, never an empty list, which would tell the reader
    // there is nothing here (decisions §989). A route that names its list
    // otherwise is read with [get], by its own key.
    if (decoded is Map<String, dynamic> && decoded.isNotEmpty) {
      final items = decoded['items'];
      if (items is! List) {
        throw FormatException(
          'list reply without `items`: ${response.request?.url.path}',
        );
      }
      final total = decoded['total'];
      // No total (an unpaginated route) means this is the whole list.
      return PagedResult(
        items,
        total is int && total >= items.length ? total : items.length,
      );
    }
    return const PagedResult([], 0);
  }
}

/// How a device-credential trade ended ([ApiClient.tradeDeviceSession]).
enum DeviceTrade {
  /// A fresh access token and a rotated credential are stored.
  renewed,

  /// The server refused the credential: the session is over.
  ended,

  /// No answer (offline, a 5xx): nothing changed.
  unavailable,
}
