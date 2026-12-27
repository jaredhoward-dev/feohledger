import 'dart:convert';

import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

import 'package:feohledger_mobile/api/api_client.dart';
import 'package:feohledger_mobile/l10n/app_localizations_delegates.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/screens/approvals_screen.dart';
import 'package:feohledger_mobile/screens/cash_flow_screen.dart';
import 'package:feohledger_mobile/screens/dashboard_screen.dart';
import 'package:feohledger_mobile/screens/exceptions_screen.dart';
import 'package:feohledger_mobile/screens/home_screen.dart';
import 'package:feohledger_mobile/screens/invoices_screen.dart';
import 'package:feohledger_mobile/screens/more_screen.dart';
import 'package:feohledger_mobile/screens/payment_queue_screen.dart';
import 'package:feohledger_mobile/screens/payments_screen.dart';
import 'package:feohledger_mobile/services/offline_store.dart';
import 'package:feohledger_mobile/stores/auth_store.dart';
import 'package:feohledger_mobile/stores/contract_store.dart';
import 'package:feohledger_mobile/stores/dashboard_store.dart';
import 'package:feohledger_mobile/stores/exception_store.dart';
import 'package:feohledger_mobile/stores/invoice_store.dart';
import 'package:feohledger_mobile/stores/org_currency_store.dart';
import 'package:feohledger_mobile/stores/payment_queue_store.dart';
import 'package:feohledger_mobile/stores/vendor_store.dart';
import 'package:feohledger_mobile/stores/payment_store.dart';
import 'package:feohledger_mobile/utils/money.dart';
import 'package:feohledger_mobile/widgets/workspace_app_bar.dart';

import '../support/role_permissions.dart';

http.Response _json(Object body, [int status = 200]) => http.Response(
      jsonEncode(body),
      status,
      headers: {'content-type': 'application/json'},
    );

Map<String, dynamic> _meBody(
  List<String> roles, {
  List<String>? permissions,
}) =>
    {
      'id': 'u1',
      'email': 'demo@acme.com',
      'full_name': 'Demo User',
      'organization_id': 'org1',
      'roles': roles,
      'permissions': permissions ?? systemRolePermissions(roles),
    };

/// Minimal-but-valid dashboard payload so DashboardStore.fetch resolves to a
/// loaded state (and the dashboard child's spinner leaves the tree). With
/// [overdue] it carries the whole-book `overdue_*` pair ([overdueCount]
/// invoices), so Home can list (or rule out) its overdue row.
Map<String, dynamic> _dashboardBody({
  bool overdue = false,
  int overdueCount = 2,
  Map<String, int>? pipeline,
}) =>
    {
      if (overdue) ...{
        'overdue_count': overdueCount,
        'overdue_total': [
          if (overdueCount > 0)
            {'currency': 'USD', 'amount': 200, 'count': overdueCount},
        ],
      },
      'total_invoices': 3,
      'total_amount': 4200,
      'pipeline': pipeline ?? {'ready_for_review': 1, 'approved': 2},
      'vendor_spend': [
        {'vendor': 'Acme', 'amount': 1000, 'invoice_count': 2},
      ],
      'aging': {
        'current': 100,
        'days_30': 50,
        'days_60': 25,
        'days_90_plus': 10,
      },
      'monthly_trend': [],
      'upcoming_payments': [],
    };

Map<String, dynamic> _invoiceJson(String id, {String status = 'pending'}) => {
      'id': id,
      'invoice_number': 'INV-$id',
      'vendor_name': 'Acme',
      'amount': 100,
      'currency': 'USD',
      'status': status,
      'created_at': '2026-01-01T12:00:00',
    };

