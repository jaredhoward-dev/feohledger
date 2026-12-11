// Leaving a workspace (#614 Phase 4, the phone side).
//
// The phone holds one session. Sign-out and the workspace switcher end it
// through one path: the device's push registration is removed, the server
// session is ended, credentials and the offline cache are cleared and every
// store is reset. These pin that path, and that nothing started under the
// session that ended can write into the next one.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

import 'package:feohledger_mobile/api/api_client.dart';
import 'package:feohledger_mobile/config.dart';
import 'package:feohledger_mobile/models/organization.dart';
import 'package:feohledger_mobile/models/workspace.dart';
import 'package:feohledger_mobile/services/offline_store.dart';
import 'package:feohledger_mobile/services/push_service.dart';
import 'package:feohledger_mobile/services/session.dart';
import 'package:feohledger_mobile/services/sign_in_prefill.dart';
import 'package:feohledger_mobile/stores/auth_store.dart';
import 'package:feohledger_mobile/stores/dashboard_store.dart';
import 'package:feohledger_mobile/stores/org_currency_store.dart';
import 'package:feohledger_mobile/stores/org_settings_store.dart';
import 'package:feohledger_mobile/stores/payment_store.dart';
import 'package:feohledger_mobile/stores/workflow_store.dart';
import 'package:feohledger_mobile/stores/workspace_store.dart';
import 'package:feohledger_mobile/utils/sequenced_fetch.dart';

http.Response _json(Object body, [int status = 200]) => http.Response(
  jsonEncode(body),
  status,
  headers: {'content-type': 'application/json'},
);

Map<String, dynamic> _dashboard(int totalInvoices) => {
  'total_invoices': totalInvoices,
  'total_amount': 1000.0,
  'pipeline': {'pending': 2},
  'vendor_spend': <Map<String, dynamic>>[],
  'aging': {'current': 100, 'days_30': 200},
  'monthly_trend': <Map<String, dynamic>>[],
  'upcoming_payments': <Map<String, dynamic>>[],
};

Map<String, dynamic> _org(String name) => {
  'id': 'org-$name',
  'name': name,
  'slug': name.toLowerCase(),
  'settings': <String, dynamic>{},
};

Map<String, dynamic> _workflow(String name) => {
  'id': 'wf-$name',
  'name': name,
  'steps_config': {'steps': <Map<String, dynamic>>[]},
};

Map<String, dynamic> _payment(String id) => {
  'id': id,
  'invoice_id': 'inv-$id',
  'amount': '10.00',
  'currency': 'USD',
  'method': 'ach',
  'status': 'completed',
  'created_at': '2026-01-01T00:00:00',
};

const _memberships = [
  {
    'name': 'Acme Corp',
    'slug': 'acme',
    'sign_in_url': 'https://acme.example.test/login',
    'current': true,
    'is_owner': true,
    'role_names': ['admin'],
  },
  {
    'name': 'Globex',
    'slug': 'globex',
    'sign_in_url': 'https://globex.example.test/login',
    'current': false,
    'is_owner': false,
    'role_names': <String>[],
  },
];

/// What each data path answers for the workspace a request names, and a log
/// of every request. A path in [held] waits for its completer first, which
/// stands in for a slow response from the session that is about to end.
class _Server {
  final log = <http.Request>[];
  final held = <String, Completer<void>>{};

  /// `tenant path` keys whose held request is answered 401 when released:
  /// the server revoked that session's token while it waited.
  final revoked = <String>{};

  /// Hold the next request to [path] made for [tenant].
  Completer<void> hold(String tenant, String path) =>
      held['$tenant $path'] = Completer<void>();

