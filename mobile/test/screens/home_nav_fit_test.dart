import 'dart:convert';

import 'package:material_ui/material_ui.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

import 'package:feohledger_mobile/api/api_client.dart';
import 'package:feohledger_mobile/l10n/app_localizations_delegates.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/main.dart';
import 'package:feohledger_mobile/screens/approvals_tab_screen.dart';
import 'package:feohledger_mobile/screens/home_screen.dart';
import 'package:feohledger_mobile/screens/invoices_screen.dart';
import 'package:feohledger_mobile/screens/payment_queue_screen.dart';
import 'package:feohledger_mobile/services/offline_store.dart';
import 'package:feohledger_mobile/stores/auth_store.dart';
import 'package:feohledger_mobile/stores/exception_store.dart';
import 'package:feohledger_mobile/stores/invoice_store.dart';
import 'package:feohledger_mobile/stores/payment_queue_store.dart';
import 'package:feohledger_mobile/stores/payment_store.dart';

import '../support/real_fonts.dart';
import '../support/role_permissions.dart';

/// The narrowest phone the app is laid out for, in logical pixels.
const _narrowWidth = 360.0;

/// The text sizes pinned: the default and a common enlarged setting.
const _scales = [1.0, 1.3];

/// How much of a row's left the capture button must leave uncovered: the
/// 16dp list margin and a 48dp avatar-or-checkbox column, at the least, so a
/// row stays identifiable (and tappable) beside it.
const _fabMinLeftClearance = 64.0;

/// The least visible space between two neighbouring bottom-bar labels.
///
/// 8dp: the Material 3 spacing unit, and twice the 4dp each tab keeps at its
/// own edge. Below it, at a glance (and to a reader who magnifies only
/// part of the screen), two labels run together as one phrase.
const _minLabelGap = 8.0;

/// The horizontal span the glyphs of [text] actually cover, in global
/// coordinates — not its layout box, which can be wider than the words.
({double left, double right}) _glyphExtent(WidgetTester tester, Finder text) {
  final paragraph = tester.renderObject<RenderParagraph>(text);
  final boxes = paragraph.getBoxesForSelection(
    TextSelection(
      baseOffset: 0,
      extentOffset: paragraph.text.toPlainText().length,
    ),
  );
  final origin = paragraph.localToGlobal(Offset.zero);
  return (
    left: origin.dx + boxes.map((b) => b.left).reduce((a, b) => a < b ? a : b),
    right:
        origin.dx + boxes.map((b) => b.right).reduce((a, b) => a > b ? a : b),
  );
}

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

/// Fails when [text]'s paragraph does not show its whole string on one line
/// inside [bounds]: ellipsised or cut by a line limit, wrapped onto a second
/// line, or drawn past the edge of its tab or of the screen.
void expectFitsOnOneLine(
  WidgetTester tester,
  Finder text,
  Rect bounds,
  String reason,
) {
  final paragraph = tester.renderObject<RenderParagraph>(text);
  final whole = paragraph.text.toPlainText();
  expect(
    paragraph.didExceedMaxLines,
    isFalse,
    reason: '$reason: "$whole" is truncated',
  );
  // The width the whole string needs on one line, against the width it got.
  final needed = paragraph.getMaxIntrinsicWidth(double.infinity);
  expect(
    needed,
    lessThanOrEqualTo(paragraph.size.width + 0.5),
    reason:
        '$reason: "$whole" needs ${needed.toStringAsFixed(1)}dp and got '
        '${paragraph.size.width.toStringAsFixed(1)}dp, so it wraps',
  );
  final rect = tester.getRect(text);
  expect(
    rect.left >= bounds.left - 0.5 && rect.right <= bounds.right + 0.5,
    isTrue,
    reason: '$reason: "$whole" at $rect is drawn outside its tab $bounds',
  );
}

/// Pumps [home] at [_narrowWidth] in [locale] at text [scale].
Future<void> _pumpNarrow(
  WidgetTester tester,
  Locale locale,
  double scale,
  Widget home,
) async {
  tester.view.devicePixelRatio = 1.0;
  tester.view.physicalSize = const Size(_narrowWidth, 800);
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    MaterialApp(
      // The app's own theme, as `main.dart` builds it: what ships is what
      // is measured.
      theme: buildAppTheme(),
      locale: locale,
      localizationsDelegates: appLocalizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      builder: (context, child) => MediaQuery(
        data: MediaQuery.of(context)
            .copyWith(textScaler: TextScaler.linear(scale)),
        child: child!,
      ),
      home: home,
    ),
  );
  await tester.pump();
}

/// Checks each of [labels] fits on one line inside the [Tab] or segment
/// ([cell]) that holds it.
void _expectCellsFit(
  WidgetTester tester,
  Type cell,
  List<String> labels,
  String reason,
) {
  for (final label in labels) {
    final text = find.descendant(
      of: find.byType(cell),
      matching: find.text(label),
    );
    expect(text, findsOneWidget, reason: '$reason: $label');
    final holder = find.ancestor(of: text, matching: find.byType(cell)).first;
    expectFitsOnOneLine(tester, text, tester.getRect(holder), reason);
  }
}

