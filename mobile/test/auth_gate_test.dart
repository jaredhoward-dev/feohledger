// Regression coverage for the forced-logout dead end.
//
// `main.dart` held the only route to HomeScreen in an imperative
// `pushReplacement` fired once from the splash screen, and nothing above
// HomeScreen listened to AuthStore. So when `ApiClient` tore the session down
// on a 401 (expired / revoked token) the tree never re-routed: the user sat on
// a home screen with no user — nav collapsed to clerk-level tabs, every tab
// erroring, Settings reading "Unknown" — with no way back to login short of
// quitting the app. `mobile/CLAUDE.md` § API integration promises "401
// responses auto-clear session **and return to login**"; only the clear half
// was implemented.
//
// The root route is now a function of auth state (`AuthGate`), so these pin
// the routing contract rather than any one screen's behaviour.
import 'dart:convert';

import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

import 'package:feohledger_mobile/api/api_client.dart';
import 'package:feohledger_mobile/main.dart';
import 'package:feohledger_mobile/screens/contract_detail_screen.dart';
import 'package:feohledger_mobile/screens/home_screen.dart';
import 'package:feohledger_mobile/screens/invoice_detail_screen.dart';
import 'package:feohledger_mobile/screens/legal_accept_screen.dart';
import 'package:feohledger_mobile/screens/login_screen.dart';
import 'package:feohledger_mobile/screens/notifications_screen.dart';
import 'package:feohledger_mobile/services/biometric_service.dart';
import 'package:feohledger_mobile/services/offline_store.dart';
import 'package:feohledger_mobile/services/push_service.dart';
import 'package:feohledger_mobile/services/sign_in_prefill.dart';
import 'package:feohledger_mobile/stores/auth_store.dart';
import 'package:feohledger_mobile/stores/dashboard_store.dart';
import 'package:feohledger_mobile/stores/invoice_store.dart';
import 'package:feohledger_mobile/stores/workspace_store.dart';

http.Response _json(Object body, [int status = 200]) => http.Response(
  jsonEncode(body),
  status,
  headers: {'content-type': 'application/json'},
);

Map<String, dynamic> _dashboardBody() => {
  'total_invoices': 0,
  'total_amount': 0,
  'pipeline': <String, int>{},
  'vendor_spend': <Map<String, dynamic>>[],
  'aging': {'current': 0, 'days_30': 0, 'days_60': 0, 'days_90_plus': 0},
  'monthly_trend': <Map<String, dynamic>>[],
  'upcoming_payments': <Map<String, dynamic>>[],
};

/// Answers every request the clerk-role home tabs make (dashboard, invoices,
/// contracts) plus the auth profile load.
///
/// A handler, not a client: a test that wraps it answers some paths itself and
/// delegates the rest by calling this directly. Re-sending the request through
/// a second `MockClient` instead fails with "Can't finalize a finalized
/// Request" — the outer client already finalized it.
MockClientHandler _homeHandler({bool Function()? legalRequired}) =>
    (req) async {
      final path = req.url.path;
      Map<String, dynamic> me({required bool required}) => {
        'id': 'u1',
        'email': 'demo@acme.com',
        'full_name': 'Demo User',
        'organization_id': 'org1',
        'roles': ['ap_clerk'],
        'legal_acceptance_required': required,
      };
      if (path == '/api/auth/me') {
        return _json(me(required: legalRequired?.call() ?? false));
      }
      if (path == '/api/auth/legal-acceptance') {
        return _json(me(required: false));
      }
      if (path == '/api/dashboard') return _json(_dashboardBody());
      if (path == '/api/invoices') {
        return _json({'items': <Map<String, dynamic>>[], 'total': 0});
      }
      if (path == '/api/contracts') {
        return _json({'items': <Map<String, dynamic>>[]});
      }
      return _json({});
    };

MockClient _homeClient({bool Function()? legalRequired}) =>
    MockClient(_homeHandler(legalRequired: legalRequired));

/// A tap on an invoice notice of the workspace [_homeHandler] signs in to.
const _invoicePush = {'invoice_id': 'inv-1', 'workspace_id': 'org1'};

