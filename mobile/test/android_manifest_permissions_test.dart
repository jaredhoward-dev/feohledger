// The website APK tells its user a newer version is out and sends them to the
// download page; it never installs anything itself (decisions §707). Google
// Play also refuses an app that can. So the app's own Android manifest must
// never ask for the install permission. This reads the source manifest; the
// release workflow separately checks the merged manifest of the built APK,
// which also carries what plugins declare.

import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

void main() {
  test('the Android manifest never requests REQUEST_INSTALL_PACKAGES', () {
    final manifest =
        File('android/app/src/main/AndroidManifest.xml').readAsStringSync();
    expect(manifest, contains('<manifest'));
    expect(manifest, isNot(contains('REQUEST_INSTALL_PACKAGES')));
  });
}
