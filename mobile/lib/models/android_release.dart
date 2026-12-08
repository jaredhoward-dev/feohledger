/// The Android release manifest (`android/latest.json`) the release workflow
/// publishes for the website APK, schema 1. The website build's new-version
/// prompt (`AppUpdateStore`, decisions §707) reads it, and so does the
/// website's download page, both from our API's validated copy
/// (`GET /api/public/mobile/android-latest`, decisions §708), never GitHub.
///
/// ```json
/// {"schema": 1, "version": "1.0.1", "version_code": 2,
///  "tag": "mobile-v1.0.1", "published_at": "2026-12-07T12:00:00Z",
///  "apk_url": "https://github.com/.../feohledger-1.0.1.apk",
///  "sha256": "<64 lowercase hex>", "size_bytes": 31457280}
/// ```
///
/// Parsed defensively by [tryParse]: the file is fetched from the network, so
/// anything this build does not fully understand reads as "no update info"
/// rather than an error, and never as a prompt.
class AndroidReleaseManifest {
  /// The only schema this build understands. A newer one may change what a
  /// field means, so it is ignored rather than half-read.
  static const supportedSchema = 1;

  /// The human version shown in the prompt, e.g. `1.0.1`.
  final String version;

  /// The Android versionCode — what "newer" is decided on.
  final int versionCode;

  /// The release tag, e.g. `mobile-v1.0.1`; null when absent or not a string.
  final String? tag;

  /// When the release was published; null when absent or unparseable.
  final DateTime? publishedAt;

  /// The signed APK's download URL — always absolute `https`.
  final Uri apkUrl;

  /// The APK's SHA-256, 64 lowercase hex; null when absent or malformed. The
  /// app itself never downloads the APK (it opens the download page), so this
  /// is informational here.
  final String? sha256;

  /// The APK's size in bytes; null when absent or not a positive integer.
  final int? sizeBytes;

  const AndroidReleaseManifest({
    required this.version,
    required this.versionCode,
    required this.apkUrl,
    this.tag,
    this.publishedAt,
    this.sha256,
    this.sizeBytes,
  });

  /// A plain release version: digits, letters, dots, `+` and `-`, short. The
  /// version string is rendered in the prompt, so anything stranger is
  /// treated as bad data rather than shown.
  static final _versionPattern = RegExp(r'^[0-9A-Za-z.+\-]{1,32}$');
  static final _sha256Pattern = RegExp(r'^[0-9a-f]{64}$');

  /// The manifest in [json], or null when it is not a schema-1 manifest with a
  /// valid `version`, a positive integer `version_code` and an absolute
  /// `https` `apk_url`. Never throws.
  static AndroidReleaseManifest? tryParse(Object? json) {
    if (json is! Map) return null;
    if (json['schema'] != supportedSchema) return null;

    final version = json['version'];
    if (version is! String || !_versionPattern.hasMatch(version)) return null;

    final versionCode = json['version_code'];
    if (versionCode is! int || versionCode <= 0) return null;

    final apkUrl = _httpsUri(json['apk_url']);
    if (apkUrl == null) return null;

    final tag = json['tag'];
    final publishedAt = json['published_at'];
    final sha256 = json['sha256'];
    final sizeBytes = json['size_bytes'];
    return AndroidReleaseManifest(
      version: version,
      versionCode: versionCode,
      apkUrl: apkUrl,
      tag: tag is String && tag.isNotEmpty ? tag : null,
      publishedAt: publishedAt is String ? DateTime.tryParse(publishedAt) : null,
      sha256:
          sha256 is String && _sha256Pattern.hasMatch(sha256) ? sha256 : null,
      sizeBytes: sizeBytes is int && sizeBytes > 0 ? sizeBytes : null,
    );
  }

  static Uri? _httpsUri(Object? value) {
    if (value is! String || value.isEmpty) return null;
    final uri = Uri.tryParse(value);
    if (uri == null || uri.scheme != 'https' || uri.host.isEmpty) return null;
    return uri;
  }
}
