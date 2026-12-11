import 'package:material_ui/material_ui.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:feohledger_mobile/l10n/app_localizations_delegates.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/main.dart';
import 'package:feohledger_mobile/widgets/bulk_action_bar.dart';

import '../support/real_fonts.dart';

/// The narrowest phone the app is laid out for, in logical pixels.
const _narrowWidth = 360.0;

/// The default text size, a common enlarged setting, and 200% (WCAG 1.4.4).
const _scales = [1.0, 1.3, 2.0];

/// Every shipped catalogue, `pt_BR` included.
const _locales = [
  Locale('en'),
  Locale('de'),
  Locale('es'),
  Locale('fr'),
  Locale('ja'),
  Locale('pt'),
  Locale('pt', 'BR'),
];

/// The two shapes the bar ships in: the invoice list's three actions, and the
/// exception queue's two, renamed resolve / dismiss.
enum _Shape { invoices, exceptions }

Widget _bar(_Shape shape) => Builder(
  builder: (context) {
    final l = AppLocalizations.of(context);
    return switch (shape) {
      _Shape.invoices => BulkActionBar(
        selectedCount: 2,
        onExport: () {},
        onStatusChange: () {},
        onDelete: () {},
      ),
      _Shape.exceptions => BulkActionBar(
        selectedCount: 2,
        onStatusChange: () {},
        statusLabel: l.exceptionActionResolve,
        onDelete: () {},
        deleteLabel: l.exceptionActionDismiss,
      ),
    };
  },
);

Future<void> _pumpNarrow(
  WidgetTester tester,
  Locale locale,
  double scale,
  _Shape shape,
) async {
  tester.view.devicePixelRatio = 1.0;
  tester.view.physicalSize = const Size(_narrowWidth, 800);
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    MaterialApp(
      theme: buildAppTheme(),
      locale: locale,
      localizationsDelegates: appLocalizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      builder: (context, child) => MediaQuery(
        data: MediaQuery.of(context)
            .copyWith(textScaler: TextScaler.linear(scale)),
        child: child!,
      ),
      home: Scaffold(
        body: const SizedBox.shrink(),
        bottomNavigationBar: _bar(shape),
      ),
    ),
  );
  await tester.pump();
}

void main() {
  setUpAll(loadRealRobotoFonts);

  // Issue: at 360dp the bar's own "N selected" was cut to "2 sel…", beside
  // the selection app bar that already states the count in full. Every text
  // the bar draws must now show whole, on one line, and every action keep a
  // 48dp target, in every catalogue at the default and an enlarged size.
  for (final shape in _Shape.values) {
    for (final locale in _locales) {
      for (final scale in _scales) {
        testWidgets(
          'the ${shape.name} bulk bar shows every label whole at 360dp, '
          '${locale.toLanguageTag()} at ${scale}x',
          (tester) async {
            await _pumpNarrow(tester, locale, scale, shape);
            expect(
              tester.takeException(),
              isNull,
              reason: 'the bar overflowed',
            );

            final bar = find.byType(BulkActionBar);
            final barRect = tester.getRect(bar);
            final texts = find.descendant(
              of: bar,
              matching: find.byType(RichText),
            );
            expect(texts, findsWidgets);
            for (final element in texts.evaluate()) {
              final p = element.renderObject! as RenderParagraph;
              final whole = p.text.toPlainText();
              expect(
                p.didExceedMaxLines,
                isFalse,
                reason: '"$whole" is cut short',
              );
              final needed = p.getMaxIntrinsicWidth(double.infinity);
              expect(
                needed,
                lessThanOrEqualTo(p.size.width + 0.5),
                reason:
                    '"$whole" needs ${needed.toStringAsFixed(1)}dp and got '
                    '${p.size.width.toStringAsFixed(1)}dp',
              );
              final rect = MatrixUtils.transformRect(
                p.getTransformTo(null),
                Offset.zero & p.size,
              );
              expect(
                rect.left >= barRect.left - 0.5 &&
                    rect.right <= barRect.right + 0.5,
                isTrue,
                reason: '"$whole" at $rect is drawn outside the bar $barRect',
              );
            }

            final buttons = find.descendant(
              of: bar,
              matching: find.byType(TextButton),
            );
            expect(buttons, findsNWidgets(shape == _Shape.invoices ? 3 : 2));
            for (final element in buttons.evaluate()) {
              final size = tester.getSize(find.byWidget(element.widget));
              expect(size.height, greaterThanOrEqualTo(48));
              expect(size.width, greaterThanOrEqualTo(48));
            }

            // The wrap is a fallback for long catalogues, not the norm: at
            // the default size English keeps every action on one row.
            if (locale == const Locale('en') && scale == 1.0) {
              final tops = {
                for (final element in buttons.evaluate())
                  tester.getTopLeft(find.byWidget(element.widget)).dy,
              };
              expect(tops, hasLength(1), reason: 'the actions wrapped');
            }
          },
        );
      }
    }
  }
}
