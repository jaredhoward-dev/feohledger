import 'dart:io';

import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';

/// A small phone in logical pixels: a Galaxy S24 is 360dp wide, the narrowest
/// width this app is held to. The KPI cards on the Pay tab were cut in half
/// at exactly this size, at the default text scale.
const Size phoneSize = Size(360, 780);

/// The text scales every layout guard runs at: the default, a common
/// "large" setting, and the largest Android offers by default (WCAG 1.4.4
/// asks for 200% without loss of content).
const List<double> phoneTextScales = [1.0, 1.3, 2.0];

/// Loads the SDK's own Roboto as the `Roboto` family, the face Material
/// draws Android text in, so the guards measure the glyphs a phone draws.
/// Without it every glyph is the test font's 1em square: wider than Roboto
/// (so two cards that fit side by side on a phone stack in a test) and
/// shorter (so a box a line too short on a phone can pass). Call it from
/// `setUpAll`; it is global to the test file from then on.
///
/// The fonts ship in every Flutter SDK (`bin/cache/artifacts/material_fonts`)
/// and `flutter test` names the SDK in `FLUTTER_ROOT`. Missing either is a
/// broken toolchain, so it fails rather than falling back to the test font.
Future<void> loadRoboto() async {
  final root = Platform.environment['FLUTTER_ROOT'];
  if (root == null) {
    throw StateError('FLUTTER_ROOT is not set: run this under `flutter test`');
  }
  final dir = '$root/bin/cache/artifacts/material_fonts';
  final loader = FontLoader('Roboto');
  for (final face in ['Regular', 'Medium', 'Bold']) {
    final file = File('$dir/Roboto-$face.ttf');
    if (!file.existsSync()) throw StateError('missing ${file.path}');
    loader.addFont(
      file.readAsBytes().then((b) => ByteData.sublistView(b)),
    );
  }
  await loader.load();
}

/// Sizes the test view to [phoneSize] and sets the system text scale to
/// [textScale], both undone when the test ends. `MaterialApp` reads the scale
/// from the view, so the screen under test sees it exactly as it would see a
/// phone's font-size setting; no host widget needs to change.
void usePhone(WidgetTester tester, {required double textScale}) {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = phoneSize;
  tester.platformDispatcher.textScaleFactorTestValue = textScale;
  addTearDown(() {
    tester.view.resetPhysicalSize();
    tester.view.resetDevicePixelRatio();
    tester.platformDispatcher.clearTextScaleFactorTestValue();
  });
}

/// Fails if any text on screen is hidden: an overflow error was raised, or a
/// visible `Text` is cut off. A cut-off text is one that is
///
/// * shorter than its own lines need (a fixed-height box gave it less height
///   than the text takes, so lines below the cut are not drawn), or
/// * cut by a clipping ancestor (a `Card`'s clip, a `ClipRRect`, the cross
///   axis of a scroll view): the text's box reaches past the box that clips
///   it. Overflow along a scroll view's own axis is not a clip, it is the
///   part of the list you scroll to, so the walk stops at the first one.
///
/// A `Text` with `maxLines` and an ellipsis is truncated on purpose, visibly,
/// and is not reported; one whose extra lines are clipped without an
/// ellipsis is. Golden-free: it reads the render tree, so it works on any
/// screen without a reference image.
void expectNoClippedText(WidgetTester tester) {
  expect(
    tester.takeException(),
    isNull,
    reason: 'an exception (often a RenderFlex overflow) was raised',
  );
  final problems = [
    for (final element in find.byType(RichText).evaluate())
      ?_clipProblem(element.renderObject),
  ];
  expect(problems, isEmpty, reason: 'text is hidden on a 360dp phone');
}

/// The same check on exactly one `Text`: the one [finder] names, which must
/// be on screen. Use it to pin the figure a fix was for, so the assertion
/// cannot pass by finding the same string somewhere else.
void expectTextWhole(WidgetTester tester, Finder finder) {
  expect(finder, findsOneWidget);
  final paragraph = tester.renderObject(
    find.descendant(of: finder, matching: find.byType(RichText)).first,
  );
  expect(
    _clipProblem(paragraph),
    isNull,
    reason: 'this figure is cut off on a 360dp phone',
  );
}

