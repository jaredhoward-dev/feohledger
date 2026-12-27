// The one step-up dialog (`lib/widgets/step_up_dialog.dart`, decisions
// §1013): the second-factor code prompt a sensitive action asks for (§678)
// and the confirmation of an action behind the account step-up (§703).
import 'dart:async';
import 'dart:io';

import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:feohledger_mobile/api/api_client.dart';
import 'package:feohledger_mobile/l10n/app_localizations_delegates.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations_en.dart';
import 'package:feohledger_mobile/models/account_step_up.dart';
import 'package:feohledger_mobile/stores/auth_store.dart';
import 'package:feohledger_mobile/widgets/step_up_dialog.dart';

import '../support/layout_guard.dart';
import '../support/named_tap_targets.dart';

Map<String, dynamic> _detail(String code, [Map<String, dynamic>? extra]) => {
  'code': code,
  'message': 'server english',
  'params': <String, dynamic>{},
  ...?extra,
};

StepUpRefusal _refused(String code, [Map<String, dynamic>? extra]) =>
    StepUpRefusal(detail: _detail(code, extra), message: 'the action says');

/// A button that opens the account step-up over [submit].
class _AccountOpener extends StatelessWidget {
  final StepUpSubmit submit;
  final Widget Function(BuildContext, bool)? action;

  const _AccountOpener(this.submit, {this.action});

  @override
  Widget build(BuildContext context) => Scaffold(
    body: Center(
      child: TextButton(
        onPressed: () => showDialog<void>(
          context: context,
          builder: (_) => StepUpDialog.account(
            title: 'Leave',
            confirmLabel: 'Leave now',
            busyLabel: 'Leaving',
            submit: submit,
            action: action,
          ),
        ),
        child: const Text('open'),
      ),
    ),
  );
}

/// A button that opens the prompt and records what it resolved to.
class _Opener extends StatelessWidget {
  final String? error;
  final void Function(String?) onResult;

  const _Opener({required this.onResult, this.error});

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: Center(
        child: TextButton(
          onPressed: () async => onResult(
            await showStepUpCodeDialog(context, hint: 'Why', error: error),
          ),
          child: const Text('open'),
        ),
      ),
    );
  }
}

Widget _host(Widget home, {Locale? locale}) => MaterialApp(
  locale: locale,
  localizationsDelegates: appLocalizationsDelegates,
  supportedLocales: AppLocalizations.supportedLocales,
  home: home,
);

