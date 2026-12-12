import 'dart:convert';

import 'package:material_ui/material_ui.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

import 'package:feohledger_mobile/api/api_client.dart';
import 'package:feohledger_mobile/l10n/app_localizations_delegates.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/screens/admin_users_screen.dart';
import 'package:feohledger_mobile/stores/admin_user_store.dart';
import 'package:feohledger_mobile/widgets/load_error_state.dart';

/// Localized host (defaults to `en`) so `AppLocalizations.of(context)` resolves.
Widget _host(Widget home) => MaterialApp(
  localizationsDelegates: appLocalizationsDelegates,
  supportedLocales: AppLocalizations.supportedLocales,
  home: home,
);

http.Response _json(Object body, [int status = 200]) => http.Response(
  jsonEncode(body),
  status,
  headers: {'content-type': 'application/json'},
);

http.Response _users(List<Map<String, dynamic>> items) =>
    _json({'items': items, 'total': items.length, 'page': 1});

http.Response _roles() => _json([
  {'id': 'r1', 'name': 'admin', 'is_system': true},
  {'id': 'r2', 'name': 'ap_manager', 'is_system': true},
  {'id': 'r3', 'name': 'ap_clerk', 'is_system': true},
  {'id': 'r4', 'name': 'cfo', 'is_system': true},
]);

Map<String, dynamic> _userJson(
  String id, {
  String name = 'User',
  bool active = true,
  List<String> roles = const ['ap_clerk'],
}) => {
  'id': id,
  'email': 'u$id@example.com',
  'full_name': '$name $id',
  'is_active': active,
  'roles': roles.map((r) => {'id': 'role-$r', 'name': r}).toList(),
  'created_at': '2026-01-01T12:00:00',
};

MockClient _client(List<Map<String, dynamic>> users) => MockClient((req) async {
  if (req.url.path.endsWith('/admin/roles')) return _roles();
  return _users(users);
});

