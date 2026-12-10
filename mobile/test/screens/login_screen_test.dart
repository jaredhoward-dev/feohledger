import 'dart:async';
import 'dart:convert';

import 'package:material_ui/material_ui.dart';
import 'package:flutter/semantics.dart' show SemanticsAction;
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

import 'package:feohledger_mobile/api/api_client.dart';
import 'package:feohledger_mobile/config.dart';
import 'package:feohledger_mobile/l10n/app_localizations_delegates.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/screens/login_screen.dart';
import 'package:feohledger_mobile/services/sign_in_prefill.dart';
import 'package:feohledger_mobile/stores/auth_store.dart';
import 'package:feohledger_mobile/widgets/workspace_lookup_link.dart';
import 'package:feohledger_mobile/widgets/brand_mark.dart';

import '../support/layout_guard.dart';
import '../support/named_tap_targets.dart';

/// Wraps the screen in a localized MaterialApp (defaults to `en`) so
/// `AppLocalizations.of(context)` resolves and the English assertions hold.
Widget _host(Widget home) => MaterialApp(
  localizationsDelegates: appLocalizationsDelegates,
  supportedLocales: AppLocalizations.supportedLocales,
  home: home,
);

/// A coded refusal as `POST /api/auth/login` sends it.
http.Response _refusal(int status, String code, Map<String, Object?> params) =>
    http.Response(
      jsonEncode({
        'detail': {'code': code, 'message': 'English fallback', 'params': params},
      }),
      status,
      headers: {'content-type': 'application/json; charset=utf-8'},
    );

String _fieldText(WidgetTester tester, String label) => tester
    .widget<TextField>(
      find.descendant(
        of: find.widgetWithText(TextFormField, label),
        matching: find.byType(TextField),
      ),
    )
    .controller!
    .text;

/// Fills the form as `pat@example.test` on workspace `wrong` and submits.
Future<void> _submit(
  WidgetTester tester, {
  String workspace = 'Workspace',
  String email = 'Email',
  String password = 'Password',
  String signIn = 'Sign In',
}) async {
  await tester.enterText(find.widgetWithText(TextFormField, workspace), 'wrong');
  await tester.enterText(
    find.widgetWithText(TextFormField, email),
    'pat@example.test',
  );
  await tester.enterText(find.widgetWithText(TextFormField, password), 'pw');
  await tester.ensureVisible(find.widgetWithText(FilledButton, signIn));
  await tester.tap(find.widgetWithText(FilledButton, signIn));
  await tester.pumpAndSettle();
}