  MockClient get client => MockClient((req) async {
    log.add(req);
    final path = req.url.path;
    final tenant = req.headers['X-Tenant-Slug'] ?? '';
    if (req.method == 'POST' && path == '/api/auth/login') {
      return _json({'access_token': 'tok-$tenant'});
    }
    if (req.method == 'POST' && path == '/api/auth/logout') return _json({});
    if (path == '/api/auth/me') {
      return _json({
        'id': 'u1',
        'email': 'pat@example.test',
        'full_name': 'Pat',
        'organization_id': 'org-$tenant',
        'roles': ['admin'],
      });
    }
    final gate = held.remove('$tenant $path');
    if (gate != null) await gate.future;
    if (revoked.remove('$tenant $path')) return http.Response('', 401);
    // Each workspace answers with a figure that names it.
    final mark = tenant == 'acme' ? 111 : 222;
    return switch (path) {
      '/api/dashboard' => _json(_dashboard(mark)),
      '/api/organization' => _json(_org(tenant)),
      '/api/workflows' => _json([_workflow(tenant)]),
      '/api/payments' => _json([_payment('pay-$tenant')]),
      '/api/auth/memberships' => _json(_memberships),
      '/api/notifications/device-token' => http.Response('', 204),
      _ => http.Response('not found', 404),
    };
  });
}

