import 'dart:async';
import 'dart:convert';

import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

import 'package:feohledger_mobile/api/api_client.dart';
import 'package:feohledger_mobile/config.dart';
import 'package:feohledger_mobile/l10n/app_localizations_delegates.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/screens/contracts_screen.dart';
import 'package:feohledger_mobile/screens/goods_receipt_record_screen.dart';
import 'package:feohledger_mobile/screens/more_screen.dart';
import 'package:feohledger_mobile/screens/settings_screen.dart';
import 'package:feohledger_mobile/stores/auth_store.dart';
import 'package:feohledger_mobile/widgets/external_link.dart';
import 'package:feohledger_mobile/widgets/workspace_app_bar.dart';

import '../support/role_permissions.dart';

http.Response _json(Object body, [int status = 200]) => http.Response(
  jsonEncode(body),
  status,
  headers: {'content-type': 'application/json'},
);

/// How `GET /api/public-config` answers in a test that needs to control it:
/// held until [gate] completes, refused with [status], and counted.
class _PublicConfigHook {
  final Completer<void>? gate;
  final int status;
  int calls = 0;

  _PublicConfigHook({this.gate, this.status = 200});
}

/// Logs a user holding [roles] in, then answers every other read the More
/// rows and the screens they open make: the public config (Help), and an
/// empty list for the rest.
Future<void> _loginAs(
  List<String> roles, {
  String tenantUrlTemplate = 'https://{slug}.feohledger.com',
  _PublicConfigHook? publicConfig,
}) async {
  ApiClient().debugConfigure(
    client: MockClient((req) async {
      final path = req.url.path;
      if (req.method == 'GET' && path == '/api/public-config') {
        if (publicConfig != null) {
          publicConfig.calls += 1;
          await publicConfig.gate?.future;
          if (publicConfig.status != 200) {
            return _json({'detail': 'boom'}, publicConfig.status);
          }
        }
        return _json({
          'hcaptcha_sitekey': '',
          'tenant_url_template': tenantUrlTemplate,
          'signup_enabled': true,
        });
      }
      if (req.method == 'POST' && path == '/api/auth/login') {
        return _json({'access_token': 'tok-123'});
      }
      if (req.method == 'GET' && path == '/api/auth/me') {
        return _json({
          'id': 'u1',
          'email': 'demo@acme.com',
          'full_name': 'Demo User',
          'organization_id': 'org1',
          'roles': roles,
          'permissions': systemRolePermissions(roles),
        });
      }
      if (req.method == 'POST' && path == '/api/auth/logout') {
        return _json({});
      }
      if (req.method == 'GET' && path == '/api/contracts') {
        return _json({'items': <Object>[], 'total': 0});
      }
      return http.Response('not found', 404);
    }),
  );
  final result = await AuthStore.instance.login(
    'demo@acme.com',
    'demo',
    'acme',
  );
  expect(result.isSuccess, isTrue);
}

