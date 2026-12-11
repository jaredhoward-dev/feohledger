import 'dart:async';
import 'dart:convert';
import 'dart:io' show IOException;

import 'package:flutter/foundation.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:http/http.dart' as http;

import 'package:feohledger_mobile/config.dart';
import 'package:feohledger_mobile/l10n/ambient_localizations.dart';
import 'package:feohledger_mobile/models/push_device.dart';
import 'package:feohledger_mobile/services/session.dart';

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

  /// Request timeout applied by [get], [post], [getList], [patch] and
  /// [delete] (the JSON/no-body calls — [getBytes]/[postBytes] set their own
  /// longer timeout for file transfers). Overridable only via
  /// [debugConfigure] so tests can shrink it instead of waiting out the real
  /// 10s in a hanging-request test.
  static const _defaultTimeout = Duration(seconds: 10);
  Duration _timeout = _defaultTimeout;

  String? _token;
  String? _tenantSlug;

  // Called on app start to restore session
  Future<void> init() async {
    _token = await _storage.read(key: _tokenKey);
    _tenantSlug = await _storage.read(key: _tenantKey);
    if (_tenantSlug != null) {
      AppConfig.tenantSlug = _tenantSlug;
    }
  }

  bool get hasToken => _token != null;

  /// Test seam: swap the underlying HTTP client for a fake, optionally shrink
  /// the request [timeout] (defaults back to the real 10s when omitted so
  /// tests don't leak a short timeout into each other), and reset the
  /// in-memory session so each test starts from a clean singleton. Not used
  /// by production code — guarded by [visibleForTesting].
  @visibleForTesting
  void debugConfigure({http.Client? client, Duration? timeout}) {
    if (client != null) _http = client;
    _timeout = timeout ?? _defaultTimeout;
    _token = null;
    _tenantSlug = null;
    AppConfig.tenantSlug = null;
  }

  Future<void> setToken(String token) async {
    _token = token;
    await _storage.write(key: _tokenKey, value: token);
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
    AppConfig.tenantSlug = null;
    await _storage.delete(key: _tokenKey);
    await _storage.delete(key: _tenantKey);
    await SessionManager.endSession();
  }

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
    final sent = _token;
    try {
      final response = await _http
          .get(uri, headers: _headers)
          .timeout(_timeout);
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
    final sent = _token;
    final response = await _http
        .get(_uri(path, params), headers: _headers)
        .timeout(_timeout);
    return _handleListResponse(response, sent);
  }

  /// [headers] carries the few per-request headers a write needs of its own —
  /// today the `Idempotency-Key` on recording a goods receipt. They are added
  /// to, never replace, the auth + tenant headers.
  Future<Map<String, dynamic>> post(
    String path, [
    Map<String, dynamic>? body,
    Map<String, String>? headers,
  ]) async {
    final uri = _uri(path);
    debugPrint('[API] POST $uri');
    final sent = _token;
    try {
      final response = await _http
          .post(
            uri,
            headers: headers == null ? _headers : {...headers, ..._headers},
            body: body != null ? jsonEncode(body) : null,
          )
          .timeout(_timeout);
      debugPrint('[API] POST $path → ${response.statusCode}');
      // Awaited for the same reason as [get] — see the note there.
      return await _handleResponse(
        response,
        sent,
        wasSignOut: path == logoutPath,
      );
    } catch (e) {
      debugPrint('[API] POST $path FAILED: $e');
      rethrow;
    }
  }

  Future<Map<String, dynamic>> patch(
    String path, [
    Map<String, dynamic>? body,
  ]) async {
    final sent = _token;
    final response = await _http
        .patch(
          _uri(path),
          headers: _headers,
          body: body != null ? jsonEncode(body) : null,
        )
        .timeout(_timeout);
    return _handleResponse(response, sent);
  }

  /// Fetch a file's raw bytes (auth + tenant headers attached) via the
  /// swappable HTTP client. [path] is API-relative (e.g.
  /// `/api/invoices/file/{key}`). Used by the invoice file viewer to load a PDF
  /// the native engine can't fetch with custom headers. A 401 clears the
  /// session; any other non-2xx throws an [ApiException].
  Future<Uint8List> getBytes(String path) async {
    final uri = Uri.parse('${AppConfig.apiBaseUrl}$path');
    final sent = _token;
    final response = await _http
        .get(uri, headers: authHeaders)
        .timeout(const Duration(seconds: 30));
    if (response.statusCode == 401) {
      await _handleUnauthorized(sent);
      throw ApiException(401, 'Unauthorized');
    }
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
    final sent = _token;
    final response = await _http
        .post(
          uri,
          headers: _headers,
          body: body != null ? jsonEncode(body) : null,
        )
        .timeout(const Duration(seconds: 30));
    debugPrint('[API] POST(bytes) $path → ${response.statusCode}');
    if (response.statusCode == 401) {
      await _handleUnauthorized(sent);
      throw ApiException(401, 'Unauthorized');
    }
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
    final sent = _token;
    final response = await _http
        .delete(_uri(path, params), headers: _headers)
        .timeout(_timeout);
    // Same forced-logout treatment as every other verb — clearSession()'s
    // "a 401 on any request lands here" is only true if this path honours it.
    if (response.statusCode == 401) {
      await _handleUnauthorized(sent);
      throw ApiException(401, 'Unauthorized');
    }
    if (response.statusCode >= 400) {
      throw _failure(response);
    }
  }

  /// Forced logout on a 401 is **awaited before the throw** so the local
  /// teardown (cache + stores) has finished by the time a caller's `catch`
  /// runs — otherwise an offline-fallback `catch` could still read the cache
  /// of the session being torn down.
  Future<Map<String, dynamic>> _handleResponse(
    http.Response response,
    String? sent, {
    bool wasSignOut = false,
  }) async {
    if (response.statusCode == 401) {
      await _handleUnauthorized(sent, wasSignOut: wasSignOut);
      throw ApiException(401, 'Unauthorized');
    }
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
    if (response.statusCode >= 400) {
      throw _failure(response);
    }
    if (response.body.isEmpty) return const PagedResult([], 0);
    final decoded = jsonDecode(response.body);
    if (decoded is List) return PagedResult(decoded, decoded.length);
    // Backend wraps lists in { "items": [...], "total": N } (the canonical
    // envelope) or, on a few older routes, { "invoices": [...] }.
    if (decoded is Map<String, dynamic>) {
      final items = decoded['items'] is List
          ? decoded['items'] as List<dynamic>
          : decoded.values.whereType<List<dynamic>>().firstOrNull ?? const [];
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
