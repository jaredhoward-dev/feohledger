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

  static String get termsUrl => '$publicWebUrl/legal/terms';
  static String get privacyUrl => '$publicWebUrl/legal/privacy';
}
