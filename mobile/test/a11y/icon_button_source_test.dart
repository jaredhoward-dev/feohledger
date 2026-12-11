import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

/// Source guard for #846: an icon-only button is built by `LabelledIconButton`
/// (`lib/widgets/labelled_icon_button.dart`) and nowhere else.
///
/// A bare `IconButton(tooltip: ...)` is named only by its tooltip, and the
/// old `Semantics(label:, button: true, child: IconButton(...))` wrapper put
/// the name on a separate node that does nothing. `LabelledIconButton` puts
/// the name, the tap action and the state on the button's own node. The
/// screen-level half of the guard is `namedTapTargetGuideline`
/// (`test/support/named_tap_targets.dart`), run on every screen
/// `accessibility_test.dart` pumps; this half also covers screens that test
/// never reaches.
///
/// Comments are stripped before matching, so prose may name `IconButton`.
void main() {
  // The one file allowed to construct an IconButton, and why.
  const allowed = {
    'lib/widgets/labelled_icon_button.dart':
        'the shared widget itself: it builds the IconButton with the label '
        'on the icon and the tooltip kept out of semantics',
  };

  final files =
      Directory('lib')
          .listSync(recursive: true)
          .whereType<File>()
          .where((f) => f.path.endsWith('.dart'))
          .where((f) => !f.path.contains('/l10n/gen/'))
          .toList()
        ..sort((a, b) => a.path.compareTo(b.path));

  String stripComments(String src) => src
      .replaceAll(RegExp(r'/\*[\s\S]*?\*/'), '')
      .split('\n')
      .map((line) {
        final i = line.indexOf('//');
        return i < 0 ? line : line.substring(0, i);
      })
      .join('\n');

  int lineOf(String src, int offset) =>
      '\n'.allMatches(src.substring(0, offset)).length + 1;

  // `IconButton(`, `IconButton.filled(` etc., but not `LabelledIconButton(`
  // or the `IconButton.styleFrom(` style helper.
  final bareIconButton = RegExp(
    r'(?<![A-Za-z0-9_])IconButton(\.(filled|filledTonal|outlined))?\s*\(',
  );
  // An icon-only FAB; the extended one is named by its visible words.
  final iconOnlyFab = RegExp(
    r'(?<![A-Za-z0-9_])FloatingActionButton(\.(small|large))?\s*\(',
  );
  final popupMenu = RegExp(r'(?<![A-Za-z0-9_])PopupMenuButton(<[^>]*>)?\s*\(');

  test('no IconButton is built outside LabelledIconButton', () {
    final offenders = <String>[];
    for (final file in files) {
      final path = file.path.replaceAll('\\', '/');
      if (allowed.containsKey(path)) continue;
      final src = stripComments(file.readAsStringSync());
      for (final m in bareIconButton.allMatches(src)) {
        offenders.add('$path:${lineOf(src, m.start)}');
      }
    }
    expect(
      offenders,
      isEmpty,
      reason:
          'Build icon-only buttons with LabelledIconButton '
          '(lib/widgets/labelled_icon_button.dart): it puts the label on the '
          'tappable node. Offenders: ${offenders.join(', ')}',
    );
  });

  test('no icon-only FloatingActionButton', () {
    final offenders = <String>[];
    for (final file in files) {
      final src = stripComments(file.readAsStringSync());
      for (final m in iconOnlyFab.allMatches(src)) {
        offenders.add('${file.path}:${lineOf(src, m.start)}');
      }
    }
    expect(
      offenders,
      isEmpty,
      reason:
          'Use FloatingActionButton.extended, whose visible words are its '
          'name. Offenders: ${offenders.join(', ')}',
    );
  });

  test('every PopupMenuButton names itself on its own node', () {
    final offenders = <String>[];
    for (final file in files) {
      final src = stripComments(file.readAsStringSync());
      for (final m in popupMenu.allMatches(src)) {
        // The argument list, up to the matching close paren.
        var depth = 0;
        var end = m.end - 1;
        for (var i = m.end - 1; i < src.length; i++) {
          if (src[i] == '(') depth++;
          if (src[i] == ')' && --depth == 0) {
            end = i;
            break;
          }
        }
        final args = src.substring(m.end, end);
        if (!args.contains('LabelledIconButton.labelledGlyph(') &&
            !args.contains('child:')) {
          offenders.add('${file.path}:${lineOf(src, m.start)}');
        }
      }
    }
    expect(
      offenders,
      isEmpty,
      reason:
          'Give an icon PopupMenuButton `icon: LabelledIconButton.'
          "labelledGlyph(label, icon)` and `tooltip: ''` inside a "
          '`Tooltip(excludeFromSemantics: true)` (payment_queue_screen '
          '_runMenu), or a `child:` with visible words. '
          'Offenders: ${offenders.join(', ')}',
    );
  });

  test('the allowlist names files that still exist', () {
    for (final path in allowed.keys) {
      expect(File(path).existsSync(), isTrue, reason: path);
    }
  });
}
