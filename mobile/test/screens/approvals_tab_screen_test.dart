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
import 'package:feohledger_mobile/screens/approvals_tab_screen.dart';
import 'package:feohledger_mobile/screens/exceptions_screen.dart';
import 'package:feohledger_mobile/services/offline_store.dart';
import 'package:feohledger_mobile/stores/auth_store.dart';
import 'package:feohledger_mobile/stores/exception_store.dart';
import 'package:feohledger_mobile/stores/invoice_store.dart';

import '../support/role_permissions.dart';

http.Response _json(Object body) => http.Response(
  jsonEncode(body),
  200,
  headers: {'content-type': 'application/json'},
);

/// Signs in as [roles]; the queue reads answer with one exception (so the
/// Exceptions page has a row to select) and no invoices.
Future<void> _loginAs(List<String> roles) async {
  ApiClient().debugConfigure(
    client: MockClient((req) async {
      final path = req.url.path;
      if (path == '/api/auth/login') return _json({'access_token': 'tok'});
      if (path == '/api/auth/me') {
        return _json({
          'id': 'u1',
          'email': 'a@acme.com',
          'full_name': 'A',
          'organization_id': 'o1',
          'roles': roles,
          'permissions': systemRolePermissions(roles),
        });
      }
      if (path == '/api/exceptions') {
        return _json({
          'items': [
            {
              'id': 'exc1',
              'invoice_id': 'inv1',
              'invoice_number': 'INV-001',
              'vendor_name': 'Acme Supplies',
              'amount': '1500.00',
              'exception_type': 'duplicate',
              'type_label': 'Duplicate Invoice',
              'severity': 'error',
              'status': 'open',
              'description': 'Possible duplicate',
              'created_at': '2026-01-01T12:00:00',
              'decision_refusals': {
                'resolve': null,
                'escalate': null,
                'dismiss': null,
              },
            },
          ],
          'total': 1,
        });
      }
      return _json({'items': <Object>[], 'total': 0});
    }),
  );
  expect(
    (await AuthStore.instance.login('a@acme.com', 'pw', 'acme')).isSuccess,
    isTrue,
  );
}

void main() {
  setUpAll(() => OfflineStore.instance.debugUseMemory());

  setUp(() async {
    InvoiceStore.instance.reset();
    ExceptionStore.instance.reset();
    await OfflineStore.instance.clear();
    FlutterSecureStorage.setMockInitialValues({});
  });

  tearDown(AuthStore.instance.reset);

  Future<void> pumpTab(WidgetTester tester) async {
    await tester.pumpWidget(
      MaterialApp(
        localizationsDelegates: appLocalizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: const ApprovalsTabScreen(),
      ),
    );
    for (var i = 0; i < 10; i++) {
      await tester.pump(const Duration(milliseconds: 50));
    }
  }

  Finder segments() => find.byKey(const ValueKey('approvals-segments'));

  Finder segment(String label) => find.ancestor(
    of: find.descendant(of: segments(), matching: find.text(label)),
    matching: find.byType(TextButton),
  );

  testWidgets('there is one segment control, shared by both pages', (
    tester,
  ) async {
    await _loginAs(['ap_manager']);
    await pumpTab(tester);

    // Both pages are mounted (the hidden one offstage); the control is drawn
    // inside neither.
    final approvals = find.byType(ApprovalsScreen, skipOffstage: false);
    final exceptions = find.byType(ExceptionsScreen, skipOffstage: false);
    expect(approvals, findsOneWidget);
    expect(exceptions, findsOneWidget);
    expect(
      find.byKey(const ValueKey('approvals-segments'), skipOffstage: false),
      findsOneWidget,
    );
    for (final page in [approvals, exceptions]) {
      expect(
        find.descendant(
          of: page,
          matching: find.byKey(
            const ValueKey('approvals-segments'),
            skipOffstage: false,
          ),
        ),
        findsNothing,
      );
    }
  });

  // Activating a segment from the keyboard (or with TalkBack / VoiceOver,
  // which act on the focused node) must leave focus on that segment. When the
  // control lived inside each page, the activated button was on the page
  // being hidden, and the IndexedStack dropped its focus and semantics.
  testWidgets('after activating Exceptions, focus is on the Exceptions '
      'segment', (tester) async {
    final handle = tester.ensureSemantics();
    await _loginAs(['ap_manager']);
    await pumpTab(tester);

    final exceptions = segment('Exceptions');
    Focus.of(
      tester.element(
        find.descendant(of: segments(), matching: find.text('Exceptions')),
      ),
    ).requestFocus();
    await tester.pump();
    await tester.sendKeyEvent(LogicalKeyboardKey.enter);
    for (var i = 0; i < 5; i++) {
      await tester.pump(const Duration(milliseconds: 50));
    }

    expect(find.byType(ExceptionsScreen).hitTestable(), findsOneWidget);
    expect(find.byType(ApprovalsScreen).hitTestable(), findsNothing);
    // Input focus: still the same segment.
    final focused = FocusManager.instance.primaryFocus!.context!;
    expect(
      find.descendant(
        of: exceptions,
        matching: find.byElementPredicate((e) => e == focused),
        matchRoot: true,
      ),
      findsOneWidget,
      reason: 'primary focus left the Exceptions segment',
    );
    // Accessibility focus: the node is still in the tree, focused and
    // selected.
    expect(
      tester.getSemantics(exceptions),
      isSemantics(isFocused: true, isSelected: true),
    );
    handle.dispose();
  });

  testWidgets('an open exception selection hides the control, so it cannot '
      'be stranded on a hidden page', (tester) async {
    await _loginAs(['ap_manager']);
    await pumpTab(tester);

    await tester.tap(segment('Exceptions'));
    for (var i = 0; i < 5; i++) {
      await tester.pump(const Duration(milliseconds: 50));
    }
    await tester.tap(find.byIcon(Icons.checklist));
    await tester.pump();

    expect(ExceptionStore.instance.selectionMode, isTrue);
    expect(segments(), findsNothing);
    expect(find.widgetWithText(AppBar, '0 selected'), findsOneWidget);

    // Cancelling the selection brings the control back.
    await tester.tap(find.byTooltip('Cancel selection'));
    await tester.pump();
    expect(segments(), findsOneWidget);
  });

  testWidgets('a CFO gets the approvals list alone, with no control', (
    tester,
  ) async {
    await _loginAs(['cfo']);
    await pumpTab(tester);

    expect(find.byType(ApprovalsScreen).hitTestable(), findsOneWidget);
    expect(find.byType(ExceptionsScreen), findsNothing);
    expect(segments(), findsNothing);
  });
}
