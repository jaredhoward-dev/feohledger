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
import 'package:feohledger_mobile/screens/dashboard_screen.dart';
import 'package:feohledger_mobile/services/offline_store.dart';
import 'package:feohledger_mobile/stores/auth_store.dart';
import 'package:feohledger_mobile/stores/dashboard_store.dart';
import 'package:feohledger_mobile/stores/exception_store.dart';
import 'package:feohledger_mobile/stores/invoice_store.dart';
import 'package:feohledger_mobile/utils/money.dart';
import 'package:feohledger_mobile/widgets/action_row.dart';
import 'package:feohledger_mobile/widgets/load_error_state.dart';
import 'package:feohledger_mobile/widgets/partial_conversion_note.dart';
import 'package:feohledger_mobile/widgets/total_row.dart';

import '../support/layout_guard.dart';
import '../support/role_permissions.dart';

// Wraps a screen with the localization delegates it now needs. No explicit
// `locale` → defaults to `en`, so the English assertions below still hold.
Widget _localized(Widget home, {Locale? locale}) => MaterialApp(
  locale: locale,
  localizationsDelegates: appLocalizationsDelegates,
  supportedLocales: AppLocalizations.supportedLocales,
  home: home,
);

http.Response _json(Object body, [int status = 200]) => http.Response(
  jsonEncode(body),
  status,
  headers: {'content-type': 'application/json'},
);

/// A full dashboard payload, in the wire shape the API returns from
/// GET /api/dashboard (consumed by DashboardData.fromJson).
Map<String, dynamic> _dashboardJson({
  int totalInvoices = 12,
  num totalAmount = 45000,
  Map<String, int>? pipeline,
  List<Map<String, dynamic>>? vendorSpend,
  Map<String, dynamic>? aging,
  List<Map<String, dynamic>>? upcomingPayments,
  num upcomingTotalAmount = 3000,
  // The endpoint serves a face-value figure AND a reporting-currency
  // counterpart for each money key, plus the code the latter set is in. The
  // screen reads the counterparts, because only those are in one currency —
  // `total_amount` / `aging` / `upcoming_total_amount` are naive sums across
  // currencies and no single code describes them. `null` models a backend
  // predating the `reporting` block, where the figures render bare.
  Object? reportingCurrency = 'USD',
  // How many rows each reporting rollup added at FACE value for want of a
  // rate lock. The endpoint always serves these beside the figures; `0` is
  // the fully-converted book.
  int unconverted = 0,
  int agingUnconverted = 0,
  int upcomingUnconverted = 0,
  // `overdue_*` / `due_soon_*` — the whole-book counts. Omitted by default,
  // modelling a backend predating them, which the legacy assertions pin.
  Map<String, dynamic>? due,
}) => {
  ...?due,
  'total_invoices': totalInvoices,
  'total_amount': totalAmount,
  if (reportingCurrency != null)
    'reporting': {
      'reporting_currency': reportingCurrency,
      'total_amount': totalAmount,
      'total_count': totalInvoices,
      'unconverted_count': unconverted,
      'by_currency': <Map<String, dynamic>>[],
    },
  if (reportingCurrency != null)
    'aging_reporting': {
      ...(aging ??
          {
            'current': 10000,
            'days_30': 8000,
            'days_60': 5000,
            'days_90': 700,
            'days_90_plus': 2000,
          }),
      'unconverted_count': agingUnconverted,
    },
  if (reportingCurrency != null)
    'upcoming_total_amount_reporting': upcomingTotalAmount,
  if (reportingCurrency != null)
    'upcoming_unconverted_count': upcomingUnconverted,
  'pipeline': pipeline ?? {'ready_for_review': 3, 'approved': 5},
  'vendor_spend':
      vendorSpend ??
      [
        {'vendor': 'Acme Corp', 'amount': 20000, 'invoice_count': 4},
        {'vendor': 'Globex', 'amount': 15000, 'invoice_count': 3},
      ],
  'aging':
      aging ??
      {
        'current': 10000,
        'days_30': 8000,
        'days_60': 5000,
        'days_90': 700,
        'days_90_plus': 2000,
      },
  'monthly_trend': <Map<String, dynamic>>[],
  'upcoming_payments':
      upcomingPayments ??
      [
        {'amount': 1000},
        {'amount': 2000},
      ],
  // Server-computed aggregate (see models/payment.dart) — the screen
  // never folds upcoming_payments' amounts itself.
  'upcoming_total_amount': upcomingTotalAmount,
};

/// Answers an admin's session: sign-in, the approvals queue (list and its
/// `/invoices/counts`), the exception tally and the dashboard. [counts] /
/// [summary] `null` answer 404, a backend or route that is not there.
MockClient _adminClient({
  required Map<String, dynamic> dashboard,
  Map<String, dynamic>? counts,
  Map<String, dynamic>? summary,
  int listTotal = 3,
}) => MockClient((req) async {
  final path = req.url.path;
  if (path == '/api/auth/login') return _json({'access_token': 'tok'});
  if (path == '/api/auth/me') {
    return _json({
      'id': 'u1',
      'email': 'a@acme.com',
      'full_name': 'A',
      'organization_id': 'o1',
      'roles': ['admin'],
      'permissions': systemRolePermissions(['admin']),
    });
  }
  if (path == '/api/exceptions/summary' && summary != null) {
    return _json(summary);
  }
  if (path == '/api/invoices/counts' && counts != null) {
    // The queue's own read: only the caller's turn.
    expect(req.url.queryParameters['awaiting_my_decision'], 'true');
    return _json(counts);
  }
  if (path == '/api/invoices') {
    return _json({'items': <Object>[], 'total': listTotal});
  }
  if (path == '/api/dashboard') return _json(dashboard);
  return http.Response('not found', 404);
});

/// Signs in as admin over [client] and reads the two "Needs you" counts the
/// home shell reads at start, so the Home tab finds them in the stores.
Future<void> _signInAdmin(MockClient client) async {
  FlutterSecureStorage.setMockInitialValues({});
  ApiClient().debugConfigure(client: client);
  expect(
    (await AuthStore.instance.login('a@acme.com', 'pw', 'acme')).isSuccess,
    isTrue,
  );
  addTearDown(AuthStore.instance.reset);
  await InvoiceStore.instance.fetchPending();
  await ExceptionStore.instance.refreshUnresolvedTotal();
}

/// The "All invoices" total row: on screen once the dashboard has loaded.
final _loaded = find.text('All invoices');

/// Pumps bounded fixed frames until [finder] appears or we run out of
/// budget — never pumpAndSettle on a screen that may hold a spinner/ticker.
Future<void> _pumpUntil(
  WidgetTester tester,
  Finder finder, {
  int maxFrames = 20,
}) async {
  for (var i = 0; i < maxFrames && finder.evaluate().isEmpty; i++) {
    await tester.pump(const Duration(milliseconds: 50));
  }
}

