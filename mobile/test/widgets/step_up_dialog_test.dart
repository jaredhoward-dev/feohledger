// The second-factor code prompt (`lib/widgets/step_up_dialog.dart`) a
// sensitive action asks for (decisions §678).
import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:feohledger_mobile/l10n/app_localizations_delegates.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/widgets/step_up_dialog.dart';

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

Widget _host(Widget home) => MaterialApp(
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
}
