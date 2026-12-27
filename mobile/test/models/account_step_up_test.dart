// Which proofs the account step-up asks for (`lib/models/account_step_up.dart`,
// decisions §703, §1013).
import 'package:flutter_test/flutter_test.dart';

import 'package:feohledger_mobile/models/account_step_up.dart';

void main() {
  test('the first guess is read off the account', () {
    List<AccountProof> guess(bool password, bool mfa) =>
        initialAccountProofs(passwordUsable: password, mfaEnabled: mfa);
    expect(guess(true, false), [AccountProof.password]);
    expect(guess(true, true), [
      AccountProof.password,
      AccountProof.secondFactor,
    ]);
    expect(guess(false, true), [AccountProof.secondFactor]);
    // Neither known: a passkey the phone cannot see, so ask for the code.
    expect(guess(false, false), [AccountProof.secondFactor]);
  });

  test("the server's needs replace it, wherever it puts them", () {
    expect(
      accountProofsFromRefusal({
        'code': kAccountStepUpRequired,
        'needs': ['second_factor'],
      }),
      [AccountProof.secondFactor],
    );
    expect(
      accountProofsFromRefusal({
        'code': kAccountStepUpRequired,
        'params': {
          'needs': ['password', 'second_factor'],
        },
      }),
      [AccountProof.password, AccountProof.secondFactor],
    );
    for (final detail in [
      null,
      'Not found',
      {
        'code': 'step_up_failed',
        'needs': ['password'],
      },
      {'code': kAccountStepUpRequired},
      {
        'code': kAccountStepUpRequired,
        'needs': ['retina'],
      },
    ]) {
      expect(accountProofsFromRefusal(detail), isNull);
    }
  });

  test('only a refused proof is a wrong proof', () {
    for (final code in [
      'step_up_failed',
      'sensitive_step_up_failed',
      'step_up_sso_only',
    ]) {
      expect(isWrongAccountProof({'code': code}), isTrue);
    }
    expect(isWrongAccountProof({'code': kAccountStepUpRequired}), isFalse);
    expect(isWrongAccountProof({'code': 'rate_limited'}), isFalse);
    expect(isWrongAccountProof(null), isFalse);
  });

  test('printing a proof prints neither value', () {
    const proof = StepUpProof(password: 'hunter22', code: '654321');
    expect('$proof', isNot(contains('hunter22')));
    expect('$proof', isNot(contains('654321')));
  });
}
