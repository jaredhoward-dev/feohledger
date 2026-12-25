import 'dart:async';
import 'dart:convert';

import 'package:material_ui/material_ui.dart';
import 'package:flutter/semantics.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

import 'package:feohledger_mobile/api/api_client.dart';
import 'package:feohledger_mobile/l10n/app_localizations_delegates.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/screens/payments_screen.dart';
import 'package:feohledger_mobile/services/offline_store.dart';
import 'package:feohledger_mobile/stores/auth_store.dart';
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

/// `GET /api/payments` as the server answers it: the paged envelope
/// (`PaymentListResponse`: `items`, `total`, `page`, `page_size`). These
/// lists fit one page, so the total is their length.
http.Response _list(List<Map<String, dynamic>> items) => http.Response(
      jsonEncode({
        'items': items,
        'total': items.length,
        'page': 1,
        'page_size': 20,
      }),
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
          'total': 3,
          'page': 1,
          'page_size': 20,
          'items': [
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
    // A saved copy is one page with no server total: no count is claimed.
    expect(find.byKey(const ValueKey('list-load-more-status')), findsNothing);
    expect(find.textContaining('Showing all'), findsNothing);
  });

  // ── Recording the US-dollar figure for the 1099 (decisions §942) ────────
  // The web's "No USD figure" filter and its form, on the phone: the chip for
  // whoever holds `payment.record_external`, the row action from the row's own
  // server verdict (`usd_figure_refusal`), and the plausibility question
  // answered by the same person.
  group('US-dollar figure', () {
    const recorder = ['payment.record_external'];
    const cad = {'currency': 'CAD'};
    Map<String, dynamic> offered(String id, {Map<String, dynamic>? figure}) =>
        _paymentJson(
          id,
          amount: '3000.00',
          currency: 'CAD',
          reference: 'REF-$id',
          extra: {'usd_figure_refusal': null, ...?figure},
        );

    http.Response json(Object body, [int status = 200]) => http.Response(
          jsonEncode(body),
          status,
          headers: {'content-type': 'application/json'},
        );

    Future<void> signIn(
      List<String> permissions,
      MockClient screenClient,
    ) async {
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          if (req.url.path == '/api/auth/login') {
            return json({'access_token': 'tok'});
          }
          return json({
            'id': 'u1',
            'email': 'demo@acme.com',
            'full_name': 'Demo User',
            'organization_id': 'org1',
            'roles': ['ap_manager'],
            'permissions': permissions,
          });
        }),
      );
      await AuthStore.instance.login('demo@acme.com', 'demo', 'acme');
      ApiClient().debugConfigure(client: screenClient);
    }

    Future<void> tall(WidgetTester tester) async {
      await tester.binding.setSurfaceSize(const Size(800, 1400));
      addTearDown(() => tester.binding.setSurfaceSize(null));
    }

    tearDown(() => AuthStore.instance.reset());

    final chip = find.byKey(const ValueKey('needs-usd-figure-filter'));
    final submit = find.byKey(const ValueKey('usd-figure-submit'));
    Finder action(String id) => find.byKey(ValueKey('usd-figure-action-$id'));

    testWidgets('the filter chip lists the payments that need a figure',
        (tester) async {
      final queries = <Map<String, String>>[];
      await signIn(
        recorder,
        MockClient((req) async {
          queries.add(req.url.queryParameters);
          return req.url.queryParameters['needs_usd_figure'] == 'true'
              ? _list([])
              : _list([_paymentJson('1')]);
        }),
      );

      await tester.pumpWidget(_localized(const PaymentsScreen()));
      await _pumpUntil(tester, find.byType(ListTile));
      expect(chip, findsOneWidget);
      expect(tester.widget<FilterChip>(chip).selected, isFalse);

      await tester.tap(chip);
      await _pumpUntil(
        tester,
        find.text('No payments need a US-dollar figure'),
      );

      expect(queries.last['needs_usd_figure'], 'true');
      expect(tester.widget<FilterChip>(chip).selected, isTrue);
      // The chip stays over the empty list, or the filter could not be left.
      expect(find.text('No payments need a US-dollar figure'), findsOneWidget);
      expect(find.text('No payments'), findsNothing);
    });

    testWidgets('the filtered list counts from the server and loads the rest',
        (tester) async {
      final queries = <Map<String, String>>[];
      await signIn(
        recorder,
        MockClient((req) async {
          final q = req.url.queryParameters;
          queries.add(q);
          final all = q['needs_usd_figure'] == 'true' ? 23 : 1;
          final page = int.parse(q['page'] ?? '1');
          final first = (page - 1) * 20;
          final count = (all - first).clamp(0, 20).toInt();
          return json({
            'items': [
              for (var i = first; i < first + count; i++) offered('$i'),
            ],
            'total': all,
            'page': page,
            'page_size': 20,
          });
        }),
      );
      final store = PaymentStore.instance;
      final scrollable = find
          .descendant(
            of: find.byType(CustomScrollView),
            matching: find.byType(Scrollable),
          )
          .first;

      await tester.pumpWidget(_localized(const PaymentsScreen()));
      await _pumpUntil(tester, find.byType(ListTile));
      await tester.tap(chip);
      for (var i = 0; i < 30 && store.payments.length < 20; i++) {
        await tester.pump(const Duration(milliseconds: 50));
      }

      final loadMore = find.byKey(const ValueKey('list-load-more'));
      await tester.scrollUntilVisible(loadMore, 400, scrollable: scrollable);
      // 23 payments still need a figure, whatever is loaded.
      expect(find.text('Showing 20 of 23'), findsOneWidget);

      await tester.tap(loadMore);
      for (var i = 0; i < 30 && store.payments.length < 23; i++) {
        await tester.pump(const Duration(milliseconds: 50));
      }

      expect(store.payments, hasLength(23));
      expect(queries.last['page'], '2');
      expect(queries.last['needs_usd_figure'], 'true');
      await tester.scrollUntilVisible(
        find.text('Showing all 23'),
        400,
        scrollable: scrollable,
      );
      expect(find.byKey(const ValueKey('list-load-more')), findsNothing);
    });

    testWidgets('a next page that fails says so under the rows, which stay',
        (tester) async {
      var failNext = false;
      await signIn(
        recorder,
        MockClient((req) async {
          final page = int.parse(req.url.queryParameters['page'] ?? '1');
          if (page > 1 && failNext) throw Exception('offline');
          final first = (page - 1) * 20;
          final count = (25 - first).clamp(0, 20).toInt();
          return json({
            'items': [
              for (var i = first; i < first + count; i++) offered('$i'),
            ],
            'total': 25,
          });
        }),
      );
      final store = PaymentStore.instance;
      final scrollable = find
          .descendant(
            of: find.byType(CustomScrollView),
            matching: find.byType(Scrollable),
          )
          .first;

      await tester.pumpWidget(_localized(const PaymentsScreen()));
      await _pumpUntil(tester, find.byType(ListTile));
      final loadMore = find.byKey(const ValueKey('list-load-more'));
      await tester.scrollUntilVisible(loadMore, 400, scrollable: scrollable);

      failNext = true;
      await tester.tap(loadMore);
      await _pumpUntil(tester, find.text("Couldn't load more."));
      expect(find.text("Couldn't load more."), findsOneWidget);

      expect(store.payments, hasLength(20));
      // Not a failed refresh: no banner over the rows, no error screen.
      expect(store.loadError, isNull);
      expect(find.byKey(const ValueKey('list-load-more')), findsOneWidget);

      failNext = false;
      await tester.ensureVisible(loadMore);
      await tester.pump();
      await tester.tap(loadMore);
      for (var i = 0; i < 30 && store.payments.length < 25; i++) {
        await tester.pump(const Duration(milliseconds: 50));
      }
      expect(store.payments, hasLength(25));
    });

    testWidgets('without payment.record_external there is no chip and no '
        'action, whatever the row says', (tester) async {
      await signIn(
        const ['payment.execute'],
        MockClient((req) async => _list([
              _paymentJson('1', extra: {
                ...cad,
                'usd_figure_refusal': {
                  'code': 'role_not_permitted',
                  'message': 'server english',
                  'params': null,
                },
              }),
            ])),
      );

      await tester.pumpWidget(_localized(const PaymentsScreen()));
      await _pumpUntil(tester, find.byType(ListTile));

      expect(chip, findsNothing);
      expect(action('1'), findsNothing);
    });

    testWidgets('a row offers the action from the server verdict alone',
        (tester) async {
      await tall(tester);
      await signIn(
        recorder,
        MockClient((req) async => _list([
              // Allowed, nothing recorded yet.
              offered('new'),
              // Allowed, a figure to correct.
              offered('fix', figure: _usdFigure),
              // No verdict (an older server): nothing is offered.
              _paymentJson('old', extra: cad),
              // Already states its dollars: nothing to do.
              _paymentJson('est', extra: {
                ...cad,
                'usd_figure_refusal': {
                  'code': 'payment_usd_figure_established',
                  'message': 'server english',
                  'params': {'basis': 'source_amount'},
                },
              }),
              // A correction in a filed year: shown, disabled, with why.
              _paymentJson('filed', extra: {
                ...cad,
                ..._usdFigure,
                'usd_figure_refusal': {
                  'code': 'payment_usd_figure_year_filed',
                  'message': 'server english',
                  'params': {'tax_year': 2026},
                },
              }),
            ])),
      );

      await tester.pumpWidget(_localized(const PaymentsScreen()));
      await _pumpUntil(tester, find.byType(ListTile));

      expect(
        find.descendant(
          of: action('new'),
          matching: find.text('Record USD figure'),
        ),
        findsOneWidget,
      );
      expect(
        find.descendant(
          of: action('fix'),
          matching: find.text('Correct USD figure'),
        ),
        findsOneWidget,
      );
      expect(action('old'), findsNothing);
      expect(action('est'), findsNothing);
      expect(tester.widget<TextButton>(action('filed')).onPressed, isNull);
      expect(find.textContaining('1099s for 2026 have been filed'),
          findsOneWidget);
      expect(find.textContaining('server english'), findsNothing);
    });

    testWidgets('the action is named for its payment to a screen reader',
        (tester) async {
      final handle = tester.ensureSemantics();
      await signIn(recorder, MockClient((req) async => _list([offered('7')])));

      await tester.pumpWidget(_localized(const PaymentsScreen()));
      await _pumpUntil(tester, find.byType(ListTile));

      // The button's own node: its name, and the tap that opens the form.
      final node = tester.getSemantics(action('7'));
      expect(node.label, 'Record USD figure, REF-7');
      final data = node.getSemanticsData();
      expect(data.hasAction(SemanticsAction.tap), isTrue);
      expect(data.flagsCollection.isButton, isTrue);
      handle.dispose();
    });

    testWidgets('a saved copy offers no action: the verdict is not cached',
        (tester) async {
      var offline = false;
      await signIn(
        recorder,
        MockClient((req) async {
          if (offline) throw Exception('offline');
          return _list([offered('1')]);
        }),
      );
      await tester.runAsync(PaymentStore.instance.fetch);
      offline = true;

      await tester.pumpWidget(_localized(const PaymentsScreen()));
      await _pumpUntil(tester, find.byIcon(Icons.cloud_off));

      expect(find.byType(ListTile), findsOneWidget);
      expect(action('1'), findsNothing);
    });

    testWidgets('recording a figure sends what was typed and says so',
        (tester) async {
      await tall(tester);
      Object? sent;
      await signIn(
        recorder,
        MockClient((req) async {
          if (req.method == 'PUT') {
            expect(req.url.path, '/api/payments/1/usd-reported-amount');
            sent = jsonDecode(req.body);
            return json(offered('1', figure: _usdFigure));
          }
          return _list([offered('1')]);
        }),
      );

      await tester.pumpWidget(_localized(const PaymentsScreen()));
      await _pumpUntil(tester, find.byType(ListTile));
      await tester.tap(action('1'));
      await tester.pumpAndSettle();

      // What was paid, in its own currency, beside the form.
      expect(find.textContaining('3,000.00'), findsWidgets);
      // Nothing typed yet: the errors name each field, and nothing is sent.
      await tester.tap(submit);
      await tester.pump();
      expect(find.text('Enter dollars and cents, more than zero.'),
          findsOneWidget);
      expect(find.text('Say where the rate came from.'), findsOneWidget);
      expect(find.text('Enter the rate’s date, today or earlier.'),
          findsOneWidget);
      expect(sent, isNull);

      await tester.enterText(
          find.byKey(const ValueKey('usd-figure-amount')), '2190.00');
      await tester.enterText(
          find.byKey(const ValueKey('usd-figure-source')), 'Bank daily rate');
      await tester.tap(find.byKey(const ValueKey('usd-figure-as-of')));
      await tester.pumpAndSettle();
      // The picker opens on today and offers nothing later.
      final picker =
          tester.widget<DatePickerDialog>(find.byType(DatePickerDialog));
      final now = DateTime.now();
      expect(picker.lastDate, DateTime(now.year, now.month, now.day));
      await tester.tap(find.text('OK'));
      await tester.pumpAndSettle();

      await tester.tap(submit);
      await tester.pumpAndSettle();

      final body = sent as Map;
      expect(body['usd_amount'], '2190.00');
      expect(body['rate_source'], 'Bank daily rate');
      expect(body['rate_as_of'], matches(RegExp(r'^\d{4}-\d{2}-\d{2}$')));
      expect(body.containsKey('acknowledge_implausible'), isFalse);
      expect(find.byType(AlertDialog), findsNothing);
      expect(find.text('US-dollar figure recorded'), findsOneWidget);
    });

    testWidgets('a figure far from the rate is asked about, and the same '
        'person may confirm it', (tester) async {
      await tall(tester);
      final bodies = <Map>[];
      await signIn(
        recorder,
        MockClient((req) async {
          if (req.method == 'PUT') {
            final body = jsonDecode(req.body) as Map;
            bodies.add(body);
            if (body['acknowledge_implausible'] == true) {
              return json(offered('1', figure: _usdFigure));
            }
            return json({
              'detail': {
                'code': 'payment_usd_figure_implausible',
                'message': 'server english',
                'params': {
                  'expected_amount': '2190.00',
                  'rate': '0.73',
                  'rate_as_of': '2026-07-01',
                },
              },
            }, 409);
          }
          return _list([offered('1', figure: _usdFigure)]);
        }),
      );

      await tester.pumpWidget(_localized(const PaymentsScreen()));
      await _pumpUntil(tester, find.byType(ListTile));
      await tester.tap(action('1'));
      await tester.pumpAndSettle();

      // A correction opens on the recorded figure.
      expect(find.text('Save correction'), findsOneWidget);
      expect(find.text('Bank of Canada daily rate'), findsWidgets);
      await tester.enterText(
          find.byKey(const ValueKey('usd-figure-amount')), '21.90');
      await tester.tap(submit);
      await tester.pumpAndSettle();

      // The question, in the reader's language, with the server's figures.
      expect(find.textContaining(r'comes to about $2,190.00'), findsOneWidget);
      expect(find.textContaining('server english'), findsNothing);
      expect(find.text(r'Save $21.90 anyway'), findsOneWidget);
      expect(find.byType(AlertDialog), findsOneWidget);

      // Changing the figure withdraws the confirmation: it is checked again.
      await tester.enterText(
          find.byKey(const ValueKey('usd-figure-amount')), '21.91');
      await tester.pump();
      expect(find.text('Save correction'), findsOneWidget);
      await tester.enterText(
          find.byKey(const ValueKey('usd-figure-amount')), '21.90');
      await tester.pump();

      await tester.tap(find.text(r'Save $21.90 anyway'));
      await tester.pumpAndSettle();

      expect(bodies, hasLength(2));
      expect(bodies[0].containsKey('acknowledge_implausible'), isFalse);
      expect(bodies[1], {
        'usd_amount': '21.90',
        'rate_source': 'Bank of Canada daily rate',
        'rate_as_of': '2026-07-01',
        'acknowledge_implausible': true,
      });
      expect(find.byType(AlertDialog), findsNothing);
    });

    testWidgets('any other refusal is stated beside the form, never raw, and '
        'offers no confirmation', (tester) async {
      await tall(tester);
      await signIn(
        recorder,
        MockClient((req) async {
          if (req.method == 'PUT') {
            return json({
              'detail': {
                'code': 'payment_usd_figure_as_of_out_of_range',
                'message': 'server english',
                'params': {'earliest': '2026-01-01', 'latest': '2027-12-31'},
              },
            }, 422);
          }
          return _list([offered('1', figure: _usdFigure)]);
        }),
      );

      await tester.pumpWidget(_localized(const PaymentsScreen()));
      await _pumpUntil(tester, find.byType(ListTile));
      await tester.tap(action('1'));
      await tester.pumpAndSettle();
      await tester.tap(submit);
      await tester.pumpAndSettle();

      expect(find.textContaining('Enter a rate date from'), findsOneWidget);
      expect(find.textContaining('server english'), findsNothing);
      expect(find.textContaining('anyway'), findsNothing);
      expect(find.byType(AlertDialog), findsOneWidget);
    });
  });
}
