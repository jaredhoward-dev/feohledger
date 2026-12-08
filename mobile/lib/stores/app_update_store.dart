import 'dart:convert';
import 'dart:io' show Platform;

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;

import 'package:feohledger_mobile/config.dart';
import 'package:feohledger_mobile/models/android_release.dart';

/// Whether a newer website APK is out (decisions §707).
///
/// A website install never updates itself, so the website build
/// (`FEOH_DISTRIBUTION=web`) reads the published release manifest and the
/// `UpdateAvailableBanner` tells its user when a newer versionCode is out.
/// Every other build is inert: a Google Play build must never carry this
/// (Play forbids an app updating itself outside Play), iOS never shows it, and
/// a build missing either flag fails safe to "never checks".
///
/// The manifest comes from OUR API (`AppConfig.androidReleaseUrl`,
/// `GET /api/public/mobile/android-latest`, decisions §708), which reads it
/// from GitHub on the server, so the phone never contacts GitHub. The fetch is
/// a plain `http.get` of that public endpoint — deliberately NOT `ApiClient`:
/// no JWT, no `X-Tenant-Slug`, no query string, nothing that identifies the
/// user, the tenant or the device. Only https is fetched, so a build pointed
/// at a plain-http API (local dev) never checks. Every failure (offline, a
/// timeout, a non-200 such as the API's 404 "not published" or 503, bad JSON,
/// a manifest this build doesn't understand) is silent: no prompt and no
/// error state.
///
/// Device-level, not account data — the release out there is the same for
/// whoever signs in — so `SessionManager.resetStores` does not reset it
/// (exempt beside `LocaleStore` in `test/services/session_test.dart`). A
/// dismissal surviving a sign-out is the intended behaviour.
class AppUpdateStore extends ChangeNotifier {
  static final AppUpdateStore instance = AppUpdateStore._();
  AppUpdateStore._();

  /// At most one fetch per this long, across app start and every resume.
  static const checkInterval = Duration(hours: 6);

  /// A fetch that takes longer than this is abandoned (silently).
  static const requestTimeout = Duration(seconds: 10);

  // Build facts and seams, replaced only by [configureForTesting].
  String _distribution = AppConfig.distribution;
  int _buildNumber = AppConfig.buildNumber;
  String Function() _manifestUrl = _apiReleaseUrl;
  bool Function() _isAndroid = _platformIsAndroid;
  DateTime Function() _now = DateTime.now;
  Duration _timeout = requestTimeout;
  http.Client? _client;

  AndroidReleaseManifest? _latest;
  DateTime? _lastCheck;
  Future<void>? _inFlight;

  /// The versionCode the user said "Later" to. In memory only: the prompt
  /// comes back on the next app launch, and at once for a still-newer
  /// release. Persisting it would let one tap hide every update for good.
  int? _dismissedVersionCode;

  static bool _platformIsAndroid() => Platform.isAndroid;
  static String _apiReleaseUrl() => AppConfig.androidReleaseUrl;

  /// True only for the website build on Android with a known build number.
  bool get enabled =>
      _distribution == 'web' && _buildNumber > 0 && _isAndroid();

  /// The newer release to offer, or null: when disabled, when nothing newer
  /// than this build is published, or when the user dismissed this version.
  AndroidReleaseManifest? get available {
    final latest = _latest;
    if (!enabled || latest == null) return null;
    if (latest.versionCode <= _buildNumber) return null;
    if (latest.versionCode == _dismissedVersionCode) return null;
    return latest;
  }

  /// Fetch the manifest unless disabled, already fetching, or fetched within
  /// [checkInterval]. Called on app start and on every resume. Never throws.
  Future<void> checkIfDue() {
    if (!enabled) return Future.value();
    final inFlight = _inFlight;
    if (inFlight != null) return inFlight;
    final now = _now();
    final last = _lastCheck;
    if (last != null && now.difference(last) < checkInterval) {
      return Future.value();
    }
    _lastCheck = now;
    final run = _fetch();
    _inFlight = run;
    return run.whenComplete(() => _inFlight = null);
  }

  Future<void> _fetch() async {
    final uri = Uri.tryParse(_manifestUrl());
    if (uri == null || uri.scheme != 'https' || uri.host.isEmpty) return;
    final injected = _client;
    final client = injected ?? http.Client();
    try {
      final response = await client.get(uri).timeout(_timeout);
      if (response.statusCode != 200) return;
      final manifest = AndroidReleaseManifest.tryParse(
        jsonDecode(response.body),
      );
      if (manifest == null) return;
      final before = available;
      _latest = manifest;
      if (available != before) notifyListeners();
    } catch (_) {
      // Silent by design: an update check that fails just doesn't prompt.
    } finally {
      if (injected == null) client.close();
    }
  }

  /// "Later": hide the prompt for this versionCode for the rest of the
  /// process (see [_dismissedVersionCode]).
  void dismiss() {
    final shown = available;
    if (shown == null) return;
    _dismissedVersionCode = shown.versionCode;
    notifyListeners();
  }

  /// Replace the build facts and seams, and clear all state. Tests call this
  /// in `setUp` (and [resetForTesting] in `tearDown`) so the singleton never
  /// carries one test's manifest, clock or dismissal into the next.
  @visibleForTesting
  void configureForTesting({
    String distribution = 'web',
    int buildNumber = 1,
    bool isAndroid = true,
    String? manifestUrl,
    http.Client? client,
    DateTime Function()? now,
    Duration timeout = requestTimeout,
  }) {
    _distribution = distribution;
    _buildNumber = buildNumber;
    _isAndroid = () => isAndroid;
    _manifestUrl = manifestUrl == null ? _apiReleaseUrl : () => manifestUrl;
    _client = client;
    _now = now ?? DateTime.now;
    _timeout = timeout;
    _clearState();
  }

  /// Back to the build's own facts and seams, with all state cleared.
  @visibleForTesting
  void resetForTesting() {
    _distribution = AppConfig.distribution;
    _buildNumber = AppConfig.buildNumber;
    _manifestUrl = _apiReleaseUrl;
    _isAndroid = _platformIsAndroid;
    _client = null;
    _now = DateTime.now;
    _timeout = requestTimeout;
    _clearState();
  }

  void _clearState() {
    _latest = null;
    _lastCheck = null;
    _inFlight = null;
    _dismissedVersionCode = null;
    notifyListeners();
  }
}