void main() {
  final store = DashboardStore.instance;

  setUpAll(() async {
    OfflineStore.instance.debugUseMemory();
  });

  setUp(() async {
    DashboardStore.instance.reset();
    InvoiceStore.instance.reset();
    ExceptionStore.instance.reset();
    await OfflineStore.instance.clear();
    ApiClient().debugConfigure();
  });

  testWidgets('shows a spinner while the dashboard is loading', (tester) async {
    // Hold the response open so the screen stays in its loading state.
    final gate = Completer<http.Response>();
    ApiClient().debugConfigure(client: MockClient((req) async => gate.future));

    await tester.pumpWidget(_localized(const DashboardScreen()));
    // One frame to run the post-frame fetch + rebuild into loading.
    await tester.pump();
    await tester.pump();

    expect(find.byType(CircularProgressIndicator), findsOneWidget);

    // Resolve to an error so the in-flight request settles (no leaked Timer).
    gate.completeError(Exception('offline'));
    await _pumpUntil(tester, find.text('Retry'));
  });

  testWidgets('shows an error state with a Retry button when fetch fails and '
      'no cache exists', (tester) async {
    ApiClient().debugConfigure(
      client: MockClient((req) async => throw Exception('offline')),
    );

    await tester.pumpWidget(_localized(const DashboardScreen()));
    await _pumpUntil(tester, find.text('Retry'));

    // A localized sentence naming what happened and the next action — never
    // the exception's own text.
    expect(
      find.text(
        "Couldn't load the dashboard. Check your connection and tap "
        'Retry.',
      ),
      findsOneWidget,
    );
    expect(find.textContaining('offline'), findsNothing);
    expect(find.textContaining('Exception'), findsNothing);
    expect(find.widgetWithText(FilledButton, 'Retry'), findsOneWidget);
    expect(find.byType(TotalRow), findsNothing);
  });

  testWidgets(
    'Retry re-issues the fetch and renders the dashboard on success',
    (tester) async {
      var failNext = true;
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          if (failNext) {
            throw Exception('offline');
          }
          return _json(_dashboardJson());
        }),
      );

      await tester.pumpWidget(_localized(const DashboardScreen()));
      await _pumpUntil(tester, find.text('Retry'));
      expect(find.widgetWithText(FilledButton, 'Retry'), findsOneWidget);

      // Next fetch will succeed.
      failNext = false;
      await tester.tap(find.widgetWithText(FilledButton, 'Retry'));
      await _pumpUntil(tester, _loaded);

      expect(_loaded, findsOneWidget);
      expect(find.text('Retry'), findsNothing);
    },
  );

  testWidgets('renders the totals, the five aging bands and top vendors', (
    tester,
  ) async {
    final semantics = tester.ensureSemantics();
    ApiClient().debugConfigure(
      client: MockClient((req) async {
        if (req.url.path == '/api/dashboard') {
          return _json(_dashboardJson());
        }
        return http.Response('not found', 404);
      }),
    );

    await tester.pumpWidget(_localized(const DashboardScreen()));
    await _pumpUntil(tester, find.byType(TotalRow));

    // A payload without the whole-book counts: the legacy Upcoming total
    // (2 rows, the server's reporting total) stands in for due soon, and
    // the figures wear the code the payload named.
    expect(
      find.bySemanticsLabel(r'Upcoming, 2 invoices, $3,000.00'),
      findsOneWidget,
    );

    // The aging bands, all five: 61 to 90 days used to be dropped.
    await tester.scrollUntilVisible(find.text('Over 90 days late'), 200);
    for (final (label, amount) in [
      ('Not yet due', r'$10,000.00'),
      ('1 to 30 days late', r'$8,000.00'),
      ('31 to 60 days late', r'$5,000.00'),
      ('61 to 90 days late', r'$700.00'),
      ('Over 90 days late', r'$2,000.00'),
    ]) {
      expect(
        find.bySemanticsLabel('$label: $amount'),
        findsOneWidget,
        reason: label,
      );
    }
    // The bar has a label of its own, naming every band.
    expect(
      tester.getSemantics(find.byKey(const ValueKey('home-aging-bar'))),
      isSemantics(
        label:
            r'What you owe, by age: Not yet due $10,000.00, 1 to 30 days '
            r'late $8,000.00, 31 to 60 days late $5,000.00, 61 to 90 days '
            r'late $700.00, Over 90 days late $2,000.00',
      ),
    );

    // The book as a whole, then the top vendors.
    await tester.scrollUntilVisible(_loaded, 200);
    // The money is the billed book (decisions §702), named as such; the
    // count of every invoice is its own row, never the money's subtitle.
    expect(
      find.bySemanticsLabel(
        r"Total billed, Leaves out rejected invoices, ones that couldn't be "
        r'read and suspected duplicates, $45,000.00',
      ),
      findsOneWidget,
    );
    expect(
      find.bySemanticsLabel(
        'All invoices, Every status, rejected included, 12 invoices',
      ),
      findsOneWidget,
    );
    await tester.scrollUntilVisible(find.text('Globex'), 200);
    expect(find.text('TOP VENDORS'), findsOneWidget);
    expect(find.text('Acme Corp'), findsOneWidget);
    expect(find.text('4 invoices'), findsOneWidget);
    semantics.dispose();
  });

  testWidgets('nothing owed says so instead of an empty bar', (tester) async {
    ApiClient().debugConfigure(
      client: MockClient(
        (req) async => _json(
          _dashboardJson(
            aging: {
              'current': 0,
              'days_30': 0,
              'days_60': 0,
              'days_90': 0,
              'days_90_plus': 0,
            },
          ),
        ),
      ),
    );

    await tester.pumpWidget(_localized(const DashboardScreen()));
    await _pumpUntil(tester, find.byType(TotalRow));
    await tester.scrollUntilVisible(find.text('Nothing owed right now.'), 200);

    expect(find.text('Nothing owed right now.'), findsOneWidget);
    expect(find.byKey(const ValueKey('home-aging-bar')), findsNothing);
  });

  testWidgets('caps top vendors at five rows', (tester) async {
    final vendors = List.generate(
      8,
      (i) => {
        'vendor': 'Vendor $i',
        'amount': 1000 * (i + 1),
        'invoice_count': i + 1,
      },
    );
    ApiClient().debugConfigure(
      client: MockClient(
        (req) async => _json(_dashboardJson(vendorSpend: vendors)),
      ),
    );

    await tester.pumpWidget(_localized(const DashboardScreen()));
    await _pumpUntil(tester, find.byType(TotalRow));
    // Top vendors is the last section, below the fold, so it has to be
    // scrolled to before its rows are built.
    await tester.scrollUntilVisible(find.text('Vendor 0'), 200);

    expect(find.text('Vendor 0'), findsOneWidget);
    await tester.scrollUntilVisible(find.text('Vendor 4'), 200);
    expect(find.text('Vendor 4'), findsOneWidget);
    // The 6th vendor (index 5) and beyond are dropped by .take(5) — they are
    // never built at all, so even after scrolling they don't exist.
    expect(find.text('Vendor 5'), findsNothing);
  });

  testWidgets('falls back to cached data when the network later fails', (
    tester,
  ) async {
    // Prime the offline cache with a successful fetch.
    ApiClient().debugConfigure(
      client: MockClient((req) async => _json(_dashboardJson())),
    );
    await store.fetch();
    expect(store.fromCache, isFalse);

    // Now the network fails — the screen should still render from cache.
    ApiClient().debugConfigure(
      client: MockClient((req) async => throw Exception('offline')),
    );

    await tester.pumpWidget(_localized(const DashboardScreen()));
    // Wait for the in-screen refetch to fail over to cache (which flips
    // fromCache and surfaces the banner).
    await _pumpUntil(tester, find.textContaining('Showing cached data'));

    // No error surface — cached data satisfies the screen...
    expect(find.byType(LoadErrorState), findsNothing);
    // ...but the user is told the data is stale.
    expect(find.textContaining('Showing cached data'), findsOneWidget);
    // The cached copy keeps what the live one showed: the Upcoming count and
    // total and the reporting currency, and every aging band, 61 to 90 days
    // included. Asserted top-down, in screen order: the list is lazy.
    expect(find.text('2 invoices'), findsOneWidget);
    expect(find.text(r'$3,000.00'), findsOneWidget);
    await tester.scrollUntilVisible(find.text(r'$700.00'), 200);
    expect(find.text(r'$700.00'), findsOneWidget);
    await tester.scrollUntilVisible(find.text(r'$45,000.00'), 200);
    expect(find.text(r'$45,000.00'), findsOneWidget);
    await tester.scrollUntilVisible(find.text('Acme Corp'), 200);
    expect(find.text('Acme Corp'), findsOneWidget);
  });

  testWidgets('does not show the cached-data banner on a live fetch', (
    tester,
  ) async {
    ApiClient().debugConfigure(
      client: MockClient((req) async => _json(_dashboardJson())),
    );

    await tester.pumpWidget(_localized(const DashboardScreen()));
    await _pumpUntil(tester, find.byType(TotalRow));

    expect(find.textContaining('Showing cached data'), findsNothing);
  });

  testWidgets('money figures follow the org reporting currency, not a `\$`', (
    tester,
  ) async {
    // The dashboard's figures are rollups with no row to read a currency
    // from, so the payload names the one it denominated them in. This screen
    // used to declare `NumberFormat.compactCurrency(symbol: '\$')` at module
    // level, so a ZAR-reporting tenant read its whole book in dollars.
    ApiClient().debugConfigure(
      client: MockClient((req) async {
        if (req.url.path == '/api/dashboard') {
          return _json(_dashboardJson(reportingCurrency: 'ZAR'));
        }
        return http.Response('not found', 404);
      }),
    );

    await tester.pumpWidget(_localized(const DashboardScreen()));
    await _pumpUntil(tester, find.byType(TotalRow));

    expect(find.text(formatMoney(3000, currency: 'ZAR')), findsOneWidget);
    expect(find.textContaining(r'$'), findsNothing);
    await tester.scrollUntilVisible(_loaded, 200);
    expect(find.text(formatMoney(45000, currency: 'ZAR')), findsOneWidget);
    expect(find.textContaining(r'$'), findsNothing);
  });

  testWidgets('a payload with no reporting block renders figures bare', (
    tester,
  ) async {
    // Degradation, not a fallback: without `reporting` the only figures on
    // offer are naive cross-currency sums, and there is no code that honestly
    // describes them.
    ApiClient().debugConfigure(
      client: MockClient((req) async {
        if (req.url.path == '/api/dashboard') {
          return _json(_dashboardJson(reportingCurrency: null));
        }
        return http.Response('not found', 404);
      }),
    );

    await tester.pumpWidget(_localized(const DashboardScreen()));
    await _pumpUntil(tester, find.byType(TotalRow));

    expect(find.text('3,000.00'), findsOneWidget);
    expect(find.textContaining(r'$'), findsNothing);
  });

  group('hierarchy, empty state and accessibility', () {
    testWidgets('what needs the user leads, then what is due, then age, then '
        'the book; section titles are headings', (tester) async {
      final semantics = tester.ensureSemantics();
      ApiClient().debugConfigure(
        client: MockClient((req) async => _json(_dashboardJson())),
      );
      tester.view.physicalSize = const Size(400, 2400);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);

      await tester.pumpWidget(_localized(const DashboardScreen()));
      await _pumpUntil(tester, _loaded);

      final order = [
        ('NEEDS YOU', 'Needs you'),
        ('COMING DUE', 'Coming due'),
        ('WHAT YOU OWE, BY AGE', 'What you owe, by age'),
        ('OVERVIEW', 'Overview'),
        ('TOP VENDORS', 'Top Vendors'),
      ];
      double? previous;
      for (final (shown, spoken) in order) {
        final title = find.text(shown);
        expect(title, findsOneWidget, reason: shown);
        final top = tester.getTopLeft(title).dy;
        if (previous != null) expect(top, greaterThan(previous));
        previous = top;
        // Announced as written, not spelled out as capitals.
        expect(
          tester.getSemantics(title),
          isSemantics(label: spoken, isHeader: true),
        );
      }
      // A vendor row announces once, not as three fragments.
      expect(
        find.bySemanticsLabel(r'Acme Corp, $20K, 4 invoices'),
        findsOneWidget,
      );
      // No empty notice on a populated book.
      expect(find.textContaining('No invoices yet'), findsNothing);
      semantics.dispose();
    });

    testWidgets('an empty book says so instead of a screen of zeros', (
      tester,
    ) async {
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async => _json(
            _dashboardJson(
              totalInvoices: 0,
              totalAmount: 0,
              pipeline: {},
              vendorSpend: [],
              upcomingPayments: [],
              upcomingTotalAmount: 0,
              aging: {
                'current': 0,
                'days_30': 0,
                'days_60': 0,
                'days_90': 0,
                'days_90_plus': 0,
              },
            ),
          ),
        ),
      );

      await tester.pumpWidget(_localized(const DashboardScreen()));
      await _pumpUntil(tester, find.textContaining('No invoices yet'));

      expect(
        find.text(
          'No invoices yet. Captured and uploaded invoices will '
          'appear here.',
        ),
        findsOneWidget,
      );
      await tester.scrollUntilVisible(find.text('No vendor spend yet.'), 200);
      expect(find.text('No vendor spend yet.'), findsOneWidget);
    });

    // English, and German (the longest of the six), with the Needs you
    // review and failed rows present.
    for (final locale in [const Locale('en'), const Locale('de')]) {
    testWidgets('survives a 200% text scale on a phone without overflow '
        '(${locale.languageCode})', (
      tester,
    ) async {
      tester.view.physicalSize = const Size(390 * 3, 844 * 3);
      tester.view.devicePixelRatio = 3;
      addTearDown(tester.view.reset);
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async => _json(
            _dashboardJson(
              reportingCurrency: 'ZAR',
              pipeline: {'ready_for_review': 3, 'failed': 2},
              unconverted: 2,
              agingUnconverted: 1,
              aging: {
                'current': 45300,
                'days_30': 1234567,
                'days_60': 98765,
                'days_90': 5555,
                'days_90_plus': 4321,
              },
            ),
          ),
        ),
      );

      await tester.pumpWidget(
        MaterialApp(
          locale: locale,
          localizationsDelegates: appLocalizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          builder: (context, child) => MediaQuery(
            data: MediaQuery.of(context)
                .copyWith(textScaler: const TextScaler.linear(2)),
            child: child!,
          ),
          home: const DashboardScreen(),
        ),
      );
      await _pumpUntil(tester, find.byType(TotalRow));
      expect(tester.takeException(), isNull);
      expect(find.byKey(const ValueKey('home-needs-failed')), findsOneWidget);
      expect(
        find.byKey(const ValueKey('home-needs-awaiting-review')),
        findsOneWidget,
      );

      if (locale.languageCode == 'en') {
        // At this scale the legend goes one band to a row, so "1 to 30 days
        // late" starts below "Not yet due" rather than beside it.
        await tester.scrollUntilVisible(find.text('1 to 30 days late'), 200);
        expect(
          tester.getTopLeft(find.text('1 to 30 days late')).dy,
          greaterThan(tester.getTopLeft(find.text('Not yet due')).dy),
        );
      }
      await tester.scrollUntilVisible(find.text('Acme Corp'), 200);
      expect(tester.takeException(), isNull);
    });
    }
  });

  group('part-converted rollups are disclosed beside their figures', () {
    // Each reporting-currency rollup keeps an invoice it could not convert in
    // at FACE value and counts it. The figure is correctly NAMED either way;
    // what the reader cannot see is that it mixes currencies — so each count
    // is said beside the figure it describes, and nothing is said at zero.
    testWidgets('the book, the upcoming total, the aging bands and the vendor '
        'ranking each say how many rows went in at face value', (tester) async {
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async => _json(
            _dashboardJson(
              reportingCurrency: 'EUR',
              unconverted: 3,
              upcomingUnconverted: 1,
              agingUnconverted: 2,
              vendorSpend: [
                {
                  'vendor': 'PartialCo',
                  'amount': 20000,
                  'invoice_count': 4,
                  'unconverted_count': 1,
                },
                {
                  'vendor': 'CleanCo',
                  'amount': 15000,
                  'invoice_count': 3,
                  'unconverted_count': 0,
                },
              ],
            ),
          ),
        ),
      );

      await tester.pumpWidget(_localized(const DashboardScreen()));
      await _pumpUntil(tester, find.byType(TotalRow));

      // In screen order (Upcoming, aging, the book, vendors), scrolling to
      // each: the list is lazy, so a note is only built once it is near the
      // viewport and disposed once it scrolls well past.
      final upcomingNote = find.text(
        'Upcoming: partial — 1 invoice with no exchange rate into '
        'EUR, counted at face value, so the total mixes currencies by '
        'that much.',
      );
      await tester.scrollUntilVisible(upcomingNote, 200);
      expect(upcomingNote, findsOneWidget);
      final agingNote = find.text(
        'Partial: 2 invoices with no exchange rate into EUR, counted '
        'at face value — the bands below mix currencies by that much.',
      );
      await tester.scrollUntilVisible(agingNote, 200);
      expect(agingNote, findsOneWidget);
      final bookNote = find.text(
        'Total billed: partial — 3 invoices with no exchange rate '
        'into EUR, counted at face value, so the total mixes currencies '
        'by that much.',
      );
      await tester.scrollUntilVisible(bookNote, 200);
      expect(bookNote, findsOneWidget);

      final vendorNote = find.text(
        'Partial: 1 invoice with no exchange rate into EUR, counted at face '
        'value — so these vendors are not all ranked in the same currency. '
        'Book the missing rate before acting on the order.',
      );
      await tester.scrollUntilVisible(vendorNote, 200);
      expect(vendorNote, findsOneWidget);
      // The row says WHICH vendor; the clean one keeps its plain subtitle.
      await tester.scrollUntilVisible(find.text('CleanCo'), 200);
      expect(find.text('4 invoices · 1 at face value'), findsOneWidget);
      expect(find.text('3 invoices'), findsOneWidget);
    });

    testWidgets('a fully converted book says nothing', (tester) async {
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async => _json(
            _dashboardJson(
              vendorSpend: [
                {
                  'vendor': 'ConvertedCo',
                  'amount': 20000,
                  'invoice_count': 4,
                  'unconverted_count': 0,
                },
              ],
            ),
          ),
        ),
      );

      await tester.pumpWidget(_localized(const DashboardScreen()));
      await _pumpUntil(tester, find.byType(TotalRow));

      // Checked at the top of the list and again at the bottom: the list is
      // lazy, so one look covers only the rows built near the viewport.
      expect(find.byType(PartialConversionNote), findsNothing);
      expect(find.textContaining('face value'), findsNothing);
      await tester.scrollUntilVisible(find.text('ConvertedCo'), 200);
      expect(find.byType(PartialConversionNote), findsNothing);
      expect(find.textContaining('face value'), findsNothing);
      expect(find.text('4 invoices'), findsOneWidget);
    });

    testWidgets('the vendor note counts only the vendors it renders', (
      tester,
    ) async {
      // The list shows five; a sixth vendor's unconverted invoice is not part
      // of the ranking on screen, so a note about it would describe rows the
      // reader cannot find.
      final vendors = [
        for (var i = 0; i < 5; i++)
          {
            'vendor': 'Shown $i',
            'amount': 9000 - i,
            'invoice_count': 1,
            'unconverted_count': 0,
          },
        {
          'vendor': 'Hidden',
          'amount': 1,
          'invoice_count': 1,
          'unconverted_count': 7,
        },
      ];
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async => _json(_dashboardJson(vendorSpend: vendors)),
        ),
      );

      await tester.pumpWidget(_localized(const DashboardScreen()));
      await _pumpUntil(tester, find.byType(TotalRow));
      await tester.scrollUntilVisible(find.text('Shown 4'), 200);

      expect(find.byType(PartialConversionNote), findsNothing);
      expect(find.textContaining('face value'), findsNothing);
    });
  });

  group('overdue and due soon', () {
    // Ten upcoming rows — the server's cap — while fifteen invoices are
    // overdue and two fall due this week.
    final tenRows = List<Map<String, dynamic>>.generate(
      10,
      (i) => {'amount': 10, 'is_overdue': true},
    );
    final due = <String, dynamic>{
      'overdue_count': 15,
      'overdue_total': [
        {'currency': 'EUR', 'amount': 1000, 'count': 1},
        {'currency': 'USD', 'amount': 2120, 'count': 14},
      ],
      'due_soon_count': 2,
      'due_soon_total': [
        {'currency': 'USD', 'amount': 2000, 'count': 2},
      ],
    };

    testWidgets('Overdue reads the whole-book count per currency, and due '
        'soon is its own count, not the capped list', (tester) async {
      final semantics = tester.ensureSemantics();
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async =>
              _json(_dashboardJson(upcomingPayments: tenRows, due: due)),
        ),
      );

      await tester.pumpWidget(_localized(const DashboardScreen()));
      await _pumpUntil(tester, find.byType(TotalRow));

      // Each currency its own figure, never summed across them.
      final eur = formatMoney(1000, currency: 'EUR');
      final usd = formatMoney(2120, currency: 'USD');
      expect(find.text(eur), findsOneWidget);
      expect(find.text(usd), findsOneWidget);
      expect(
        find.bySemanticsLabel('Overdue, 15 invoices, $eur, $usd'),
        findsOneWidget,
      );
      // The "Needs you" row says how many, and jumps to them.
      expect(
        find.bySemanticsLabel('15 invoices overdue, Past due and not yet paid'),
        findsOneWidget,
      );

      // Due soon: the two due this week, in their own currency — not the ten
      // capped rows, and not the reporting rollup of them.
      final soon = formatMoney(2000, currency: 'USD');
      expect(
        find.bySemanticsLabel('Due in the next 7 days, 2 invoices, $soon'),
        findsOneWidget,
      );
      expect(find.text('Upcoming'), findsNothing);
      expect(find.text('10 invoices'), findsNothing);
      semantics.dispose();
    });

    testWidgets('nothing overdue: a zero total, and no row needs the user', (
      tester,
    ) async {
      final semantics = tester.ensureSemantics();
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async => _json(
            _dashboardJson(
              // Nothing in review and nothing failed either.
              pipeline: {'approved': 5},
              due: {
                'overdue_count': 0,
                'overdue_total': <Object>[],
                'due_soon_count': 0,
                'due_soon_total': <Object>[],
              },
            ),
          ),
        ),
      );

      await tester.pumpWidget(_localized(const DashboardScreen()));
      await _pumpUntil(tester, find.byType(TotalRow));

      final zero = formatMoney(0, currency: 'USD');
      expect(
        find.bySemanticsLabel('Overdue, 0 invoices, $zero'),
        findsOneWidget,
      );
      expect(find.byType(ActionRow), findsNothing);
      // Every count this reader gets was read, and each is zero: calm.
      expect(find.text('Nothing needs you right now.'), findsOneWidget);
      semantics.dispose();
    });

    testWidgets('a payload without the counts shows no Overdue figure, and '
        'does not claim nothing needs the user', (tester) async {
      // Nothing in review or failed, so the overdue count is the unknown.
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async => _json(_dashboardJson(pipeline: {'approved': 5})),
        ),
      );

      await tester.pumpWidget(_localized(const DashboardScreen()));
      await _pumpUntil(tester, find.byType(TotalRow));

      // Absent, never a `0` nobody reported.
      expect(find.text('Overdue'), findsNothing);
      expect(find.text('Nothing needs you right now.'), findsNothing);
      expect(
        find.text(
          "Some of your work couldn't be checked. Pull down to refresh.",
        ),
        findsOneWidget,
      );
    });

    testWidgets('tapping the overdue row opens the overdue invoices, and it '
        'is one button to a screen reader', (tester) async {
      final semantics = tester.ensureSemantics();
      ApiClient().debugConfigure(
        client: MockClient((req) async => _json(_dashboardJson(due: due))),
      );
      var opened = 0;

      await tester.pumpWidget(
        _localized(DashboardScreen(onShowOverdue: () => opened++)),
      );
      await _pumpUntil(tester, find.byType(TotalRow));

      final row = find.byKey(const ValueKey('home-needs-overdue'));
      expect(row, findsOneWidget);
      expect(
        tester.getSemantics(row),
        isSemantics(
          isButton: true,
          hasTapAction: true,
          label: '15 invoices overdue, Past due and not yet paid',
        ),
      );
      expect(tester.getSize(row).height, greaterThanOrEqualTo(64));

      await tester.tap(row);
      await tester.pump();
      expect(opened, 1);

      // The totals are figures, not buttons.
      expect(
        tester.getSemantics(find.widgetWithText(TotalRow, 'Overdue')),
        isSemantics(isButton: false, hasTapAction: false),
      );
      semantics.dispose();
    });

    testWidgets('without a tap-through the overdue row is not a button', (
      tester,
    ) async {
      final semantics = tester.ensureSemantics();
      ApiClient().debugConfigure(
        client: MockClient((req) async => _json(_dashboardJson(due: due))),
      );

      await tester.pumpWidget(_localized(const DashboardScreen()));
      await _pumpUntil(tester, find.byType(TotalRow));

      expect(
        tester.getSemantics(find.byKey(const ValueKey('home-needs-overdue'))),
        isSemantics(isButton: false, hasTapAction: false),
      );
      expect(find.byIcon(Icons.chevron_right), findsNothing);
      semantics.dispose();
    });

    testWidgets('the offline cache keeps the counts', (tester) async {
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async =>
              _json(_dashboardJson(upcomingPayments: tenRows, due: due)),
        ),
      );
      await store.fetch();

      ApiClient().debugConfigure(
        client: MockClient((req) async => throw Exception('offline')),
      );
      await store.fetch();

      expect(store.fromCache, isTrue);
      expect(store.data!.overdue!.count, 15);
      expect(
        store.data!.overdue!.byCurrency.map((c) => (c.currency, c.amount)),
        [('EUR', 1000.0), ('USD', 2120.0)],
      );
      expect(store.data!.dueSoon!.count, 2);
      expect(store.data!.aging.ninetyDays, 700.0);
    });

    testWidgets('a currency-less group renders without a symbol', (
      tester,
    ) async {
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async => _json(
            _dashboardJson(
              due: {
                'overdue_count': 1,
                'overdue_total': [
                  {'currency': null, 'amount': 500, 'count': 1},
                ],
                'due_soon_count': 0,
                'due_soon_total': <Object>[],
              },
            ),
          ),
        ),
      );

      await tester.pumpWidget(_localized(const DashboardScreen()));
      await _pumpUntil(tester, find.byType(TotalRow));

      final row = tester.widget<TotalRow>(
        find.widgetWithText(TotalRow, 'Overdue'),
      );
      expect(row.amounts, [formatMoney(500)]);
    });

    testWidgets('the overdue row says how late the oldest invoice is', (
      tester,
    ) async {
      final semantics = tester.ensureSemantics();
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async =>
              _json(_dashboardJson(due: {...due, 'overdue_oldest_days': 12})),
        ),
      );

      await tester.pumpWidget(_localized(const DashboardScreen()));
      await _pumpUntil(tester, find.byType(TotalRow));

      expect(
        find.bySemanticsLabel(
          '15 invoices overdue, The oldest is 12 days late',
        ),
        findsOneWidget,
      );
      expect(find.text('The oldest is 12 days late'), findsOneWidget);
      semantics.dispose();
    });

    testWidgets('one overdue invoice, one day late: singular words', (
      tester,
    ) async {
      final semantics = tester.ensureSemantics();
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async => _json(
            _dashboardJson(
              due: {
                'overdue_count': 1,
                'overdue_total': [
                  {'currency': 'USD', 'amount': 90, 'count': 1},
                ],
                'overdue_oldest_days': 1,
                'due_soon_count': 0,
                'due_soon_total': <Object>[],
              },
            ),
          ),
        ),
      );

      await tester.pumpWidget(_localized(const DashboardScreen()));
      await _pumpUntil(tester, find.byType(TotalRow));

      expect(
        find.bySemanticsLabel('1 invoice overdue, It is 1 day late'),
        findsOneWidget,
      );
      semantics.dispose();
    });

    for (final (name, days) in [
      ('absent', const <String, dynamic>{}),
      ('null', const <String, dynamic>{'overdue_oldest_days': null}),
      ('not a count', const <String, dynamic>{'overdue_oldest_days': 'x'}),
    ]) {
      testWidgets('an oldest age that is $name keeps the generic line', (
        tester,
      ) async {
        final semantics = tester.ensureSemantics();
        ApiClient().debugConfigure(
          client: MockClient(
            (req) async => _json(_dashboardJson(due: {...due, ...days})),
          ),
        );

        await tester.pumpWidget(_localized(const DashboardScreen()));
        await _pumpUntil(tester, find.byType(TotalRow));

        expect(
          find.bySemanticsLabel(
            '15 invoices overdue, Past due and not yet paid',
          ),
          findsOneWidget,
        );
        expect(find.textContaining('null'), findsNothing);
        semantics.dispose();
      });
    }

    testWidgets('the offline cache keeps the oldest age', (tester) async {
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async =>
              _json(_dashboardJson(due: {...due, 'overdue_oldest_days': 40})),
        ),
      );
      await store.fetch();
      ApiClient().debugConfigure(
        client: MockClient((req) async => throw Exception('offline')),
      );
      await store.fetch();

      expect(store.fromCache, isTrue);
      expect(store.data!.overdueOldestDays, 40);
    });
  });

  _secondLines();

  _phoneLayoutGuard();
}