void main() {
  const localAuthChannel = MethodChannel('plugins.flutter.io/local_auth');

  setUp(() {
    FlutterSecureStorage.setMockInitialValues({});
    ApiClient().debugConfigure();
    // Settings (pushed from the You section) probes biometrics on open; the
    // channel has no implementation in the test VM, so report none.
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(localAuthChannel, (call) async {
          switch (call.method) {
            case 'getAvailableBiometrics':
              return <String>[];
            case 'isDeviceSupported':
              return false;
          }
          return null;
        });
  });

  tearDown(() async {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(localAuthChannel, null);
    ApiClient().debugConfigure(client: MockClient((req) async => _json({})));
    await AuthStore.instance.logout();
    AppConfig.tenantSlug = null;
  });

  Widget wrap({UrlOpener? opener}) => MaterialApp(
    localizationsDelegates: appLocalizationsDelegates,
    supportedLocales: AppLocalizations.supportedLocales,
    home: MoreScreen(opener: opener),
  );

  /// Pumps a fresh More screen. Fresh per role: re-pumping the same tree
  /// would keep the previous login's build.
  ///
  /// Tall enough that every row is built: an assertion on the whole list, or
  /// a tap on the last row, must not depend on what a 600px viewport lazily
  /// left unbuilt (a findsNothing would pass vacuously).
  Future<void> pumpMore(WidgetTester tester, {UrlOpener? opener}) async {
    tester.view.physicalSize = const Size(1080, 3000);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(const SizedBox());
    await tester.pumpWidget(wrap(opener: opener));
    await tester.pump();
  }

  /// Fixed frames through a route's push or pop transition (never
  /// pumpAndSettle: a screen's spinner may animate forever).
  Future<void> settleRoute(WidgetTester tester) async {
    for (var i = 0; i < 12; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
  }

  /// The rows, by key, in screen order.
  List<String> rowKeys(WidgetTester tester) => tester
      .widgetList<ListTile>(find.byType(ListTile))
      .map((t) => (t.key! as ValueKey<String>).value)
      .toList();

  /// The section headers, in screen order (not the app bar's title, which
  /// is a heading too).
  List<String> headers(WidgetTester tester) => tester
      .widgetList<Semantics>(
        find.descendant(
          of: find.byType(ListView),
          matching: find.byWidgetPredicate(
            (w) => w is Semantics && w.properties.header == true,
          ),
        ),
      )
      .map((s) => (s.child! as Padding).child! as Text)
      .map((t) => t.data!)
      .toList();

  // Each row is gated per entry against the backend gate of the surface it
  // opens (the gates the old tabs and Settings rows had). A row shown to a
  // role the API refuses is a guaranteed 403; a row hidden from a role the
  // API admits is a dead end.
  final expected = <String, (List<String>, List<String>)>{
    'ap_clerk': (
      ['Look up', 'Receiving', 'You'],
      [
        'more-contracts',
        'more-inspections',
        'more-record-goods-receipt',
        'more-settings',
        'more-help',
      ],
    ),
    'cfo': (
      ['Look up', 'Receiving', 'Set up this workspace', 'You'],
      [
        'more-vendors',
        'more-contracts',
        // A CFO records no receipt: receiving is segregated from approval.
        'more-inspections',
        'more-adaptive',
        'more-settings',
        'more-help',
      ],
    ),
    'ap_manager': (
      ['Look up', 'Receiving', 'Set up this workspace', 'You'],
      [
        'more-vendors',
        'more-contracts',
        'more-inspections',
        'more-record-goods-receipt',
        'more-adaptive',
        'more-settings',
        'more-help',
      ],
    ),
    'admin': (
      ['Look up', 'Receiving', 'Set up this workspace', 'You'],
      [
        'more-vendors',
        'more-contracts',
        'more-inspections',
        'more-record-goods-receipt',
        'more-users',
        'more-workspace-settings',
        'more-workflows',
        'more-adaptive',
        'more-settings',
        'more-help',
      ],
    ),
  };

  for (final MapEntry(key: role, value: (sections, rows)) in expected.entries) {
    testWidgets('$role: the rows and sections its role can open', (
      tester,
    ) async {
      await _loginAs([role]);
      await pumpMore(tester);

      expect(headers(tester), sections);
      expect(rowKeys(tester), rows);
    });
  }

  testWidgets('a clerk gets no "Set up this workspace" section at all', (
    tester,
  ) async {
    await _loginAs(['ap_clerk']);
    await pumpMore(tester);

    expect(find.text('Set up this workspace'), findsNothing);
  });

  testWidgets('rows are single-line, chevroned and at least 48dp tall', (
    tester,
  ) async {
    await _loginAs(['admin']);
    await pumpMore(tester);

    for (final tile in tester.widgetList<ListTile>(find.byType(ListTile))) {
      expect(tile.subtitle, isNull, reason: '${tile.key}');
      expect(tile.leading, isA<Icon>(), reason: '${tile.key}');
      if (tile.key != const Key('more-help')) {
        expect(
          (tile.trailing! as Icon).icon,
          Icons.chevron_right,
          reason: '${tile.key}',
        );
      }
      expect(
        tester.getSize(find.byKey(tile.key!)).height,
        greaterThanOrEqualTo(48),
      );
    }
  });

  testWidgets('the More tab carries the workspace bar', (tester) async {
    await _loginAs(['ap_clerk']);
    await pumpMore(tester);

    expect(find.byType(WorkspaceAppBar), findsOneWidget);
    expect(find.widgetWithText(AppBar, 'acme'), findsOneWidget);
  });

  testWidgets('a row pushes its screen with its own title and back arrow', (
    tester,
  ) async {
    await _loginAs(['ap_clerk']);
    await pumpMore(tester);

    await tester.tap(find.byKey(const Key('more-contracts')));
    for (var i = 0; i < 10; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }

    expect(find.byType(ContractsScreen), findsOneWidget);
    expect(find.widgetWithText(AppBar, 'Contracts'), findsOneWidget);
    expect(find.byType(BackButton), findsOneWidget);
  });

  testWidgets('You → Settings opens the personal settings', (tester) async {
    await _loginAs(['ap_clerk']);
    await pumpMore(tester);

    await tester.tap(find.byKey(const Key('more-settings')));
    await tester.pumpAndSettle();

    expect(find.byType(SettingsScreen), findsOneWidget);
    expect(find.widgetWithText(AppBar, 'Settings'), findsOneWidget);
    expect(find.byType(BackButton), findsOneWidget);
  });

  // Help (decisions §503): the row opens the web help centre of the signed-in
  // workspace in the browser — `{slug}` in the platform's published tenant URL
  // template, plus `/help` — and is announced as a link that leaves the app.
  group('Help row', () {
    const helpLabel = 'Help, Guides for your workspace, opened in your browser';
    const unavailable =
        "Couldn't open the help centre. Sign in to your workspace on the "
        'web and open Help there.';

    testWidgets('every role gets it, announced as a link', (tester) async {
      await _loginAs(['ap_clerk']);
      await pumpMore(tester);

      expect(find.text('Help'), findsOneWidget);
      expect(
        tester.getSemantics(find.bySemanticsLabel(helpLabel)),
        isSemantics(isLink: true, hasTapAction: true),
      );
    });

    testWidgets("tapping opens the workspace's /help in the browser", (
      tester,
    ) async {
      await _loginAs(['admin']);
      final opened = <Uri>[];
      await pumpMore(
        tester,
        opener: (uri) async {
          opened.add(uri);
          return true;
        },
      );

      await tester.tap(find.byKey(const Key('more-help')));
      await tester.pumpAndSettle();

      expect(opened, [Uri.parse('https://acme.feohledger.com/help')]);
      expect(find.byType(SnackBar), findsNothing);
    });

    testWidgets('a template with no safe https URL opens nothing and says so', (
      tester,
    ) async {
      // The local-dev default; the app launches https only (ExternalLink).
      await _loginAs([
        'admin',
      ], tenantUrlTemplate: 'http://{slug}.localhost:7777');
      final opened = <Uri>[];
      await pumpMore(
        tester,
        opener: (uri) async {
          opened.add(uri);
          return true;
        },
      );

      await tester.tap(find.byKey(const Key('more-help')));
      await tester.pumpAndSettle();

      expect(opened, isEmpty);
      expect(find.text(unavailable), findsOneWidget);
    });

    testWidgets('a browser that refuses the URL gets the same message', (
      tester,
    ) async {
      await _loginAs(['admin']);
      await pumpMore(tester, opener: (_) async => false);

      await tester.tap(find.byKey(const Key('more-help')));
      await tester.pumpAndSettle();

      expect(find.text(unavailable), findsOneWidget);
    });

    testWidgets('a failed public-config read opens nothing and says so', (
      tester,
    ) async {
      final config = _PublicConfigHook(status: 500);
      await _loginAs(['admin'], publicConfig: config);
      final opened = <Uri>[];
      await pumpMore(
        tester,
        opener: (uri) async {
          opened.add(uri);
          return true;
        },
      );

      await tester.tap(find.byKey(const Key('more-help')));
      await tester.pumpAndSettle();

      expect(config.calls, 1);
      expect(opened, isEmpty);
      expect(find.text(unavailable), findsOneWidget);
      // Settled: the row is back to its link icon, ready for another try.
      expect(find.byKey(const Key('more-help-busy')), findsNothing);
      expect(find.byIcon(Icons.open_in_new), findsOneWidget);
    });

    testWidgets('a second tap while the first resolves is ignored, and the '
        'row shows progress meanwhile', (tester) async {
      final gate = Completer<void>();
      final config = _PublicConfigHook(gate: gate);
      await _loginAs(['admin'], publicConfig: config);
      final opened = <Uri>[];
      await pumpMore(
        tester,
        opener: (uri) async {
          opened.add(uri);
          return true;
        },
      );

      await tester.tap(find.byKey(const Key('more-help')));
      await tester.pump();
      expect(find.byKey(const Key('more-help-busy')), findsOneWidget);
      expect(find.byIcon(Icons.open_in_new), findsNothing);
      expect(find.bySemanticsLabel('Help, Loading…'), findsOneWidget);

      await tester.tap(find.byKey(const Key('more-help')));
      await tester.pump();

      gate.complete();
      await tester.pumpAndSettle();

      expect(config.calls, 1);
      expect(opened, [Uri.parse('https://acme.feohledger.com/help')]);
      expect(find.byKey(const Key('more-help-busy')), findsNothing);
      expect(find.byType(SnackBar), findsNothing);
    });
  });

  // Recording a receipt pops the form with its number, and the More list
  // says which one was recorded (the behaviour the Settings row had).
  testWidgets('a recorded goods receipt is named in a snackbar on More',
      (tester) async {
    await _loginAs(['ap_clerk']);
    await pumpMore(tester);

    await tester.tap(find.byKey(const Key('more-record-goods-receipt')));
    await settleRoute(tester);
    expect(find.byType(GoodsReceiptRecordScreen), findsOneWidget);

    // What the form does once POST /api/goods-receipts has answered: pop
    // with the new receipt's number.
    tester
        .state<NavigatorState>(find.byType(Navigator))
        .pop<String>('GR-0042');
    await settleRoute(tester);

    expect(find.byType(GoodsReceiptRecordScreen), findsNothing);
    expect(find.byType(MoreScreen), findsOneWidget);
    expect(
      find.widgetWithText(
        SnackBar,
        lookupAppLocalizations(const Locale('en')).grRecordRecorded('GR-0042'),
      ),
      findsOneWidget,
    );
  });

  testWidgets('a form closed without recording shows no snackbar',
      (tester) async {
    await _loginAs(['ap_clerk']);
    await pumpMore(tester);

    await tester.tap(find.byKey(const Key('more-record-goods-receipt')));
    await settleRoute(tester);
    tester.state<NavigatorState>(find.byType(Navigator)).pop();
    await settleRoute(tester);
    expect(find.byType(GoodsReceiptRecordScreen), findsNothing);

    expect(find.byType(MoreScreen), findsOneWidget);
    expect(find.byType(SnackBar), findsNothing);
  });
}