/// A MockClient that answers every fetch the HomeScreen's child screens make:
/// auth (login/me/logout), dashboard, invoices, and payments. The IndexedStack
/// builds ALL visible children at once, so each must resolve or their infinite
/// loaders leak a pending Timer past tear-down.
MockClient _homeClient(
  List<String> roles, {
  List<Map<String, dynamic>>? invoices,
  List<String>? permissions,
  bool overdue = false,
  int overdueCount = 2,
  bool orgReadFails = false,
  int exceptionsOpen = 0,
  int exceptionsEscalated = 0,
  int? paymentBlocking,
  int? overdueOldestDays,
  Map<String, dynamic>? counts,
  Map<String, int>? pipeline,
}) {
  return MockClient((req) async {
    final path = req.url.path;
    // The approvals queue's count and money; absent = a backend without the
    // route, which the Home row must survive.
    if (req.method == 'GET' && path == '/api/invoices/counts' && counts != null) {
      return _json(counts);
    }
    // The exception tally behind the Approvals badge (admin / AP manager).
    if (req.method == 'GET' && path == '/api/exceptions/summary') {
      return _json({
        'open': exceptionsOpen,
        'escalated': exceptionsEscalated,
        'resolved': 12,
        'dismissed': 4,
        'by_type': <String, int>{},
        'by_severity': <String, int>{},
        'payment_blocking': ?paymentBlocking,
      });
    }
    // The session-start read of the organization: its display name titles
    // the workspace bar.
    if (req.method == 'GET' && path == '/api/organization') {
      if (orgReadFails) return http.Response('boom', 500);
      return _json({
        'id': 'org1',
        'name': 'Acme Holdings',
        'slug': 'acme',
        'plan': 'pro',
        'created_at': '2026-01-01T00:00:00',
        'settings': <String, dynamic>{},
      });
    }
    if (req.method == 'POST' && path == '/api/auth/login') {
      return _json({'access_token': 'tok-123'});
    }
    if (req.method == 'GET' && path == '/api/auth/me') {
      return _json(_meBody(roles, permissions: permissions));
    }
    if (req.method == 'POST' && path == '/api/auth/logout') {
      return _json({});
    }
    if (req.method == 'GET' && path == '/api/dashboard') {
      return _json({
        ..._dashboardBody(
          overdue: overdue,
          overdueCount: overdueCount,
          pipeline: pipeline,
        ),
        'overdue_oldest_days': ?overdueOldestDays,
      });
    }
    if (req.method == 'GET' && path == '/api/invoices') {
      // Honour the `status` filter the way the real endpoint does. The
      // Approvals tab now asks the server for `status=ready_for_review`
      // instead of slicing the Invoices tab's already-fetched page, so a
      // fake that ignores the filter would hand it rows the API would
      // never have returned.
      final wanted = req.url.queryParameters['status'];
      final all = invoices ?? [_invoiceJson('1')];
      final rows = wanted == null
          ? all
          : all.where((i) => i['status'] == wanted).toList();
      return _json({'items': rows, 'total': rows.length});
    }
    if (req.method == 'GET' && path == '/api/payments') {
      return _json({
        'items': <Map<String, dynamic>>[],
        'total': 0,
        'page': 1,
        'page_size': 20,
      });
    }
    if (req.method == 'GET' && path == '/api/vendors') {
      return _json({'items': <Map<String, dynamic>>[]});
    }
    if (req.method == 'GET' && path == '/api/payments/queue') {
      return _json({
        'items': <Map<String, dynamic>>[],
        'total': 0,
        'total_amount': 0,
        'total_savings': 0,
      });
    }
    if (req.method == 'GET' && path == '/api/payments/summary') {
      return _json({
        'total_paid': 0,
        'total_pending': 0,
        'payment_count': 0,
        'total_rebates': 0,
        'queue_count': 0,
      });
    }
    if (req.method == 'GET' && path == '/api/payments/runs/') {
      return _json({'items': <Map<String, dynamic>>[], 'total': 0});
    }
    if (req.method == 'GET' && path == '/api/contracts') {
      return _json({'items': <Map<String, dynamic>>[]});
    }
    if (req.method == 'GET' && path == '/api/exceptions') {
      return _json({'items': <Map<String, dynamic>>[]});
    }
    return http.Response('not found', 404);
  });
}