void main() {
  setUpAll(loadRoboto);

  setUp(() {
    FlutterSecureStorage.setMockInitialValues({});
    ApiClient().debugConfigure();
    AuthStore.instance.reset();
    SignInPrefill.take();
  });

  tearDown(() {
    AuthStore.instance.reset();
    SignInPrefill.take();
  });

  testWidgets(
    'renders the workspace/email/password fields and Sign In button',
    (tester) async {
      await tester.pumpWidget(_host(const LoginScreen()));

      expect(find.widgetWithText(TextFormField, 'Workspace'), findsOneWidget);
      expect(find.widgetWithText(TextFormField, 'Email'), findsOneWidget);
      expect(find.widgetWithText(TextFormField, 'Password'), findsOneWidget);
      expect(find.widgetWithText(FilledButton, 'Sign In'), findsOneWidget);
      expect(find.byType(BrandMark), findsOneWidget);
    },
  );

  testWidgets('the workspace field starts empty and says where its name comes '
      'from', (tester) async {
    await tester.pumpWidget(_host(const LoginScreen()));

    final field = tester.widget<TextField>(
      find.descendant(
        of: find.widgetWithText(TextFormField, 'Workspace'),
        matching: find.byType(TextField),
      ),
    );
    // No demo slug: `acme` is the local seed's workspace, nobody's real one.
    expect(field.controller!.text, isEmpty);
    expect(find.text('acme'), findsNothing);
    expect(field.decoration!.hintText, 'yourcompany');
    // The domain is the configured public web host (FEOH_PUBLIC_WEB_URL,
    // `https://feohledger.com` by default), not a literal in the screen.
    expect(AppConfig.publicWebDomain, 'feohledger.com');
    expect(
      field.decoration!.helperText,
      'The first part of your web address: yourcompany.feohledger.com',
    );
    expect(find.text(field.decoration!.helperText!), findsOneWidget);
  });

  testWidgets('the workspace helper is localized', (tester) async {
    await tester.pumpWidget(
      MaterialApp(
        locale: const Locale('de'),
        localizationsDelegates: appLocalizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: const LoginScreen(),
      ),
    );
    await tester.pump();

    expect(
      find.widgetWithText(TextFormField, 'Arbeitsbereich'),
      findsOneWidget,
    );
    expect(
      find.text(
        'Der erste Teil Ihrer Webadresse: '
        'ihrefirma.${AppConfig.publicWebDomain}',
      ),
      findsOneWidget,
    );
  });

  testWidgets('blocks submit and shows validation errors when email/password '
      'are empty', (tester) async {
    // Any network hit would fail the test — submit must not reach the API.
    ApiClient().debugConfigure(
      client: MockClient((req) async {
        fail('login should not be attempted with an invalid form');
      }),
    );

    await tester.pumpWidget(_host(const LoginScreen()));

    await tester.tap(find.widgetWithText(FilledButton, 'Sign In'));
    await tester.pump();

    expect(find.text('Required'), findsNWidgets(3));
  });

  testWidgets('surfaces the auth error after a failed sign-in', (tester) async {
    ApiClient().debugConfigure(
      client: MockClient((req) async => http.Response('nope', 401)),
    );

    await tester.pumpWidget(_host(const LoginScreen()));

    await tester.enterText(
      find.widgetWithText(TextFormField, 'Workspace'),
      'acme',
    );
    await tester.enterText(
      find.widgetWithText(TextFormField, 'Email'),
      'demo@acme.com',
    );
    await tester.enterText(
      find.widgetWithText(TextFormField, 'Password'),
      'wrong',
    );
    await tester.tap(find.widgetWithText(FilledButton, 'Sign In'));
    await tester.pumpAndSettle();

    expect(find.text('Invalid credentials'), findsOneWidget);
  });

  testWidgets('busy: Sign In keeps an accessible name while it spins', (
    tester,
  ) async {
    final handle = tester.ensureSemantics();
    final held = Completer<http.Response>();
    ApiClient().debugConfigure(client: MockClient((req) => held.future));

    await tester.pumpWidget(_host(const LoginScreen()));
    await tester.enterText(
      find.widgetWithText(TextFormField, 'Workspace'),
      'acme',
    );
    await tester.enterText(
      find.widgetWithText(TextFormField, 'Email'),
      'demo@acme.com',
    );
    await tester.enterText(
      find.widgetWithText(TextFormField, 'Password'),
      'demo',
    );
    await tester.tap(find.widgetWithText(FilledButton, 'Sign In'));
    await tester.pump();

    // Only a spinner is on the button now; its label is the button's name.
    expect(
      tester.getSemantics(find.byType(FilledButton)),
      isSemantics(label: 'Loading…', isButton: true),
    );

    held.complete(http.Response('nope', 401));
    await tester.pumpAndSettle();
    expect(find.text('Invalid credentials'), findsOneWidget);
    handle.dispose();
  });

  group('opened from the workspace switcher', () {
    testWidgets('starts with that workspace and the e-mail address filled in, '
        'the password empty', (tester) async {
      SignInPrefill.offer(
        const SignInPrefill(workspace: 'globex', email: 'pat@example.test'),
      );
      await tester.pumpWidget(_host(const LoginScreen()));

      expect(_fieldText(tester, 'Workspace'), 'globex');
      expect(_fieldText(tester, 'Email'), 'pat@example.test');
      expect(_fieldText(tester, 'Password'), isEmpty);
      // Taken once: the next visit to the screen starts empty.
      expect(SignInPrefill.take(), isNull);

      await tester.pumpWidget(_host(const SizedBox()));
      await tester.pumpWidget(_host(const LoginScreen()));
      expect(_fieldText(tester, 'Workspace'), isEmpty);
      expect(_fieldText(tester, 'Email'), isEmpty);
    });
  });

  group('"Email me my workspaces"', () {
    testWidgets('is offered before any sign-in attempt and opens the '
        "website's lookup page", (tester) async {
      final opened = <Uri>[];
      ApiClient().debugConfigure(
        client: MockClient((req) async => fail('no request expected')),
      );
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(
        _host(
          LoginScreen(
            opener: (uri) async {
              opened.add(uri);
              return true;
            },
          ),
        ),
      );

      final link = find.bySemanticsLabel(
        'Email me my workspaces, opens the website',
      );
      await tester.ensureVisible(link);
      await tester.tap(link);
      await tester.pump();

      expect(opened.single.toString(), WorkspaceLookupLink.url);
      handle.dispose();
    });
  });

  group('a sign-in refused for the workspace', () {
    // The shapes below are the server's own (`POST /api/auth/login` 403
    // `wrong_workspace`): `params` always carries `sign_in_url`, `slug` and
    // `workspaces`, and every listed workspace carries `name`, `slug` and
    // `sign_in_url`.
    testWidgets('lists the workspaces the server names as buttons, each with '
        'its sign-in address, and choosing one sets the workspace',
        (tester) async {
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async => _refusal(403, 'wrong_workspace', {
            'sign_in_url': null,
            'slug': null,
            'workspaces': [
              {
                'name': 'Acme Corp',
                'slug': 'acme',
                'sign_in_url':
                    'https://acme.example.test/login?email=pat%40example.test',
              },
              {
                // On its own domain: the address does not hold the slug.
                'name': 'Globex',
                'slug': 'globex',
                'sign_in_url':
                    'https://ap.globex-group.example/login?email=pat%40example.test',
              },
            ],
          }),
        ),
      );
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(const LoginScreen()));
      await _submit(tester);

      expect(
        find.text('This sign-in belongs to these workspaces:'),
        findsOneWidget,
      );
      expect(find.text('Invalid credentials'), findsNothing);
      expect(find.text('Acme Corp'), findsOneWidget);
      // The host only: the link's query (the e-mail address) is not shown.
      expect(find.text('acme.example.test'), findsOneWidget);
      expect(find.text('ap.globex-group.example'), findsOneWidget);
      expect(find.textContaining('pat%40'), findsNothing);
      // Every entry can be chosen, so there is nothing to type.
      expect(find.textContaining('Type the first part'), findsNothing);
      expect(_fieldText(tester, 'Workspace'), 'wrong');
      expect(find.byType(WorkspaceLookupLink), findsOneWidget);
      for (final label in [
        'Use Acme Corp, acme.example.test',
        'Use Globex, ap.globex-group.example',
      ]) {
        final node = tester.getSemantics(find.bySemanticsLabel(label));
        final data = node.getSemanticsData();
        expect(data.flagsCollection.isButton, isTrue);
        expect(data.hasAction(SemanticsAction.tap), isTrue);
        expect(node.rect.height, greaterThanOrEqualTo(48));
      }

      final choice = find.bySemanticsLabel(
        'Use Globex, ap.globex-group.example',
      );
      await tester.ensureVisible(choice);
      await tester.tap(choice);
      await tester.pump();

      // The slug the server sent, never a piece of the address.
      expect(_fieldText(tester, 'Workspace'), 'globex');
      expect(_fieldText(tester, 'Email'), 'pat@example.test');
      handle.dispose();
    });

    testWidgets('an entry with no slug is stated with its address, not '
        'offered, and a line says what to type', (tester) async {
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async => _refusal(403, 'wrong_workspace', {
            'sign_in_url': null,
            'slug': null,
            'workspaces': [
              {
                'name': 'Acme Corp',
                'slug': null,
                'sign_in_url': 'https://acme.example.test/login',
              },
              {
                'name': 'Globex',
                'slug': 'globex',
                'sign_in_url': 'https://globex.example.test/login',
              },
            ],
          }),
        ),
      );
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(const LoginScreen()));
      await _submit(tester);

      expect(
        find.text(
          'Type the first part of its sign-in address in the Workspace field '
          'above, then sign in again.',
        ),
        findsOneWidget,
      );
      final row = tester
          .getSemantics(find.bySemanticsLabel('Acme Corp, acme.example.test'))
          .getSemanticsData();
      expect(row.hasAction(SemanticsAction.tap), isFalse);
      expect(row.flagsCollection.isButton, isFalse);
      expect(
        find.bySemanticsLabel('Use Globex, globex.example.test'),
        findsOneWidget,
      );
      expect(_fieldText(tester, 'Workspace'), 'wrong');
      handle.dispose();
    });

    testWidgets('the single-workspace form with a slug is a button that sets '
        'the workspace', (tester) async {
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async => _refusal(403, 'wrong_workspace', {
            'sign_in_url':
                'https://acme.example.test/login?email=pat%40example.test',
            'slug': 'acme',
            'workspaces': <Object>[],
          }),
        ),
      );
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(const LoginScreen()));
      await _submit(tester);

      expect(
        find.text('This sign-in belongs to this workspace:'),
        findsOneWidget,
      );
      expect(find.text('acme.example.test'), findsOneWidget);
      expect(find.textContaining('pat%40'), findsNothing);
      expect(find.textContaining('Type the first part'), findsNothing);
      final choice = find.bySemanticsLabel('Use acme.example.test');
      final node = tester.getSemantics(choice);
      expect(node.getSemanticsData().flagsCollection.isButton, isTrue);
      expect(node.rect.height, greaterThanOrEqualTo(48));

      await tester.ensureVisible(choice);
      await tester.tap(choice);
      await tester.pump();

      expect(_fieldText(tester, 'Workspace'), 'acme');
      expect(_fieldText(tester, 'Email'), 'pat@example.test');
      handle.dispose();
    });

    testWidgets('the single-workspace form with a null slug (a custom domain, '
        'or an address without the slug) is stated, not offered, with what to '
        'type', (tester) async {
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async => _refusal(403, 'wrong_workspace', {
            'sign_in_url':
                'https://ap.acme-corp.example/login?email=pat%40example.test',
            'slug': null,
            'workspaces': <Object>[],
          }),
        ),
      );
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(const LoginScreen()));
      await _submit(tester);

      expect(
        find.text('This sign-in belongs to this workspace:'),
        findsOneWidget,
      );
      expect(find.text('ap.acme-corp.example'), findsOneWidget);
      expect(find.textContaining('pat%40'), findsNothing);
      expect(
        find.text(
          'Type the first part of its sign-in address in the Workspace field '
          'above, then sign in again.',
        ),
        findsOneWidget,
      );
      final row = tester
          .getSemantics(find.bySemanticsLabel('ap.acme-corp.example'))
          .getSemanticsData();
      expect(row.hasAction(SemanticsAction.tap), isFalse);
      expect(row.flagsCollection.isButton, isFalse);
      expect(find.byIcon(Icons.chevron_right), findsNothing);
      // Nothing is worked out of the address on the person's behalf.
      expect(_fieldText(tester, 'Workspace'), 'wrong');
      handle.dispose();
    });

    testWidgets('a link that is not https is never shown', (tester) async {
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async => _refusal(403, 'wrong_workspace', {
            'sign_in_url': 'javascript:alert(1)',
            'slug': null,
            'workspaces': <Object>[],
          }),
        ),
      );
      await tester.pumpWidget(_host(const LoginScreen()));
      await _submit(tester);

      expect(find.text('Invalid credentials'), findsOneWidget);
      expect(find.textContaining('javascript'), findsNothing);
      expect(
        find.byKey(const ValueKey('login-refused-workspaces')),
        findsNothing,
      );
    });

    for (final (name, response) in [
      (
        'wrong_workspace naming nothing',
        _refusal(403, 'wrong_workspace', {
          'sign_in_url': null,
          'slug': null,
          'workspaces': <Object>[],
        }),
      ),
      ('workspace_required', _refusal(400, 'workspace_required', {})),
    ]) {
      testWidgets('$name keeps the usual message, with the lookup link',
          (tester) async {
        ApiClient().debugConfigure(client: MockClient((req) async => response));
        await tester.pumpWidget(_host(const LoginScreen()));
        await _submit(tester);

        expect(find.text('Invalid credentials'), findsOneWidget);
        expect(
          find.byKey(const ValueKey('login-refused-workspaces')),
          findsNothing,
        );
        expect(find.byType(WorkspaceLookupLink), findsOneWidget);
        expect(find.text('English fallback'), findsNothing);
      });
    }

    testWidgets('an ended membership is stated plainly, never as a code',
        (tester) async {
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async => _refusal(409, 'membership_ended', {}),
        ),
      );
      await tester.pumpWidget(_host(const LoginScreen()));
      await _submit(tester);

      expect(
        find.text('You’re no longer a member of this workspace.'),
        findsOneWidget,
      );
      expect(find.textContaining('membership_ended'), findsNothing);
    });

    testWidgets('the next attempt clears the list', (tester) async {
      var first = true;
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          if (!first) return http.Response('nope', 401);
          first = false;
          return _refusal(403, 'wrong_workspace', {
            'sign_in_url': null,
            'slug': null,
            'workspaces': [
              {
                'name': 'Globex',
                'slug': 'globex',
                'sign_in_url': 'https://g.example.test/login',
              },
            ],
          });
        }),
      );
      await tester.pumpWidget(_host(const LoginScreen()));
      await _submit(tester);
      expect(find.text('Globex'), findsOneWidget);

      await _submit(tester);
      expect(find.text('Globex'), findsNothing);
      expect(find.text('Invalid credentials'), findsOneWidget);
    });
  });

  group('on a 360dp phone', () {
    // One stated and one offered, so the line saying what to type is laid
    // out too.
    final refusal = _refusal(403, 'wrong_workspace', {
      'sign_in_url': null,
      'slug': null,
      'workspaces': [
        {
          'name': 'Northwind Traders International Holdings',
          'slug': null,
          'sign_in_url': 'https://northwind-traders-international.example.test/login',
        },
        {
          'name': 'Wolframm & Hart Steuerberatungsgesellschaft mbH',
          'slug': 'wolfram',
          'sign_in_url': 'https://wolfram.example.test/login',
        },
      ],
    });

    for (final locale in AppLocalizations.supportedLocales) {
      for (final scale in phoneTextScales) {
        testWidgets('the refused sign-in and the lookup link wrap, $locale, '
            'text x$scale', (tester) async {
          usePhone(tester, textScale: scale);
          ApiClient().debugConfigure(client: MockClient((req) async => refusal));
          await tester.pumpWidget(
            MaterialApp(
              locale: locale,
              localizationsDelegates: appLocalizationsDelegates,
              supportedLocales: AppLocalizations.supportedLocales,
              home: const LoginScreen(),
            ),
          );
          await tester.pump();
          final l = lookupAppLocalizations(locale);
          await _submit(
            tester,
            workspace: l.loginWorkspace,
            email: l.loginEmail,
            password: l.loginPassword,
            signIn: l.loginSignIn,
          );

          expect(
            find.byKey(const ValueKey('login-refused-workspaces')),
            findsOneWidget,
          );
          // The heading is in the screen's language, not the store's.
          expect(find.text(l.loginWrongWorkspace(2)), findsOneWidget);
          await expectNoClippedTextWhileScrolling(tester);
        });
      }
    }

    testWidgets('the refused sign-in meets the tap-target and naming '
        'guidelines', (tester) async {
      usePhone(tester, textScale: 1.0);
      ApiClient().debugConfigure(client: MockClient((req) async => refusal));
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(const LoginScreen()));
      await _submit(tester);

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(iOSTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      // Contrast is checked on this same state in
      // test/a11y/accessibility_test.dart, on an unscrolled screen: the
      // guideline samples pixels, and reads a field scrolled under the
      // viewport's edge as low contrast.
      handle.dispose();
    });
  });

  // The successful-login path navigates to the real HomeScreen (which spins an
  // infinite progress indicator); that's covered at the right altitude by
  // auth_store_test + home_screen_test, not by mounting the whole tree here.
}