void main() {
  late _Server server;

  setUp(() {
    FlutterSecureStorage.setMockInitialValues({});
    OfflineStore.instance.debugUseMemory();
    SessionManager.resetStores();
    SignInPrefill.take();
    PushService.debugPushLiveOverride = null;
    server = _Server();
    ApiClient().debugConfigure(client: server.client);
  });

  tearDown(() {
    PushService.debugPushLiveOverride = null;
    SignInPrefill.take();
  });

  Future<void> signIn(String tenant) async {
    final result = await AuthStore.instance.login(
      'pat@example.test',
      'pw',
      tenant,
    );
    expect(result.isSuccess, isTrue);
  }

  /// Lets every pending microtask and zero-delay timer run.
  Future<void> settle() => Future<void>.delayed(Duration.zero);

  group('sign-out', () {
    test('removes the device registration before it ends the session, and '
        'that request never carries the device id', () async {
      PushService.debugPushLiveOverride = true;
      PushService.instance.debugSetRegistration('fid-secret-123');
      addTearDown(() => PushService.instance.debugSetRegistration(null));
      await signIn('acme');
      server.log.clear();

      await AuthStore.instance.logout();

      final calls = [
        for (final r in server.log) '${r.method} ${r.url.path}',
      ];
      expect(calls, [
        'DELETE /api/notifications/device-token',
        'POST /api/auth/logout',
      ]);
      final unregister = server.log.first;
      expect(unregister.url.queryParameters, {
        'platform': Platform.isIOS ? 'ios' : 'android',
      });
      // Sent as the workspace being left, with the token that may remove it.
      expect(unregister.headers['X-Tenant-Slug'], 'acme');
      expect(unregister.headers['Authorization'], 'Bearer tok-acme');
      expect(unregister.url.toString(), isNot(contains('fid-secret-123')));
      expect(unregister.body, isEmpty);
      expect(AuthStore.instance.loggedIn, isFalse);
      expect(ApiClient().hasToken, isFalse);
    });

    test('names this phone in the sign-out body, and nowhere else', () async {
      PushService.debugPushLiveOverride = true;
      PushService.instance.debugSetRegistration('fid-secret-123');
      addTearDown(() => PushService.instance.debugSetRegistration(null));
      await signIn('acme');
      server.log.clear();
      final printed = <String>[];
      final print = debugPrint;
      debugPrint = (String? message, {int? wrapWidth}) =>
          printed.add(message ?? '');
      addTearDown(() => debugPrint = print);

      await AuthStore.instance.logout();

      final signOut = server.log.last;
      expect(signOut.url.path, '/api/auth/logout');
      expect(signOut.headers['Authorization'], 'Bearer tok-acme');
      expect(signOut.headers['X-Tenant-Slug'], 'acme');
      expect(signOut.headers['Content-Type'], startsWith('application/json'));
      expect(jsonDecode(signOut.body), {
        'device': {
          'token': 'fid-secret-123',
          'platform': Platform.isIOS ? 'ios' : 'android',
        },
      });
      // The server reads the body only when its length is stated.
      expect(signOut.contentLength, utf8.encode(signOut.body).length);
      for (final r in server.log) {
        expect(r.url.toString(), isNot(contains('fid-secret-123')));
        expect(r.headers.values.join(' '), isNot(contains('fid-secret-123')));
      }
      expect(printed, isNotEmpty);
      expect(printed.join('\n'), isNot(contains('fid-secret-123')));
      expect(
        PushService.instance.signOutDevice.toString(),
        isNot(contains('fid-secret-123')),
      );
    });

    test('a sign-out names no device when the phone holds no registration',
        () async {
      PushService.debugPushLiveOverride = true;
      PushService.instance.debugSetRegistration(null);
      await signIn('acme');
      server.log.clear();

      await AuthStore.instance.logout();

      expect(server.log.last.url.path, '/api/auth/logout');
      expect(server.log.last.body, isEmpty);
    });

    test('a sign-out names no device while push is not live', () async {
      PushService.debugPushLiveOverride = false;
      PushService.instance.debugSetRegistration('fid-secret-123');
      addTearDown(() => PushService.instance.debugSetRegistration(null));
      await signIn('acme');
      server.log.clear();

      await AuthStore.instance.logout();

      expect(server.log.single.url.path, '/api/auth/logout');
      expect(server.log.single.body, isEmpty);
    });

    test('a failed sign-out request says nothing of the device', () async {
      PushService.debugPushLiveOverride = true;
      PushService.instance.debugSetRegistration('fid-secret-123');
      addTearDown(() => PushService.instance.debugSetRegistration(null));
      await signIn('acme');
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async => throw http.ClientException('offline', req.url),
        ),
      );
      await ApiClient().setTenant('acme');
      await ApiClient().setToken('tok-acme');
      final printed = <String>[];
      final print = debugPrint;
      debugPrint = (String? message, {int? wrapWidth}) =>
          printed.add(message ?? '');
      addTearDown(() => debugPrint = print);

      await AuthStore.instance.logout();

      expect(printed.join('\n'), contains('/auth/logout'));
      expect(printed.join('\n'), isNot(contains('fid-secret-123')));
      expect(ApiClient().hasToken, isFalse);
    });
  });

  group('a session the server refuses', () {
    setUp(() {
      PushService.debugPushLiveOverride = true;
      PushService.instance.debugSetRegistration('fid-secret-123');
      addTearDown(() => PushService.instance.debugSetRegistration(null));
    });

    test('names this phone to the sign-out route with the refused token',
        () async {
      await signIn('acme');
      server.log.clear();
      server.revoked.add('acme /api/dashboard');

      await DashboardStore.instance.fetch();
      await settle();

      expect(ApiClient().hasToken, isFalse);
      expect(AuthStore.instance.loggedIn, isFalse);
      expect(
        [for (final r in server.log) '${r.method} ${r.url.path}'],
        ['GET /api/dashboard', 'POST /api/auth/logout'],
      );
      final signOut = server.log.last;
      expect(signOut.headers['Authorization'], 'Bearer tok-acme');
      expect(signOut.headers['X-Tenant-Slug'], 'acme');
      expect(jsonDecode(signOut.body), {
        'device': {
          'token': 'fid-secret-123',
          'platform': Platform.isIOS ? 'ios' : 'android',
        },
      });
      expect(signOut.contentLength, utf8.encode(signOut.body).length);
      expect(signOut.url.toString(), isNot(contains('fid-secret-123')));
    });

    test('does not wait for that request before the session is torn down',
        () async {
      await signIn('acme');
      final gate = Completer<void>();
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          if (req.url.path == '/api/auth/logout') {
            await gate.future;
            return _json({});
          }
          return http.Response('', 401);
        }),
      );
      await ApiClient().setTenant('acme');
      await ApiClient().setToken('tok-acme');

      await DashboardStore.instance.fetch();

      expect(ApiClient().hasToken, isFalse);
      gate.complete();
      await settle();
    });

    test('its own 401 ends nothing: the next session stays', () async {
      await signIn('acme');
      final gate = Completer<void>();
      final log = <String>[];
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          log.add('${req.method} ${req.url.path}');
          if (req.url.path == '/api/auth/logout') {
            await gate.future;
            return http.Response('', 401);
          }
          return switch (req.url.path) {
            '/api/auth/login' => _json({'access_token': 'tok-globex'}),
            '/api/auth/me' => _json({
              'id': 'u1',
              'email': 'pat@example.test',
              'full_name': 'Pat',
              'organization_id': 'org-globex',
              'roles': ['admin'],
            }),
            _ => http.Response('', 401),
          };
        }),
      );
      await ApiClient().setTenant('acme');
      await ApiClient().setToken('tok-acme');

      await DashboardStore.instance.fetch();
      await signIn('globex');
      gate.complete();
      await settle();

      expect(log.where((c) => c == 'POST /api/auth/logout'), hasLength(1));
      expect(AuthStore.instance.loggedIn, isTrue);
      expect(ApiClient().hasToken, isTrue);
    });

    test('the next device registration waits for it, so it cannot remove '
        'that registration', () async {
      await signIn('acme');
      final gate = Completer<void>();
      final log = <String>[];
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          final path = req.url.path;
          if (path == '/api/auth/logout') {
            await gate.future;
            log.add('sign-out answered');
            return _json({});
          }
          log.add('${req.method} $path');
          if (path == '/api/dashboard') return http.Response('', 401);
          return _json({'platform': 'android', 'updated_at': 'x'});
        }),
      );
      await ApiClient().setTenant('acme');
      await ApiClient().setToken('tok-acme');
      await DashboardStore.instance.fetch();
      await ApiClient().setTenant('acme');
      await ApiClient().setToken('tok-acme-2');

      final registered = PushService.instance.registerWithBackend();
      await settle();
      expect(log, ['GET /api/dashboard']);

      gate.complete();
      await registered;
      expect(log, [
        'GET /api/dashboard',
        'sign-out answered',
        'POST /api/notifications/device-token',
      ]);
      await ApiClient().clearSession();
    });

    test('sends nothing when the phone holds no registration', () async {
      PushService.instance.debugSetRegistration(null);
      await signIn('acme');
      server.log.clear();
      server.revoked.add('acme /api/dashboard');

      await DashboardStore.instance.fetch();
      await settle();

      expect(
        [for (final r in server.log) '${r.method} ${r.url.path}'],
        ['GET /api/dashboard'],
      );
      expect(ApiClient().hasToken, isFalse);
    });

    test('a sign-out the server answers 401 is not sent a second time',
        () async {
      await signIn('acme');
      final log = <String>[];
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          log.add('${req.method} ${req.url.path}');
          if (req.method == 'DELETE') return http.Response('', 204);
          return http.Response('', 401);
        }),
      );
      await ApiClient().setTenant('acme');
      await ApiClient().setToken('tok-acme');

      await AuthStore.instance.logout();
      await settle();

      expect(log, [
        'DELETE /api/notifications/device-token',
        'POST /api/auth/logout',
      ]);
      expect(ApiClient().hasToken, isFalse);
    });

    test('sends no unregistration while push is not live', () async {
      PushService.debugPushLiveOverride = false;
      await signIn('acme');
      server.log.clear();

      await AuthStore.instance.logout();

      expect(
        [for (final r in server.log) '${r.method} ${r.url.path}'],
        ['POST /api/auth/logout'],
      );
    });

    test('a failed unregistration does not block the sign-out', () async {
      PushService.debugPushLiveOverride = true;
      await signIn('acme');
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          if (req.method == 'DELETE') throw http.ClientException('offline');
          return _json({});
        }),
      );
      // debugConfigure drops the in-memory session; restore what a signed-in
      // client holds.
      await ApiClient().setTenant('acme');
      await ApiClient().setToken('tok-acme');

      await AuthStore.instance.logout();

      expect(AuthStore.instance.loggedIn, isFalse);
      expect(ApiClient().hasToken, isFalse);
    });
  });

  group('sign-out, again', () {
    test('a second call while one is under way joins it', () async {
      await signIn('acme');
      server.log.clear();

      await Future.wait([
        AuthStore.instance.logout(),
        AuthStore.instance.logout(),
      ]);

      expect(
        server.log.where((r) => r.url.path == '/api/auth/logout').length,
        1,
      );
      // And the next sign-out is a new one.
      await signIn('acme');
      server.log.clear();
      await AuthStore.instance.logout();
      expect(server.log.single.url.path, '/api/auth/logout');
    });

    testWidgets('waits three seconds for the unregistration, no longer',
        (tester) async {
      PushService.debugPushLiveOverride = true;
      await signIn('acme');
      final never = Completer<http.Response>();
      ApiClient().debugConfigure(
        client: MockClient(
          (req) => req.method == 'DELETE' ? never.future : Future.value(_json({})),
        ),
      );
      await ApiClient().setTenant('acme');
      await ApiClient().setToken('tok-acme');

      var done = false;
      unawaited(AuthStore.instance.logout().then((_) => done = true));
      await tester.pump(const Duration(seconds: 2));
      expect(done, isFalse);
      expect(ApiClient().hasToken, isTrue);

      await tester.pump(const Duration(seconds: 2));
      expect(done, isTrue);
      expect(ApiClient().hasToken, isFalse);
      expect(AuthStore.instance.loggedIn, isFalse);

      // Let the abandoned request's own timeout run out.
      await tester.pump(const Duration(seconds: 10));
    });

    test("a 401 that answers the ended session's request does not end the "
        'next session', () async {
      await signIn('acme');
      final gate = server.hold('acme', '/api/dashboard');
      server.revoked.add('acme /api/dashboard');
      final stale = DashboardStore.instance.fetch();
      await settle();

      await AuthStore.instance.logout();
      await signIn('globex');
      gate.complete();
      await stale;
      await settle();

      expect(AuthStore.instance.loggedIn, isTrue);
      expect(ApiClient().hasToken, isTrue);
      expect(AppConfig.tenantSlug, 'globex');
    });

    test('a 401 on a request of the session still held ends it', () async {
      await signIn('acme');
      final gate = server.hold('acme', '/api/dashboard');
      server.revoked.add('acme /api/dashboard');
      final read = DashboardStore.instance.fetch();
      await settle();
      gate.complete();
      await read;
      await settle();

      expect(AuthStore.instance.loggedIn, isFalse);
      expect(ApiClient().hasToken, isFalse);
    });
  });

  group('switching workspace', () {
    final globex = Workspace.fromJsonOrNull(_memberships[1])!;

    test('ends this session the way sign-out does and hands the sign-in '
        'screen the workspace and the e-mail address', () async {
      PushService.debugPushLiveOverride = true;
      await signIn('acme');
      await DashboardStore.instance.fetch();
      await WorkspaceStore.instance.ensureLoaded();
      await OrgCurrencyStore.instance.ensureLoaded();
      expect(DashboardStore.instance.data!.totalInvoices, 111);
      expect(WorkspaceStore.instance.canSwitch, isTrue);
      server.log.clear();

      await AuthStore.instance.switchWorkspace(globex);

      // The same two calls sign-out makes, in the same order, as the
      // workspace being left. Nothing is sent to the other workspace.
      expect(
        [for (final r in server.log) '${r.method} ${r.url.path}'],
        ['DELETE /api/notifications/device-token', 'POST /api/auth/logout'],
      );
      expect(
        server.log.map((r) => r.headers['X-Tenant-Slug']).toSet(),
        {'acme'},
      );
      expect(AuthStore.instance.loggedIn, isFalse);
      expect(AuthStore.instance.switching, isFalse);
      expect(ApiClient().hasToken, isFalse);
      expect(AppConfig.tenantSlug, isNull);
      // Every cached store is empty, the list of workspaces included.
      expect(DashboardStore.instance.data, isNull);
      expect(WorkspaceStore.instance.workspaces, isEmpty);
      expect(WorkspaceStore.instance.loaded, isFalse);
      expect(OrgCurrencyStore.instance.name, isNull);
      expect(await OfflineStore.instance.get('dashboard'), isNull);

      final prefill = SignInPrefill.take();
      expect(prefill?.workspace, 'globex');
      expect(prefill?.email, 'pat@example.test');
      // Handed over once: a later visit to the sign-in screen starts empty.
      expect(SignInPrefill.take(), isNull);
    });

    test('the current workspace and one with no sign-in address are not '
        'switched to', () async {
      await signIn('acme');
      server.log.clear();

      await AuthStore.instance.switchWorkspace(
        Workspace.fromJsonOrNull(_memberships[0])!,
      );
      await AuthStore.instance.switchWorkspace(
        const Workspace(name: 'No Address', slug: 'noaddr'),
      );

      expect(server.log, isEmpty);
      expect(AuthStore.instance.loggedIn, isTrue);
      expect(SignInPrefill.take(), isNull);
    });

    test('a plain sign-out leaves the sign-in screen nothing to fill in',
        () async {
      await signIn('acme');
      await AuthStore.instance.logout();
      expect(SignInPrefill.take(), isNull);
    });

    test('an offer no sign-in screen took does not outlive the next sign-in',
        () async {
      SignInPrefill.offer(
        const SignInPrefill(workspace: 'globex', email: 'pat@example.test'),
      );
      await signIn('acme');
      await AuthStore.instance.logout();
      expect(SignInPrefill.take(), isNull);
    });
  });

  group('a response from the session that ended', () {
    // Each case: start a read as acme and hold its answer, end the session,
    // sign in to globex, read again, and only then let acme's answer land.
    // Acme's figure must reach neither the store nor globex's cache.
    Future<void> leaveAcmeFor(String path, Future<void> Function() read) async {
      await signIn('acme');
      final gate = server.hold('acme', path);
      final stale = read();
      await settle();
      await AuthStore.instance.logout();
      await signIn('globex');
      await read();
      gate.complete();
      await stale;
      await settle();
    }

    test('does not repopulate the dashboard, nor write into the next '
        "workspace's cache", () async {
      await leaveAcmeFor('/api/dashboard', DashboardStore.instance.fetch);

      expect(DashboardStore.instance.data!.totalInvoices, 222);
      final cached = await OfflineStore.instance.get('dashboard');
      expect((cached as Map)['total_invoices'], 222);
    });

    test('does not repopulate the payments list or its cache', () async {
      await leaveAcmeFor('/api/payments', PaymentStore.instance.fetch);

      expect(PaymentStore.instance.payments.map((p) => p.id), ['pay-globex']);
    });

    test('does not repopulate the workflow list', () async {
      await leaveAcmeFor('/api/workflows', WorkflowStore.instance.fetch);

      expect(WorkflowStore.instance.workflows.map((w) => w.name), ['globex']);
      expect(WorkflowStore.instance.loading, isFalse);
    });

    test('does not repopulate the organization settings', () async {
      await leaveAcmeFor('/api/organization', OrgSettingsStore.instance.fetch);

      expect(OrgSettingsStore.instance.settings!.name, 'globex');
    });

    test('does not repopulate the list of workspaces', () async {
      await signIn('acme');
      final gate = server.hold('acme', '/api/auth/memberships');
      final stale = WorkspaceStore.instance.refresh();
      await settle();

      await AuthStore.instance.logout();
      gate.complete();
      await stale;
      await settle();

      expect(WorkspaceStore.instance.workspaces, isEmpty);
      expect(WorkspaceStore.instance.loaded, isFalse);
      expect(WorkspaceStore.instance.loading, isFalse);
    });

    test('a save answered after the session ended reports nothing', () async {
      await signIn('acme');
      await OrgSettingsStore.instance.fetch();
      final gate = Completer<void>();
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          if (req.method == 'PATCH') {
            await gate.future;
            return _json(_org('acme'));
          }
          return _json({});
        }),
      );
      final save = OrgSettingsStore.instance.save(
        const OrgSettingsUpdate(
          name: 'Acme',
          companyAddress: '',
          companyPhone: '',
          companyWebsite: '',
          companyTaxId: '',
          companyLogoUrl: '',
          defaultCurrency: 'USD',
          defaultPaymentTerms: '',
          invoiceNumberPrefix: '',
          defaultGlAccount: '',
          defaultCostCenter: '',
        ),
      );
      await settle();
      SessionManager.resetStores();
      gate.complete();

      expect(await save, isFalse);
      expect(OrgSettingsStore.instance.settings, isNull);
      expect(OrgSettingsStore.instance.error, isNull);
      expect(OrgSettingsStore.instance.saving, isFalse);
    });

    test('whoever awaited the session-start read of the workspaces resumes '
        'when the read that superseded it lands', () async {
      await signIn('acme');
      final first = server.hold('acme', '/api/auth/memberships');
      final started = WorkspaceStore.instance.ensureLoaded();
      await settle();
      // The switcher opens and reads again; the first answer is now stale.
      final second = server.hold('acme', '/api/auth/memberships');
      final refresh = WorkspaceStore.instance.refresh();
      await settle();

      first.complete();
      await settle();
      expect(WorkspaceStore.instance.loaded, isFalse);
      expect(WorkspaceStore.instance.loading, isTrue);

      second.complete();
      await started;
      await refresh;
      expect(WorkspaceStore.instance.loaded, isTrue);
      expect(WorkspaceStore.instance.loading, isFalse);
      expect(WorkspaceStore.instance.canSwitch, isTrue);
    });

    test('a store left with nothing after sign-out stays empty', () async {
      await signIn('acme');
      final gate = server.hold('acme', '/api/dashboard');
      final stale = DashboardStore.instance.fetch();
      await settle();

      await AuthStore.instance.logout();
      gate.complete();
      await stale;
      await settle();

      expect(DashboardStore.instance.data, isNull);
    });
  });

  group('the request sequence', () {
    test('reset supersedes what is in flight and never reissues its token',
        () {
      final seq = RequestSequence();
      final old = seq.next();
      seq.reset();
      expect(seq.isCurrent(old), isFalse);
      // The next session's first request must not get the same token.
      expect(seq.next(), isNot(old));
      expect(seq.isCurrent(old), isFalse);
    });

    test('every store that reads the API can drop a late response, and its '
        'reset does', () {
      // Derived from the code, so a new store cannot be forgotten: a store
      // singleton that awaits an API call must hold a request sequence
      // (`SequencedFetch` or a `RequestSequence`), and its `reset()` must
      // supersede it. `auth_store.dart` is the one store whose sign-in
      // requests are the session, not reads made under it; its profile
      // refresh is sequenced and its reset takes a new token.
      final problems = <String>[];
      for (final file in Directory('lib/stores').listSync().whereType<File>()) {
        final name = file.uri.pathSegments.last;
        final source = file.readAsStringSync();
        final readsApi = RegExp(r'await\s+\w+Api\.').hasMatch(source) ||
            source.contains('cachedFetch');
        if (!source.contains('void reset()') || !readsApi) continue;
        final sequenced = source.contains('with SequencedFetch') ||
            source.contains('RequestSequence');
        if (!sequenced) {
          problems.add('$name reads the API with no request sequence');
          continue;
        }
        final start = source.indexOf('void reset()');
        final body = source.substring(start, source.indexOf('\n  }', start));
        final supersedes = body.contains('debugResetSequence()') ||
            body.contains('nextRequestToken()') ||
            RegExp(r'\.(next|reset)\(\)').hasMatch(body);
        if (!supersedes) {
          problems.add("$name's reset() leaves requests in flight current");
        }
      }
      expect(problems, isEmpty);
    });
  });
}
