import 'dart:async';
import 'dart:convert';

import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

import 'package:feohledger_mobile/api/api_client.dart';
import 'package:feohledger_mobile/config.dart';
import 'package:feohledger_mobile/l10n/app_localizations_delegates.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/services/session.dart';
import 'package:feohledger_mobile/stores/org_currency_store.dart';
import 'package:feohledger_mobile/widgets/workspace_app_bar.dart';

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
}
