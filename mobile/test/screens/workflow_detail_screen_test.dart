import 'dart:convert';
import 'dart:io';

import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

import 'package:feohledger_mobile/api/api_client.dart';
import 'package:feohledger_mobile/l10n/app_localizations_delegates.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/models/workflow.dart';
import 'package:feohledger_mobile/screens/workflow_detail_screen.dart';

// A stored condition, webhook, email or delay step does nothing on an invoice
// (decisions §990). The web marks one on its canvas; so does the phone (§1000).

const _mark = 'Not run on invoices';

Map<String, dynamic> _step(
  int number,
  String type,
  String name, {
  bool enabled = true,
  Map<String, dynamic> config = const {},
}) => {
  'number': number,
  'type': type,
  'name': name,
  'enabled': enabled,
  'config': config,
};

Future<void> _pump(
  WidgetTester tester,
  List<Map<String, dynamic>> steps, {
  Locale locale = const Locale('en'),
}) async {
  // Tall enough that every row is built.
  tester.view.physicalSize = const Size(1200, 4000);
  addTearDown(tester.view.resetPhysicalSize);
  ApiClient().debugConfigure(
    client: MockClient(
      (req) async => http.Response(
        jsonEncode({
          'id': 'w1',
          'name': 'Stored workflow',
          'is_active': true,
          'is_default': false,
          'steps_config': {'steps': steps},
          'created_at': '2026-01-01T12:00:00',
        }),
        200,
        headers: {'content-type': 'application/json'},
      ),
    ),
  );
  await tester.pumpWidget(
    MaterialApp(
      locale: locale,
      localizationsDelegates: appLocalizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: const WorkflowDetailScreen(workflowId: 'w1'),
    ),
  );
  await tester.pumpAndSettle();
}

/// The `'workflows.builder.notRun.badge'` text of a web locale module.
String _webBadge(String file) {
  final source =
      File('../frontend/src/lib/i18n/locales/$file').readAsStringSync();
  return RegExp(r'''workflows\.builder\.notRun\.badge':\s*["'](.+)["'],''')
      .firstMatch(source)!
      .group(1)!;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() => ApiClient().debugConfigure());

  testWidgets('marks each kind of step nothing runs, and says no more of it', (
    tester,
  ) async {
    await _pump(tester, [
      _step(1, 'condition', 'Small ones', config: {'field': 'amount'}),
      _step(2, 'webhook', 'Tell the ERP'),
      _step(3, 'email', 'Tell the CFO'),
      _step(4, 'delay', 'Wait a day', config: {'delay_hours': 24}),
    ]);

    expect(find.text(_mark), findsNWidgets(4));
    // What the step would have done is not described: it reads as if it did.
    expect(find.text('Condition'), findsOneWidget);
    expect(find.text('Delay'), findsOneWidget);
    expect(find.textContaining('amount'), findsNothing);
    expect(find.textContaining('24'), findsNothing);
  });

  testWidgets('leaves the steps an invoice goes through unmarked', (
    tester,
  ) async {
    await _pump(tester, [
      _step(1, 'extraction', 'Read'),
      _step(
        2,
        'approval',
        'Sign',
        config: {
          'approver_strategy': 'specific',
          'approver_ids': ['a', 'b'],
        },
      ),
      _step(3, 'erp_export', 'Send'),
      _step(4, 'done', 'Finish'),
    ]);

    expect(find.text('Sign'), findsOneWidget);
    expect(find.text(_mark), findsNothing);
    expect(find.text('Approval · specific · 2 approvers'), findsOneWidget);
  });

  testWidgets('announces the mark with its row, on or off', (tester) async {
    final semantics = tester.ensureSemantics();
    await _pump(tester, [
      _step(1, 'webhook', 'Hook'),
      _step(2, 'delay', 'Wait', enabled: false),
    ]);

    expect(
      find.bySemanticsLabel('Step 1, Webhook, Hook, Enabled, $_mark'),
      findsOneWidget,
    );
    expect(
      find.bySemanticsLabel('Step 2, Delay, Wait, Disabled, $_mark'),
      findsOneWidget,
    );
    await expectLater(tester, meetsGuideline(textContrastGuideline));
    semantics.dispose();
  });

  for (final (locale, file) in [
    (const Locale('en'), 'en.ts'),
    (const Locale('de'), 'de.ts'),
    (const Locale('es'), 'es.ts'),
    (const Locale('fr'), 'fr.ts'),
    (const Locale('ja'), 'ja.ts'),
    (const Locale('pt', 'BR'), 'pt-BR.ts'),
  ]) {
    testWidgets('says it in the web\'s words in $locale', (tester) async {
      await _pump(tester, [_step(1, 'email', 'Mail')], locale: locale);
      expect(find.text(_webBadge(file)), findsOneWidget);
    });
  }

  test('the kinds are the backend\'s', () {
    final source = File('../backend/app/services/workflow_step_types.py')
        .readAsStringSync();
    final row = RegExp(r'^UNRUN_STEP_TYPES[^=]*=\s*\(([^)]*)\)', multiLine: true)
        .firstMatch(source);
    expect(row, isNotNull, reason: 'UNRUN_STEP_TYPES in workflow_step_types.py');
    expect(
      {
        for (final m in RegExp(r'"(\w+)"').allMatches(row!.group(1)!))
          m.group(1)!,
      },
      unrunStepTypes,
    );
  });
}
