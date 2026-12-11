import 'dart:async';
import 'dart:convert';

import 'package:material_ui/material_ui.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

import 'package:feohledger_mobile/api/api_client.dart';
import 'package:feohledger_mobile/config.dart';
import 'package:feohledger_mobile/l10n/app_localizations_delegates.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/main.dart';
import 'package:feohledger_mobile/screens/invoices_screen.dart';
import 'package:feohledger_mobile/services/offline_store.dart';
import 'package:feohledger_mobile/services/session.dart';
import 'package:feohledger_mobile/stores/auth_store.dart';
import 'package:feohledger_mobile/stores/invoice_store.dart';
import 'package:feohledger_mobile/stores/org_currency_store.dart';
import 'package:feohledger_mobile/widgets/workspace_app_bar.dart';

import '../support/real_fonts.dart';

http.Response _org({String name = 'Northwind Traders'}) => http.Response(
  jsonEncode({
    'id': 'org1',
    'name': name,
    'slug': 'acme',
    'plan': 'pro',
    'created_at': '2026-01-01T00:00:00',
    'settings': <String, dynamic>{},
  }),
  200,
  headers: {'content-type': 'application/json'},
);

/// Answers `GET /api/organization` with [org] once [gate] opens (at once
/// without one); the bell's unread count and anything else get a 404.
MockClient _client(
  Future<http.Response> Function() org, {
  Completer<void>? gate,
}) => MockClient((req) async {
  if (req.url.path == '/api/organization') {
    await gate?.future;
    return org();
  }
  return http.Response('not found', 404);
});