String? _clipProblem(RenderObject? paragraph) {
  if (paragraph is! RenderParagraph || !paragraph.hasSize) return null;
  if (!paragraph.attached || paragraph.size.isEmpty) return null;
  final label = _describe(paragraph);

  final needed = paragraph.getMaxIntrinsicHeight(paragraph.size.width);
  if (needed > paragraph.size.height + 0.5) {
    return '$label is ${paragraph.size.height.toStringAsFixed(1)}dp tall but '
        'its lines need ${needed.toStringAsFixed(1)}dp';
  }
  if (paragraph.didExceedMaxLines &&
      paragraph.overflow != TextOverflow.ellipsis &&
      paragraph.overflow != TextOverflow.fade) {
    return '$label has more lines than maxLines and no ellipsis';
  }

  final rect = _globalRect(paragraph);
  RenderObject? node = paragraph.parent;
  while (node != null) {
    if (node is RenderAbstractViewport) {
      if (node is! RenderBox) return null;
      // Only the cross axis clips; the main axis scrolls.
      final viewport = _globalRect(node as RenderBox);
      // Both viewport kinds (a sliver list's and a SingleChildScrollView's,
      // whose render object is private) expose their scroll direction.
      final axis = axisDirectionToAxis(
        (node as dynamic).axisDirection as AxisDirection,
      );
      final cut = axis == Axis.vertical
          ? rect.left < viewport.left - 0.5 ||
                rect.right > viewport.right + 0.5
          : rect.top < viewport.top - 0.5 ||
                rect.bottom > viewport.bottom + 0.5;
      return cut ? '$label is clipped across a scroll view' : null;
    }
    if (node is RenderBox && node.hasSize && _clips(node)) {
      final bounds = _globalRect(node);
      if (rect.top < bounds.top - 0.5 ||
          rect.bottom > bounds.bottom + 0.5 ||
          rect.left < bounds.left - 0.5 ||
          rect.right > bounds.right + 0.5) {
        return '$label (${_fmt(rect)}) is clipped by '
            '${node.runtimeType} (${_fmt(bounds)})';
      }
    }
    node = node.parent;
  }
  return null;
}

bool _clips(RenderBox box) => switch (box) {
  RenderClipRect(:final clipBehavior) ||
  RenderClipRRect(:final clipBehavior) ||
  RenderClipOval(:final clipBehavior) ||
  RenderClipPath(:final clipBehavior) ||
  RenderPhysicalModel(:final clipBehavior) ||
  RenderPhysicalShape(:final clipBehavior) => clipBehavior != Clip.none,
  _ => false,
};

Rect _globalRect(RenderBox box) =>
    MatrixUtils.transformRect(box.getTransformTo(null), Offset.zero & box.size);

String _describe(RenderParagraph p) {
  final text = p.text.toPlainText();
  final short = text.length > 40 ? '${text.substring(0, 40)}…' : text;
  return 'Text "$short"';
}

String _fmt(Rect r) =>
    '${r.left.toStringAsFixed(0)},${r.top.toStringAsFixed(0)} '
    '${r.width.toStringAsFixed(0)}x${r.height.toStringAsFixed(0)}';

/// [expectNoClippedText] over the whole of a scrolling screen, not just the
/// first screenful: a lazy list builds only what is in view, so the check
/// runs, the screen is dragged up by most of its height the way a thumb would
/// (so a `NestedScrollView` moves its header and its list together), and it
/// runs again until nothing moves. [scrollable] is where the drag starts; it
/// defaults to the first vertical scroll view on screen.
Future<void> expectNoClippedTextWhileScrolling(
  WidgetTester tester, {
  Finder? scrollable,
}) async {
  final vertical = find.byWidgetPredicate(
    (w) => w is Scrollable && w.axisDirection == AxisDirection.down,
  );
  final target = scrollable ?? vertical.first;
  double offsets() => [
    for (final e in vertical.evaluate())
      if (e is StatefulElement && e.state is ScrollableState)
        (e.state as ScrollableState).position.pixels,
  ].fold(0.0, (a, b) => a + b);

  for (var guard = 0; guard < 50; guard++) {
    expectNoClippedText(tester);
    final before = offsets();
    final height = tester.getSize(target).height;
    await tester.dragFrom(
      tester.getCenter(target),
      Offset(0, -height * 0.6),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 500));
    if ((offsets() - before).abs() < 1) return;
  }
  fail('the screen kept growing while it was scrolled');
}
