import 'package:flutter_test/flutter_test.dart';

import 'package:feohledger_mobile/models/android_release.dart';

Map<String, Object?> _manifest({
  Object? schema = 1,
  Object? version = '1.0.1',
  Object? versionCode = 2,
  Object? apkUrl =
      'https://github.com/jaredhoward-dev/feohledger/releases/download/mobile-v1.0.1/feohledger-1.0.1.apk',
  Object? sha256 =
      '0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef',
}) =>
    {
      'schema': schema,
      'version': version,
      'version_code': versionCode,
      'tag': 'mobile-v1.0.1',
      'published_at': '2026-12-07T12:00:00Z',
      'apk_url': apkUrl,
      'sha256': sha256,
      'size_bytes': 31457280,
    };

void main() {
  test('parses a schema-1 manifest', () {
    final m = AndroidReleaseManifest.tryParse(_manifest())!;
    expect(m.version, '1.0.1');
    expect(m.versionCode, 2);
    expect(m.tag, 'mobile-v1.0.1');
    expect(m.publishedAt, DateTime.utc(2026, 12, 7, 12));
    expect(m.apkUrl.scheme, 'https');
    expect(m.sha256, hasLength(64));
    expect(m.sizeBytes, 31457280);
  });

  test('an unknown schema is no update info', () {
    expect(AndroidReleaseManifest.tryParse(_manifest(schema: 2)), isNull);
    expect(AndroidReleaseManifest.tryParse(_manifest(schema: '1')), isNull);
    expect(AndroidReleaseManifest.tryParse(_manifest(schema: null)), isNull);
  });

  test('a missing or invalid version_code is no update info', () {
    expect(
      AndroidReleaseManifest.tryParse(_manifest(versionCode: null)),
      isNull,
    );
    expect(
      AndroidReleaseManifest.tryParse(_manifest(versionCode: '2')),
      isNull,
    );
    expect(AndroidReleaseManifest.tryParse(_manifest(versionCode: 2.5)), isNull);
    expect(AndroidReleaseManifest.tryParse(_manifest(versionCode: 0)), isNull);
    expect(AndroidReleaseManifest.tryParse(_manifest(versionCode: -3)), isNull);
  });

  test('a non-https apk_url is no update info', () {
    for (final url in [
      'http://example.com/app.apk',
      'file:///sdcard/app.apk',
      '/relative/app.apk',
      'https://',
      '',
      null,
      42,
    ]) {
      expect(
        AndroidReleaseManifest.tryParse(_manifest(apkUrl: url)),
        isNull,
        reason: '$url',
      );
    }
  });

  test('a missing or strange version string is no update info', () {
    expect(AndroidReleaseManifest.tryParse(_manifest(version: null)), isNull);
    expect(AndroidReleaseManifest.tryParse(_manifest(version: '')), isNull);
    expect(
      AndroidReleaseManifest.tryParse(_manifest(version: '1.0 <b>now</b>')),
      isNull,
    );
  });

  test('a malformed checksum is dropped, not fatal', () {
    final m = AndroidReleaseManifest.tryParse(_manifest(sha256: 'ABC'))!;
    expect(m.sha256, isNull);
  });

  test('anything that is not an object is no update info', () {
    expect(AndroidReleaseManifest.tryParse(null), isNull);
    expect(AndroidReleaseManifest.tryParse('latest'), isNull);
    expect(AndroidReleaseManifest.tryParse(const [1, 2]), isNull);
  });
}
