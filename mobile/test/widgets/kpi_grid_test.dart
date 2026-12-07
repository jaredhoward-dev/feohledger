import 'package:flutter/rendering.dart';
import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:feohledger_mobile/widgets/kpi_card.dart';
import 'package:feohledger_mobile/widgets/kpi_grid.dart';

import '../support/layout_guard.dart';

// The Pay tab's four figures as a phone showed them cut in half.
List<KpiCard> _payCards() => const [
  KpiCard(title: 'Total Paid', value: r'$2,020.86', icon: Icons.check_circle),
  KpiCard(title: 'Pending', value: r'$0.00', icon: Icons.hourglass_bottom),
  KpiCard(
    title: 'Ready to Pay',
    value: '0',
    subtitle: '0 payments',
    icon: Icons.payments,
  ),
  KpiCard(title: 'Card Rebates', value: r'$0.00', icon: Icons.savings),
];

Widget _host(Widget child) => MaterialApp(
  home: Scaffold(
    body: SingleChildScrollView(
      padding: const EdgeInsets.all(12),
      child: child,
    ),
  ),
);

void main() {
  setUpAll(loadRoboto);

  for (final scale in phoneTextScales) {
    testWidgets('a KpiGrid shows every figure whole at text scale $scale', (
      tester,
    ) async {
      usePhone(tester, textScale: scale);
      await tester.pumpWidget(_host(KpiGrid(cards: _payCards())));

      expectNoClippedText(tester);
      // Each figure on one line: never broken across lines to fit a column.
      for (final value in [r'$2,020.86', r'$0.00', '0']) {
        for (final element in find.text(value).evaluate()) {
          final box = element.renderObject! as RenderBox;
          final lineHeight = tester
              .renderObject<RenderParagraph>(
                find.descendant(
                  of: find.byWidget(element.widget),
                  matching: find.byType(RichText),
                ),
              )
              .getMinIntrinsicHeight(double.infinity);
          expect(box.size.height, lessThanOrEqualTo(lineHeight + 0.5));
        }
      }
    });

    testWidgets('a lone KpiCard shows its figure whole at text scale $scale', (
      tester,
    ) async {
      usePhone(tester, textScale: scale);
      await tester.pumpWidget(
        _host(
          const KpiCard(
            title: 'Overdue',
            value: '12',
            subtitle: r'$1,234,567.89 · €12,345.00',
            icon: Icons.warning,
          ),
        ),
      );
      expectNoClippedText(tester);
    });
  }

  testWidgets('two figures that fit share a row; the row is one height', (
    tester,
  ) async {
    usePhone(tester, textScale: 1.0);
    await tester.pumpWidget(_host(KpiGrid(cards: _payCards())));

    final paid = tester.getRect(find.byType(KpiCard).at(0));
    final pending = tester.getRect(find.byType(KpiCard).at(1));
    final queue = tester.getRect(find.byType(KpiCard).at(2));
    final rebates = tester.getRect(find.byType(KpiCard).at(3));
    expect(paid.top, pending.top);
    expect(paid.height, pending.height);
    // The row holding a subtitle is taller, and both its cards match it.
    expect(queue.top, rebates.top);
    expect(queue.height, rebates.height);
    expect(queue.height, greaterThan(paid.height));
  });

  testWidgets('at 2x text the cards stack one to a row instead of shrinking', (
    tester,
  ) async {
    usePhone(tester, textScale: 2.0);
    await tester.pumpWidget(_host(KpiGrid(cards: _payCards())));

    final tops = [
      for (var i = 0; i < 4; i++) tester.getRect(find.byType(KpiCard).at(i)).top,
    ];
    expect(tops.toSet(), hasLength(4));
    final value = tester.widget<Text>(find.text(r'$2,020.86'));
    expect(value.style!.fontSize, 24);
  });

  // The guard itself: the layout the Pay tab shipped with must fail it, or
  // the screen tests built on it prove nothing.
  testWidgets('the guard catches a fixed-aspect grid cutting a figure', (
    tester,
  ) async {
    usePhone(tester, textScale: 1.0);
    await tester.pumpWidget(
      _host(
        GridView.count(
          crossAxisCount: 2,
          shrinkWrap: true,
          physics: const NeverScrollableScrollPhysics(),
          mainAxisSpacing: 8,
          crossAxisSpacing: 8,
          childAspectRatio: 2.4,
          children: _payCards(),
        ),
      ),
    );
    // The old layout overflowed its 68dp tiles (a RenderFlex error in debug,
    // a clipped figure on a release phone).
    final overflow = tester.takeException();
    expect(overflow, isNotNull);
    expect(() => expectNoClippedText(tester), throwsA(isA<TestFailure>()));
  });
}