void main() {
  setUpAll(() async {
    await loadRealRobotoFonts();
    OfflineStore.instance.debugUseMemory();
  });

  setUp(() async {
    InvoiceStore.instance.reset();
    ExceptionStore.instance.reset();
    PaymentQueueStore.instance.reset();
    PaymentStore.instance.reset();
    await OfflineStore.instance.clear();
    FlutterSecureStorage.setMockInitialValues({});
  });

  // The bottom bar at its fullest (an admin, AP manager or CFO): five tabs
  // share 360dp, about 72dp each. A label that cannot fit is fixed with a
  // shorter correct translation of the TAB label — never by shrinking the
  // text, clipping it, or loosening this test.
  for (final locale in _locales) {
    for (final scale in _scales) {
      testWidgets('the five-tab bar fits at ${_narrowWidth.toInt()}dp, '
          '$locale, text x$scale', (tester) async {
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
              bottomNavigationBar: HomeNavBar(
                tabs: HomeTab.values,
                selectedIndex: 0,
                onSelected: (_) {},
              ),
            ),
          ),
        );
        await tester.pump();
        // A RenderFlex overflow is reported as an exception.
        expect(tester.takeException(), isNull);

        final l = AppLocalizations.of(tester.element(find.byType(HomeNavBar)));
        final labels = [
          l.navHome,
          l.navInvoices,
          l.navApprovals,
          l.navPay,
          l.navMore,
        ];
        final destinations = find.byType(NavigationDestination);
        expect(destinations, findsNWidgets(labels.length));

        for (var i = 0; i < labels.length; i++) {
          final destination = destinations.at(i);
          final label = find.descendant(
            of: destination,
            matching: find.text(labels[i]),
          );
          expect(label, findsOneWidget, reason: labels[i]);
          expectFitsOnOneLine(
            tester,
            label,
            tester.getRect(destination),
            '$locale x$scale',
          );
          // Each tab is a full-size touch target.
          final size = tester.getSize(destination);
          expect(size.width, greaterThanOrEqualTo(48));
          expect(size.height, greaterThanOrEqualTo(48));
        }

        // Neighbouring labels must read as separate words, not one phrase:
        // fitting its own tab is not enough when two full-width labels meet
        // at the shared edge (German "Freigabe Bezahlen" did).
        final extents = [
          for (var i = 0; i < labels.length; i++)
            _glyphExtent(
              tester,
              find.descendant(
                of: destinations.at(i),
                matching: find.text(labels[i]),
              ),
            ),
        ];
        for (var i = 0; i + 1 < extents.length; i++) {
          final gap = extents[i + 1].left - extents[i].right;
          expect(
            gap,
            greaterThanOrEqualTo(_minLabelGap),
            reason: '$locale x$scale: "${labels[i]}" and "${labels[i + 1]}" '
                'are ${gap.toStringAsFixed(1)}dp apart',
          );
        }
      });
    }
  }

  // Pay's three tabs share the 360dp bar: about 88dp of label each.
  for (final locale in _locales) {
    for (final scale in _scales) {
      testWidgets("Pay's Queue / Runs / History tabs fit at "
          '${_narrowWidth.toInt()}dp, $locale, text x$scale', (tester) async {
        // Every read fails: the tab bar is drawn regardless.
        ApiClient().debugConfigure(
          client: MockClient((_) async => http.Response('nope', 404)),
        );
        await _pumpNarrow(
          tester,
          locale,
          scale,
          const PaymentQueueScreen(tabRoot: true),
        );
        await tester.pump(const Duration(milliseconds: 50));
        expect(tester.takeException(), isNull);

        final l = AppLocalizations.of(
          tester.element(find.byType(PaymentQueueScreen)),
        );
        _expectCellsFit(tester, Tab, [
          l.payTabQueue,
          l.payTabRuns,
          l.payTabHistory,
        ], '$locale x$scale');
      });
    }
  }

  // The Approvals tab's two segments, each half of the bar's width, each
  // carrying its count at the widest it can display ("99+": both counts are
  // over the cap here).
  for (final locale in _locales) {
    for (final scale in _scales) {
      testWidgets('the To approve / Exceptions segments fit at '
          '${_narrowWidth.toInt()}dp with 99+ counts, $locale, '
          'text x$scale', (tester) async {
        ApiClient().debugConfigure(
          client: MockClient((req) async {
            if (req.url.path == '/api/exceptions/summary') {
              return _json({
                'open': 1000,
                'escalated': 200,
                'resolved': 0,
                'dismissed': 0,
              });
            }
            if (req.url.path == '/api/invoices') {
              return _json({'items': <Object>[], 'total': 150});
            }
            // The To approve count is this response's own total
            // (InvoiceStore.awaitingDecisionCount), the one the Home row's
            // money comes with.
            if (req.url.path == '/api/invoices/counts') {
              return _json({
                'counts': {'ready_for_review': 150},
                'total': 150,
                'totals': [
                  {'currency': 'USD', 'amount': 4310.0, 'count': 150},
                ],
              });
            }
            if (req.url.path == '/api/auth/login') {
              return _json({'access_token': 'tok'});
            }
            if (req.url.path == '/api/auth/me') {
              return _json({
                'id': 'u1',
                'email': 'a@acme.com',
                'full_name': 'A',
                'organization_id': 'o1',
                'roles': ['admin'],
                'permissions': systemRolePermissions(['admin']),
              });
            }
            return _json({'items': <Object>[], 'total': 0});
          }),
        );
        expect(
          (await AuthStore.instance.login(
            'a@acme.com',
            'pw',
            'acme',
          )).isSuccess,
          isTrue,
        );
        addTearDown(AuthStore.instance.reset);

        await _pumpNarrow(tester, locale, scale, const ApprovalsTabScreen());
        await ExceptionStore.instance.refreshUnresolvedTotal();
        for (var i = 0; i < 4; i++) {
          await tester.pump(const Duration(milliseconds: 50));
        }
        expect(tester.takeException(), isNull);

        final l = AppLocalizations.of(
          tester.element(find.byType(ApprovalsTabScreen)),
        );
        final onStage = find
            .byType(SegmentedButton<ApprovalsSegment>)
            .hitTestable();
        expect(onStage, findsOneWidget);
        for (final label in [
          l.approvalsSegmentToApprove,
          l.approvalsSegmentExceptions,
        ]) {
          final text = find.descendant(of: onStage, matching: find.text(label));
          expect(text, findsOneWidget, reason: label);
          final segment = tester.getRect(
            find.ancestor(of: text, matching: find.byType(TextButton)).first,
          );
          expectFitsOnOneLine(tester, text, segment, '$locale x$scale');
          expect(segment.height, greaterThanOrEqualTo(40));
        }
        for (final name in ['toApprove', 'exceptions']) {
          final count = find.byKey(ValueKey('approvals-segment-count-$name'));
          final text = find.descendant(of: count, matching: find.text('99+'));
          expect(text, findsOneWidget, reason: name);
          final segment = tester.getRect(
            find.ancestor(of: count, matching: find.byType(TextButton)).first,
          );
          expectFitsOnOneLine(tester, text, segment, '$locale x$scale $name');
        }
      });
    }
  }

  // The Invoices capture button: an extended FAB, bottom right over the list.
  // It may be wide, but its label must fit on one line, and it must leave the
  // left of every row clear — a vendor name is never wholly under it.
  for (final locale in _locales) {
    for (final scale in _scales) {
      testWidgets('the capture button fits at ${_narrowWidth.toInt()}dp, '
          '$locale, text x$scale', (tester) async {
        ApiClient().debugConfigure(
          client: MockClient((req) async {
            if (req.url.path == '/api/auth/login') {
              return _json({'access_token': 'tok'});
            }
            if (req.url.path == '/api/auth/me') {
              return _json({
                'id': 'u1',
                'email': 'a@acme.com',
                'full_name': 'A',
                'organization_id': 'o1',
                'roles': ['ap_clerk'],
                'permissions': <String>[],
              });
            }
            return _json({'items': <Object>[], 'total': 0});
          }),
        );
        expect(
          (await AuthStore.instance.login('a@acme.com', 'pw', 'acme'))
              .isSuccess,
          isTrue,
        );
        addTearDown(AuthStore.instance.reset);

        await _pumpNarrow(tester, locale, scale, const InvoicesScreen());
        await tester.pump(const Duration(milliseconds: 50));
        expect(tester.takeException(), isNull);

        final l = AppLocalizations.of(
          tester.element(find.byType(InvoicesScreen)),
        );
        final fab = find.byKey(const ValueKey('invoices-capture-fab'));
        final rect = tester.getRect(fab);
        final label = find.descendant(
          of: fab,
          matching: find.text(l.invoicesCaptureInvoiceLabel),
        );
        expect(label, findsOneWidget);
        expectFitsOnOneLine(tester, label, rect, '$locale x$scale');
        expect(rect.left, greaterThanOrEqualTo(0));
        expect(rect.right, lessThanOrEqualTo(_narrowWidth));
        expect(rect.height, greaterThanOrEqualTo(48));
        expect(
          rect.left,
          greaterThanOrEqualTo(_fabMinLeftClearance),
          reason: '$locale x$scale: the button is ${rect.width}dp wide and '
              'covers the row from ${rect.left}dp',
        );
      });
    }
  }
}


http.Response _json(Object body) => http.Response(
  jsonEncode(body),
  200,
  headers: {'content-type': 'application/json'},
);
