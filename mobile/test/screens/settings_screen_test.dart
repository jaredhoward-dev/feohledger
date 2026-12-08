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
import 'package:feohledger_mobile/screens/login_screen.dart';
import 'package:feohledger_mobile/screens/settings_screen.dart';
import 'package:feohledger_mobile/stores/auth_store.dart';
import 'package:feohledger_mobile/widgets/external_link.dart';
import 'package:feohledger_mobile/services/push_service.dart';

http.Response _json(Object body, [int status = 200]) => http.Response(
      jsonEncode(body),
      status,
      headers: {'content-type': 'application/json'},
    );

Map<String, dynamic> _meBody({
  String fullName = 'Demo User',
  String email = 'demo@acme.com',
  List<String> roles = const ['admin'],
}) =>
    {
      'id': 'u1',
      'email': email,
      'full_name': fullName,
      'organization_id': 'org1',
      'roles': roles,
    };

/// MockClient that logs a user in (with the given profile) and 200s on logout.
MockClient _happyClient({
  String fullName = 'Demo User',
  String email = 'demo@acme.com',
  List<String> roles = const ['admin'],
  String tenantUrlTemplate = 'https://{slug}.feohledger.com',
  _PublicConfigHook? publicConfig,
}) {
  return MockClient((req) async {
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
      return _json(_meBody(fullName: fullName, email: email, roles: roles));
    }
    if (req.method == 'POST' && path == '/api/auth/logout') {
      return _json({});
    }
    return http.Response('not found', 404);
  });
}

/// How `GET /api/public-config` answers in a test that needs to control it:
/// held until [gate] completes, refused with [status], and counted.
class _PublicConfigHook {
  final Completer<void>? gate;
  final int status;
  int calls = 0;

  _PublicConfigHook({this.gate, this.status = 200});
}

/// Drive a real login so the screen renders behind an authenticated user.
Future<void> _loginAs({
  String fullName = 'Demo User',
  String email = 'demo@acme.com',
  List<String> roles = const ['admin'],
  String tenantUrlTemplate = 'https://{slug}.feohledger.com',
  _PublicConfigHook? publicConfig,
}) async {
  ApiClient().debugConfigure(
    client: _happyClient(
      fullName: fullName,
      email: email,
      roles: roles,
      tenantUrlTemplate: tenantUrlTemplate,
      publicConfig: publicConfig,
    ),
  );
  final result = await AuthStore.instance.login(email, 'demo', 'acme');
  expect(result.isSuccess, isTrue);
}