/// A JWT the session clock can read (`utils/session_clock.dart`); the
/// signature is never checked on the phone.
String _jwt(Map<String, Object?> payload) {
  String part(Object o) =>
      base64Url.encode(utf8.encode(jsonEncode(o))).replaceAll('=', '');
  return '${part({'alg': 'HS256', 'typ': 'JWT'})}.${part(payload)}.sig';
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;

  setUpAll(() async {
    OfflineStore.instance.debugUseMemory();
  });

  setUp(() async {
    AuthStore.instance.reset();
    DashboardStore.instance.reset();
    InvoiceStore.instance.reset();
    WorkspaceStore.instance.reset();
    SignInPrefill.take();
    await OfflineStore.instance.clear();
    PushService.instance.takePendingLink();
    ApiClient().debugConfigure();
    // Settings queries local_auth in initState; keep biometrics "unavailable".
    messenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/local_auth'),
      (call) async =>
          call.method == 'getAvailableBiometrics' ? <String>[] : false,
    );
  });

  tearDown(() {
    messenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/local_auth'),
      null,
    );
  });

  /// Pumps bounded frames — never pumpAndSettle; the loaders animate forever.
  Future<void> pumpFrames(WidgetTester tester, {int frames = 30}) async {
    for (var i = 0; i < frames; i++) {
      await tester.pump(const Duration(milliseconds: 50));
    }
  }

  testWidgets('with no stored session the gate renders the login screen', (
    tester,
  ) async {
    FlutterSecureStorage.setMockInitialValues({});
    ApiClient().debugConfigure(client: _homeClient());

    await tester.pumpWidget(const APApp());
    await pumpFrames(tester);

    expect(find.byType(LoginScreen), findsOneWidget);
    expect(find.byType(HomeScreen), findsNothing);
  });

  testWidgets('a restored session renders the home screen', (tester) async {
    FlutterSecureStorage.setMockInitialValues({
      'auth_token': 'tok',
      'tenant_slug': 'acme',
    });
    ApiClient().debugConfigure(client: _homeClient());

    await tester.pumpWidget(const APApp());
    await pumpFrames(tester);

    expect(find.byType(HomeScreen), findsOneWidget);
    expect(find.byType(LoginScreen), findsNothing);
  });

  testWidgets('choosing another workspace in the switcher signs this one '
      'out and opens the sign-in screen for the other', (tester) async {
    FlutterSecureStorage.setMockInitialValues({
      'auth_token': 'tok',
      'tenant_slug': 'acme',
    });
    final calls = <String>[];
    final home = _homeHandler();
    ApiClient().debugConfigure(
      client: MockClient((req) async {
        calls.add('${req.method} ${req.url.path}');
        if (req.url.path == '/api/auth/memberships') {
          return _json([
            {
              'name': 'Acme Corp',
              'slug': 'acme',
              'sign_in_url': 'https://acme.example.test/login',
              'current': true,
              'is_owner': false,
              'role_names': ['ap_clerk'],
            },
            {
              'name': 'Globex',
              'slug': 'globex',
              'sign_in_url': 'https://globex.example.test/login',
              'current': false,
              'is_owner': false,
              'role_names': <String>[],
            },
          ]);
        }
        return home(req);
      }),
    );

    await tester.pumpWidget(const APApp());
    await pumpFrames(tester);
    expect(find.byType(HomeScreen), findsOneWidget);

    // The session's one read of the list made the title a button.
    await tester.tap(find.byKey(const ValueKey('workspace-switcher')).first);
    await pumpFrames(tester);
    await tester.tap(find.byKey(const ValueKey('workspace-row-globex')));
    await pumpFrames(tester, frames: 5);
    calls.clear();
    await tester.tap(find.widgetWithText(FilledButton, 'Sign out and switch'));
    await pumpFrames(tester);

    // The sheet and the dialog went with the session.
    expect(find.byType(LoginScreen), findsOneWidget);
    expect(find.byType(HomeScreen), findsNothing);
    expect(find.byType(AlertDialog), findsNothing);
    expect(
      find.byKey(const ValueKey('workspace-switcher-sheet')),
      findsNothing,
    );
    expect(calls, contains('POST /api/auth/logout'));
    expect(ApiClient().hasToken, isFalse);

    String field(String label) => tester
        .widget<TextField>(
          find.descendant(
            of: find.widgetWithText(TextFormField, label),
            matching: find.byType(TextField),
          ),
        )
        .controller!
        .text;
    expect(field('Workspace'), 'globex');
    expect(field('Email'), 'demo@acme.com');
    expect(field('Password'), isEmpty);
  });

  testWidgets('a 401 forced logout returns to login instead of stranding the '
      'user on the home screen', (tester) async {
    FlutterSecureStorage.setMockInitialValues({
      'auth_token': 'tok',
      'tenant_slug': 'acme',
    });
    ApiClient().debugConfigure(client: _homeClient());

    await tester.pumpWidget(const APApp());
    await pumpFrames(tester);
    expect(find.byType(HomeScreen), findsOneWidget);

    // The token is revoked server-side; the next request 401s.
    ApiClient().debugConfigure(
      client: MockClient((req) async => _json({'detail': 'nope'}, 401)),
      timeout: const Duration(milliseconds: 50),
    );
    await ApiClient().setToken('tok');
    await expectLater(
      ApiClient().get('/invoices'),
      throwsA(isA<ApiException>()),
    );
    await pumpFrames(tester);

    expect(find.byType(LoginScreen), findsOneWidget);
    expect(find.byType(HomeScreen), findsNothing);
  });

  testWidgets('a forced logout also pops routes pushed above the gate', (
    tester,
  ) async {
    FlutterSecureStorage.setMockInitialValues({
      'auth_token': 'tok',
      'tenant_slug': 'acme',
    });
    ApiClient().debugConfigure(client: _homeClient());

    await tester.pumpWidget(const APApp());
    await pumpFrames(tester);
    expect(find.byType(HomeScreen), findsOneWidget);

    // The user drills into a detail route (the gate is the FIRST route, so a
    // login screen rendered underneath would otherwise stay invisible).
    PushService.navigatorKey.currentState!.push(
      MaterialPageRoute(
        builder: (_) => const Scaffold(body: Text('pushed detail')),
      ),
    );
    await pumpFrames(tester, frames: 10);
    expect(find.text('pushed detail'), findsOneWidget);

    ApiClient().debugConfigure(
      client: MockClient((req) async => _json({'detail': 'nope'}, 401)),
      timeout: const Duration(milliseconds: 50),
    );
    await ApiClient().setToken('tok');
    await expectLater(
      ApiClient().get('/invoices'),
      throwsA(isA<ApiException>()),
    );
    await pumpFrames(tester);

    expect(find.text('pushed detail'), findsNothing);
    expect(find.byType(LoginScreen), findsOneWidget);
  });

  // Decisions §498: nothing of the app is reachable until the Terms / Privacy
  // in force are accepted.
  testWidgets('a session whose /me requires acceptance renders the accept '
      'screen, not the shell', (tester) async {
    FlutterSecureStorage.setMockInitialValues({
      'auth_token': 'tok',
      'tenant_slug': 'acme',
    });
    ApiClient().debugConfigure(client: _homeClient(legalRequired: () => true));

    await tester.pumpWidget(const APApp());
    await pumpFrames(tester);

    expect(find.byType(LegalAcceptScreen), findsOneWidget);
    expect(find.byType(HomeScreen), findsNothing);
  });

  testWidgets('a requirement raised while backgrounded meets the user on '
      'resume, above any pushed route', (tester) async {
    FlutterSecureStorage.setMockInitialValues({
      'auth_token': 'tok',
      'tenant_slug': 'acme',
    });
    var required = false;
    ApiClient().debugConfigure(
      client: _homeClient(legalRequired: () => required),
    );

    await tester.pumpWidget(const APApp());
    await pumpFrames(tester);
    expect(find.byType(HomeScreen), findsOneWidget);

    PushService.navigatorKey.currentState!.push(
      MaterialPageRoute(
        builder: (_) => const Scaffold(body: Text('pushed detail')),
      ),
    );
    await pumpFrames(tester, frames: 10);

    required = true; // the Terms were bumped while the app was away
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await pumpFrames(tester);

    expect(find.text('pushed detail'), findsNothing);
    expect(find.byType(LegalAcceptScreen), findsOneWidget);
    expect(find.byType(HomeScreen), findsNothing);
  });

  // Decisions §779: a phone that sat in the background past the token's
  // `exp` goes straight to sign-in on resume, with no renewal and no request;
  // one back before `exp` stays signed in and re-reads its profile.
  group('resume and the session clock', () {
    const t0 = 1800000000; // server epoch seconds the token was minted
    const idle = 30 * 60;
    final token = _jwt({
      'sub': 'u1',
      'jti': 's1',
      'rat': t0,
      'exp': t0 + idle,
      'sxp': t0 + 12 * 60 * 60,
    });

    /// Boots the gate signed in with [token] at `t0` on a fake clock and
    /// returns the clock's setter and the requests made from then on.
    Future<(void Function(int), List<String>)> bootSignedIn(
      WidgetTester tester,
    ) async {
      FlutterSecureStorage.setMockInitialValues({
        'auth_token': token,
        'tenant_slug': 'acme',
        'auth_token_clock': '0', // the phone's clock agrees with the server's
      });
      var nowMs = t0 * 1000;
      final calls = <String>[];
      final home = _homeHandler();
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          calls.add('${req.method} ${req.url.path}');
          return home(req);
        }),
        nowMs: () => nowMs,
      );

      await tester.pumpWidget(const APApp());
      await pumpFrames(tester);
      expect(find.byType(HomeScreen), findsOneWidget);
      expect(ApiClient().hasToken, isTrue);
      calls.clear();
      return ((int ms) => nowMs = ms, calls);
    }

    // The order the framework itself walks (AppLifecycleListener asserts it).
    void background(WidgetTester tester) {
      for (final state in const [
        AppLifecycleState.inactive,
        AppLifecycleState.hidden,
        AppLifecycleState.paused,
      ]) {
        tester.binding.handleAppLifecycleStateChanged(state);
      }
    }

    void resume(WidgetTester tester) {
      for (final state in const [
        AppLifecycleState.hidden,
        AppLifecycleState.inactive,
        AppLifecycleState.resumed,
      ]) {
        tester.binding.handleAppLifecycleStateChanged(state);
      }
    }

    testWidgets('a resume past exp signs out to the login screen with no '
        'request', (tester) async {
      final (setNow, calls) = await bootSignedIn(tester);

      background(tester);
      setNow((t0 + idle) * 1000);
      resume(tester);
      await pumpFrames(tester);

      expect(find.byType(LoginScreen), findsOneWidget);
      expect(find.byType(HomeScreen), findsNothing);
      expect(ApiClient().hasToken, isFalse);
      expect(AuthStore.instance.loggedIn, isFalse);
      expect(
        await const FlutterSecureStorage().read(key: 'auth_token'),
        isNull,
      );
      // No renewal attempt, no profile read: the expiry is decided locally.
      expect(calls, isEmpty);
    });

    testWidgets('a resume before exp keeps the user signed in and re-reads '
        'the profile', (tester) async {
      final (setNow, calls) = await bootSignedIn(tester);

      background(tester);
      setNow((t0 + idle - 1) * 1000);
      resume(tester);
      await pumpFrames(tester);

      expect(find.byType(HomeScreen), findsOneWidget);
      expect(find.byType(LoginScreen), findsNothing);
      expect(ApiClient().hasToken, isTrue);
      expect(AuthStore.instance.loggedIn, isTrue);
      expect(calls, contains('GET /api/auth/me'));
    });
  });

  // Decisions §796: a device session outlives its access token. Back after
  // the idle window, the gate asks for the device check (when it is on),
  // then trades the device credential instead of signing the person out.
  group('resume with a device session', () {
    const t0 = 1800000000;
    const idle = 30 * 60;
    String tokenAt(int mintedAt) => _jwt({
      'sub': 'u1',
      'jti': 's1',
      'rat': mintedAt,
      'exp': mintedAt + idle,
      'sxp': t0 + 90 * 24 * 60 * 60,
    });

    Future<(void Function(int), List<String>)> bootSignedIn(
      WidgetTester tester, {
      required bool biometric,
      int tradeStatus = 200,
    }) async {
      FlutterSecureStorage.setMockInitialValues({
        'auth_token': tokenAt(t0),
        'tenant_slug': 'acme',
        'auth_token_clock': '0',
        'device_session_token': 'fdv1.u1.s1.first',
        if (biometric) 'biometric_enabled': 'true',
      });
      var nowMs = t0 * 1000;
      final calls = <String>[];
      final home = _homeHandler();
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          calls.add('${req.method} ${req.url.path}');
          if (req.url.path.endsWith(ApiClient.deviceSessionPath)) {
            if (tradeStatus != 200) {
              return _json({'detail': 'Session has ended'}, tradeStatus);
            }
            return _json({
              'access_token': tokenAt(nowMs ~/ 1000),
              'device_token': 'fdv1.u1.s1.rotated',
              'expires_at': '2027-01-01T00:00:00Z',
              'session_expires_at': '2027-03-01T00:00:00Z',
            });
          }
          return home(req);
        }),
        nowMs: () => nowMs,
      );
      await tester.pumpWidget(const APApp());
      await pumpFrames(tester);
      expect(find.byType(HomeScreen), findsOneWidget);
      calls.clear();
      return ((int ms) => nowMs = ms, calls);
    }

    void awayAndBack(WidgetTester tester) {
      for (final state in const [
        AppLifecycleState.inactive,
        AppLifecycleState.hidden,
        AppLifecycleState.paused,
        AppLifecycleState.hidden,
        AppLifecycleState.inactive,
        AppLifecycleState.resumed,
      ]) {
        tester.binding.handleAppLifecycleStateChanged(state);
      }
    }

    tearDown(() => BiometricService.instance.debugAuthenticate = null);

    testWidgets('a day later it trades the credential and stays signed in', (
      tester,
    ) async {
      final (setNow, calls) = await bootSignedIn(tester, biometric: false);

      setNow((t0 + 24 * 60 * 60) * 1000);
      awayAndBack(tester);
      await pumpFrames(tester);

      expect(find.byType(HomeScreen), findsOneWidget);
      expect(find.byType(LoginScreen), findsNothing);
      expect(calls.first, 'POST /api${ApiClient.deviceSessionPath}');
      expect(calls, contains('GET /api/auth/me'));
      expect(
        await const FlutterSecureStorage().read(key: 'device_session_token'),
        'fdv1.u1.s1.rotated',
      );
    });

    testWidgets('the device check comes first, and a passed one unlocks', (
      tester,
    ) async {
      var prompts = 0;
      BiometricService.instance.debugAuthenticate = () async {
        prompts++;
        return true;
      };
      final (setNow, calls) = await bootSignedIn(tester, biometric: true);
      expect(prompts, 1); // at launch

      setNow((t0 + 24 * 60 * 60) * 1000);
      awayAndBack(tester);
      await pumpFrames(tester);

      expect(prompts, 2);
      expect(find.byType(HomeScreen), findsOneWidget);
      expect(calls, contains('POST /api${ApiClient.deviceSessionPath}'));
    });

    testWidgets('a failed device check locks the app and trades nothing', (
      tester,
    ) async {
      var pass = true;
      BiometricService.instance.debugAuthenticate = () async => pass;
      final (setNow, calls) = await bootSignedIn(tester, biometric: true);

      pass = false;
      setNow((t0 + 24 * 60 * 60) * 1000);
      awayAndBack(tester);
      await pumpFrames(tester);

      expect(find.byType(LoginScreen), findsOneWidget);
      expect(find.byType(HomeScreen), findsNothing);
      expect(calls, isNot(contains('POST /api${ApiClient.deviceSessionPath}')));
      // Kept: a failed Face ID says nothing about the credential.
      expect(ApiClient().hasDeviceSession, isTrue);
    });

    testWidgets('at launch the device check comes before any request', (
      tester,
    ) async {
      final events = <String>[];
      BiometricService.instance.debugAuthenticate = () async {
        events.add('prompt');
        return false;
      };
      FlutterSecureStorage.setMockInitialValues({
        'auth_token': tokenAt(t0),
        'tenant_slug': 'acme',
        'auth_token_clock': '0',
        'device_session_token': 'fdv1.u1.s1.first',
        'biometric_enabled': 'true',
      });
      final home = _homeHandler();
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          events.add('${req.method} ${req.url.path}');
          return home(req);
        }),
        // A day after the token was minted: the restore would trade.
        nowMs: () => (t0 + 24 * 60 * 60) * 1000,
      );

      await tester.pumpWidget(const APApp());
      await pumpFrames(tester);

      // The check failed, so nothing was restored and nothing was traded.
      expect(events, ['prompt']);
      expect(find.byType(LoginScreen), findsOneWidget);
      expect(ApiClient().hasDeviceSession, isTrue);
      // And behind the lock, a request cannot trade either.
      await ApiClient().get('/invoices');
      expect(
        events,
        isNot(contains('POST /api${ApiClient.deviceSessionPath}')),
      );
    });

    testWidgets('behind a failed check on resume, requests trade nothing', (
      tester,
    ) async {
      var pass = true;
      BiometricService.instance.debugAuthenticate = () async => pass;
      final (setNow, calls) = await bootSignedIn(tester, biometric: true);

      pass = false;
      setNow((t0 + 24 * 60 * 60) * 1000);
      awayAndBack(tester);
      await pumpFrames(tester);
      expect(find.byType(LoginScreen), findsOneWidget);

      await ApiClient().get('/invoices');
      expect(calls, isNot(contains('POST /api${ApiClient.deviceSessionPath}')));
      expect(ApiClient().hasDeviceSession, isTrue);
    });

    testWidgets('a refused credential signs out', (tester) async {
      final (setNow, _) = await bootSignedIn(
        tester,
        biometric: false,
        tradeStatus: 401,
      );

      setNow((t0 + 24 * 60 * 60) * 1000);
      awayAndBack(tester);
      await pumpFrames(tester);

      expect(find.byType(LoginScreen), findsOneWidget);
      expect(ApiClient().hasToken, isFalse);
      expect(
        await const FlutterSecureStorage().read(key: 'device_session_token'),
        isNull,
      );
    });
  });

  // A notification tap is an entry point from outside the tree. It used to
  // push the invoice detail straight onto the root navigator, so a user who
  // had not accepted the Terms / Privacy in force could open — and approve —
  // an invoice on top of the accept step (decisions §498). The gate now holds
  // every deep link until the shell is reachable.
  group('notification deep links', () {
    testWidgets('a tap on the shell opens the invoice', (tester) async {
      FlutterSecureStorage.setMockInitialValues({
        'auth_token': 'tok',
        'tenant_slug': 'acme',
      });
      ApiClient().debugConfigure(client: _homeClient());

      await tester.pumpWidget(const APApp());
      await pumpFrames(tester);
      expect(find.byType(HomeScreen), findsOneWidget);

      PushService.instance.openFromNotification(_invoicePush);
      await pumpFrames(tester, frames: 10);

      expect(find.byType(InvoiceDetailScreen), findsOneWidget);
      expect(PushService.instance.pendingLink.value, isNull);
    });

    // The same map and gates as the notification center (decisions §1001).
    // `_homeHandler` signs in as an AP clerk.
    for (final (label, data, screen) in <(String, Map<String, dynamic>, Type)>[
      (
        'a contract notice opens the contract',
        {
          'event_type': 'contract_renewal_due',
          'entity_type': 'contract',
          'entity_id': 'c1',
          'workspace_id': 'org1',
        },
        ContractDetailScreen,
      ),
      // A push outlives its session in the phone's tray (decisions §1029).
      (
        "another workspace's notice opens this one's notification center",
        {
          'event_type': 'contract_renewal_due',
          'entity_type': 'contract',
          'entity_id': 'c1',
          'workspace_id': 'org2',
        },
        NotificationsScreen,
      ),
      (
        'a notice naming no workspace opens the notification center',
        {
          'event_type': 'contract_renewal_due',
          'entity_type': 'contract',
          'entity_id': 'c1',
        },
        NotificationsScreen,
      ),
      (
        "a notice the reader's role cannot open opens the notification center",
        {
          'event_type': 'approvals_handed_over',
          'entity_type': 'workflow_definition',
          'workspace_id': 'org1',
        },
        NotificationsScreen,
      ),
      (
        'a notice with no phone screen opens the notification center',
        {
          'event_type': 'ai_invoice_usage',
          'entity_type': 'billing',
          'workspace_id': 'org1',
        },
        NotificationsScreen,
      ),
    ]) {
      testWidgets('a tap on $label', (tester) async {
        FlutterSecureStorage.setMockInitialValues({
          'auth_token': 'tok',
          'tenant_slug': 'acme',
        });
        ApiClient().debugConfigure(client: _homeClient());
        await tester.pumpWidget(const APApp());
        await pumpFrames(tester);

        PushService.instance.openFromNotification(data);
        await pumpFrames(tester, frames: 10);

        expect(find.byType(screen), findsOneWidget);
        expect(PushService.instance.pendingLink.value, isNull);
      });
    }

    testWidgets('a tap while acceptance is required is held behind the accept '
        'step, then opens once accepted', (tester) async {
      FlutterSecureStorage.setMockInitialValues({
        'auth_token': 'tok',
        'tenant_slug': 'acme',
      });
      var required = true;
      ApiClient().debugConfigure(
        client: _homeClient(legalRequired: () => required),
      );

      // Delivered during boot, as a cold-start tap is.
      PushService.instance.openFromNotification(_invoicePush);
      await tester.pumpWidget(const APApp());
      await pumpFrames(tester);

      expect(find.byType(LegalAcceptScreen), findsOneWidget);
      expect(find.byType(InvoiceDetailScreen), findsNothing);

      // And one delivered while the accept step is already showing.
      PushService.instance.openFromNotification(_invoicePush);
      await pumpFrames(tester, frames: 10);
      expect(find.byType(InvoiceDetailScreen), findsNothing);
      expect(find.byType(LegalAcceptScreen), findsOneWidget);

      required = false;
      final accepting = AuthStore.instance.acceptLegalDocuments();
      await pumpFrames(tester);
      expect(await accepting, LegalAcceptOutcome.accepted);

      expect(find.byType(InvoiceDetailScreen), findsOneWidget);
      expect(find.byType(LegalAcceptScreen), findsNothing);
    });

    testWidgets('a requirement raised on resume holds a later tap', (
      tester,
    ) async {
      FlutterSecureStorage.setMockInitialValues({
        'auth_token': 'tok',
        'tenant_slug': 'acme',
      });
      var required = false;
      ApiClient().debugConfigure(
        client: _homeClient(legalRequired: () => required),
      );

      await tester.pumpWidget(const APApp());
      await pumpFrames(tester);
      expect(find.byType(HomeScreen), findsOneWidget);

      required = true;
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await pumpFrames(tester);
      expect(find.byType(LegalAcceptScreen), findsOneWidget);

      PushService.instance.openFromNotification(_invoicePush);
      await pumpFrames(tester, frames: 10);

      expect(find.byType(InvoiceDetailScreen), findsNothing);
      expect(find.byType(LegalAcceptScreen), findsOneWidget);
    });

    testWidgets('a tap while signed out does not open over the login screen', (
      tester,
    ) async {
      FlutterSecureStorage.setMockInitialValues({});
      ApiClient().debugConfigure(client: _homeClient());

      await tester.pumpWidget(const APApp());
      await pumpFrames(tester);
      expect(find.byType(LoginScreen), findsOneWidget);

      PushService.instance.openFromNotification(_invoicePush);
      await pumpFrames(tester, frames: 10);

      expect(find.byType(InvoiceDetailScreen), findsNothing);
      expect(find.byType(LoginScreen), findsOneWidget);
    });

    testWidgets("a cold-start tap on another workspace's notice opens the "
        'notification center of the one restored', (tester) async {
      FlutterSecureStorage.setMockInitialValues({
        'auth_token': 'tok',
        'tenant_slug': 'acme',
      });
      ApiClient().debugConfigure(client: _homeClient());

      PushService.instance.openFromNotification({
        'invoice_id': 'inv-1',
        'workspace_id': 'org2',
      });
      await tester.pumpWidget(const APApp());
      await pumpFrames(tester);

      expect(find.byType(InvoiceDetailScreen), findsNothing);
      expect(find.byType(NotificationsScreen), findsOneWidget);
    });

    // A tap that met the sign-in screen: the next person in may be in another
    // workspace, so it opens in its own or not at all (decisions §1029).
    for (final (label, data, opens) in <(String, Map<String, dynamic>, bool)>[
      ('opens after signing in to its workspace', _invoicePush, true),
      (
        'is dropped after signing in to another workspace',
        {'invoice_id': 'inv-1', 'workspace_id': 'org2'},
        false,
      ),
      (
        'is dropped at sign-in when it names no workspace',
        {'invoice_id': 'inv-1'},
        false,
      ),
    ]) {
      testWidgets('a tap made while signed out $label', (tester) async {
        FlutterSecureStorage.setMockInitialValues({});
        final home = _homeHandler();
        ApiClient().debugConfigure(
          client: MockClient((req) async {
            if (req.url.path == '/api/auth/login') {
              return _json({'access_token': 'tok', 'token_type': 'bearer'});
            }
            return home(req);
          }),
        );
        await tester.pumpWidget(const APApp());
        await pumpFrames(tester);
        PushService.instance.openFromNotification(data);
        await pumpFrames(tester, frames: 10);
        expect(find.byType(LoginScreen), findsOneWidget);

        final signingIn = AuthStore.instance.login(
          'demo@acme.com',
          'demo',
          'acme',
        );
        await pumpFrames(tester);
        expect((await signingIn).isSuccess, isTrue);

        expect(
          find.byType(InvoiceDetailScreen),
          opens ? findsOneWidget : findsNothing,
        );
        expect(find.byType(NotificationsScreen), findsNothing);
        if (!opens) expect(find.byType(HomeScreen), findsOneWidget);
        expect(PushService.instance.pendingLink.value, isNull);
      });
    }

    test('a notification naming nothing holds nothing', () {
      PushService.instance.openFromNotification({'type': 'digest'});
      expect(PushService.instance.pendingLink.value, isNull);
    });
  });
  // Decisions §505: the server refuses an unaccepted user everywhere but the
  // accept step. A refusal met mid-session puts the step up, and a push
  // registration the gate refused at sign-in is sent again once it clears.
  group('the server-side Terms / Privacy gate', () {
    http.Response legalRefusal() => _json({
      'detail': {
        'code': 'legal_acceptance_required',
        'message':
            'Please accept the current Terms of Service and '
            'Privacy Policy to continue.',
        'params': <String, dynamic>{},
      },
    }, 403);

    testWidgets('a call it refuses mid-session puts the accept screen up', (
      tester,
    ) async {
      FlutterSecureStorage.setMockInitialValues({
        'auth_token': 'tok',
        'tenant_slug': 'acme',
      });
      var required = false;
      final home = _homeHandler(legalRequired: () => required);
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          if (required && req.url.path == '/api/dashboard') {
            return legalRefusal();
          }
          return home(req);
        }),
      );

      await tester.pumpWidget(const APApp());
      await pumpFrames(tester);
      expect(find.byType(HomeScreen), findsOneWidget);

      required = true; // the Terms were bumped while the session stayed open
      await expectLater(
        ApiClient().get('/dashboard'),
        throwsA(
          isA<ApiException>().having((e) => e.statusCode, 'statusCode', 403),
        ),
      );
      await pumpFrames(tester);

      expect(find.byType(LegalAcceptScreen), findsOneWidget);
      expect(find.byType(HomeScreen), findsNothing);
      // Still signed in: the refusal is the accept step, not a logout.
      expect(AuthStore.instance.loggedIn, isTrue);
    });

    testWidgets('the push registration it refused is sent once the user '
        'accepts', (tester) async {
      FlutterSecureStorage.setMockInitialValues({
        'auth_token': 'tok',
        'tenant_slug': 'acme',
      });
      // Registration is what this pins, so push is live here; a build with
      // push off registers nothing at all (push_service_test.dart).
      PushService.debugPushLiveOverride = true;
      addTearDown(() => PushService.debugPushLiveOverride = null);
      PushService.instance.debugSetRegistration('fid-1');
      addTearDown(() => PushService.instance.debugSetRegistration(null));
      var required = true;
      var refusedRegistrations = 0;
      var acceptedRegistrations = 0;
      final home = _homeHandler(legalRequired: () => required);
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          if (req.url.path == '/api/notifications/device-token') {
            if (required) {
              refusedRegistrations++;
              return legalRefusal();
            }
            acceptedRegistrations++;
            return _json({});
          }
          return home(req);
        }),
      );

      await tester.pumpWidget(const APApp());
      await pumpFrames(tester);
      expect(find.byType(LegalAcceptScreen), findsOneWidget);
      expect(acceptedRegistrations, 0);

      required = false;
      final accepting = AuthStore.instance.acceptLegalDocuments();
      await pumpFrames(tester);
      expect(await accepting, LegalAcceptOutcome.accepted);

      expect(acceptedRegistrations, 1);
      // At most the one attempt a sign-in made before the flag was known.
      expect(refusedRegistrations, lessThanOrEqualTo(1));
    });
  });
}
