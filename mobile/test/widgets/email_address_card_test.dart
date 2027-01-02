// Settings → Email address (`lib/widgets/email_address_card.dart`): the
// person changing their own account's address over
// `/api/auth/account/email` (backend decisions §952; decisions §974).
import 'dart:async';
import 'dart:convert';

import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

import 'package:feohledger_mobile/api/api_client.dart';
import 'package:feohledger_mobile/l10n/app_localizations_delegates.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations_en.dart';
import 'package:feohledger_mobile/stores/account_email_store.dart';
import 'package:feohledger_mobile/widgets/email_address_card.dart';

http.Response _json(Object body, [int status = 200]) => http.Response(
  jsonEncode(body),
  status,
  headers: {'content-type': 'application/json'},
);

http.Response _refused(
  int status,
  String code, [
  Map<String, dynamic>? extra,
]) => _json({
  'detail': {
    'code': code,
    'message': 'server english',
    'params': {},
    ...?extra,
  },
}, status);

const _pending = {
  'new_email': 'new@acme.com',
  'expires_at': '2026-12-25T17:00:00Z',
};

Widget _host() => MaterialApp(
  localizationsDelegates: appLocalizationsDelegates,
  supportedLocales: AppLocalizations.supportedLocales,
  home: const Scaffold(body: SingleChildScrollView(child: EmailAddressCard())),
);