/// The "Needs you" rows' second lines, from the figures the server sends
/// beside each count — and the generic line when it sends none.
void _secondLines() {
  // The web dashboard's "To do today" rules (dashboardTodos.ts), on the
  // phone's "Needs you": the review count is split into "yours" and
  // "another approver's" only when the reader approves and their own queue
  // is known; otherwise it is the plain count. Failed reads are for everyone.
  // A zero count adds no row.
  group('Needs you: review and failed rows', () {
    const toApprove = ValueKey('home-needs-to-approve');
    const others = ValueKey('home-needs-awaiting-others');
    const review = ValueKey('home-needs-awaiting-review');
    const failed = ValueKey('home-needs-failed');
    final noneDue = {
      'overdue_count': 0,
      'overdue_total': <Object>[],
      'due_soon_count': 0,
      'due_soon_total': <Object>[],
    };

    Map<String, dynamic> queueOf(int n) => {
      'counts': {'ready_for_review': n},
      'total': n,
      'totals': <Object>[],
    };

    Future<void> pumpNeeds(WidgetTester tester) async {
      await tester.pumpWidget(_localized(const DashboardScreen()));
      await _pumpUntil(tester, _loaded);
    }

    String labelOf(WidgetTester tester, Key key) =>
        tester.getSemantics(find.byKey(key)).label;

    testWidgets('a reader who cannot approve sees the plain review count '
        'and the failed count', (tester) async {
      final semantics = tester.ensureSemantics();
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async => _json(
            _dashboardJson(
              pipeline: {'ready_for_review': 3, 'failed': 2},
              due: noneDue,
            ),
          ),
        ),
      );
      await pumpNeeds(tester);

      expect(find.byKey(toApprove), findsNothing);
      expect(find.byKey(others), findsNothing);
      expect(
        labelOf(tester, review),
        '3 invoices waiting for review, Ready for an approver',
      );
      expect(
        labelOf(tester, failed),
        "2 invoices need fixing, Couldn't be read or sent",
      );
      // Review before failed, as on the web.
      expect(
        tester.getTopLeft(find.byKey(review)).dy,
        lessThan(tester.getTopLeft(find.byKey(failed)).dy),
      );
      semantics.dispose();
    });

    testWidgets('one of each: singular words', (tester) async {
      final semantics = tester.ensureSemantics();
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async => _json(
            _dashboardJson(
              pipeline: {'ready_for_review': 1, 'failed': 1},
              due: noneDue,
            ),
          ),
        ),
      );
      await pumpNeeds(tester);

      expect(
        labelOf(tester, review),
        '1 invoice waiting for review, Ready for an approver',
      );
      expect(
        labelOf(tester, failed),
        "1 invoice needs fixing, Couldn't be read or sent",
      );
      semantics.dispose();
    });

    testWidgets('zero in review and zero failed add no row', (tester) async {
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async => _json(
            _dashboardJson(
              pipeline: {'ready_for_review': 0, 'failed': 0, 'approved': 4},
              due: noneDue,
            ),
          ),
        ),
      );
      await pumpNeeds(tester);

      for (final key in [toApprove, others, review, failed]) {
        expect(find.byKey(key), findsNothing);
      }
      expect(find.text('Nothing needs you right now.'), findsOneWidget);
    });

    testWidgets('an approver: their own queue, then the rest of the review '
        'count as another approver\'s', (tester) async {
      final semantics = tester.ensureSemantics();
      await _signInAdmin(
        _adminClient(
          dashboard: _dashboardJson(
            pipeline: {'ready_for_review': 3},
            due: noneDue,
          ),
          counts: queueOf(1),
          summary: {'open': 0, 'escalated': 0},
        ),
      );
      await pumpNeeds(tester);

      expect(find.byKey(toApprove), findsOneWidget);
      expect(
        labelOf(tester, others),
        '2 invoices waiting for another approver, In review, but not yours '
        'to decide',
      );
      expect(find.byKey(review), findsNothing);
      expect(find.byKey(failed), findsNothing);
      semantics.dispose();
    });

    testWidgets('an approver whose queue is the whole review count sees no '
        '"another approver" row', (tester) async {
      await _signInAdmin(
        _adminClient(
          dashboard: _dashboardJson(
            pipeline: {'ready_for_review': 3},
            due: noneDue,
          ),
          counts: queueOf(3),
          summary: {'open': 0, 'escalated': 0},
        ),
      );
      await pumpNeeds(tester);

      expect(find.byKey(toApprove), findsOneWidget);
      expect(find.byKey(others), findsNothing);
      expect(find.byKey(review), findsNothing);
    });

    testWidgets('an approver whose queue is not read yet sees the plain '
        'review count, never a split', (tester) async {
      final semantics = tester.ensureSemantics();
      final client = _adminClient(
        dashboard: _dashboardJson(
          pipeline: {'ready_for_review': 3},
          due: noneDue,
        ),
        counts: queueOf(1),
      );
      FlutterSecureStorage.setMockInitialValues({});
      ApiClient().debugConfigure(client: client);
      expect(
        (await AuthStore.instance.login('a@acme.com', 'pw', 'acme')).isSuccess,
        isTrue,
      );
      addTearDown(AuthStore.instance.reset);
      // No fetchPending: the queue has not landed.
      await pumpNeeds(tester);

      expect(find.byKey(toApprove), findsNothing);
      expect(find.byKey(others), findsNothing);
      expect(
        labelOf(tester, review),
        '3 invoices waiting for review, Ready for an approver',
      );
      semantics.dispose();
    });

    testWidgets('without a tap-through the status rows are not buttons', (
      tester,
    ) async {
      final semantics = tester.ensureSemantics();
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async => _json(
            _dashboardJson(
              pipeline: {'ready_for_review': 3, 'failed': 2},
              due: noneDue,
            ),
          ),
        ),
      );
      await pumpNeeds(tester);
      for (final key in [review, failed]) {
        expect(
          tester.getSemantics(find.byKey(key)),
          isSemantics(isButton: false, hasTapAction: false),
          reason: '$key',
        );
      }
      semantics.dispose();
    });

    testWidgets('a tap hands the status to the shell', (tester) async {
      final opened = <String>[];
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async => _json(
            _dashboardJson(
              pipeline: {'ready_for_review': 3, 'failed': 2},
              due: noneDue,
            ),
          ),
        ),
      );
      await tester.pumpWidget(
        _localized(DashboardScreen(onShowStatus: opened.add)),
      );
      await _pumpUntil(tester, find.byKey(failed));
      await tester.tap(find.byKey(review));
      await tester.tap(find.byKey(failed));
      expect(opened, ['ready_for_review', 'failed']);
    });

    testWidgets('the label and the rows are localized', (tester) async {
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async => _json(
            _dashboardJson(pipeline: {'failed': 2}, due: noneDue),
          ),
        ),
      );
      await tester.pumpWidget(
        _localized(const DashboardScreen(), locale: const Locale('de')),
      );
      await _pumpUntil(tester, find.byKey(failed));
      expect(
        find.text('2 Rechnungen müssen korrigiert werden'),
        findsOneWidget,
      );
      await tester.scrollUntilVisible(find.text('Rechnungssumme'), 200);
      expect(find.text('Rechnungssumme'), findsOneWidget);
    });
  });

  group('Needs you second lines', () {
    final dashboard = _dashboardJson(
      due: {
        'overdue_count': 0,
        'overdue_total': <Object>[],
        'due_soon_count': 0,
        'due_soon_total': <Object>[],
      },
    );
    const toApprove = ValueKey('home-needs-to-approve');
    const exceptions = ValueKey('home-needs-exceptions');

    Future<String> labelOf(WidgetTester tester, Key key) async {
      await tester.pumpWidget(_localized(const DashboardScreen()));
      await _pumpUntil(tester, find.byKey(key));
      return tester.getSemantics(find.byKey(key)).label;
    }

    Map<String, dynamic> countsOf(List<Map<String, dynamic>> totals) => {
      'counts': {
        'ready_for_review': totals.fold<int>(
          0,
          (n, t) => n + (t['count'] as int),
        ),
      },
      'total': totals.fold<int>(0, (n, t) => n + (t['count'] as int)),
      'totals': totals,
    };

    testWidgets('one currency: what the queue is worth', (tester) async {
      final semantics = tester.ensureSemantics();
      await _signInAdmin(
        _adminClient(
          dashboard: dashboard,
          counts: countsOf([
            {'currency': 'USD', 'amount': 4310, 'count': 3},
          ]),
        ),
      );

      final usd = formatMoneyString('4310.00', currency: 'USD');
      expect(
        await labelOf(tester, toApprove),
        '3 invoices to approve, $usd in total',
      );
      expect(find.text('$usd in total'), findsOneWidget);
      semantics.dispose();
    });

    testWidgets('the count comes from the same response as the money, and '
        'the Approvals badge reads that count too', (tester) async {
      final semantics = tester.ensureSemantics();
      // The list request resolved the queue to 5, the counts request to 3:
      // the row's number and its money must describe one set.
      await _signInAdmin(
        _adminClient(
          dashboard: dashboard,
          listTotal: 5,
          counts: countsOf([
            {'currency': 'USD', 'amount': 4310, 'count': 3},
          ]),
        ),
      );

      expect(InvoiceStore.instance.pendingTotal, 5);
      expect(InvoiceStore.instance.awaitingDecisionCount, 3);
      expect(
        await labelOf(tester, toApprove),
        startsWith('3 invoices to approve, '),
      );
      semantics.dispose();
    });

    testWidgets('two currencies: each its own figure, never a sum', (
      tester,
    ) async {
      final semantics = tester.ensureSemantics();
      await _signInAdmin(
        _adminClient(
          dashboard: dashboard,
          counts: countsOf([
            {'currency': 'EUR', 'amount': 410.25, 'count': 1},
            {'currency': 'USD', 'amount': 4310, 'count': 2},
          ]),
        ),
      );

      final eur = formatMoneyString('410.25', currency: 'EUR');
      final usd = formatMoneyString('4310.00', currency: 'USD');
      expect(
        await labelOf(tester, toApprove),
        '3 invoices to approve, $eur + $usd in total',
      );
      semantics.dispose();
    });

    testWidgets('more than two currencies: the first two, then a count', (
      tester,
    ) async {
      final semantics = tester.ensureSemantics();
      await _signInAdmin(
        _adminClient(
          dashboard: dashboard,
          counts: countsOf([
            {'currency': 'EUR', 'amount': 410.25, 'count': 1},
            {'currency': 'GBP', 'amount': 99, 'count': 1},
            {'currency': 'USD', 'amount': 4310, 'count': 2},
            {'currency': null, 'amount': 500, 'count': 1},
          ]),
        ),
      );

      final eur = formatMoneyString('410.25', currency: 'EUR');
      final gbp = formatMoneyString('99.00', currency: 'GBP');
      expect(
        await labelOf(tester, toApprove),
        '5 invoices to approve, $eur + $gbp + 2 more currencies in total',
      );
      semantics.dispose();
    });

    testWidgets('a currency-less group shows its figure with no symbol', (
      tester,
    ) async {
      final semantics = tester.ensureSemantics();
      await _signInAdmin(
        _adminClient(
          dashboard: dashboard,
          counts: countsOf([
            {'currency': null, 'amount': 500, 'count': 1},
          ]),
        ),
      );

      expect(
        await labelOf(tester, toApprove),
        '1 invoice to approve, ${formatMoneyString('500.00')} in total',
      );
      expect(
        tester.widget<ActionRow>(find.byKey(toApprove)).subtitle,
        isNot(contains(r'$')),
      );
      semantics.dispose();
    });

    for (final (name, counts) in [
      ('a backend without `totals`', <String, dynamic>{'total': 3}),
      ('no counts route', null),
    ]) {
      testWidgets('$name keeps the generic line and the list\'s count', (
        tester,
      ) async {
        final semantics = tester.ensureSemantics();
        await _signInAdmin(_adminClient(dashboard: dashboard, counts: counts));

        expect(
          await labelOf(tester, toApprove),
          '3 invoices to approve, Waiting for your decision',
        );
        semantics.dispose();
      });
    }

    Map<String, dynamic> summary(int open, Object? blocking) => {
      'open': open,
      'escalated': 0,
      'resolved': 0,
      'dismissed': 0,
      'payment_blocking': ?blocking,
    };

    for (final (open, blocking, expected) in [
      (2, 2, '2 open exceptions, Each one is holding a payment'),
      (1, 1, '1 open exception, It is holding a payment'),
      (5, 2, '5 open exceptions, 2 are holding a payment'),
      (5, 1, '5 open exceptions, 1 is holding a payment'),
      (5, 0, '5 open exceptions, Waiting to be resolved'),
      (5, null, '5 open exceptions, Waiting to be resolved'),
    ]) {
      testWidgets('exceptions: $open open, $blocking holding a payment', (
        tester,
      ) async {
        final semantics = tester.ensureSemantics();
        await _signInAdmin(
          _adminClient(dashboard: dashboard, summary: summary(open, blocking)),
        );

        expect(await labelOf(tester, exceptions), expected);
        semantics.dispose();
      });
    }
  });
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

