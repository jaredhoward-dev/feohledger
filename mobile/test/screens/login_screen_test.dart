import 'dart:async';

import 'package:material_ui/material_ui.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

import 'package:feohledger_mobile/api/api_client.dart';
import 'package:feohledger_mobile/config.dart';
import 'package:feohledger_mobile/l10n/app_localizations_delegates.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/screens/login_screen.dart';
import 'package:feohledger_mobile/widgets/brand_mark.dart';

/// Wraps the screen in a localized MaterialApp (defaults to `en`) so
/// `AppLocalizations.of(context)` resolves and the English assertions hold.
Widget _host(Widget home) => MaterialApp(
  localizationsDelegates: appLocalizationsDelegates,
  supportedLocales: AppLocalizations.supportedLocales,
  home: home,
);

void main() {
  setUp(() {
    FlutterSecureStorage.setMockInitialValues({});
    ApiClient().debugConfigure();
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

  // The successful-login path navigates to the real HomeScreen (which spins an
  // infinite progress indicator); that's covered at the right altitude by
  // auth_store_test + home_screen_test, not by mounting the whole tree here.
}
