// The second-factor retry loop (`lib/utils/sensitive_step_up.dart`) — the
// mobile half of the web `sensitiveStepUp.test.ts`. Backend contract:
// `api/auth.require_sensitive_step_up` (decisions §678).
import 'package:flutter_test/flutter_test.dart';

import 'package:feohledger_mobile/api/api_client.dart';
import 'package:feohledger_mobile/utils/sensitive_step_up.dart';

ApiException _refusal(int status, String code) => ApiException(
  status,
  'server english',
  detail: {'code': code, 'message': 'server english', 'params': {}},
);

void main() {
  test('an action the server does not gate runs once and never asks', () async {
    final sent = <String?>[];
    var asked = 0;
    final result = await runWithStepUp<String>(
      (code) async {
        sent.add(code);
        return 'ok';
      },
      (_) async {
        asked++;
        return '123456';
      },
    );
    expect(result, 'ok');
    expect(sent, [null]);
    expect(asked, 0);
  });

  test('a step-up demand asks for a code and resends with it', () async {
    final sent = <String?>[];
    final refusals = <Object?>[];
    final result = await runWithStepUp<String>(
      (code) async {
        sent.add(code);
        if (code == null) {
          throw _refusal(403, 'sensitive_step_up_required');
        }
        return 'ok';
      },
      (refusal) async {
        refusals.add(refusal);
        return '123456';
      },
    );
    expect(result, 'ok');
    expect(sent, [null, '123456']);
    // The first ask has nothing to report.
    expect(refusals, [null]);
  });

  test(
    'a code that does not verify asks again, handing over the refusal',
    () async {
      final sent = <String?>[];
      final refusals = <Object?>[];
      final result = await runWithStepUp<String>(
        (code) async {
          sent.add(code);
          if (code == null) {
            throw _refusal(403, 'sensitive_step_up_required');
          }
          if (code == '000000') {
            throw _refusal(400, 'sensitive_step_up_failed');
          }
          return 'ok';
        },
        (refusal) async {
          refusals.add(refusal);
          return refusals.length == 1 ? '000000' : '654321';
        },
      );
      expect(result, 'ok');
      expect(sent, [null, '000000', '654321']);
      expect(refusals, hasLength(2));
      expect(refusals[0], isNull);
      expect((refusals[1]! as Map)['code'], 'sensitive_step_up_failed');
    },
  );

  test('cancelling throws StepUpCancelled and sends nothing more', () async {
    final sent = <String?>[];
    await expectLater(
      runWithStepUp<String>((code) async {
        sent.add(code);
        throw _refusal(403, 'sensitive_step_up_required');
      }, (_) async => null),
      throwsA(isA<StepUpCancelled>()),
    );
    expect(sent, [null]);
  });

  test('a refusal a code cannot fix reaches the caller unchanged', () async {
    // No second factor at all: asking for a code would be a dead end.
    var asked = 0;
    await expectLater(
      runWithStepUp<String>(
        (code) async => throw _refusal(403, 'sensitive_step_up_no_factor'),
        (_) async {
          asked++;
          return '123456';
        },
      ),
      throwsA(
        isA<ApiException>().having(
          (e) => (e.detail as Map)['code'],
          'code',
          'sensitive_step_up_no_factor',
        ),
      ),
    );
    expect(asked, 0);

    // A different refusal on the resend (here a validation error) ends the
    // loop too, rather than prompting forever.
    await expectLater(
      runWithStepUp<String>(
        (code) async => throw code == null
            ? _refusal(403, 'sensitive_step_up_required')
            : _refusal(422, 'user_roles_required'),
        (_) async => '123456',
      ),
      throwsA(isA<ApiException>()),
    );
  });
}