/// Nothing on the Home tab may be cut off on a 360dp phone, at any text size
/// the guard runs or in any language: test/support/layout_guard.dart. An
/// admin, so every row is drawn — all three "Needs you" rows and the
/// cash-flow link — with counts and figures as wide as they get.
void _phoneLayoutGuard() {
  group('on a 360dp phone', () {
    setUpAll(loadRoboto);

    for (final locale in _locales) {
      for (final scale in phoneTextScales) {
        testWidgets('no text is cut off, $locale, text scale $scale', (
          tester,
        ) async {
          usePhone(tester, textScale: scale);
          // The widest second lines: four currencies of large figures (two
          // named, the rest counted), some exceptions holding a payment, and
          // a four-digit age.
          await _signInAdmin(
            _adminClient(
              counts: {
                'counts': {'ready_for_review': 128},
                'total': 128,
                'totals': [
                  {'currency': 'EUR', 'amount': 1234567.89, 'count': 40},
                  {'currency': 'GBP', 'amount': 98765.43, 'count': 30},
                  {'currency': 'USD', 'amount': 2020864.12, 'count': 50},
                  {'currency': null, 'amount': 45678.9, 'count': 8},
                ],
              },
              summary: {
                'open': 1200,
                'escalated': 34,
                'resolved': 0,
                'dismissed': 0,
                'payment_blocking': 1199,
              },
              listTotal: 128,
              dashboard: _dashboardJson(
                totalInvoices: 1284,
                totalAmount: 2020864.12,
                aging: {
                  'current': 1234567.89,
                  'days_30': 98765.43,
                  'days_60': 45678.9,
                  'days_90': 12345.67,
                  'days_90_plus': 2020864.12,
                },
                due: {
                  'overdue_count': 1717,
                  'overdue_total': [
                    {'currency': 'USD', 'amount': 2020864.12, 'count': 12},
                    {'currency': 'EUR', 'amount': 12345.5, 'count': 5},
                  ],
                  'overdue_oldest_days': 1234,
                  'due_soon_count': 9,
                  'due_soon_total': [
                    {'currency': 'USD', 'amount': 98765.43, 'count': 9},
                  ],
                },
              ),
            ),
          );

          await tester.pumpWidget(
            _localized(const DashboardScreen(), locale: locale),
          );
          await _pumpUntil(tester, find.byType(TotalRow));
          // Every "Needs you" row is drawn (the cash-flow link further down
          // is reached by the scroll below).
          for (final key in [
            'home-needs-to-approve',
            'home-needs-exceptions',
            'home-needs-overdue',
          ]) {
            expect(find.byKey(ValueKey(key)), findsOneWidget, reason: key);
          }
          // ...each with its figure, not the generic line.
          final l = lookupAppLocalizations(locale);
          for (final (key, generic) in [
            ('home-needs-to-approve', l.homeToApproveDetail),
            ('home-needs-exceptions', l.homeExceptionsDetail),
            ('home-needs-overdue', l.homeOverdueDetail),
          ]) {
            final row = tester.widget<ActionRow>(find.byKey(ValueKey(key)));
            expect(row.subtitle, isNot(generic), reason: key);
          }

          await expectNoClippedTextWhileScrolling(tester);
        });
      }
    }
  });
}