void main() {
  setUp(() {
    OrgCurrencyStore.instance.reset();
    ApiClient().debugConfigure();
    // After debugConfigure, which clears the session's tenant.
    AppConfig.tenantSlug = 'acme';
  });

  tearDown(() {
    OrgCurrencyStore.instance.reset();
    AppConfig.tenantSlug = null;
  });

  Future<void> pumpBar(WidgetTester tester) async {
    await tester.pumpWidget(
      MaterialApp(
        localizationsDelegates: appLocalizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: const Scaffold(appBar: WorkspaceAppBar()),
      ),
    );
    await tester.pump();
  }

  String title(WidgetTester tester) =>
      tester.widget<Text>(find.byKey(const ValueKey('workspace-name'))).data!;

  String initial(WidgetTester tester) => tester
      .widget<Text>(
        find.descendant(
          of: find.byKey(const ValueKey('workspace-avatar')),
          matching: find.byType(Text),
        ),
      )
      .data!;

  testWidgets('shows the slug until the display name lands, then the name', (
    tester,
  ) async {
    final gate = Completer<void>();
    ApiClient().debugConfigure(client: _client(() async => _org(), gate: gate));
    AppConfig.tenantSlug = 'acme';

    await pumpBar(tester);
    final load = OrgCurrencyStore.instance.ensureLoaded();
    await tester.pump();

    // In flight: the slug, never an empty title or a spinner.
    expect(title(tester), 'acme');
    expect(initial(tester), 'A');
    expect(find.byType(CircularProgressIndicator), findsNothing);

    gate.complete();
    await load;
    await tester.pump();

    expect(title(tester), 'Northwind Traders');
    expect(initial(tester), 'N', reason: 'the initial follows the name shown');
  });

  testWidgets('a failed read keeps the slug', (tester) async {
    ApiClient().debugConfigure(
      client: _client(() async => http.Response('boom', 500)),
    );
    AppConfig.tenantSlug = 'acme';

    await pumpBar(tester);
    await OrgCurrencyStore.instance.ensureLoaded();
    await tester.pump();

    expect(title(tester), 'acme');
    expect(initial(tester), 'A');
  });

  testWidgets('the name goes with the session', (tester) async {
    ApiClient().debugConfigure(client: _client(() async => _org()));
    AppConfig.tenantSlug = 'acme';
    await pumpBar(tester);
    await OrgCurrencyStore.instance.ensureLoaded();
    await tester.pump();
    expect(title(tester), 'Northwind Traders');

    // What `SessionManager.endSession` runs on sign-out or a 401.
    SessionManager.resetStores();
    await tester.pump();

    expect(OrgCurrencyStore.instance.name, isNull);
    expect(title(tester), 'acme');
    expect(initial(tester), 'A');
  });

  testWidgets('with neither a name nor a slug it names the app, not a blank', (
    tester,
  ) async {
    AppConfig.tenantSlug = null;

    await pumpBar(tester);

    expect(title(tester), 'FeohLedger');
    expect(initial(tester), 'F');
  });

  testWidgets('the app-name fallback is the localized one', (tester) async {
    AppConfig.tenantSlug = null;
    await tester.pumpWidget(
      MaterialApp(
        locale: const Locale('ja'),
        localizationsDelegates: appLocalizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: const Scaffold(appBar: WorkspaceAppBar()),
      ),
    );
    await tester.pump();

    expect(
      title(tester),
      lookupAppLocalizations(const Locale('ja')).shellAppName,
    );
  });

  // The Invoices tab carries the most bar actions (select multiple for a
  // bulk-capable role, then the bell; advanced search sits in the search box
  // and capture is a floating button). At 360dp an ordinary name must show in
  // full; a long one may ellipsize, but must not push an action off the
  // screen or squeeze one below 48dp, and a screen reader still gets it all.
  group('the Invoices tab bar at 360dp', () {
    const longName = 'Consolidated Northwestern Agricultural Equipment '
        'Distributors of America Limited';

    setUpAll(() async {
      await loadRealRobotoFonts();
      OfflineStore.instance.debugUseMemory();
    });

    /// Signs in as an admin of a workspace named [name] and pumps the
    /// Invoices tab at 360dp and text [scale].
    Future<void> pumpInvoices(
      WidgetTester tester, {
      required String name,
      required double scale,
    }) async {
      tester.view.devicePixelRatio = 1.0;
      tester.view.physicalSize = const Size(360, 800);
      addTearDown(tester.view.reset);
      InvoiceStore.instance.reset();
      await OfflineStore.instance.clear();
      FlutterSecureStorage.setMockInitialValues({});
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          final path = req.url.path;
          if (path == '/api/auth/login') {
            return _json({'access_token': 'tok'});
          }
          if (path == '/api/auth/me') {
            return _json({
              'id': 'u1',
              'email': 'a@acme.com',
              'full_name': 'A',
              'organization_id': 'org1',
              'roles': ['admin'],
              'permissions': ['invoice.approve'],
            });
          }
          if (path == '/api/organization') return _org(name: name);
          if (path == '/api/invoices') {
            return _json({'items': <Object>[], 'total': 0});
          }
          return http.Response('not found', 404);
        }),
      );
      await AuthStore.instance.login('a@acme.com', 'pw', 'acme');
      addTearDown(AuthStore.instance.reset);
      await OrgCurrencyStore.instance.ensureLoaded();

      await tester.pumpWidget(
        MaterialApp(
          theme: buildAppTheme(),
          localizationsDelegates: appLocalizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          builder: (context, child) => MediaQuery(
            data: MediaQuery.of(context)
                .copyWith(textScaler: TextScaler.linear(scale)),
            child: child!,
          ),
          home: const InvoicesScreen(),
        ),
      );
      for (var i = 0; i < 5; i++) {
        await tester.pump(const Duration(milliseconds: 50));
      }
      // A RenderFlex overflow is reported as an exception.
      expect(tester.takeException(), isNull);
    }

    /// The bar's toolbar actions (not the search box's own button below it).
    List<Rect> toolbarActions(WidgetTester tester) => [
          for (final e in find
              .descendant(
                of: find.byKey(const ValueKey('workspace-app-bar')),
                matching: find.byType(IconButton),
              )
              .evaluate())
            tester.getRect(find.byWidget(e.widget)),
        ].where((r) => r.bottom <= kToolbarHeight).toList();

    testWidgets('"Sandbox Co" shows in full at text x1.0', (tester) async {
      await pumpInvoices(tester, name: 'Sandbox Co', scale: 1.0);

      expect(title(tester), 'Sandbox Co');
      final paragraph = tester.renderObject<RenderParagraph>(
        find.byKey(const ValueKey('workspace-name')),
      );
      expect(paragraph.didExceedMaxLines, isFalse, reason: 'ellipsized');
      expect(
        paragraph.getMaxIntrinsicWidth(double.infinity),
        lessThanOrEqualTo(paragraph.size.width + 0.5),
        reason: 'the whole name is laid out, not cut',
      );
      // Select multiple and the bell; the moved controls are not in the bar.
      expect(toolbarActions(tester), hasLength(2));
      expect(find.bySemanticsLabel('Select multiple'), findsOneWidget);
    });

    for (final scale in [1.0, 1.3]) {
      testWidgets('a long name ellipsizes and gives way, text x$scale',
          (tester) async {
        final handle = tester.ensureSemantics();
        await pumpInvoices(tester, name: longName, scale: scale);

        expect(title(tester), longName);
        final actions = toolbarActions(tester);
        expect(actions, hasLength(2));
        for (final rect in actions) {
          expect(rect.width, greaterThanOrEqualTo(48), reason: '$rect');
          expect(rect.height, greaterThanOrEqualTo(48), reason: '$rect');
          expect(rect.left, greaterThanOrEqualTo(0), reason: '$rect');
          expect(rect.right, lessThanOrEqualTo(360), reason: '$rect');
        }
        // The name gave way, not the actions; the avatar is whole.
        final nameRect = tester.getRect(
          find.byKey(const ValueKey('workspace-name')),
        );
        expect(nameRect.right, lessThanOrEqualTo(actions.first.left));
        expect(
          tester.getSize(find.byKey(const ValueKey('workspace-avatar'))),
          const Size(32, 32),
        );
        // Ellipsized on screen, whole for a screen reader.
        expect(find.bySemanticsLabel(longName), findsOneWidget);
        handle.dispose();
      });
    }
  });
}

http.Response _json(Object body) => http.Response(
  jsonEncode(body),
  200,
  headers: {'content-type': 'application/json'},
);
