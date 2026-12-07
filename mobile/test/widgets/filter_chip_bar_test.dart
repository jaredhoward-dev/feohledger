import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:feohledger_mobile/widgets/filter_chip_bar.dart';

import '../support/layout_guard.dart';

const _labels = ['All', 'Overdue', 'New', 'Pending', 'Review', 'Approved'];

List<Widget> _chips() => [
  for (final label in _labels)
    Padding(
      padding: const EdgeInsets.symmetric(horizontal: 4),
      child: FilterChip(
        label: Text(label),
        selected: label == 'All',
        onSelected: (_) {},
      ),
    ),
];

Widget _host(Widget bar) => MaterialApp(
  home: Scaffold(
    body: Column(
      children: [
        bar,
        const Expanded(child: Placeholder()),
      ],
    ),
  ),
);

void main() {
  setUpAll(loadRoboto);

  for (final scale in phoneTextScales) {
    testWidgets('every chip label is whole at text scale $scale', (
      tester,
    ) async {
      usePhone(tester, textScale: scale);
      await tester.pumpWidget(_host(FilterChipBar(children: _chips())));

      expectNoClippedText(tester);
      // The bar is as tall as its chips, never less than the 48dp target.
      final bar = tester.getSize(find.byType(FilterChipBar)).height;
      final chip = tester.getSize(find.byType(FilterChip).first).height;
      expect(bar, greaterThanOrEqualTo(48));
      expect(bar, greaterThanOrEqualTo(chip));
    });
  }

  testWidgets('the chips scroll sideways when they do not all fit', (
    tester,
  ) async {
    usePhone(tester, textScale: 2.0);
    await tester.pumpWidget(_host(FilterChipBar(children: _chips())));

    expect(find.text('Approved'), findsOneWidget);
    await tester.drag(find.byType(FilterChipBar), const Offset(-2000, 0));
    await tester.pump();
    expect(
      tester.getRect(find.text('Approved')).right,
      lessThanOrEqualTo(phoneSize.width),
    );
  });

  // The guard itself: the fixed-height bar the six list screens shipped must
  // fail it at a large text size, or the passes above prove nothing.
  testWidgets('the guard catches a 48dp bar cutting a chip label', (
    tester,
  ) async {
    usePhone(tester, textScale: 2.0);
    await tester.pumpWidget(
      _host(
        SizedBox(
          height: 48,
          child: ListView(
            scrollDirection: Axis.horizontal,
            padding: const EdgeInsets.symmetric(horizontal: 12),
            children: _chips(),
          ),
        ),
      ),
    );
    tester.takeException();
    expect(() => expectNoClippedText(tester), throwsA(isA<TestFailure>()));
  });
}