void main() {
  // Ensure the test binding exists before we touch its binary messenger.
  TestWidgetsFlutterBinding.ensureInitialized();
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;

  setUpAll(() async {
    OfflineStore.instance.debugUseMemory();
  });

  setUp(() async {
    DashboardStore.instance.reset();
    InvoiceStore.instance.reset();
    ContractStore.instance.reset();
    ExceptionStore.instance.reset();
    VendorStore.instance.reset();
    PaymentQueueStore.instance.reset();
    PaymentStore.instance.reset();
    OrgCurrencyStore.instance.reset();
    await OfflineStore.instance.clear();
    FlutterSecureStorage.setMockInitialValues({});
    ApiClient().debugConfigure();

    // The Settings child queries local_auth in initState. No platform
    // implementation is registered in the test VM, so stub the default
    // local_auth channel to keep biometrics "unavailable" (switch hidden)
    // without leaking a MissingPluginException out of the fire-and-forget call.
    messenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/local_auth'),
      (call) async {
        switch (call.method) {
          case 'getAvailableBiometrics':
            return <String>[];
          case 'isDeviceSupported':
            return false;
        }
        return null;
      },
    );
  });

  tearDown(() {
    messenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/local_auth'),
      null,
    );
  });

  Future<void> loginAs(
    List<String> roles, {
    List<Map<String, dynamic>>? invoices,
    List<String>? permissions,
    bool overdue = false,
    int overdueCount = 2,
    bool orgReadFails = false,
    int exceptionsOpen = 0,
    int exceptionsEscalated = 0,
    int? paymentBlocking,
    int? overdueOldestDays,
    Map<String, dynamic>? counts,
    Map<String, int>? pipeline,
  }) async {
    ApiClient().debugConfigure(
      client: _homeClient(
        roles,
        invoices: invoices,
        permissions: permissions,
        overdue: overdue,
        overdueCount: overdueCount,
        orgReadFails: orgReadFails,
        exceptionsOpen: exceptionsOpen,
        exceptionsEscalated: exceptionsEscalated,
        paymentBlocking: paymentBlocking,
        overdueOldestDays: overdueOldestDays,
        counts: counts,
        pipeline: pipeline,
      ),
    );
    final result =
        await AuthStore.instance.login('demo@acme.com', 'demo', 'acme');
    expect(result.isSuccess, isTrue);
  }

  /// The labels of the bottom-bar destinations, in order. Reading the bar's
  /// own model avoids matching any screen's text.
  List<String> navLabels(WidgetTester tester) => tester
      .widget<NavigationBar>(find.byType(NavigationBar))
      .destinations
      .map((d) => (d as NavigationDestination).label)
      .toList();

  int selectedIndex(WidgetTester tester) =>
      tester.widget<NavigationBar>(find.byType(NavigationBar)).selectedIndex;

  /// A bottom-bar destination by its label, scoped to the bar.
  Finder navItem(String label) => find.descendant(
        of: find.byType(NavigationBar),
        matching: find.text(label),
      );

  /// Pumps bounded fixed frames until the home nav is mounted and every child
  /// loader has resolved — never pumpAndSettle (the spinners animate forever).
  Future<void> pumpHome(WidgetTester tester) async {
    await tester.pumpWidget(MaterialApp(
      localizationsDelegates: appLocalizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: const HomeScreen(),
    ));
    for (var i = 0;
        i < 30 &&
            find.byType(CircularProgressIndicator).evaluate().isNotEmpty;
        i++) {
      await tester.pump(const Duration(milliseconds: 50));
    }
    // One more drain so any post-fetch notifyListeners settles.
    await tester.pump(const Duration(milliseconds: 50));
  }

  /// Pumps fixed frames until [finder] matches, for a read that lands after
  /// [pumpHome] (a tab-select refetch, a page built on first visit).
  Future<void> pumpUntil(WidgetTester tester, Finder finder) async {
    for (var i = 0; i < 30 && finder.evaluate().isEmpty; i++) {
      await tester.pump(const Duration(milliseconds: 50));
    }
  }

  // ── The tab set per role ─────────────────────────────────────────────
  //
  // Home · Invoices · Approve · Pay · More, in that order. A tab the role
  // cannot use is left out, and nothing takes its place.

  testWidgets('clerk: Home / Invoices / More', (tester) async {
    await loginAs(['ap_clerk']);
    await pumpHome(tester);

    expect(navLabels(tester), ['Home', 'Invoices', 'More']);
    expect(find.byType(CircularProgressIndicator), findsNothing);
  });

  testWidgets(
      'a custom role granted invoice.approve gets four tabs; the tab follows '
      'the permission, not the role name', (tester) async {
    await loginAs(['ap_clerk', 'approver'], permissions: ['invoice.approve']);
    await pumpHome(tester);

    expect(navLabels(tester), ['Home', 'Invoices', 'Approve', 'More']);
  });

  // The CFO holds `invoice.approve` and is the ONLY role the
  // `require_cfo_above` gate accepts for a high-value invoice, so hiding
  // Approvals from them left such an invoice unapprovable from mobile.
  for (final role in ['cfo', 'ap_manager', 'admin']) {
    testWidgets('$role: all five tabs', (tester) async {
      await loginAs([role]);
      await pumpHome(tester);

      expect(
        navLabels(tester),
        ['Home', 'Invoices', 'Approve', 'Pay', 'More'],
      );
    });
  }

  testWidgets('the bar shows every label, not only the selected one',
      (tester) async {
    await loginAs(['admin']);
    await pumpHome(tester);

    expect(
      tester.widget<NavigationBar>(find.byType(NavigationBar)).labelBehavior,
      NavigationDestinationLabelBehavior.alwaysShow,
    );
    for (final label in ['Home', 'Invoices', 'Approve', 'Pay', 'More']) {
      expect(navItem(label), findsOneWidget, reason: label);
    }
  });

  // ── Tab roots ────────────────────────────────────────────────────────

  testWidgets('Home is selected on mount, under the workspace bar',
      (tester) async {
    await loginAs(['admin']);
    await pumpHome(tester);

    expect(selectedIndex(tester), 0);
    // The shell read the organization at session start: its display name is
    // the title, not the slug and no page title.
    final bar = find.byType(WorkspaceAppBar).hitTestable();
    expect(bar, findsOneWidget);
    expect(
      find.descendant(of: bar, matching: find.text('Acme Holdings')),
      findsOneWidget,
    );
    expect(find.descendant(of: bar, matching: find.text('acme')), findsNothing);
    expect(find.text('Dashboard'), findsNothing);
  });

  testWidgets('a failed organization read leaves the slug as the title',
      (tester) async {
    await loginAs(['ap_clerk'], orgReadFails: true);
    await pumpHome(tester);

    final bar = find.byType(WorkspaceAppBar).hitTestable();
    expect(
      find.descendant(of: bar, matching: find.text('acme')),
      findsOneWidget,
    );
  });

  testWidgets('every tab root carries the workspace bar', (tester) async {
    await loginAs(['admin']);
    await pumpHome(tester);

    for (final label in ['Home', 'Invoices', 'Approve', 'Pay', 'More']) {
      await tester.tap(navItem(label));
      await tester.pump(const Duration(milliseconds: 50));
      expect(
        find.byType(WorkspaceAppBar).hitTestable(),
        findsOneWidget,
        reason: label,
      );
      // The title is not a control: there is no workspace switcher yet.
      expect(
        find.descendant(
          of: find.byType(WorkspaceAppBar).hitTestable(),
          matching: find.byIcon(Icons.arrow_drop_down),
        ),
        findsNothing,
        reason: label,
      );
    }
  });

  testWidgets('tapping More shows the More list', (tester) async {
    await loginAs(['admin']);
    await pumpHome(tester);

    await tester.tap(navItem('More'));
    await tester.pump();

    expect(selectedIndex(tester), 4);
    expect(find.byType(MoreScreen).hitTestable(), findsOneWidget);
    // Its first row, on screen without scrolling.
    expect(
      find.byKey(const Key('more-vendors')).hitTestable(),
      findsOneWidget,
    );
  });

  testWidgets('switching to the Invoices tab shows fetched invoice content',
      (tester) async {
    await loginAs(
      ['ap_clerk'],
      invoices: [_invoiceJson('1'), _invoiceJson('2')],
    );
    await pumpHome(tester);

    await tester.tap(navItem('Invoices'));
    await tester.pump();

    expect(find.byType(InvoicesScreen).hitTestable(), findsOneWidget);
    // Two invoices fetched -> the empty-state copy must NOT be shown.
    expect(find.text('No invoices found'), findsNothing);
    expect(find.byType(CircularProgressIndicator), findsNothing);
  });

  // ── Approvals ────────────────────────────────────────────────────────

  testWidgets('Approvals tab shows the all-caught-up empty state when no '
      'invoices are awaiting review', (tester) async {
    // ap_manager (can approve) with only a non-review invoice -> pending is
    // empty, so the Approvals child paints its empty state, not a spinner.
    await loginAs(
      ['ap_manager'],
      invoices: [_invoiceJson('1', status: 'pending')],
    );
    await pumpHome(tester);

    await tester.tap(navItem('Approve'));
    // Selecting the tab refetches the queue: let that read land.
    await pumpUntil(tester, find.text('All caught up!'));

    expect(find.text('All caught up!'), findsOneWidget);
  });

  testWidgets('admin / AP manager: Approve has To approve and Exceptions '
      'segments, To approve first', (tester) async {
    await loginAs(['ap_manager']);
    await pumpHome(tester);

    await tester.tap(navItem('Approve'));
    await tester.pump(const Duration(milliseconds: 50));

    final segments = find.byKey(const ValueKey('approvals-segments'));
    expect(segments.hitTestable(), findsOneWidget);
    expect(find.byType(ApprovalsScreen).hitTestable(), findsOneWidget);

    await tester.tap(
      find.descendant(
        of: segments.hitTestable(),
        matching: find.text('Exceptions'),
      ),
    );
    await tester.pump(const Duration(milliseconds: 50));

    expect(find.byType(ExceptionsScreen).hitTestable(), findsOneWidget);
    expect(find.byType(ApprovalsScreen).hitTestable(), findsNothing);
  });

  // The exception queue is require_roles(admin, ap_manager): a CFO or an
  // approve-only custom role gets the approvals list alone, no control.
  for (final (name, roles, permissions) in [
    ('cfo', ['cfo'], null),
    ('an approve-only custom role', ['approver'], ['invoice.approve']),
  ]) {
    testWidgets('$name: Approve is the approvals list, no segments',
        (tester) async {
      await loginAs(roles, permissions: permissions);
      await pumpHome(tester);

      await tester.tap(navItem('Approve'));
      await tester.pump(const Duration(milliseconds: 50));

      expect(find.byType(ApprovalsScreen).hitTestable(), findsOneWidget);
      expect(find.byType(ExceptionsScreen), findsNothing);
      expect(find.byKey(const ValueKey('approvals-segments')), findsNothing);
    });
  }

  testWidgets('the Approvals tab carries the pending count, and selecting it '
      'refetches the queue', (tester) async {
    await loginAs(
      ['ap_manager'],
      invoices: [
        _invoiceJson('1', status: 'ready_for_review'),
        _invoiceJson('2', status: 'ready_for_review'),
        _invoiceJson('3', status: 'pending'),
      ],
    );
    var queueReads = 0;
    final inner = _homeClient(
      ['ap_manager'],
      invoices: [
        _invoiceJson('1', status: 'ready_for_review'),
        _invoiceJson('2', status: 'ready_for_review'),
      ],
    );
    ApiClient().debugConfigure(
      client: MockClient((req) {
        if (req.url.path == '/api/invoices' &&
            req.url.queryParameters['status'] == 'ready_for_review') {
          queueReads++;
        }
        // A fresh copy: `send` finalizes its request, and this one already
        // was, so forwarding it as-is throws and every read fails.
        final copy = http.Request(req.method, req.url)
          ..headers.addAll(req.headers)
          ..bodyBytes = req.bodyBytes;
        return inner.send(copy).then(http.Response.fromStream);
      }),
    );
    await pumpHome(tester);

    final badge = find.byKey(const ValueKey('approvals-tab-badge'));
    expect(badge, findsOneWidget);
    // The count is the Approvals queue's own read (a post-frame fetch), not
    // the dashboard's that pumpHome waits out: let that read land.
    await pumpUntil(
      tester,
      find.descendant(of: badge, matching: find.text('2')),
    );
    expect(
      find.descendant(of: badge, matching: find.text('2')),
      findsOneWidget,
    );

    final before = queueReads;
    await tester.tap(navItem('Approve'));
    await tester.pump(const Duration(milliseconds: 50));
    await tester.pump(const Duration(milliseconds: 50));
    expect(queueReads, greaterThan(before));
  });

  // ── The Approvals badge: approvals + exceptions ──────────────────────

  final twoToApprove = [
    _invoiceJson('1', status: 'ready_for_review'),
    _invoiceJson('2', status: 'ready_for_review'),
  ];

  /// The badge's numeral, once both reads have landed.
  Future<String?> badgeText(WidgetTester tester, String expected) async {
    final badge = find.byKey(const ValueKey('approvals-tab-badge'));
    await pumpUntil(
      tester,
      find.descendant(of: badge, matching: find.text(expected)),
    );
    final texts = tester
        .widgetList<Text>(find.descendant(of: badge, matching: find.byType(Text)))
        .map((t) => t.data)
        .toList();
    return texts.isEmpty ? null : texts.single;
  }

  for (final role in ['ap_manager', 'admin']) {
    testWidgets('$role: the badge adds unresolved exceptions to approvals, '
        'and says both in words', (tester) async {
      final handle = tester.ensureSemantics();
      // 2 to approve; 3 open + 1 escalated exceptions (resolved and
      // dismissed are not counted).
      await loginAs(
        [role],
        invoices: twoToApprove,
        exceptionsOpen: 3,
        exceptionsEscalated: 1,
      );
      await pumpHome(tester);

      expect(await badgeText(tester, '6'), '6');
      expect(
        find.bySemanticsLabel(
          RegExp('2 invoices to approve, 4 open exceptions'),
        ),
        findsOneWidget,
      );
      // The bare numeral is not read out on its own.
      expect(find.bySemanticsLabel('6'), findsNothing);
      handle.dispose();
    });
  }

  testWidgets('cfo: the badge is approvals only, and no tally is requested',
      (tester) async {
    final handle = tester.ensureSemantics();
    var summaryReads = 0;
    await loginAs(['cfo'], invoices: twoToApprove, exceptionsOpen: 7);
    final inner = _homeClient(['cfo'], invoices: twoToApprove, exceptionsOpen: 7);
    ApiClient().debugConfigure(
      client: MockClient((req) {
        if (req.url.path == '/api/exceptions/summary') summaryReads++;
        final copy = http.Request(req.method, req.url)
          ..headers.addAll(req.headers)
          ..bodyBytes = req.bodyBytes;
        return inner.send(copy).then(http.Response.fromStream);
      }),
    );
    await pumpHome(tester);
    await tester.tap(navItem('Approve'));
    await tester.pump(const Duration(milliseconds: 50));

    expect(await badgeText(tester, '2'), '2');
    expect(summaryReads, 0, reason: 'the summary would 403 for a CFO');
    expect(
      find.bySemanticsLabel(RegExp('2 invoices to approve')),
      findsOneWidget,
    );
    expect(find.bySemanticsLabel(RegExp('open exception')), findsNothing);
    handle.dispose();
  });

  // Not a payload the server sends today — admin and AP manager both hold
  // invoice.approve by default — but the badge must not assume it: a reader
  // with the exception queue and no approve permission gets exceptions only.
  testWidgets('exceptions access without invoice.approve: exceptions only',
      (tester) async {
    await loginAs(
      ['ap_manager'],
      permissions: <String>[],
      invoices: twoToApprove,
      exceptionsOpen: 5,
    );
    await pumpHome(tester);

    expect(await badgeText(tester, '5'), '5');
  });

  testWidgets('a failed tally adds nothing: the badge is approvals alone',
      (tester) async {
    await loginAs(['ap_manager'], invoices: twoToApprove);
    final inner = _homeClient(['ap_manager'], invoices: twoToApprove);
    ApiClient().debugConfigure(
      client: MockClient((req) {
        if (req.url.path == '/api/exceptions/summary') {
          return Future.value(http.Response('boom', 500));
        }
        final copy = http.Request(req.method, req.url)
          ..headers.addAll(req.headers)
          ..bodyBytes = req.bodyBytes;
        return inner.send(copy).then(http.Response.fromStream);
      }),
    );
    await pumpHome(tester);

    expect(await badgeText(tester, '2'), '2');
  });

  testWidgets('selecting the Approvals tab re-reads the tally', (tester) async {
    var summaryReads = 0;
    await loginAs(['admin']);
    final inner = _homeClient(['admin'], exceptionsOpen: 1);
    ApiClient().debugConfigure(
      client: MockClient((req) {
        if (req.url.path == '/api/exceptions/summary') summaryReads++;
        final copy = http.Request(req.method, req.url)
          ..headers.addAll(req.headers)
          ..bodyBytes = req.bodyBytes;
        return inner.send(copy).then(http.Response.fromStream);
      }),
    );
    await pumpHome(tester);
    final atStart = summaryReads;
    expect(atStart, 1, reason: 'one read at shell start, not one per bell');

    await tester.tap(navItem('Approve'));
    await tester.pump(const Duration(milliseconds: 50));
    expect(summaryReads, atStart + 1);

    // To the background and back, through the states the platform reports.
    for (final state in [
      AppLifecycleState.inactive,
      AppLifecycleState.hidden,
      AppLifecycleState.paused,
      AppLifecycleState.hidden,
      AppLifecycleState.inactive,
      AppLifecycleState.resumed,
    ]) {
      tester.binding.handleAppLifecycleStateChanged(state);
    }
    await tester.pump(const Duration(milliseconds: 50));
    expect(summaryReads, atStart + 2);
  });

  // ── Pay ──────────────────────────────────────────────────────────────

  testWidgets('Pay has Queue / Runs / History, History the payment list',
      (tester) async {
    await loginAs(['cfo']);
    await pumpHome(tester);

    await tester.tap(navItem('Pay'));
    await tester.pump(const Duration(milliseconds: 50));

    final tabs = find.byKey(const ValueKey('pay-tabs'));
    for (final label in ['Queue', 'Runs', 'History']) {
      expect(
        find.descendant(of: tabs, matching: find.text(label)),
        findsOneWidget,
        reason: label,
      );
    }

    await tester.tap(find.descendant(of: tabs, matching: find.text('History')));
    // The tab view slides the page in; let the slide finish and its read land.
    for (var i = 0; i < 10; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
    await pumpUntil(tester, find.text('No payments'));

    expect(find.byType(PaymentsScreen).hitTestable(), findsOneWidget);
    expect(find.text('No payments'), findsOneWidget);
  });

  // ── A permission change under the shell ──────────────────────────────
  //
  // `/auth/me` is re-read while the app runs (resume, the legal step), and a
  // role edited on the web changes the tab set under a user who is already
  // somewhere. The shell tracks the selected tab, not a position.

  /// Re-reads the profile as [roles] / [permissions], the way a resume does.
  Future<void> refreshAs(
    WidgetTester tester,
    List<String> roles, {
    List<String>? permissions,
  }) async {
    ApiClient().debugConfigure(
      client: _homeClient(roles, permissions: permissions),
    );
    await AuthStore.instance.refreshProfile();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 50));
  }

  String selectedLabel(WidgetTester tester) =>
      navLabels(tester)[selectedIndex(tester)];

  testWidgets('gaining Approvals while on More stays on More',
      (tester) async {
    await loginAs(['ap_clerk']);
    await pumpHome(tester);
    await tester.tap(navItem('More'));
    await tester.pump();
    expect(selectedLabel(tester), 'More');

    // Granted invoice.approve: a tab appears ahead of More.
    await refreshAs(tester, ['ap_clerk', 'approver'],
        permissions: ['invoice.approve']);

    expect(navLabels(tester), ['Home', 'Invoices', 'Approve', 'More']);
    expect(selectedLabel(tester), 'More');
    expect(find.byType(MoreScreen).hitTestable(), findsOneWidget);
  });

  testWidgets('losing Pay while on Pay goes to Home, not whatever slid into '
      'its place', (tester) async {
    await loginAs(['cfo']);
    await pumpHome(tester);
    await tester.tap(navItem('Pay'));
    await tester.pump();
    expect(selectedLabel(tester), 'Pay');

    await refreshAs(tester, ['ap_clerk']);

    expect(navLabels(tester), ['Home', 'Invoices', 'More']);
    expect(selectedLabel(tester), 'Home');
    expect(find.byType(DashboardScreen).hitTestable(), findsOneWidget);
  });

  testWidgets('a tab that survives a tab-set change keeps its state',
      (tester) async {
    // A CFO holding invoice.approve: Home, Invoices, Approve, Pay, More.
    await loginAs(['cfo'], permissions: ['invoice.approve']);
    await pumpHome(tester);
    await tester.tap(navItem('Pay'));
    await tester.pump(const Duration(milliseconds: 50));
    // Leave Pay on its Runs tab: state a rebuild would lose.
    await tester.tap(
      find.descendant(
        of: find.byKey(const ValueKey('pay-tabs')),
        matching: find.text('Runs'),
      ),
    );
    await tester.pump(const Duration(milliseconds: 400));
    // More is a hidden tab (offstage) but mounted.
    final payState = tester.state(find.byType(PaymentQueueScreen));
    final moreState = tester.state(
      find.byType(MoreScreen, skipOffstage: false),
    );

    // invoice.approve withdrawn: Approve, AHEAD of Pay and More, goes away,
    // so both move down a position.
    await refreshAs(tester, ['cfo'], permissions: <String>[]);

    expect(navLabels(tester), ['Home', 'Invoices', 'Pay', 'More']);
    expect(selectedLabel(tester), 'Pay');
    expect(
      tester.state(find.byType(PaymentQueueScreen)),
      same(payState),
      reason: 'Pay was moved, not rebuilt',
    );
    expect(
      tester.state(find.byType(MoreScreen, skipOffstage: false)),
      same(moreState),
    );
    expect(
      tester
          .widget<TabBar>(find.byKey(const ValueKey('pay-tabs')))
          .controller!
          .index,
      PaymentQueueScreen.runsTab,
      reason: 'still on Runs',
    );
  });

  // ── Home: "Needs you" ─────────────────────────────────────────────────
  //
  // One row per kind of waiting work, each behind the gate of the page it
  // opens and left out at zero; a tap switches the shell's tab (and the
  // Approvals segment), it does not push a second copy of the screen.

  const toApproveRow = ValueKey('home-needs-to-approve');
  const exceptionsRow = ValueKey('home-needs-exceptions');
  const overdueRow = ValueKey('home-needs-overdue');

  /// The "Needs you" rows on Home, by key, once every count has landed.
  Future<List<String>> needsRows(WidgetTester tester) async {
    await pumpUntil(tester, find.byKey(overdueRow));
    // The approvals queue and the tally land after the dashboard.
    for (var i = 0; i < 6; i++) {
      await tester.pump(const Duration(milliseconds: 50));
    }
    return [
      for (final key in [toApproveRow, exceptionsRow, overdueRow])
        if (find.byKey(key).evaluate().isNotEmpty) key.value,
    ];
  }

  for (final (name, roles, permissions, expected, cashFlow) in [
    // A clerk approves nothing and may not see the exception queue.
    ('clerk', ['ap_clerk'], null, ['home-needs-overdue'], false),
    // invoice.approve alone: the approvals row, never the exceptions one.
    (
      'an approve-only custom role',
      ['approver'],
      ['invoice.approve'],
      ['home-needs-to-approve', 'home-needs-overdue'],
      false,
    ),
    (
      'ap_manager',
      ['ap_manager'],
      null,
      ['home-needs-to-approve', 'home-needs-exceptions', 'home-needs-overdue'],
      false,
    ),
    (
      'admin',
      ['admin'],
      null,
      ['home-needs-to-approve', 'home-needs-exceptions', 'home-needs-overdue'],
      true,
    ),
    // The CFO approves but the exception queue is admin / AP manager.
    (
      'cfo',
      ['cfo'],
      null,
      ['home-needs-to-approve', 'home-needs-overdue'],
      true,
    ),
  ]) {
    testWidgets('$name: Needs you lists only what the role can act on', (
      tester,
    ) async {
      final handle = tester.ensureSemantics();
      await loginAs(
        roles,
        permissions: permissions,
        invoices: twoToApprove,
        exceptionsOpen: 3,
        overdue: true,
      );
      await pumpHome(tester);

      expect(await needsRows(tester), expected);
      if (expected.contains('home-needs-to-approve')) {
        expect(
          find.bySemanticsLabel(
            '2 invoices to approve, Waiting for your decision',
          ),
          findsOneWidget,
        );
      }
      if (expected.contains('home-needs-exceptions')) {
        expect(
          find.bySemanticsLabel('3 open exceptions, Waiting to be resolved'),
          findsOneWidget,
        );
      }
      // The cash-flow link follows the forecast's own gate (admin, CFO).
      expect(
        find.byKey(const ValueKey('home-cash-flow'), skipOffstage: false),
        cashFlow ? findsOneWidget : findsNothing,
      );
      // ...and is the only way in: the top bar carries no second chart
      // action beside the workspace name, for any role (#846).
      expect(
        find.descendant(
          of: find.byKey(const ValueKey('workspace-app-bar')),
          matching: find.byIcon(Icons.show_chart),
        ),
        findsNothing,
      );
      handle.dispose();
    });
  }

  testWidgets('the rows carry their figures, and the badge counts what the '
      'row counts', (tester) async {
    final handle = tester.ensureSemantics();
    // The list resolved the queue to two; the counts response, which also
    // carries the money, to three. Badge and row both say three.
    await loginAs(
      ['admin'],
      invoices: twoToApprove,
      exceptionsOpen: 3,
      paymentBlocking: 1,
      overdue: true,
      overdueOldestDays: 12,
      counts: {
        'counts': {'ready_for_review': 3},
        'total': 3,
        'totals': [
          {'currency': 'USD', 'amount': 4310, 'count': 3},
        ],
      },
    );
    await pumpHome(tester);
    await pumpUntil(tester, find.byKey(toApproveRow));

    final usd = formatMoneyString('4310.00', currency: 'USD');
    expect(
      find.bySemanticsLabel('3 invoices to approve, $usd in total'),
      findsOneWidget,
    );
    expect(
      find.bySemanticsLabel('3 open exceptions, 1 is holding a payment'),
      findsOneWidget,
    );
    expect(
      find.bySemanticsLabel('2 invoices overdue, The oldest is 12 days late'),
      findsOneWidget,
    );
    expect(await badgeText(tester, '6'), '6');
    handle.dispose();
  });

  testWidgets('a row with nothing in it is left out', (tester) async {
    // Nothing to approve and nothing overdue; two open exceptions.
    await loginAs(
      ['ap_manager'],
      exceptionsOpen: 2,
      overdue: true,
      overdueCount: 0,
    );
    await pumpHome(tester);
    await pumpUntil(tester, find.byKey(exceptionsRow));

    expect(find.byKey(exceptionsRow), findsOneWidget);
    expect(find.byKey(toApproveRow), findsNothing);
    expect(find.byKey(overdueRow), findsNothing);
    expect(find.text('Nothing needs you right now.'), findsNothing);
  });

  testWidgets('nothing waiting: one calm line instead of an empty card', (
    tester,
  ) async {
    // Nothing in review and nothing failed either.
    await loginAs(
      ['admin'],
      overdue: true,
      overdueCount: 0,
      pipeline: {'approved': 3},
    );
    await pumpHome(tester);
    await pumpUntil(tester, find.text('Nothing needs you right now.'));

    expect(find.text('Nothing needs you right now.'), findsOneWidget);
    for (final key in [toApproveRow, exceptionsRow, overdueRow]) {
      expect(find.byKey(key), findsNothing);
    }
  });

  testWidgets('a count that could not be read is not reported as nothing', (
    tester,
  ) async {
    // The tally fails; nothing else is waiting.
    const calm = {'approved': 3};
    await loginAs(
      ['ap_manager'],
      overdue: true,
      overdueCount: 0,
      pipeline: calm,
    );
    final inner = _homeClient(
      ['ap_manager'],
      overdue: true,
      overdueCount: 0,
      pipeline: calm,
    );
    ApiClient().debugConfigure(
      client: MockClient((req) {
        if (req.url.path == '/api/exceptions/summary') {
          return Future.value(http.Response('boom', 500));
        }
        final copy = http.Request(req.method, req.url)
          ..headers.addAll(req.headers)
          ..bodyBytes = req.bodyBytes;
        return inner.send(copy).then(http.Response.fromStream);
      }),
    );
    await pumpHome(tester);
    final unchecked = find.text(
      "Some of your work couldn't be checked. Pull down to refresh.",
    );
    await pumpUntil(tester, unchecked);

    expect(unchecked, findsOneWidget);
    expect(find.text('Nothing needs you right now.'), findsNothing);
  });

  testWidgets('the approvals row opens the Approvals tab on To approve', (
    tester,
  ) async {
    await loginAs(['ap_manager'], invoices: twoToApprove, exceptionsOpen: 1);
    await pumpHome(tester);
    await pumpUntil(tester, find.byKey(toApproveRow));

    await tester.tap(find.byKey(toApproveRow));
    await tester.pump(const Duration(milliseconds: 50));

    expect(selectedLabel(tester), 'Approve');
    expect(find.byType(ApprovalsScreen).hitTestable(), findsOneWidget);
    expect(find.byType(ExceptionsScreen).hitTestable(), findsNothing);
  });

  testWidgets('the exceptions row opens the Approvals tab on Exceptions, '
      'and the segment control still switches pages', (tester) async {
    await loginAs(['admin'], invoices: twoToApprove, exceptionsOpen: 2);
    await pumpHome(tester);
    await pumpUntil(tester, find.byKey(exceptionsRow));

    await tester.tap(find.byKey(exceptionsRow));
    await tester.pump(const Duration(milliseconds: 50));

    expect(selectedLabel(tester), 'Approve');
    expect(find.byType(ExceptionsScreen).hitTestable(), findsOneWidget);
    expect(find.byType(ApprovalsScreen).hitTestable(), findsNothing);

    // The reader picks To approve on the control: the shell follows.
    final segments = find.byKey(const ValueKey('approvals-segments'));
    await tester.tap(
      find.descendant(
        of: segments.hitTestable(),
        matching: find.text('To approve'),
      ),
    );
    await tester.pump(const Duration(milliseconds: 50));
    expect(find.byType(ApprovalsScreen).hitTestable(), findsOneWidget);

    // Back on Home, the exceptions row opens Exceptions again, wherever the
    // control was left.
    await tester.tap(navItem('Home'));
    await tester.pump(const Duration(milliseconds: 50));
    await tester.tap(find.byKey(exceptionsRow));
    await tester.pump(const Duration(milliseconds: 50));
    expect(find.byType(ExceptionsScreen).hitTestable(), findsOneWidget);
  });

  testWidgets('the cash-flow row opens the cash-flow forecast', (tester) async {
    await loginAs(['cfo']);
    await pumpHome(tester);
    final row = find.byKey(const ValueKey('home-cash-flow'));
    await tester.scrollUntilVisible(
      row,
      200,
      scrollable: find
          .descendant(
            of: find.byType(DashboardScreen),
            matching: find.byType(Scrollable),
          )
          .first,
    );

    await tester.tap(row);
    for (var i = 0; i < 10; i++) {
      await tester.pump(const Duration(milliseconds: 50));
    }
    expect(find.byType(CashFlowScreen), findsOneWidget);
  });

  // ── The Overdue tap-through ──────────────────────────────────────────

  // The Home overdue row hands off to the home shell, which owns the tabs.
  // The Invoices tab's index is looked up from the built tab list.
  for (final role in ['ap_clerk', 'cfo']) {
    testWidgets('$role: tapping the overdue row opens the Invoices tab on '
        'its Overdue view', (tester) async {
      await loginAs([role], overdue: true);
      await pumpHome(tester);

      final row = find.byKey(overdueRow);
      await pumpUntil(tester, row);
      await tester.tap(row);
      await tester.pump(const Duration(milliseconds: 50));

      expect(navLabels(tester)[selectedIndex(tester)], 'Invoices');
      expect(find.byType(InvoicesScreen).hitTestable(), findsOneWidget);
      expect(InvoiceStore.instance.overdueOnly, isTrue);
      expect(
        tester
            .widget<FilterChip>(find.widgetWithText(FilterChip, 'Overdue'))
            .selected,
        isTrue,
      );
    });
  }

  // ── The status tap-throughs (waiting for review, needs fixing) ────────

  // Each opens the Invoices tab filtered to the one status its count is
  // read from (`pipeline`), every other filter cleared, so the list holds
  // exactly the rows the row counted.
  for (final (role, key, status, chip) in [
    ('ap_clerk', 'home-needs-awaiting-review', 'ready_for_review', 'Review'),
    ('ap_clerk', 'home-needs-failed', 'failed', 'Failed'),
    ('admin', 'home-needs-awaiting-others', 'ready_for_review', 'Review'),
  ]) {
    testWidgets('$role: tapping $key opens the Invoices tab on $status', (
      tester,
    ) async {
      await loginAs([role], pipeline: {'ready_for_review': 2, 'failed': 1});
      InvoiceStore.instance.setSearch('stale search');
      await pumpHome(tester);

      final row = find.byKey(ValueKey(key));
      await pumpUntil(tester, row);
      await tester.tap(row);
      await tester.pump(const Duration(milliseconds: 50));

      expect(navLabels(tester)[selectedIndex(tester)], 'Invoices');
      expect(find.byType(InvoicesScreen).hitTestable(), findsOneWidget);
      expect(InvoiceStore.instance.statusFilter, status);
      expect(InvoiceStore.instance.overdueOnly, isFalse);
      expect(InvoiceStore.instance.searchQuery, isNull);
      // The filter it set is on screen as a selected chip, so it can be seen
      // and cleared.
      expect(
        tester.widget<FilterChip>(find.widgetWithText(FilterChip, chip)).selected,
        isTrue,
      );
    });
  }
}
