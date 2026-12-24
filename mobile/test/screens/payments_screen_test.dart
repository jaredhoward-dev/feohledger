import 'dart:async';
import 'dart:convert';

import 'package:material_ui/material_ui.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

import 'package:feohledger_mobile/api/api_client.dart';
import 'package:feohledger_mobile/l10n/app_localizations_delegates.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/screens/payments_screen.dart';
import 'package:feohledger_mobile/services/offline_store.dart';
import 'package:feohledger_mobile/stores/payment_store.dart';
import 'package:feohledger_mobile/utils/format_locale.dart';

import '../support/layout_guard.dart';

/// The history list is a page of the Pay tab's tab view, with no scaffold of
/// its own: the test hosts it in one, as `PaymentQueueScreen` does.
Widget _localized(Widget page) => MaterialApp(
      localizationsDelegates: appLocalizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: Scaffold(body: page),
    );

http.Response _list(List<Map<String, dynamic>> items) => http.Response(
      jsonEncode({'payments': items}),
      200,
      headers: {'content-type': 'application/json'},
    );

Map<String, dynamic> _paymentJson(
  String id, {
  // A number or the decimal string the backend actually sends (`MoneyAmount`).
  Object amount = 1250.50,
  String method = 'ach',
  String status = 'completed',
  String? reference = 'REF-001',
  // `PaymentResponse.currency` joins the invoice's code through, so a fixture
  // omitting it describes a payment whose invoice carries none. `null` models
  // exactly that (a legacy row), which is the case that must render bare.
  Object? currency = 'USD',
  String? failureCode,
  Map<String, dynamic> extra = const {},
}) =>
    {
      'id': id,
      'invoice_id': 'inv-$id',
      'amount': amount,
      'currency': ?currency,
      'method': method,
      'status': status,
      'reference': reference,
      'created_at': '2026-01-01T12:00:00',
      'failure_code': ?failureCode,
      ...extra,
    };

const _usdFigure = {
  'usd_reported_amount': '2190.00',
  'usd_reported_rate_source': 'Bank of Canada daily rate',
  'usd_reported_as_of': '2026-07-01',
  'usd_reported_at': '2026-07-02T10:00:00Z',
};

/// Pumps fixed bounded frames until [finder] appears (or the budget runs out),
/// so the screen's fetch resolves and the loading spinner leaves the tree.
/// Never use pumpAndSettle here — a CircularProgressIndicator animates forever.
Future<void> _pumpUntil(WidgetTester tester, Finder finder) async {
  for (var i = 0; i < 20 && finder.evaluate().isEmpty; i++) {
    await tester.pump(const Duration(milliseconds: 50));
  }
}