Future<void> _pumpUntil(WidgetTester tester, Finder finder) async {
  for (var i = 0; i < 20 && finder.evaluate().isEmpty; i++) {
    await tester.pump(const Duration(milliseconds: 50));
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() {
    AdminUserStore.instance.reset();
    FlutterSecureStorage.setMockInitialValues({});
    ApiClient().debugConfigure();
  });

  testWidgets('lists each org user once loaded', (tester) async {
    ApiClient().debugConfigure(
      client: _client([_userJson('1'), _userJson('2', active: false)]),
    );

    await tester.pumpWidget(_host(const AdminUsersScreen()));
    await _pumpUntil(tester, find.text('User 1'));

    expect(find.text('User 1'), findsOneWidget);
    expect(find.text('User 2'), findsOneWidget);
    // Deactivated users carry the Inactive badge.
    expect(find.text('Inactive'), findsOneWidget);
    expect(find.byType(CircularProgressIndicator), findsNothing);
  });

  testWidgets('tapping a user opens the action sheet', (tester) async {
    ApiClient().debugConfigure(client: _client([_userJson('1')]));

    await tester.pumpWidget(_host(const AdminUsersScreen()));
    await _pumpUntil(tester, find.text('User 1'));

    await tester.tap(find.text('User 1'));
    await tester.pumpAndSettle();

    expect(find.text('Edit roles'), findsOneWidget);
    expect(find.text('Deactivate user'), findsOneWidget);
  });

  testWidgets('a meaningful error surfaces a Retry affordance', (tester) async {
    ApiClient().debugConfigure(
      client: MockClient((req) async => http.Response('boom', 500)),
    );

    await tester.pumpWidget(_host(const AdminUsersScreen()));
    await _pumpUntil(tester, find.text('Could not load users'));

    // The shared first-load state, carrying the localized sentence and never
    // the description the store holds (a bare 500 has no server sentence).
    expect(find.byType(LoadErrorState), findsOneWidget);
    expect(AdminUserStore.instance.error, contains('HTTP 500'));
    expect(find.textContaining('boom'), findsNothing);
    expect(find.textContaining('ApiException'), findsNothing);
    expect(find.textContaining('Request failed'), findsNothing);

    expect(find.widgetWithText(FilledButton, 'Retry'), findsOneWidget);
  });

  testWidgets('editing roles PATCHes the chosen role set', (tester) async {
    Map<String, dynamic>? patchBody;
    ApiClient().debugConfigure(
      client: MockClient((req) async {
        if (req.method == 'PATCH') {
          patchBody = jsonDecode(req.body) as Map<String, dynamic>;
          return _json(_userJson('1', roles: ['ap_manager']));
        }
        if (req.url.path.endsWith('/admin/roles')) return _roles();
        return _users([_userJson('1')]);
      }),
    );

    await tester.pumpWidget(_host(const AdminUsersScreen()));
    await _pumpUntil(tester, find.text('User 1'));

    await tester.tap(find.text('User 1'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Edit roles'));
    await tester.pumpAndSettle();

    // Toggle ap_manager on (ap_clerk is already checked from the seed).
    await tester.ensureVisible(find.text('ap_manager'));
    await tester.tap(find.text('ap_manager'));
    await tester.pump();
    await tester.ensureVisible(find.widgetWithText(FilledButton, 'Apply'));
    await tester.tap(find.widgetWithText(FilledButton, 'Apply'));
    await tester.pumpAndSettle();

    expect(patchBody, isNotNull);
    expect((patchBody!['role_names'] as List).toSet(), {
      'ap_clerk',
      'ap_manager',
    });
  });

  testWidgets('Apply stays disabled while no role is ticked, and says why', (
    tester,
  ) async {
    var patches = 0;
    ApiClient().debugConfigure(
      client: MockClient((req) async {
        if (req.method == 'PATCH') patches++;
        if (req.url.path.endsWith('/admin/roles')) return _roles();
        return _users([_userJson('1')]);
      }),
    );

    await tester.pumpWidget(_host(const AdminUsersScreen()));
    await _pumpUntil(tester, find.text('User 1'));
    await tester.tap(find.text('User 1'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Edit roles'));
    await tester.pumpAndSettle();

    FilledButton apply() =>
        tester.widget<FilledButton>(find.widgetWithText(FilledButton, 'Apply'));
    final hint = find.byKey(const ValueKey('edit-roles-required'));
    expect(apply().onPressed, isNotNull);
    expect(hint, findsNothing);

    // Unticking the only role (ap_clerk, from the seed) disables Apply.
    final clerk = find.widgetWithText(CheckboxListTile, 'ap_clerk');
    await tester.ensureVisible(clerk);
    await tester.tap(clerk);
    await tester.pump();
    expect(apply().onPressed, isNull);
    expect(
      find.descendant(
        of: hint,
        matching: find.text('Choose at least one role.'),
        matchRoot: true,
      ),
      findsOneWidget,
    );
    await tester.ensureVisible(find.widgetWithText(FilledButton, 'Apply'));
    await tester.tap(find.widgetWithText(FilledButton, 'Apply'));
    await tester.pumpAndSettle();
    expect(patches, 0);

    // Ticking one again enables it and clears the reason.
    await tester.ensureVisible(clerk);
    await tester.tap(clerk);
    await tester.pump();
    expect(apply().onPressed, isNotNull);
    expect(hint, findsNothing);
  });

  testWidgets(
    'a user the old API left with no role: the sheet edits roles only, so '
    'Apply waits for a role, and the account stays editable elsewhere',
    (tester) async {
      // The sheet's ONLY field is the role set, so "unchanged and empty" has
      // nothing to save (and the server refuses an empty set,
      // `user_roles_required`); Apply waits for a tick. The account's other
      // actions live on the action sheet and do not depend on its roles.
      Map<String, dynamic>? patchBody;
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          if (req.method == 'PATCH') {
            patchBody = jsonDecode(req.body) as Map<String, dynamic>;
            return _json(_userJson('1', roles: ['cfo']));
          }
          if (req.url.path.endsWith('/admin/roles')) return _roles();
          return _users([_userJson('1', roles: const [])]);
        }),
      );

      await tester.pumpWidget(_host(const AdminUsersScreen()));
      await _pumpUntil(tester, find.text('User 1'));
      await tester.tap(find.text('User 1'));
      await tester.pumpAndSettle();
      expect(find.text('Deactivate user'), findsOneWidget);
      await tester.tap(find.text('Edit roles'));
      await tester.pumpAndSettle();

      FilledButton apply() => tester.widget<FilledButton>(
        find.widgetWithText(FilledButton, 'Apply'),
      );
      for (final tile in tester.widgetList<CheckboxListTile>(
        find.byType(CheckboxListTile),
      )) {
        expect(tile.value, isFalse);
      }
      expect(apply().onPressed, isNull);
      expect(find.byKey(const ValueKey('edit-roles-required')), findsOneWidget);

      final cfo = find.widgetWithText(CheckboxListTile, 'cfo');
      await tester.ensureVisible(cfo);
      await tester.tap(cfo);
      await tester.pump();
      expect(apply().onPressed, isNotNull);
      await tester.ensureVisible(find.widgetWithText(FilledButton, 'Apply'));
      await tester.tap(find.widgetWithText(FilledButton, 'Apply'));
      await tester.pumpAndSettle();
      expect(patchBody?['role_names'], ['cfo']);
    },
  );

  testWidgets('create-user flow POSTs the form and refreshes the list', (
    tester,
  ) async {
    Map<String, dynamic>? postBody;
    var created = false;
    ApiClient().debugConfigure(
      client: MockClient((req) async {
        if (req.method == 'POST' && req.url.path.endsWith('/admin/users')) {
          postBody = jsonDecode(req.body) as Map<String, dynamic>;
          created = true;
          return _json({
            ..._userJson('9', name: 'Ada', roles: ['ap_clerk']),
            'set_password_link_expires_at': '2026-11-20T12:00:00Z',
          }, 201);
        }
        if (req.url.path.endsWith('/admin/roles')) return _roles();
        // Before create: only User 1. After: User 1 + the new Ada.
        return _users(
          created
              ? [_userJson('1'), _userJson('9', name: 'Ada')]
              : [_userJson('1')],
        );
      }),
    );

    await tester.pumpWidget(_host(const AdminUsersScreen()));
    await _pumpUntil(tester, find.text('User 1'));

    // Open the create sheet.
    await tester.tap(find.widgetWithText(FloatingActionButton, 'Create user'));
    await tester.pumpAndSettle();
    expect(find.text('New user'), findsOneWidget);

    // Fill the form and pick a role.
    await tester.enterText(
      find.widgetWithText(TextFormField, 'Full name'),
      'Ada Lovelace',
    );
    await tester.enterText(
      find.widgetWithText(TextFormField, 'Email'),
      'ada@example.com',
    );
    // The role checkbox in the sheet (the same label also appears on a user
    // tile behind the modal, so scope to the CheckboxListTile).
    final clerkCheckbox = find.widgetWithText(CheckboxListTile, 'ap_clerk');
    await tester.ensureVisible(clerkCheckbox);
    await tester.tap(clerkCheckbox);
    await tester.pump();

    await tester.ensureVisible(find.widgetWithText(FilledButton, 'Create'));
    await tester.tap(find.widgetWithText(FilledButton, 'Create'));
    await tester.pumpAndSettle();

    // The body carried the validated form.
    expect(postBody, isNotNull);
    expect(postBody!['email'], 'ada@example.com');
    expect(postBody!['full_name'], 'Ada Lovelace');
    expect((postBody!['role_names'] as List), ['ap_clerk']);

    // No credential is shown: the user was emailed a set-password link, and
    // the confirmation says so — never a password dialog to hand over.
    expect(
      find.text(
        'Invited Ada 9. We emailed u9@example.com a link to set their password.',
      ),
      findsOneWidget,
    );
    expect(find.byType(AlertDialog), findsNothing);

    // The list refreshed and now shows the new user.
    expect(find.text('Ada 9'), findsOneWidget);
  });

  testWidgets('create-user validation rejects a bad email', (tester) async {
    var postCalls = 0;
    ApiClient().debugConfigure(
      client: MockClient((req) async {
        if (req.method == 'POST') postCalls++;
        if (req.url.path.endsWith('/admin/roles')) return _roles();
        return _users([_userJson('1')]);
      }),
    );

    await tester.pumpWidget(_host(const AdminUsersScreen()));
    await _pumpUntil(tester, find.text('User 1'));

    await tester.tap(find.widgetWithText(FloatingActionButton, 'Create user'));
    await tester.pumpAndSettle();

    await tester.enterText(
      find.widgetWithText(TextFormField, 'Full name'),
      'Ada',
    );
    await tester.enterText(
      find.widgetWithText(TextFormField, 'Email'),
      'not-an-email',
    );
    // A role, so Create is enabled and the email check is what blocks.
    final clerkCheckbox = find.widgetWithText(CheckboxListTile, 'ap_clerk');
    await tester.ensureVisible(clerkCheckbox);
    await tester.tap(clerkCheckbox);
    await tester.pump();
    await tester.ensureVisible(find.widgetWithText(FilledButton, 'Create'));
    await tester.tap(find.widgetWithText(FilledButton, 'Create'));
    await tester.pumpAndSettle();

    // The form blocks submit — no POST went out, the error is shown, and the
    // sheet stays open.
    expect(postCalls, 0);
    expect(find.text('Enter a valid email address'), findsOneWidget);
    expect(find.text('New user'), findsOneWidget);
  });

  testWidgets('Create stays disabled until a role is chosen, and says why', (
    tester,
  ) async {
    // The server refuses an invite naming no role (`user_roles_required`,
    // decisions §677); the form no longer lets one go out.
    var postCalls = 0;
    ApiClient().debugConfigure(
      client: MockClient((req) async {
        if (req.method == 'POST') postCalls++;
        if (req.url.path.endsWith('/admin/roles')) return _roles();
        return _users([_userJson('1')]);
      }),
    );

    await tester.pumpWidget(_host(const AdminUsersScreen()));
    await _pumpUntil(tester, find.text('User 1'));
    await tester.tap(find.widgetWithText(FloatingActionButton, 'Create user'));
    await tester.pumpAndSettle();

    await tester.enterText(
      find.widgetWithText(TextFormField, 'Full name'),
      'Ada',
    );
    await tester.enterText(
      find.widgetWithText(TextFormField, 'Email'),
      'ada@example.com',
    );
    await tester.pump();

    FilledButton create() => tester.widget<FilledButton>(
      find.widgetWithText(FilledButton, 'Create'),
    );
    expect(create().onPressed, isNull);
    final hint = find.byKey(const ValueKey('create-user-roles-required'));
    expect(hint, findsOneWidget);
    // The key is on the hint's own Text, so the root must count as a match.
    expect(
      find.descendant(
        of: hint,
        matching: find.text('Choose at least one role.'),
        matchRoot: true,
      ),
      findsOneWidget,
    );

    final clerkCheckbox = find.widgetWithText(CheckboxListTile, 'ap_clerk');
    await tester.ensureVisible(clerkCheckbox);
    await tester.tap(clerkCheckbox);
    await tester.pump();
    expect(create().onPressed, isNotNull);
    expect(hint, findsNothing);

    // Unticking it disables Create again.
    await tester.tap(clerkCheckbox);
    await tester.pump();
    expect(create().onPressed, isNull);
    expect(postCalls, 0);
  });

  group('granting a role that needs a second factor', () {
    // Backend decisions §678: the first request goes out with no proof; on
    // `sensitive_step_up_required` the screen asks for an authenticator code
    // and the request is resent with `step_up: {code}`.
    http.Response refusal(int status, String code) => _json({
      'detail': {'code': code, 'message': 'server english', 'params': {}},
    }, status);

    Future<void> openCreateAndFill(WidgetTester tester) async {
      await tester.pumpWidget(_host(const AdminUsersScreen()));
      await _pumpUntil(tester, find.text('User 1'));
      await tester.tap(
        find.widgetWithText(FloatingActionButton, 'Create user'),
      );
      await tester.pumpAndSettle();
      await tester.enterText(
        find.widgetWithText(TextFormField, 'Full name'),
        'Ada Lovelace',
      );
      await tester.enterText(
        find.widgetWithText(TextFormField, 'Email'),
        'ada@example.com',
      );
      final cfo = find.widgetWithText(CheckboxListTile, 'cfo');
      await tester.ensureVisible(cfo);
      await tester.tap(cfo);
      await tester.pump();
      await tester.ensureVisible(find.widgetWithText(FilledButton, 'Create'));
      await tester.tap(find.widgetWithText(FilledButton, 'Create'));
      await tester.pumpAndSettle();
    }

    testWidgets('asks for a code, states a wrong one, and resends with it', (
      tester,
    ) async {
      final bodies = <Map<String, dynamic>>[];
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          if (req.method == 'POST' && req.url.path.endsWith('/admin/users')) {
            final body = jsonDecode(req.body) as Map<String, dynamic>;
            bodies.add(body);
            final stepUp = body['step_up'] as Map<String, dynamic>?;
            if (stepUp == null) {
              return refusal(403, 'sensitive_step_up_required');
            }
            if (stepUp['code'] != '654321') {
              return refusal(400, 'sensitive_step_up_failed');
            }
            return _json({
              ..._userJson('9', name: 'Ada', roles: ['cfo']),
              'set_password_link_expires_at': '2026-11-20T12:00:00Z',
            }, 201);
          }
          if (req.url.path.endsWith('/admin/roles')) return _roles();
          return _users([_userJson('1')]);
        }),
      );

      await openCreateAndFill(tester);

      // The prompt, explaining why, with no error yet.
      expect(find.text('Confirm it’s you'), findsOneWidget);
      final l = lookupAppLocalizations(const Locale('en'));
      expect(find.text(l.stepUpHintAdminRoleGrant), findsOneWidget);

      await tester.enterText(
        find.byKey(const ValueKey('step-up-code')),
        '000000',
      );
      await tester.pump();
      await tester.tap(find.widgetWithText(FilledButton, 'Confirm'));
      await tester.pumpAndSettle();

      // Refused: asked again, saying why in the reader's language.
      expect(find.text('Confirm it’s you'), findsOneWidget);
      expect(find.text(l.codedRefusalSensitiveStepUpFailed), findsOneWidget);
      expect(find.text('server english'), findsNothing);

      await tester.enterText(
        find.byKey(const ValueKey('step-up-code')),
        '654321',
      );
      await tester.pump();
      await tester.tap(find.widgetWithText(FilledButton, 'Confirm'));
      await tester.pumpAndSettle();

      expect(bodies.map((b) => b['step_up']).toList(), [
        null,
        {'code': '000000'},
        {'code': '654321'},
      ]);
      expect(find.byType(AlertDialog), findsNothing);
      expect(
        find.text(
          'Invited Ada 9. We emailed u9@example.com a link to set their '
          'password.',
        ),
        findsOneWidget,
      );
    });

    testWidgets('cancelling the prompt says nothing was saved', (tester) async {
      var posts = 0;
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          if (req.method == 'POST') {
            posts++;
            return refusal(403, 'sensitive_step_up_required');
          }
          if (req.url.path.endsWith('/admin/roles')) return _roles();
          return _users([_userJson('1')]);
        }),
      );

      await openCreateAndFill(tester);
      await tester.tap(find.widgetWithText(TextButton, 'Cancel'));
      await tester.pumpAndSettle();

      expect(posts, 1);
      expect(
        find.text('Not saved: the second-factor confirmation was cancelled.'),
        findsOneWidget,
      );
    });

    testWidgets('an account with no second factor is told so, localized, '
        'never prompted', (tester) async {
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          if (req.method == 'POST') {
            return refusal(403, 'sensitive_step_up_no_factor');
          }
          if (req.url.path.endsWith('/admin/roles')) return _roles();
          return _users([_userJson('1')]);
        }),
      );

      await openCreateAndFill(tester);

      final l = lookupAppLocalizations(const Locale('en'));
      expect(find.text('Confirm it’s you'), findsNothing);
      expect(
        find.text(
          l.adminUsersCreateFailed(l.codedRefusalSensitiveStepUpNoFactor),
        ),
        findsOneWidget,
      );
      expect(find.textContaining('server english'), findsNothing);
    });
  });

  testWidgets('delete-user confirms then DELETEs and refreshes', (
    tester,
  ) async {
    var deleteCalls = 0;
    var deleted = false;
    ApiClient().debugConfigure(
      client: MockClient((req) async {
        if (req.method == 'DELETE') {
          deleteCalls++;
          deleted = true;
          expect(req.url.path, endsWith('/admin/users/2'));
          return http.Response('', 204);
        }
        if (req.url.path.endsWith('/admin/roles')) return _roles();
        return _users(
          deleted ? [_userJson('1')] : [_userJson('1'), _userJson('2')],
        );
      }),
    );

    await tester.pumpWidget(_host(const AdminUsersScreen()));
    await _pumpUntil(tester, find.text('User 2'));

    await tester.tap(find.text('User 2'));
    await tester.pumpAndSettle();
    expect(find.text('Delete user'), findsWidgets);

    // Tap the action-sheet delete tile.
    await tester.tap(find.widgetWithText(ListTile, 'Delete user'));
    await tester.pumpAndSettle();

    // Confirm dialog, then confirm.
    expect(find.text('Delete User 2?'), findsOneWidget);
    await tester.tap(find.widgetWithText(FilledButton, 'Delete user'));
    await tester.pumpAndSettle();

    expect(deleteCalls, 1);
    // The list refreshed; User 2 is gone.
    expect(find.text('User 2'), findsNothing);
    expect(find.text('User 1'), findsOneWidget);
  });
}