void main() {
  test('a complete code is six to eight digits', () {
    expect(isCompleteStepUpCode('123456'), isTrue);
    expect(isCompleteStepUpCode('12345678'), isTrue);
    expect(isCompleteStepUpCode('12345'), isFalse);
    expect(isCompleteStepUpCode('123456789'), isFalse);
    expect(isCompleteStepUpCode('12a456'), isFalse);
    expect(isCompleteStepUpCode(''), isFalse);
  });

  testWidgets('Confirm waits for a complete code, then returns it', (
    tester,
  ) async {
    String? result = 'unset';
    await tester.pumpWidget(_host(_Opener(onResult: (r) => result = r)));
    await tester.tap(find.text('open'));
    await tester.pumpAndSettle();

    expect(find.text('Confirm it’s you'), findsOneWidget);
    expect(find.text('Why'), findsOneWidget);
    FilledButton confirm() => tester.widget<FilledButton>(
      find.widgetWithText(FilledButton, 'Confirm'),
    );
    expect(confirm().onPressed, isNull);

    await tester.enterText(find.byKey(const ValueKey('step-up-code')), '123');
    await tester.pump();
    expect(confirm().onPressed, isNull);

    await tester.enterText(
      find.byKey(const ValueKey('step-up-code')),
      '123456',
    );
    await tester.pump();
    expect(confirm().onPressed, isNotNull);

    await tester.tap(find.widgetWithText(FilledButton, 'Confirm'));
    await tester.pumpAndSettle();
    expect(result, '123456');
    expect(find.byType(AlertDialog), findsNothing);
  });

  testWidgets('Cancel resolves to null', (tester) async {
    String? result = 'unset';
    await tester.pumpWidget(_host(_Opener(onResult: (r) => result = r)));
    await tester.tap(find.text('open'));
    await tester.pumpAndSettle();

    await tester.tap(find.widgetWithText(TextButton, 'Cancel'));
    await tester.pumpAndSettle();
    expect(result, isNull);
  });

  testWidgets('the refusal of the last code is shown on the field, and the '
      'prompt meets the tap-target, label and contrast guidelines', (
    tester,
  ) async {
    final handle = tester.ensureSemantics();
    await tester.pumpWidget(
      _host(_Opener(onResult: (_) {}, error: 'That code did not verify.')),
    );
    await tester.tap(find.text('open'));
    await tester.pumpAndSettle();

    expect(find.text('That code did not verify.'), findsOneWidget);
    expect(find.text('Authenticator code'), findsOneWidget);

    await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
    await expectLater(tester, meetsGuideline(iOSTapTargetGuideline));
    await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
    await expectLater(tester, meetsGuideline(textContrastGuideline));
    handle.dispose();
  });

  group('the account step-up', () {
    final en = AppLocalizationsEn();
    final password = find.byKey(const Key('step-up-password'));
    final code = find.byKey(const Key('step-up-code'));
    final confirm = find.byKey(const Key('step-up-confirm'));
    final error = find.byKey(const Key('step-up-error'));

    TextField field(WidgetTester tester, Finder f) => tester.widget(f);
    bool enabled(WidgetTester tester) =>
        tester.widget<FilledButton>(confirm).onPressed != null;

    setUp(AuthStore.instance.reset);

    Future<void> open(
      WidgetTester tester,
      StepUpSubmit submit, {
      Widget Function(BuildContext, bool)? action,
      Locale? locale,
    }) async {
      await tester.pumpWidget(
        _host(_AccountOpener(submit, action: action), locale: locale),
      );
      await tester.tap(find.text('open'));
      await tester.pumpAndSettle();
    }

    Future<void> enter(WidgetTester tester, Finder f, String text) async {
      await tester.enterText(f, text);
      await tester.pump();
    }

    Future<void> send(WidgetTester tester) async {
      await tester.tap(confirm);
      await tester.pumpAndSettle();
    }

    testWidgets('a password alone is sent alone, and success closes', (
      tester,
    ) async {
      final sent = <(String?, String?)>[];
      await open(tester, (p) async {
        sent.add((p.password, p.code));
        return null;
      });

      expect(find.text(en.accountStepUpPassword), findsOneWidget);
      expect(code, findsNothing);
      expect(field(tester, password).focusNode!.hasFocus, isTrue);
      expect(field(tester, password).obscureText, isTrue);
      expect(field(tester, password).autofillHints, [AutofillHints.password]);
      expect(enabled(tester), isFalse);

      await enter(tester, password, 'pw');
      await send(tester);

      expect(sent, [('pw', null)]);
      expect(find.byType(AlertDialog), findsNothing);
    });

    testWidgets('a code alone, once the server wants no password, is sent '
        'without the password typed before', (tester) async {
      final sent = <(String?, String?)>[];
      await open(tester, (p) async {
        sent.add((p.password, p.code));
        return sent.length == 1
            ? _refused(kAccountStepUpRequired, {
                'needs': ['second_factor'],
              })
            : null;
      });
      await enter(tester, password, 'pw');
      final typed = field(tester, password).controller!;
      await send(tester);

      expect(password, findsNothing);
      expect(typed.text, isEmpty, reason: 'no longer asked for: not kept');
      expect(find.text(en.accountStepUpCode), findsOneWidget);
      expect(field(tester, code).autofillHints, [AutofillHints.oneTimeCode]);
      expect(field(tester, code).focusNode!.hasFocus, isTrue);
      expect(error, findsNothing);

      await enter(tester, code, '12345');
      expect(enabled(tester), isFalse);
      await enter(tester, code, '123456');
      await send(tester);

      expect(sent, [('pw', null), (null, '123456')]);
      expect(find.byType(AlertDialog), findsNothing);
    });

    testWidgets('both are asked for when the server names both, and a wrong '
        'one is said under them with the code dropped', (tester) async {
      final sent = <(String?, String?)>[];
      await open(tester, (p) async {
        sent.add((p.password, p.code));
        return sent.length == 1
            ? _refused(kAccountStepUpRequired, {
                'needs': ['password', 'second_factor'],
              })
            : _refused('step_up_failed');
      });
      await enter(tester, password, 'pw');
      await send(tester);

      expect(find.text(en.accountStepUpBoth), findsOneWidget);
      expect(field(tester, code).focusNode!.hasFocus, isTrue);

      await enter(tester, code, '123456');
      await send(tester);

      expect(sent, [('pw', null), ('pw', '123456')]);
      // Which of the two was wrong is not said, so neither field is blamed.
      expect(tester.widget<Text>(error).data, en.accountStepUpFailed);
      expect(field(tester, password).decoration!.errorText, isNull);
      expect(field(tester, code).decoration!.errorText, isNull);
      expect(field(tester, code).controller!.text, isEmpty);
      expect(enabled(tester), isFalse);
    });

    for (final wrong in [
      'step_up_failed',
      'sensitive_step_up_failed',
      'step_up_sso_only',
    ]) {
      testWidgets('$wrong on the one proof asked for is on its field', (
        tester,
      ) async {
        await open(tester, (_) async => _refused(wrong));
        await enter(tester, password, 'pw');
        await send(tester);

        expect(
          field(tester, password).decoration!.errorText,
          en.accountStepUpFailed,
        );
        expect(field(tester, password).focusNode!.hasFocus, isTrue);
        expect(error, findsNothing);
      });
    }

    testWidgets("the limiter's wait, a missing factor and the action's own "
        'refusal are each a sentence', (tester) async {
      late StepUpRefusal answer;
      await open(tester, (_) async => answer);
      for (final (refusal, sentence) in [
        (
          _refused('rate_limited', {
            'params': {'retry_after_seconds': 61},
          }),
          en.accountStepUpRateLimitedMinutes(2),
        ),
        (
          _refused('sensitive_step_up_no_factor'),
          en.codedRefusalSensitiveStepUpNoFactor,
        ),
        (_refused('workspace_only_owner'), 'the action says'),
      ]) {
        answer = refusal;
        await enter(tester, password, 'pw');
        await send(tester);
        expect(tester.widget<Text>(error).data, sentence);
        expect(find.text('server english'), findsNothing);
      }
    });

    testWidgets('a proof this build does not know is still said, not a '
        'button that does nothing', (tester) async {
      await open(
        tester,
        (_) async => _refused(kAccountStepUpRequired, {
          'needs': ['password', 'retina'],
        }),
      );
      await enter(tester, password, 'pw');
      await send(tester);

      expect(tester.widget<Text>(error).data, en.accountStepUpPassword);
    });

    testWidgets('an action that throws is said, and can be tried again', (
      tester,
    ) async {
      await open(tester, (_) async => throw ApiException(500, 'boom'));
      await enter(tester, password, 'pw');
      await send(tester);

      final said = tester.widget<Text>(error).data!;
      expect(said, isNot(contains('boom')));
      expect(enabled(tester), isTrue);
    });

    testWidgets('it cannot be closed or sent twice while the action runs', (
      tester,
    ) async {
      final answer = Completer<StepUpRefusal?>();
      var calls = 0;
      final working = <bool>[];
      await open(
        tester,
        (_) {
          calls++;
          return answer.future;
        },
        action: (_, busy) {
          working.add(busy);
          return const Text('You will leave Acme.');
        },
      );
      expect(find.text('You will leave Acme.'), findsOneWidget);
      await enter(tester, password, 'pw');
      await tester.tap(confirm);
      await tester.pump();

      expect(working.last, isTrue);
      expect(find.text('Leaving'), findsOneWidget);
      expect(field(tester, password).enabled, isFalse);
      await tester.tap(confirm);
      await tester.tapAt(const Offset(5, 5));
      await tester.binding.handlePopRoute();
      await tester.pump(const Duration(seconds: 1));
      expect(find.byType(AlertDialog), findsOneWidget);
      expect(calls, 1);

      answer.complete(null);
      await tester.pumpAndSettle();
      expect(find.byType(AlertDialog), findsNothing);
    });

    testWidgets('it meets the tap-target, label and contrast guidelines and '
        'speaks a changed ask', (tester) async {
      final handle = tester.ensureSemantics();
      var calls = 0;
      await open(tester, (_) async {
        calls++;
        return calls == 1
            ? _refused(kAccountStepUpRequired, {
                'needs': ['password', 'second_factor'],
              })
            : _refused('step_up_failed');
      });
      await enter(tester, password, 'pw');
      await send(tester);

      expect(
        tester.getSemantics(find.text(en.accountStepUpBoth)),
        isSemantics(isLiveRegion: true),
      );
      await enter(tester, code, '123456');
      await send(tester);
      expect(tester.getSemantics(error), isSemantics(isLiveRegion: true));

      for (final label in [en.loginPassword, en.stepUpCodeLabel]) {
        expect(find.bySemanticsLabel(label), findsOneWidget);
      }
      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(iOSTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      handle.dispose();
    });

    group('on a 360dp phone', () {
      setUpAll(loadRoboto);
      for (final locale in AppLocalizations.supportedLocales) {
        for (final scale in phoneTextScales) {
          testWidgets('$locale at x$scale hides no text', (tester) async {
            usePhone(tester, textScale: scale);
            var calls = 0;
            await open(tester, (_) async {
              calls++;
              return calls == 1
                  ? _refused(kAccountStepUpRequired, {
                      'needs': ['password', 'second_factor'],
                    })
                  : _refused('step_up_failed');
            }, locale: locale);
            await enter(tester, password, 'pw');
            await tester.ensureVisible(confirm);
            await send(tester);
            await enter(tester, code, '123456');
            await tester.ensureVisible(confirm);
            await send(tester);

            expect(error, findsOneWidget);
            expectNoClippedText(tester);
          });
        }
      }
    });
  });

  test('no other file under lib asks for a password or a one-time code', () {
    // The sign-in screen's password is not a step-up: nobody is signed in.
    const allowed = {'step_up_dialog.dart', 'login_screen.dart'};
    final offenders = Directory('lib')
        .listSync(recursive: true)
        .whereType<File>()
        .where((f) => f.path.endsWith('.dart'))
        .where((f) => !allowed.contains(f.uri.pathSegments.last))
        .where((f) {
          final source = f.readAsStringSync();
          return source.contains('obscureText:') ||
              source.contains('AutofillHints.oneTimeCode') ||
              source.contains('AutofillHints.password');
        })
        .map((f) => f.path)
        .toList();
    expect(
      offenders,
      isEmpty,
      reason: 'Ask through lib/widgets/step_up_dialog.dart (decisions §1013).',
    );
  });
}