void main() {
  setUpAll(() {
    OfflineStore.instance.debugUseMemory();
  });

  setUp(() async {
    FlutterSecureStorage.setMockInitialValues({});
    ApiClient().debugConfigure();
    // The store is a process-lifetime singleton: without this, one test's
    // rows (or cached copy) would be on screen when the next one starts.
    PaymentStore.instance.reset();
    await OfflineStore.instance.clear();
  });

  testWidgets('shows a loading spinner while the fetch is in flight',
      (tester) async {
    // Hold the response open so the screen stays in its loading state.
    final completer = Completer<http.Response>();
    ApiClient().debugConfigure(
      client: MockClient((req) async => completer.future),
    );

    await tester.pumpWidget(_localized(const PaymentsScreen()));
    await tester.pump();

    expect(find.byType(CircularProgressIndicator), findsOneWidget);

    // Resolve the fetch before the test ends so no Timer/ticker is left pending.
    completer.complete(_list([]));
    await _pumpUntil(tester, find.text('No payments'));
  });

  // A page of the Pay tab, under the Pay screen's own bar and tabs: an app
  // bar here would stack a second one inside the tab view.
  testWidgets('draws no app bar of its own', (tester) async {
    ApiClient().debugConfigure(
      client: MockClient((req) async => _list([])),
    );

    await tester.pumpWidget(_localized(const PaymentsScreen()));
    await _pumpUntil(tester, find.text('No payments'));

    expect(find.byType(AppBar), findsNothing);
  });

  testWidgets('renders an empty state when there are no payments',
      (tester) async {
    ApiClient().debugConfigure(
      client: MockClient((req) async => _list([])),
    );

    await tester.pumpWidget(_localized(const PaymentsScreen()));
    await _pumpUntil(tester, find.text('No payments'));

    expect(find.text('No payments'), findsOneWidget);
    expect(find.byType(ListTile), findsNothing);
  });

  testWidgets('renders a list tile per payment with formatted amount',
      (tester) async {
    ApiClient().debugConfigure(
      client: MockClient((req) async => _list([
            _paymentJson('1', amount: 1250.50, reference: 'REF-001'),
            _paymentJson('2', amount: 99.00, reference: 'REF-002'),
          ])),
    );

    await tester.pumpWidget(_localized(const PaymentsScreen()));
    await _pumpUntil(tester, find.byType(ListTile));

    expect(find.byType(ListTile), findsNWidgets(2));
    expect(find.text(r'$1,250.50'), findsOneWidget);
    expect(find.text(r'$99.00'), findsOneWidget);
  });

  testWidgets('renders each payment in the currency its own invoice carries',
      (tester) async {
    // A payment is denominated in its invoice's currency, and one tenant's
    // history mixes them. The screen used to run every row through a
    // module-level `NumberFormat.currency(symbol: '\$')`, so a EUR payment
    // and a JPY payment both read as dollars — and JPY additionally grew two
    // decimal places the currency does not have.
    ApiClient().debugConfigure(
      client: MockClient((req) async => _list([
            _paymentJson('1', amount: 1250.50, currency: 'EUR'),
            _paymentJson('2', amount: 1250, currency: 'JPY', reference: 'R2'),
          ])),
    );

    await tester.pumpWidget(_localized(const PaymentsScreen()));
    await _pumpUntil(tester, find.byType(ListTile));

    expect(find.text('€1,250.50'), findsOneWidget);
    expect(find.text('¥1,250'), findsOneWidget);
    expect(find.textContaining(r'$'), findsNothing);
  });

  testWidgets('renders the bare figure when no currency was joined',
      (tester) async {
    // `PaymentResponse.currency` is explicit that `None` "is NOT a licence to
    // substitute a default". The digits still render; the symbol does not.
    ApiClient().debugConfigure(
      client: MockClient((req) async => _list([
            _paymentJson('1', amount: '1250.50', currency: null),
          ])),
    );

    await tester.pumpWidget(_localized(const PaymentsScreen()));
    await _pumpUntil(tester, find.byType(ListTile));

    // With no code there is nothing to format with, so the server's own
    // decimal string is the figure, verbatim (`formatMoneyString`).
    expect(find.text('1250.50'), findsOneWidget);
    expect(find.textContaining(r'$'), findsNothing);
  });

  testWidgets('subtitle shows the method label and reference', (tester) async {
    ApiClient().debugConfigure(
      client: MockClient((req) async => _list([
            _paymentJson('1', method: 'wire', reference: 'WIRE-9'),
          ])),
    );

    await tester.pumpWidget(_localized(const PaymentsScreen()));
    await _pumpUntil(tester, find.byType(ListTile));

    expect(find.text('Wire • WIRE-9'), findsOneWidget);
  });

  testWidgets('subtitle falls back to a truncated id when reference is null',
      (tester) async {
    ApiClient().debugConfigure(
      client: MockClient((req) async => _list([
            _paymentJson('abcdef1234567890', method: 'check', reference: null),
          ])),
    );

    await tester.pumpWidget(_localized(const PaymentsScreen()));
    await _pumpUntil(tester, find.byType(ListTile));

    // id.substring(0, 8) of 'abcdef1234567890' -> 'abcdef12'
    expect(find.text('Check • abcdef12'), findsOneWidget);
  });

  testWidgets('renders the status chip label for each payment status',
      (tester) async {
    ApiClient().debugConfigure(
      client: MockClient((req) async => _list([
            _paymentJson('1', status: 'pending', reference: 'A'),
            _paymentJson('2', status: 'processing', reference: 'B'),
            _paymentJson('3', status: 'completed', reference: 'C'),
            _paymentJson('4', status: 'failed', reference: 'D'),
            _paymentJson('5', status: 'cancelled', reference: 'E'),
          ])),
    );

    await tester.pumpWidget(_localized(const PaymentsScreen()));
    await _pumpUntil(tester, find.byType(ListTile));

    expect(find.text('Pending'), findsOneWidget);
    expect(find.text('Processing'), findsOneWidget);
    expect(find.text('Completed'), findsOneWidget);
    expect(find.text('Failed'), findsOneWidget);
    expect(find.text('Cancelled'), findsOneWidget);
  });

  testWidgets('a submitted payment and a voided one each read as themselves, '
      'not pending', (tester) async {
    // Both used to fall back to Pending: a payment already handed to the
    // processor, and one a person reversed, read as money still queued
    // (the fallback §669 / §690 removed for the compliance hold).
    ApiClient().debugConfigure(
      client: MockClient((req) async => _list([
            _paymentJson('1', status: 'submitted', reference: 'A'),
            _paymentJson('2', status: 'voided', reference: 'B'),
          ])),
    );

    await tester.pumpWidget(_localized(const PaymentsScreen()));
    await _pumpUntil(tester, find.byType(ListTile));

    expect(find.text('Submitted'), findsOneWidget);
    expect(find.text('Voided'), findsOneWidget);
    expect(find.text('Pending'), findsNothing);
  });

  testWidgets('a payment held for compliance review reads as held, not '
      'pending', (tester) async {
    // `pending_compliance` used to fall back to Pending, telling the reader
    // money was queued to move when it waited on a person (decisions §669).
    ApiClient().debugConfigure(
      client: MockClient((req) async => _list([
            _paymentJson(
              '1',
              status: 'pending_compliance',
              failureCode: 'compliance_hold',
            ),
          ])),
    );

    await tester.pumpWidget(_localized(const PaymentsScreen()));
    await _pumpUntil(tester, find.byType(ListTile));

    expect(find.text('Compliance Hold'), findsOneWidget);
    expect(find.text('Pending'), findsNothing);
    expect(find.text('Held for compliance review'), findsOneWidget);
  });

  testWidgets('a failed payment states its coded reason, localized, and the '
      'row announces it', (tester) async {
    final handle = tester.ensureSemantics();
    ApiClient().debugConfigure(
      client: MockClient((req) async {
        final body = {
          'payments': [
            {
              ..._paymentJson('1', status: 'failed', reference: 'R-1'),
              'failure_code': 'payee_details_missing',
              // The free text is never rendered: it can name a person.
              'failure_reason': "method 'ach' requires bank details",
            },
            _paymentJson(
              '2',
              status: 'failed',
              reference: 'R-2',
              failureCode: 'a_code_from_a_newer_server',
            ),
            _paymentJson('3', status: 'completed', reference: 'R-3'),
          ],
        };
        return http.Response(
          jsonEncode(body),
          200,
          headers: {'content-type': 'application/json'},
        );
      }),
    );

    await tester.pumpWidget(
      MaterialApp(
        locale: const Locale('de'),
        localizationsDelegates: appLocalizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: const Scaffold(body: PaymentsScreen()),
      ),
    );
    await _pumpUntil(tester, find.byType(ListTile));

    final de = lookupAppLocalizations(const Locale('de'));
    expect(find.text(de.paymentFailurePayeeDetailsMissing), findsOneWidget);
    // An unknown code is still a stated failure, never the raw identifier.
    expect(find.text(de.paymentFailureOther), findsOneWidget);
    expect(find.textContaining('a_code_from_a_newer_server'), findsNothing);
    expect(find.textContaining('bank details'), findsNothing);
    // Only the two failures carry a reason line.
    expect(
      find.byKey(const ValueKey('payment-failure-reason')),
      findsNWidgets(2),
    );
    expect(
      find.bySemanticsLabel(
        RegExp(RegExp.escape(de.paymentFailurePayeeDetailsMissing)),
      ),
      findsOneWidget,
    );
    handle.dispose();
  });

  testWidgets('a completed payment shows its recorded US-dollar figure, rate '
      'source and rate date, and the row announces them', (tester) async {
    final handle = tester.ensureSemantics();
    ApiClient().debugConfigure(
      client: MockClient((req) async => _list([
            _paymentJson('1',
                amount: '3000.00', currency: 'EUR', extra: _usdFigure),
          ])),
    );

    await tester.pumpWidget(_localized(const PaymentsScreen()));
    await _pumpUntil(tester, find.byType(ListTile));

    // Beside the payment's own amount, which stays the headline.
    expect(find.text('€3,000.00'), findsOneWidget);
    // Dollars, never the payment's own currency.
    expect(find.text(r'US-dollar figure for the 1099: $2,190.00'), findsOneWidget);
    expect(
      find.text('Rate source: Bank of Canada daily rate'),
      findsOneWidget,
    );
    // The calendar day as served, whatever the device's timezone.
    expect(find.text('Rate date: Jul 1, 2026'), findsOneWidget);
    expect(
      find.bySemanticsLabel(
        RegExp(
          RegExp.escape(
            r'US-dollar figure for the 1099: $2,190.00, '
            'Rate source: Bank of Canada daily rate, Rate date: Jul 1, 2026',
          ),
        ),
      ),
      findsOneWidget,
    );
    expect(tester.takeException(), isNull);
    handle.dispose();
  });

  testWidgets('a payment that did not complete, or has no figure, shows none',
      (tester) async {
    ApiClient().debugConfigure(
      client: MockClient((req) async => _list([
            // Reversed after the figure was recorded: the 1099 leaves it out.
            _paymentJson('1', status: 'voided', extra: _usdFigure),
            _paymentJson('2', currency: 'CAD', reference: 'R2'),
          ])),
    );

    await tester.pumpWidget(_localized(const PaymentsScreen()));
    await _pumpUntil(tester, find.byType(ListTile));

    expect(find.byType(ListTile), findsNWidgets(2));
    expect(find.textContaining('1099'), findsNothing);
    expect(find.textContaining('Rate '), findsNothing);
  });

  testWidgets('the US-dollar figure is localized', (tester) async {
    ApiClient().debugConfigure(
      client: MockClient((req) async => _list([
            _paymentJson('1', currency: 'CAD', extra: _usdFigure),
          ])),
    );

    addTearDown(() => setActiveFormatLocale(null));
    await tester.pumpWidget(
      MaterialApp(
        locale: const Locale('de'),
        localizationsDelegates: appLocalizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        // As main.dart does: figures and dates follow the words.
        builder: (context, child) => FormatLocaleScope(child: child!),
        home: const Scaffold(body: PaymentsScreen()),
      ),
    );
    await _pumpUntil(tester, find.byType(ListTile));

    expect(find.textContaining('US-Dollar-Betrag für das 1099: 2.190,00'), findsOneWidget);
    expect(
      find.text('Kursquelle: Bank of Canada daily rate'),
      findsOneWidget,
    );
    expect(find.text('Kursdatum: 1. Juli 2026'), findsOneWidget);
  });

  group('on a 360dp phone', () {
    setUpAll(loadRoboto);

    for (final locale in AppLocalizations.supportedLocales) {
      for (final scale in phoneTextScales) {
        testWidgets('every row is whole in $locale at text x$scale',
            (tester) async {
          usePhone(tester, textScale: scale);
          addTearDown(() => setActiveFormatLocale(null));
          ApiClient().debugConfigure(
            client: MockClient((req) async => _list([
                  _paymentJson('1',
                      amount: '1234567.89', currency: 'CAD', extra: _usdFigure),
                  _paymentJson('2',
                      status: 'failed', failureCode: 'provider_declined'),
                  _paymentJson('3', status: 'pending_compliance'),
                ])),
          );
          await tester.pumpWidget(
            MaterialApp(
              locale: locale,
              localizationsDelegates: appLocalizationsDelegates,
              supportedLocales: AppLocalizations.supportedLocales,
              builder: (context, child) => FormatLocaleScope(child: child!),
              home: const Scaffold(body: PaymentsScreen()),
            ),
          );
          await _pumpUntil(tester, find.byType(ListTile));
          await expectNoClippedTextWhileScrolling(tester);
        });
      }
    }
  });

  testWidgets('renders a method icon (CircleAvatar) for each payment',
      (tester) async {
    ApiClient().debugConfigure(
      client: MockClient((req) async => _list([
            _paymentJson('1', method: 'ach', reference: 'A'),
            _paymentJson('2', method: 'virtual_card', reference: 'B'),
          ])),
    );

    await tester.pumpWidget(_localized(const PaymentsScreen()));
    await _pumpUntil(tester, find.byType(ListTile));

    expect(find.byType(CircleAvatar), findsNWidgets(2));
    expect(find.byIcon(Icons.account_balance), findsOneWidget);
    expect(find.byIcon(Icons.credit_card), findsOneWidget);
  });

  testWidgets('a failed first load says why and offers Retry, which reloads',
      (tester) async {
    // It used to print "Error: …" as plain text with no way to try again
    // short of leaving the screen.
    var fail = true;
    ApiClient().debugConfigure(
      client: MockClient((req) async => fail
          ? http.Response(
              jsonEncode({'detail': 'Not permitted'}),
              403,
              headers: {'content-type': 'application/json'},
            )
          : _list([_paymentJson('1', amount: 99.00)])),
    );

    await tester.pumpWidget(_localized(const PaymentsScreen()));
    await _pumpUntil(tester, find.text('Retry'));

    // The server's own reason, framed in the screen's words.
    expect(
      find.text("Couldn't load payments: Not permitted"),
      findsOneWidget,
    );
    expect(find.widgetWithText(FilledButton, 'Retry'), findsOneWidget);
    expect(find.byType(ListTile), findsNothing);
    expect(find.byType(CircularProgressIndicator), findsNothing);
    // Never the empty state: "No payments" on a refused read would be false.
    expect(find.text('No payments'), findsNothing);

    fail = false;
    await tester.tap(find.widgetWithText(FilledButton, 'Retry'));
    await _pumpUntil(tester, find.byType(ListTile));

    expect(find.text(r'$99.00'), findsOneWidget);
    expect(find.text('Retry'), findsNothing);
  });

  testWidgets('a transport failure reads as the connection sentence + Retry',
      (tester) async {
    ApiClient().debugConfigure(
      client: MockClient((req) async => throw Exception('network down')),
    );

    await tester.pumpWidget(_localized(const PaymentsScreen()));
    await _pumpUntil(tester, find.text('Retry'));

    expect(
      find.text(
        "Couldn't reach FeohLedger. Check your connection and tap Retry.",
      ),
      findsOneWidget,
    );
    // Never the raw exception.
    expect(find.textContaining('network down'), findsNothing);
    expect(find.byType(CircularProgressIndicator), findsNothing);
  });

  testWidgets('offline, the saved copy is shown and labelled as one',
      (tester) async {
    var offline = false;
    ApiClient().debugConfigure(
      client: MockClient((req) async {
        if (offline) throw Exception('offline');
        return _list([_paymentJson('1', amount: 1250.50, currency: 'EUR')]);
      }),
    );
    // Prime the cache with one live load, then lose the network.
    await tester.runAsync(PaymentStore.instance.fetch);
    offline = true;

    await tester.pumpWidget(_localized(const PaymentsScreen()));
    await _pumpUntil(tester, find.byType(ListTile));
    await _pumpUntil(tester, find.byIcon(Icons.cloud_off));

    expect(find.text('€1,250.50'), findsOneWidget);
    expect(find.byIcon(Icons.cloud_off), findsOneWidget);
    expect(PaymentStore.instance.fromCache, isTrue);
  });
}
