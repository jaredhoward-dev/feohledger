// The workspace switcher behind the workspace title (#614 Phase 4).
import 'dart:async';
import 'dart:convert';

import 'package:flutter/semantics.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';

import 'package:feohledger_mobile/api/api_client.dart';
import 'package:feohledger_mobile/l10n/app_localizations_delegates.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/main.dart';
import 'package:feohledger_mobile/services/offline_store.dart';
import 'package:feohledger_mobile/services/push_service.dart';
import 'package:feohledger_mobile/services/session.dart';
import 'package:feohledger_mobile/services/sign_in_prefill.dart';
import 'package:feohledger_mobile/stores/auth_store.dart';
import 'package:feohledger_mobile/stores/workspace_store.dart';
import 'package:feohledger_mobile/widgets/status_pill.dart';
import 'package:feohledger_mobile/widgets/workspace_app_bar.dart';
import 'package:feohledger_mobile/widgets/workspace_lookup_link.dart';
import 'package:feohledger_mobile/widgets/workspace_switcher_sheet.dart';

import '../support/layout_guard.dart';
import '../support/named_tap_targets.dart';

http.Response _json(Object body, [int status = 200]) => http.Response(
  jsonEncode(body),
  status,
  headers: {'content-type': 'application/json; charset=utf-8'},
);

Map<String, dynamic> _entry(
  String name,
  String slug, {
  bool current = false,
  bool owner = false,
  List<String> roles = const [],
  bool signIn = true,
}) => {
  'name': name,
  'slug': slug,
  'sign_in_url': signIn ? 'https://$slug.example.test/login' : null,
  'current': current,
  'is_owner': owner,
  'role_names': roles,
};

final _two = [
  _entry('Acme Corp', 'acme', current: true, owner: true, roles: ['admin']),
  _entry('Globex', 'globex'),
];

/// Signs in as a member of `acme` and answers the workspace list with
/// whatever [memberships] returns at that moment. Every request is logged.
class _Server {
  final log = <String>[];
  Future<http.Response> Function() memberships;

  _Server(this.memberships);

  MockClient get client => MockClient((req) async {
    final path = req.url.path;
    log.add('${req.method} $path');
    if (path == '/api/auth/login') return _json({'access_token': 'tok'});
    if (path == '/api/auth/logout') return _json({});
    if (path == '/api/auth/me') {
      return _json({
        'id': 'u1',
        'email': 'pat@example.test',
        'full_name': 'Pat',
        'organization_id': 'org1',
        'roles': ['admin'],
      });
    }
    if (path == '/api/auth/memberships') return memberships();
    if (path == '/api/notifications/device-token') {
      return http.Response('', 204);
    }
    return http.Response('not found', 404);
  });
}