void main() {
  final en = AppLocalizationsEn();
  const status = Key('email-address-status');
  const open = Key('email-address-open');
  const cancel = Key('email-address-cancel');
  const send = Key('step-up-confirm');

  setUp(() {
    AccountEmailStore.instance.reset();
    ApiClient().debugConfigure();
  });

  tearDown(AccountEmailStore.instance.reset);

  void serve(Future<http.Response> Function(http.Request req) handler) =>
      ApiClient().debugConfigure(client: MockClient(handler));

  String statusText(WidgetTester tester) =>
      tester.widget<Text>(find.byKey(status)).data!;

  FilledButton sendButton(WidgetTester tester) =>
      tester.widget<FilledButton>(find.byKey(send));

  testWidgets('an account that may ask is told how and offered the button', (
    tester,
  ) async {
    serve((req) async => _json({'can_change': true, 'pending': null}));

    await tester.pumpWidget(_host());
    await tester.pumpAndSettle();

    expect(find.text(en.accountEmailHeading), findsOneWidget);
    expect(statusText(tester), en.accountEmailHint);
    expect(
      find.widgetWithText(OutlinedButton, 'Change address'),
      findsOneWidget,
    );
    expect(find.byKey(cancel), findsNothing);
  });

  testWidgets('a waiting request names its address and can be cancelled', (
    tester,
  ) async {
    final calls = <String>[];
    serve((req) async {
      calls.add(req.method);
      if (req.method == 'DELETE') return http.Response('', 204);
      return _json({'can_change': true, 'pending': _pending});
    });

    await tester.pumpWidget(_host());
    await tester.pumpAndSettle();

    expect(statusText(tester), contains('new@acme.com'));
    expect(statusText(tester), contains('2026'));
    expect(
      find.widgetWithText(OutlinedButton, 'Use a different address'),
      findsOneWidget,
    );

    await tester.tap(find.byKey(cancel));
    await tester.pumpAndSettle();

    expect(calls, ['GET', 'DELETE']);
    expect(find.text(en.accountEmailCancelled), findsOneWidget);
    expect(statusText(tester), en.accountEmailHint);
    expect(find.byKey(cancel), findsNothing);
  });

  testWidgets('a refused cancel says so and leaves the request', (
    tester,
  ) async {
    serve((req) async {
      if (req.method == 'DELETE') return http.Response('boom', 500);
      return _json({'can_change': true, 'pending': _pending});
    });

    await tester.pumpWidget(_host());
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(cancel));
    await tester.pumpAndSettle();

    expect(find.text(en.accountEmailCancelFailed), findsOneWidget);
    expect(statusText(tester), contains('new@acme.com'));
  });

  for (final (reason, sentence) in [
    ('account_proof_required', en.accountEmailNeedsProof),
    ('email_change_managed', en.accountEmailManaged),
    ('email_change_ownership_open', en.accountEmailOwnershipOpen),
  ]) {
    testWidgets('$reason is stated, with nothing to press', (tester) async {
      serve(
        (req) async =>
            _json({'can_change': false, 'reason': reason, 'pending': null}),
      );

      await tester.pumpWidget(_host());
      await tester.pumpAndSettle();

      expect(statusText(tester), sentence);
      expect(find.byType(OutlinedButton), findsNothing);
    });
  }

  testWidgets('a failed read offers Retry', (tester) async {
    var fail = true;
    serve((req) async {
      if (fail) return http.Response('boom', 500);
      return _json({'can_change': true, 'pending': null});
    });

    await tester.pumpWidget(_host());
    await tester.pumpAndSettle();

    expect(statusText(tester), en.accountEmailLoadFailed);
    expect(find.byKey(open), findsNothing);

    fail = false;
    await tester.tap(find.byKey(const Key('email-address-retry')));
    await tester.pumpAndSettle();

    expect(statusText(tester), en.accountEmailHint);
  });

  testWidgets(
    'asking sends the password, then the code the server asks for, and '
    'ends on the waiting request',
    (tester) async {
      final bodies = <Map<String, dynamic>>[];
      serve((req) async {
        if (req.method == 'GET') {
          return _json({'can_change': true, 'pending': null});
        }
        final body = jsonDecode(req.body) as Map<String, dynamic>;
        bodies.add(body);
        if ((body['step_up'] as Map)['code'] == null) {
          return _refused(403, 'account_step_up_required', {
            'needs': ['password', 'second_factor'],
          });
        }
        return _json(_pending, 202);
      });

      await tester.pumpWidget(_host());
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(open));
      await tester.pumpAndSettle();

      expect(find.text(en.accountEmailDialogBody), findsOneWidget);
      expect(find.text(en.accountStepUpPassword), findsOneWidget);
      expect(find.byKey(const Key('step-up-code')), findsNothing);
      // Nothing to send until the address and the password are typed.
      expect(sendButton(tester).onPressed, isNull);

      await tester.enterText(
        find.byKey(const Key('email-address-new')),
        ' new@acme.com ',
      );
      await tester.enterText(find.byKey(const Key('step-up-password')), 'pw');
      await tester.pump();
      await tester.tap(find.byKey(send));
      await tester.pumpAndSettle();

      // The server named both proofs: the code field appears, with why.
      expect(find.byKey(const Key('step-up-code')), findsOneWidget);
      expect(find.text(en.accountStepUpBoth), findsOneWidget);
      expect(find.byKey(const Key('step-up-error')), findsNothing);
      expect(sendButton(tester).onPressed, isNull);

      await tester.enterText(find.byKey(const Key('step-up-code')), '123456');
      await tester.pump();
      await tester.tap(find.byKey(send));
      await tester.pumpAndSettle();

      expect(bodies, [
        {
          'new_email': 'new@acme.com',
          'step_up': {'password': 'pw'},
        },
        {
          'new_email': 'new@acme.com',
          'step_up': {'password': 'pw', 'code': '123456'},
        },
      ]);
      expect(find.byKey(send), findsNothing);
      expect(statusText(tester), contains('new@acme.com'));
      expect(find.byKey(cancel), findsOneWidget);
    },
  );

  Future<void> askAndGet(WidgetTester tester, http.Response answer) async {
    serve((req) async {
      if (req.method == 'GET') {
        return _json({'can_change': true, 'pending': null});
      }
      return answer;
    });
    await tester.pumpWidget(_host());
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(open));
    await tester.pumpAndSettle();
    await tester.enterText(
      find.byKey(const Key('email-address-new')),
      'new@acme.com',
    );
    await tester.enterText(find.byKey(const Key('step-up-password')), 'pw');
    await tester.pump();
    await tester.tap(find.byKey(send));
    await tester.pumpAndSettle();
  }

  testWidgets('a refused address is said on its own field', (tester) async {
    await askAndGet(tester, _refused(422, 'email_change_same_address'));

    final field = tester.widget<TextField>(
      find.byKey(const Key('email-address-new')),
    );
    expect(field.decoration!.errorText, en.accountEmailSameAddress);
    expect(find.byKey(const Key('step-up-error')), findsNothing);
    // Focus goes back to it, and the password was not judged, so it stands.
    expect(field.focusNode!.hasFocus, isTrue);
    expect(
      tester
          .widget<TextField>(find.byKey(const Key('step-up-password')))
          .controller!
          .text,
      'pw',
    );
    expect(find.byKey(send), findsOneWidget);
  });

  testWidgets('focus goes back to a refused address once the field is enabled '
      'again', (tester) async {
    final answer = Completer<http.Response>();
    serve((req) async {
      if (req.method == 'GET') {
        return _json({'can_change': true, 'pending': null});
      }
      return answer.future;
    });
    await tester.pumpWidget(_host());
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(open));
    await tester.pumpAndSettle();
    final address = find.byKey(const Key('email-address-new'));
    await tester.enterText(address, 'new@acme.com');
    await tester.enterText(find.byKey(const Key('step-up-password')), 'pw');
    await tester.pump();
    await tester.tap(find.byKey(send));
    // A frame with the request out: the fields are disabled, as on a phone.
    await tester.pump();
    expect(tester.widget<TextField>(address).enabled, isFalse);

    answer.complete(_refused(422, 'email_change_same_address'));
    await tester.pumpAndSettle();

    expect(tester.widget<TextField>(address).focusNode!.hasFocus, isTrue);
  });

  testWidgets('a wrong password is said in the dialog, which stays open', (
    tester,
  ) async {
    await askAndGet(tester, _refused(400, 'step_up_failed'));

    expect(
      tester
          .widget<TextField>(find.byKey(const Key('step-up-password')))
          .decoration!
          .errorText,
      en.accountStepUpFailed,
    );
    expect(find.text('server english'), findsNothing);
  });

  testWidgets('a lock met on asking is stated and the button goes', (
    tester,
  ) async {
    await askAndGet(tester, _refused(409, 'email_change_ownership_open'));

    expect(
      tester.widget<Text>(find.byKey(const Key('step-up-error'))).data,
      en.accountEmailOwnershipOpen,
    );
    await tester.tap(find.text(en.commonCancel));
    await tester.pumpAndSettle();

    expect(statusText(tester), en.accountEmailOwnershipOpen);
    expect(find.byKey(open), findsNothing);
  });

  testWidgets('a refusal with no code is a sentence, not a status dump', (
    tester,
  ) async {
    await askAndGet(tester, http.Response('boom', 500));

    final said = tester
        .widget<Text>(find.byKey(const Key('step-up-error')))
        .data!;
    expect(said, isNot(contains('ApiException')));
    expect(said, isNotEmpty);
  });
}
