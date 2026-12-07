import 'dart:io';

import 'package:flutter/services.dart';

/// Loads the real Roboto faces from the Flutter SDK into the `Roboto` family
/// the Material theme asks for on Android, so a widget test measures text the
/// way a phone draws it.
///
/// Without this a test renders every glyph in the test font, a square one em
/// wide, which makes Latin text roughly twice its real width: a fit test would
/// fail labels that fit, and could never say which ones truly don't. Glyphs
/// Roboto lacks (Japanese) still fall back to the one-em squares, which is
/// the width full-width CJK glyphs really have.
///
/// The faces ship in the SDK's cache (`bin/cache/artifacts/material_fonts`),
/// the same artifacts `flutter build` bundles. A missing directory throws: a
/// fit test that silently measured the square font would prove nothing.
Future<void> loadRealRobotoFonts() async {
  final dir = _materialFontsDir();
  final loader = FontLoader('Roboto');
  for (final face in const [
    'Roboto-Regular.ttf',
    'Roboto-Medium.ttf',
    'Roboto-Bold.ttf',
  ]) {
    final bytes = File('${dir.path}/$face').readAsBytesSync();
    loader.addFont(Future.value(ByteData.sublistView(bytes)));
  }
  await loader.load();
}

Directory _materialFontsDir() {
  final candidates = <Directory>[
    if (Platform.environment['FLUTTER_ROOT'] case final root?)
      Directory('$root/bin/cache/artifacts/material_fonts'),
  ];
  // The test runner is `<sdk>/bin/cache/artifacts/engine/<platform>/
  // flutter_tester`: walk up from it to the artifacts directory.
  var dir = File(Platform.resolvedExecutable).parent;
  for (var i = 0; i < 6; i++) {
    candidates.add(Directory('${dir.path}/material_fonts'));
    dir = dir.parent;
  }
  for (final candidate in candidates) {
    if (File('${candidate.path}/Roboto-Medium.ttf').existsSync()) {
      return candidate;
    }
  }
  throw StateError(
    'Roboto not found in the Flutter SDK cache (looked in '
    '${candidates.map((d) => d.path).join(', ')}). Run `flutter precache`.',
  );
}