void main() {
  late _Server server;

  setUpAll(loadRoboto);

  setUp(() async {
    FlutterSecureStorage.setMockInitialValues({});
    OfflineStore.instance.debugUseMemory();
    SessionManager.resetStores();
    SignInPrefill.take();
    PushService.debugPushLiveOverride = true;
    server = _Server(() async => _json(_two));
    ApiClient().debugConfigure(client: server.client);
  });

  tearDown(() {
    PushService.debugPushLiveOverride = null;
    SignInPrefill.take();
    SessionManager.resetStores();
  });

  Future<void> signIn(WidgetTester tester) async {
    await tester.runAsync(
      () => AuthStore.instance.login('pat@example.test', 'pw', 'acme'),
    );
    expect(AuthStore.instance.loggedIn, isTrue);
  }

  Widget host(Widget home, {Locale? locale}) => MaterialApp(
    theme: buildAppTheme(),
    locale: locale,
    localizationsDelegates: appLocalizationsDelegates,
    supportedLocales: AppLocalizations.supportedLocales,
    home: home,
  );

  /// The sheet's content alone, in a page: its states do not depend on how
  /// it was opened.
  Future<void> pumpSheet(
    WidgetTester tester, {
    Locale? locale,
    List<Uri>? opened,
  }) async {
    await tester.pumpWidget(
      host(
        Scaffold(
          body: WorkspaceSwitcherSheet(
            opener: (uri) async {
              opened?.add(uri);
              return true;
            },
          ),
        ),
        locale: locale,
      ),
    );
    await tester.pump();
  }

  /// Lets the mock client's answers land.
  Future<void> land(WidgetTester tester) async {
    await tester.runAsync(() => Future<void>.delayed(Duration.zero));
    await tester.pump();
  }

  group('the workspace title', () {
    Future<void> pumpBar(WidgetTester tester) async {
      await tester.pumpWidget(
        host(const Scaffold(appBar: WorkspaceAppBar())),
      );
      await tester.pump();
    }

    testWidgets('is plain text, with no arrow, until the list has loaded and '
        'when it holds one workspace', (tester) async {
      server.memberships = () async => _json([_two.first]);
      await signIn(tester);
      final handle = tester.ensureSemantics();
      await pumpBar(tester);

      expect(find.byKey(const ValueKey('workspace-switcher')), findsNothing);
      expect(find.byKey(const ValueKey('workspace-switch-arrow')), findsNothing);

      await tester.runAsync(WorkspaceStore.instance.ensureLoaded);
      await tester.pump();

      expect(WorkspaceStore.instance.loaded, isTrue);
      expect(find.byKey(const ValueKey('workspace-switcher')), findsNothing);
      expect(find.byKey(const ValueKey('workspace-switch-arrow')), findsNothing);
      expect(find.bySemanticsLabel(RegExp('switch workspace')), findsNothing);
      handle.dispose();
    });

    testWidgets('with more than one workspace is one named button that opens '
        'the switcher', (tester) async {
      await signIn(tester);
      await tester.runAsync(WorkspaceStore.instance.ensureLoaded);
      final handle = tester.ensureSemantics();
      await pumpBar(tester);

      expect(find.byKey(const ValueKey('workspace-switch-arrow')), findsOne);
      final title = find.bySemanticsLabel('acme, switch workspace');
      expect(title, findsOneWidget);
      final node = tester.getSemantics(title);
      final data = node.getSemanticsData();
      expect(data.flagsCollection.isButton, isTrue);
      expect(data.hasAction(SemanticsAction.tap), isTrue);
      expect(node.rect.height, greaterThanOrEqualTo(48));
      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));

      await tester.tap(title);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 400));

      expect(
        find.byKey(const ValueKey('workspace-switcher-sheet')),
        findsOneWidget,
      );
      expect(find.text('Your workspaces'), findsOneWidget);
      // Opening the sheet reads the list again.
      await land(tester);
      expect(
        server.log.where((c) => c == 'GET /api/auth/memberships').length,
        2,
      );
      handle.dispose();
    });
  });

  group('the sheet', () {
    testWidgets('shows a named spinner while the first read is in flight',
        (tester) async {
      final gate = Completer<void>();
      server.memberships = () async {
        await gate.future;
        return _json(_two);
      };
      await signIn(tester);
      await pumpSheet(tester);

      expect(
        tester
            .widget<CircularProgressIndicator>(
              find.byType(CircularProgressIndicator),
            )
            .semanticsLabel,
        'Loading…',
      );
      expect(find.byType(WorkspaceLookupLink), findsOneWidget);

      gate.complete();
      await land(tester);
      expect(find.byType(CircularProgressIndicator), findsNothing);
      expect(find.text('Globex'), findsOneWidget);
    });

    testWidgets('marks the current workspace with its roles and the owner '
        'badge, and lists the others as buttons', (tester) async {
      await signIn(tester);
      final handle = tester.ensureSemantics();
      await pumpSheet(tester);
      await land(tester);

      expect(find.text('Current workspace · admin'), findsOneWidget);
      expect(
        find.descendant(
          of: find.byKey(const ValueKey('workspace-row-acme')),
          matching: find.byType(StatusPill),
        ),
        findsOneWidget,
      );
      expect(
        find.descendant(
          of: find.byKey(const ValueKey('workspace-row-globex')),
          matching: find.byType(StatusPill),
        ),
        findsNothing,
      );

      // One node per row: the name, the state, and the tap where there is one.
      final current = tester
          .getSemantics(
            find.bySemanticsLabel(
              'Acme Corp, Current workspace, admin, Owner',
            ),
          )
          .getSemanticsData();
      expect(current.flagsCollection.isSelected.toBoolOrNull(), isTrue);
      expect(current.hasAction(SemanticsAction.tap), isFalse);
      expect(current.flagsCollection.isButton, isFalse);

      final other = tester.getSemantics(
        find.bySemanticsLabel('Switch to Globex'),
      );
      final otherData = other.getSemanticsData();
      expect(otherData.flagsCollection.isButton, isTrue);
      expect(otherData.hasAction(SemanticsAction.tap), isTrue);
      expect(other.rect.height, greaterThanOrEqualTo(48));
      handle.dispose();
    });

    testWidgets('shows a workspace with no sign-in address, says why, and '
        'does not offer it', (tester) async {
      server.memberships = () async => _json([
        _two.first,
        _entry('Initech', 'initech', signIn: false),
      ]);
      await signIn(tester);
      final handle = tester.ensureSemantics();
      await pumpSheet(tester);
      await land(tester);

      expect(find.text('Initech'), findsOneWidget);
      const why =
          'Can’t be opened from here: this workspace has no sign-in address.';
      expect(find.text(why), findsOneWidget);
      final node = tester
          .getSemantics(find.bySemanticsLabel('Initech, $why'))
          .getSemanticsData();
      expect(node.hasAction(SemanticsAction.tap), isFalse);
      expect(node.flagsCollection.isButton, isFalse);

      server.log.clear();
      await tester.tap(find.text('Initech'));
      await tester.pump();
      expect(find.byType(AlertDialog), findsNothing);
      expect(server.log, isEmpty);
      handle.dispose();
    });

    testWidgets('a failed first read says so and Retry reads again',
        (tester) async {
      var fail = true;
      server.memberships = () async =>
          fail ? http.Response('boom', 500) : _json(_two);
      await signIn(tester);
      await pumpSheet(tester);
      await land(tester);

      expect(
        find.byKey(const ValueKey('workspace-switcher-error')),
        findsOneWidget,
      );
      expect(find.textContaining('Couldn’t load your workspaces.'), findsOne);
      expect(
        find.byKey(const ValueKey('workspace-switcher-empty')),
        findsNothing,
      );
      expect(find.byType(WorkspaceLookupLink), findsOneWidget);

      fail = false;
      await tester.tap(find.widgetWithText(OutlinedButton, 'Retry'));
      await tester.pump();
      await land(tester);

      expect(
        find.byKey(const ValueKey('workspace-switcher-error')),
        findsNothing,
      );
      expect(find.text('Globex'), findsOneWidget);
    });

    testWidgets('a failed refresh keeps the rows the session already holds',
        (tester) async {
      await signIn(tester);
      await tester.runAsync(WorkspaceStore.instance.ensureLoaded);
      server.memberships = () async => http.Response('boom', 500);
      await pumpSheet(tester);
      await land(tester);

      expect(find.text('Globex'), findsOneWidget);
      expect(
        find.byKey(const ValueKey('workspace-switcher-error')),
        findsOneWidget,
      );
    });

    testWidgets('says so when the server lists nothing', (tester) async {
      server.memberships = () async => _json(<Object>[]);
      await signIn(tester);
      await pumpSheet(tester);
      await land(tester);

      expect(find.text('No workspaces to show.'), findsOneWidget);
      expect(find.byType(WorkspaceLookupLink), findsOneWidget);
    });

    testWidgets('"Email me my workspaces" opens the website\'s lookup page',
        (tester) async {
      await signIn(tester);
      final opened = <Uri>[];
      final handle = tester.ensureSemantics();
      await pumpSheet(tester, opened: opened);
      await land(tester);
      server.log.clear();

      await tester.tap(
        find.bySemanticsLabel('Email me my workspaces, opens the website'),
      );
      await tester.pump();

      expect(opened.single.toString(), WorkspaceLookupLink.url);
      expect(opened.single.scheme, 'https');
      expect(opened.single.path, '/find-workspace');
      // Nothing about the person travels in the link, and the app itself
      // sends no request.
      expect(opened.single.query, isEmpty);
      expect(server.log, isEmpty);
      handle.dispose();
    });
  });

  group('choosing another workspace', () {
    testWidgets('asks first, and Cancel changes nothing', (tester) async {
      await signIn(tester);
      await pumpSheet(tester);
      await land(tester);
      server.log.clear();

      await tester.tap(find.text('Globex'));
      await tester.pump();

      expect(find.text('Switch to Globex?'), findsOneWidget);
      expect(
        find.text(
          'You’ll be signed out of Acme Corp on this phone, then asked to '
          'sign in to the other workspace.',
        ),
        findsOneWidget,
      );

      await tester.tap(find.widgetWithText(TextButton, 'Cancel'));
      await tester.pump();

      expect(server.log, isEmpty);
      expect(AuthStore.instance.loggedIn, isTrue);
      expect(SignInPrefill.take(), isNull);
    });

    testWidgets('confirmed: unregisters the device, ends the session, empties '
        'the stores and hands over the workspace and e-mail', (tester) async {
      await signIn(tester);
      await pumpSheet(tester);
      await land(tester);
      server.log.clear();

      await tester.tap(find.text('Globex'));
      await tester.pump();
      await tester.runAsync(() async {
        await tester.tap(
          find.widgetWithText(FilledButton, 'Sign out and switch'),
        );
        await Future<void>.delayed(const Duration(milliseconds: 20));
      });
      await tester.pump();

      expect(server.log, [
        'DELETE /api/notifications/device-token',
        'POST /api/auth/logout',
      ]);
      expect(AuthStore.instance.loggedIn, isFalse);
      expect(ApiClient().hasToken, isFalse);
      expect(WorkspaceStore.instance.workspaces, isEmpty);
      final prefill = SignInPrefill.take();
      expect(prefill?.workspace, 'globex');
      expect(prefill?.email, 'pat@example.test');
    });
  });

  group('on a 360dp phone', () {
    final long = [
      _entry(
        'Northwind Traders International Holdings',
        'northwind',
        current: true,
        owner: true,
        roles: ['admin', 'ap_manager', 'cfo'],
      ),
      _entry('Wolframm & Hart Steuerberatungsgesellschaft mbH', 'wolfram'),
      _entry('Initech', 'initech', signIn: false),
    ];

    for (final locale in AppLocalizations.supportedLocales) {
      for (final scale in phoneTextScales) {
        testWidgets('the sheet and its confirmation wrap, $locale, text '
            'x$scale', (tester) async {
          usePhone(tester, textScale: scale);
          server.memberships = () async => _json(long);
          await signIn(tester);
          await pumpSheet(tester, locale: locale);
          await land(tester);

          await expectNoClippedTextWhileScrolling(tester);

          await tester.scrollUntilVisible(
            find.byKey(const ValueKey('workspace-row-wolfram')),
            -100,
          );
          await tester.tap(find.byKey(const ValueKey('workspace-row-wolfram')));
          await tester.pump();
          expect(find.byType(AlertDialog), findsOneWidget);
          expectNoClippedText(tester);
        });
      }
    }
  });
}
