class AppConfig {
  /// The API origin the app talks to. Local dev keeps the loopback default
  /// (guard rail 7); a build for real users passes
  /// `--dart-define=FEOH_API_URL=https://...`, which `mobile-release.yml` sets
  /// from the repository's `PUBLIC_API_URL`, the same origin the web app uses.
  /// The sign-in screen has no server field, so this is the only way a build
  /// reaches a deployed backend.
  static const String defaultApiUrl = String.fromEnvironment(
    'FEOH_API_URL',
    defaultValue: 'http://localhost:8000',
  );
  static const String apiPrefix = '/api';

  // Set via login screen or env
  static String apiBaseUrl = defaultApiUrl;
  static String? tenantSlug;

  static String get apiUrl => '$apiBaseUrl$apiPrefix';

  /// Origin of the public web site that publishes the legal pages
  /// (`frontend/src/routes/legal/`). The accept screen links the Terms and the
  /// Privacy Policy there, opened in the browser — the app holds no copy of
  /// either text. Override per build with
  /// `--dart-define=FEOH_PUBLIC_WEB_URL=https://...` (it must be https:
  /// `ExternalLink` renders anything else as plain text).
  static const String publicWebUrl = String.fromEnvironment(
    'FEOH_PUBLIC_WEB_URL',
    defaultValue: 'https://feohledger.com',
  );

  /// Whether push notifications are live: the backend has an FCM sender
  /// (backend/docs/notifications.md). Until it does, the app never asks the
  /// OS for notification permission — a prompt for alerts that cannot arrive
  /// — and never registers a device; the settings row says push is not live
  /// yet. Turn on per build with `--dart-define=FEOH_PUSH_LIVE=true` once the
  /// sender ships. Read through `PushService.live`, the one gate.
  static const bool pushLive = bool.fromEnvironment('FEOH_PUSH_LIVE');

  /// Which channel this build is distributed through: `web` for the signed
  /// APK offered on the website, `play` for the Google Play bundle, empty for
  /// dev, CI and iOS builds. Set per build with
  /// `--dart-define=FEOH_DISTRIBUTION=web`. Only `web` turns on the in-app
  /// new-version prompt (`AppUpdateStore`, decisions §707): a website install
  /// never updates itself, while Play forbids an app updating itself outside
  /// Play. A build missing the flag never prompts — the fail-safe direction.
  static const String distribution = String.fromEnvironment(
    'FEOH_DISTRIBUTION',
  );

  /// This build's own Android versionCode (the `+N` of `pubspec.yaml`'s
  /// `version`), passed by the release job as
  /// `--dart-define=FEOH_BUILD_NUMBER=N`. The new-version check compares the
  /// published manifest's `version_code` against it; 0 means unknown, and an
  /// unknown build never checks.
  static const int buildNumber = int.fromEnvironment('FEOH_BUILD_NUMBER');

  /// Where the website build checks for a newer version: OUR API's public
  /// copy of the release manifest (`GET /api/public/mobile/android-latest`,
  /// decisions §708), the same endpoint the website's download page reads.
  /// The server reads the manifest from GitHub, so the phone never contacts
  /// GitHub in the background. Derived from [apiUrl] on every read, so it
  /// follows the API origin this build talks to; fetched with no credentials,
  /// tenant or identifiers.
  static String get androidReleaseUrl => '$apiUrl/public/mobile/android-latest';

  /// The host workspaces live under, from [publicWebUrl] (`feohledger.com`
  /// from `https://feohledger.com`; a leading `www.` is dropped). The sign-in
  /// screen shows it as the example address (`yourcompany.feohledger.com`) so
  /// a person can find their workspace name in the address they already use.
  /// Null when the configured URL has no host, and the example is left out.
  static String? get publicWebDomain {
    final host = Uri.tryParse(publicWebUrl)?.host ?? '';
    final bare = host.startsWith('www.') ? host.substring(4) : host;
    return bare.isEmpty ? null : bare;
  }

  static String get termsUrl => '$publicWebUrl/legal/terms';
  static String get privacyUrl => '$publicWebUrl/legal/privacy';

  /// The website's download page, where the new-version prompt sends the
  /// reader (the page verifies and offers the signed APK).
  static String get downloadPageUrl => '$publicWebUrl/download';
}