void main() {
  // The settings screen calls BiometricService.isAvailable in initState, which
  // hits the local_auth method channel. In the test VM that channel is
  // unregistered, so without a stub it throws MissingPluginException (which the
  // service does NOT catch — it only catches PlatformException), surfacing as an
  // unhandled async error. We register a no-op handler that reports "no
  // biometrics" so the screen settles into its non-biometric branch. We are NOT
  // exercising the biometric toggle here (the platform channel can't be driven
  // in tests) — this only keeps the screen from crashing during render.
  const localAuthChannel = MethodChannel('plugins.flutter.io/local_auth');

  setUp(() {
    FlutterSecureStorage.setMockInitialValues({});
    ApiClient().debugConfigure();

    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(localAuthChannel, (call) async {
      switch (call.method) {
        case 'getAvailableBiometrics':
          return <String>[];
        case 'isDeviceSupported':
          return false;
        case 'authenticate':
          return false;
        default:
          return null;
      }
    });
  });

  tearDown(() async {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(localAuthChannel, null);
    // Reset shared singleton state so it doesn't leak into sibling tests.
    // logout() swallows network errors, but point it at a mock so it never
    // touches a real localhost client during teardown.
    ApiClient().debugConfigure(
      client: MockClient((req) async => _json({})),
    );
    await AuthStore.instance.logout();
    AppConfig.apiBaseUrl = AppConfig.defaultApiUrl;
    AppConfig.tenantSlug = null;
  });

  // Localization delegates are required now that the screen reads
  // AppLocalizations; with no explicit `locale` the default is `en`, so the
  // existing English assertions below still hold.
  Widget wrap({UrlOpener? opener}) => MaterialApp(
        localizationsDelegates: appLocalizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: SettingsScreen(opener: opener),
      );

  testWidgets('renders the logged-in user name, email and role chips',
      (tester) async {
    await _loginAs(
      fullName: 'Ada Lovelace',
      email: 'ada@acme.com',
      roles: ['admin', 'cfo'],
    );

    await tester.pumpWidget(wrap());
    await tester.pump();

    expect(find.text('Ada Lovelace'), findsOneWidget);
    expect(find.text('ada@acme.com'), findsOneWidget);
    // One Chip per role.
    expect(find.widgetWithText(Chip, 'admin'), findsOneWidget);
    expect(find.widgetWithText(Chip, 'cfo'), findsOneWidget);
  });

  testWidgets('avatar shows the first letter of the full name, uppercased',
      (tester) async {
    await _loginAs(fullName: 'ada lovelace', roles: ['ap_clerk']);

    await tester.pumpWidget(wrap());
    await tester.pump();

    final avatar = tester.widget<CircleAvatar>(find.byType(CircleAvatar));
    expect(((avatar.child as Text).data), 'A');
  });

  testWidgets('falls back to placeholders when there is no logged-in user',
      (tester) async {
    // No login — AuthStore.instance.user is null after the tearDown logout.
    expect(AuthStore.instance.user, isNull);

    await tester.pumpWidget(wrap());
    await tester.pump();

    expect(find.text('Unknown'), findsOneWidget);
    // Avatar placeholder for a missing name.
    final avatar = tester.widget<CircleAvatar>(find.byType(CircleAvatar));
    expect(((avatar.child as Text).data), '?');
  });

  testWidgets('shows the workspace slug and API server connection rows',
      (tester) async {
    await _loginAs();
    // login() set the tenant to 'acme' on AppConfig via ApiClient.setTenant.

    await tester.pumpWidget(wrap());
    await tester.pump();

    expect(find.widgetWithText(ListTile, 'Workspace'), findsOneWidget);
    expect(find.text('acme'), findsOneWidget);
    expect(find.widgetWithText(ListTile, 'API Server'), findsOneWidget);
    expect(find.text(AppConfig.apiBaseUrl), findsOneWidget);
  });

  testWidgets('says push notifications are not live yet', (tester) async {
    await _loginAs();

    await tester.pumpWidget(wrap());
    await tester.pump();

    final row = find.byKey(const Key('settings-push-not-live'));
    await tester.scrollUntilVisible(row, 200,
        scrollable: find.byType(Scrollable).first);
    expect(
      find.descendant(of: row, matching: find.text('Push notifications')),
      findsOneWidget,
    );
    expect(
      find.descendant(of: row, matching: find.textContaining('Not live yet')),
      findsOneWidget,
    );
    // A statement, not a control that implies it can be turned on.
    expect(find.descendant(of: row, matching: find.byType(Switch)), findsNothing);
  });

  testWidgets('drops the not-live row once push is live', (tester) async {
    PushService.debugPushLiveOverride = true;
    addTearDown(() => PushService.debugPushLiveOverride = null);
    await _loginAs();

    await tester.pumpWidget(wrap());
    await tester.pump();

    expect(find.byKey(const Key('settings-push-not-live')), findsNothing);
  });

  testWidgets('renders "Not set" when no tenant is configured', (tester) async {
    await _loginAs();
    AppConfig.tenantSlug = null;

    await tester.pumpWidget(wrap());
    await tester.pump();

    expect(find.text('Not set'), findsOneWidget);
  });

  testWidgets('does not render the biometric toggle when biometrics are '
      'unavailable', (tester) async {
    await _loginAs();

    await tester.pumpWidget(wrap());
    // Let the (stubbed, unavailable) biometric probe resolve.
    await tester.pump();
    await tester.pump();

    expect(find.byType(SwitchListTile), findsNothing);
    expect(find.text('Biometric Unlock'), findsNothing);
  });

  testWidgets('always renders the Sign Out row', (tester) async {
    await _loginAs();

    await tester.pumpWidget(wrap());
    await tester.pump();

    // The language picker added a row, so Sign Out sits below the 600px test
    // viewport in the ListView — scroll it into view before asserting.
    await tester.scrollUntilVisible(
      find.widgetWithText(ListTile, 'Sign Out'),
      200,
    );

    expect(find.widgetWithText(ListTile, 'Sign Out'), findsOneWidget);
    expect(find.byIcon(Icons.logout), findsOneWidget);
  });


  // ── Navigation sections ───────────────────────────────────────────────
  //
  // The Settings list is the app's hub for everything that isn't a bottom-nav
  // tab, and each row is gated against the backend gate of the surface it opens
  // — per entry, not per section. These tests pin that mapping, because a row
  // shown to a role the API refuses is a guaranteed 403 on first paint, and a
  // row hidden from a role the API admits is a dead end.

  /// Bring the Procurement and Administration sections into the built part of
  /// the list before asserting on what is and isn't there.
  ///
  /// Not "scroll to the bottom": the list builds rows near the viewport only,
  /// and rows below Administration (Help, biometric unlock, Sign Out) are tall enough
  /// that the bottom of the list leaves both sections scrolled out of the tree
  /// — which fails a `findsOneWidget` and, worse, passes a `findsNothing`
  /// vacuously. Pinning the Procurement header to the top of the viewport
  /// keeps it and everything up to the end of Administration built.
  Future<void> scrollToSections(WidgetTester tester) async {
    final procurement = find.text('Procurement');
    await tester.scrollUntilVisible(procurement, 200);
    await tester.ensureVisible(procurement);
    await tester.pumpAndSettle();
  }

  testWidgets('every role gets Procurement → Quality Inspections',
      (tester) async {
    // `GET /api/inspections` and its detail are `get_current_user`, so the entry
    // point is not role-gated; the record affordance inside the screen is.
    for (final roles in [['ap_clerk'], ['cfo'], ['admin']]) {
      await _loginAs(roles: roles);
      // A fresh screen per role, so each pass scrolls from the top.
      await tester.pumpWidget(const SizedBox());
      await tester.pumpWidget(wrap());
      await tester.pump();
      await scrollToSections(tester);

      expect(find.text('Procurement'), findsOneWidget, reason: '$roles');
      expect(
        find.widgetWithText(ListTile, 'Quality Inspections'),
        findsOneWidget,
        reason: '$roles',
      );
    }
  });

  testWidgets('Record receipt is offered to RECEIPT_ENTRY_ROLES only',
      (tester) async {
    // `POST /api/goods-receipts` is admin / ap_manager / ap_clerk; a CFO would
    // get a guaranteed 403, so the row is hidden for them.
    for (final (roles, shown) in [
      (['ap_clerk'], true),
      (['ap_manager'], true),
      (['admin'], true),
      (['cfo'], false),
    ]) {
      await _loginAs(roles: roles);
      // A fresh screen per role: re-pumping the same tree keeps the previous
      // login's build, so the CFO pass would see the admin's row.
      await tester.pumpWidget(const SizedBox());
      await tester.pumpWidget(wrap());
      await tester.pump();
      // Scroll to the row's neighbour, not the list's bottom: an admin's
      // Administration section sits below Procurement, and the list only
      // builds rows near the viewport.
      await tester.scrollUntilVisible(
        find.widgetWithText(ListTile, 'Quality Inspections'),
        200,
      );
      await tester.pumpAndSettle();

      expect(
        find.byKey(const Key('settings-record-goods-receipt')),
        shown ? findsOneWidget : findsNothing,
        reason: '$roles',
      );
    }
  });

  testWidgets('an admin gets all four Administration rows', (tester) async {
    await _loginAs(roles: ['admin']);

    await tester.pumpWidget(wrap());
    await tester.pump();
    await scrollToSections(tester);

    expect(find.text('Administration'), findsOneWidget);
    expect(find.widgetWithText(ListTile, 'User Management'), findsOneWidget);
    expect(
      find.widgetWithText(ListTile, 'Organization Settings'),
      findsOneWidget,
    );
    expect(find.widgetWithText(ListTile, 'Workflows'), findsOneWidget);
    expect(
      find.widgetWithText(ListTile, 'Adaptive Workflows'),
      findsOneWidget,
    );
  });

  testWidgets('a manager gets Adaptive Workflows and none of the admin rows',
      (tester) async {
    // The half a group-level `isOrgAdmin` gate got wrong: every /api/adaptive
    // read is admin | ap_manager | cfo, so hiding the whole section from a
    // manager hid a surface the backend admits.
    await _loginAs(roles: ['ap_manager']);

    await tester.pumpWidget(wrap());
    await tester.pump();
    await scrollToSections(tester);

    expect(find.text('Administration'), findsOneWidget);
    expect(
      find.widgetWithText(ListTile, 'Adaptive Workflows'),
      findsOneWidget,
    );
    expect(find.widgetWithText(ListTile, 'User Management'), findsNothing);
    expect(
      find.widgetWithText(ListTile, 'Organization Settings'),
      findsNothing,
    );
  });

  testWidgets('a CFO gets Adaptive Workflows too', (tester) async {
    await _loginAs(roles: ['cfo']);

    await tester.pumpWidget(wrap());
    await tester.pump();
    await scrollToSections(tester);

    expect(
      find.widgetWithText(ListTile, 'Adaptive Workflows'),
      findsOneWidget,
    );
    expect(find.widgetWithText(ListTile, 'User Management'), findsNothing);
  });

  testWidgets('a clerk gets no Administration section at all', (tester) async {
    // Clerks are outside `_READ_ROLES` as well as the admin surfaces, so the
    // section has nothing to show them.
    await _loginAs(roles: ['ap_clerk']);

    await tester.pumpWidget(wrap());
    await tester.pump();
    await scrollToSections(tester);

    expect(find.text('Administration'), findsNothing);
    expect(
      find.widgetWithText(ListTile, 'Adaptive Workflows'),
      findsNothing,
    );
    expect(find.widgetWithText(ListTile, 'User Management'), findsNothing);
  });

  // Sign Out ends the session and nothing more. Returning to login is the root
  // AuthGate's job (test/auth_gate_test.dart) — this screen used to rebuild the
  // whole navigator stack with `pushAndRemoveUntil(..., (_) => false)`, which
  // removed the gate route itself and left the app with no reactive auth
  // routing for the rest of its lifetime.
  testWidgets('tapping Sign Out ends the session without rebuilding the stack',
      (tester) async {
    await _loginAs();
    expect(AuthStore.instance.loggedIn, isTrue);

    await tester.pumpWidget(wrap());
    await tester.pump();

    await tester.scrollUntilVisible(
      find.widgetWithText(ListTile, 'Sign Out'),
      200,
    );
    // scrollUntilVisible stops at the first partial view; the tap must land
    // on the whole row, not just past the bottom edge.
    await tester.ensureVisible(find.widgetWithText(ListTile, 'Sign Out'));
    await tester.pumpAndSettle();
    await tester.tap(find.widgetWithText(ListTile, 'Sign Out'));
    await tester.pumpAndSettle();

    expect(AuthStore.instance.loggedIn, isFalse);
    expect(
      find.byType(LoginScreen),
      findsNothing,
      reason: 'the screen must not navigate — the AuthGate re-routes',
    );
  });

  // Help (decisions §503): the row opens the web help centre of the signed-in
  // workspace in the browser — `{slug}` in the platform's published tenant URL
  // template, plus `/help` — and is announced as a link that leaves the app.
  group('Help row', () {
    const helpLabel = 'Help, Guides for your workspace, opened in your browser';

    Future<void> showHelpRow(WidgetTester tester) async {
      final row = find.byKey(const Key('settings-help'));
      await tester.scrollUntilVisible(row, 200);
      await tester.ensureVisible(row);
      await tester.pumpAndSettle();
    }

    testWidgets('every role gets it, announced as a link', (tester) async {
      await _loginAs(roles: ['ap_clerk']);
      await tester.pumpWidget(wrap());
      await tester.pump();
      await showHelpRow(tester);

      expect(find.text('Help'), findsOneWidget);
      expect(
        tester.getSemantics(find.bySemanticsLabel(helpLabel)),
        isSemantics(isLink: true, hasTapAction: true),
      );
    });

    testWidgets("tapping opens the workspace's /help in the browser",
        (tester) async {
      await _loginAs();
      final opened = <Uri>[];
      await tester.pumpWidget(wrap(opener: (uri) async {
        opened.add(uri);
        return true;
      }));
      await tester.pump();
      await showHelpRow(tester);

      await tester.tap(find.byKey(const Key('settings-help')));
      await tester.pumpAndSettle();

      expect(opened, [Uri.parse('https://acme.feohledger.com/help')]);
      expect(find.byType(SnackBar), findsNothing);
    });

    testWidgets('a template with no safe https URL opens nothing and says so',
        (tester) async {
      // The local-dev default; the app launches https only (ExternalLink).
      await _loginAs(tenantUrlTemplate: 'http://{slug}.localhost:7777');
      final opened = <Uri>[];
      await tester.pumpWidget(wrap(opener: (uri) async {
        opened.add(uri);
        return true;
      }));
      await tester.pump();
      await showHelpRow(tester);

      await tester.tap(find.byKey(const Key('settings-help')));
      await tester.pumpAndSettle();

      expect(opened, isEmpty);
      expect(
        find.text(
          "Couldn't open the help centre. Sign in to your workspace on the "
          'web and open Help there.',
        ),
        findsOneWidget,
      );
    });

    testWidgets('a browser that refuses the URL gets the same message',
        (tester) async {
      await _loginAs();
      await tester.pumpWidget(wrap(opener: (_) async => false));
      await tester.pump();
      await showHelpRow(tester);

      await tester.tap(find.byKey(const Key('settings-help')));
      await tester.pumpAndSettle();

      expect(find.byType(SnackBar), findsOneWidget);
    });

    testWidgets('a failed public-config read opens nothing and says so',
        (tester) async {
      final config = _PublicConfigHook(status: 500);
      await _loginAs(publicConfig: config);
      final opened = <Uri>[];
      await tester.pumpWidget(wrap(opener: (uri) async {
        opened.add(uri);
        return true;
      }));
      await tester.pump();
      await showHelpRow(tester);

      await tester.tap(find.byKey(const Key('settings-help')));
      await tester.pumpAndSettle();

      expect(config.calls, 1);
      expect(opened, isEmpty);
      expect(
        find.text(
          "Couldn't open the help centre. Sign in to your workspace on the "
          'web and open Help there.',
        ),
        findsOneWidget,
      );
      // Settled: the row is back to its link icon, ready for another try.
      expect(find.byKey(const Key('settings-help-busy')), findsNothing);
      expect(find.byIcon(Icons.open_in_new), findsOneWidget);
    });

    testWidgets('a second tap while the first resolves is ignored, and the '
        'row shows progress meanwhile', (tester) async {
      final gate = Completer<void>();
      final config = _PublicConfigHook(gate: gate);
      await _loginAs(publicConfig: config);
      final opened = <Uri>[];
      await tester.pumpWidget(wrap(opener: (uri) async {
        opened.add(uri);
        return true;
      }));
      await tester.pump();
      await showHelpRow(tester);

      await tester.tap(find.byKey(const Key('settings-help')));
      await tester.pump();
      expect(find.byKey(const Key('settings-help-busy')), findsOneWidget);
      expect(find.byIcon(Icons.open_in_new), findsNothing);
      expect(
        find.bySemanticsLabel('Help, Loading…'),
        findsOneWidget,
      );

      await tester.tap(find.byKey(const Key('settings-help')));
      await tester.pump();

      gate.complete();
      await tester.pumpAndSettle();

      expect(config.calls, 1);
      expect(opened, [Uri.parse('https://acme.feohledger.com/help')]);
      expect(find.byKey(const Key('settings-help-busy')), findsNothing);
      expect(find.byType(SnackBar), findsNothing);
    });
  });
}
