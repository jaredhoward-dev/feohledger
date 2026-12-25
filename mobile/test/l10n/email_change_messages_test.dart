// The address change's refusals and locked states in the reader's language
// (`lib/l10n/email_change_messages.dart`, decisions §974).
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

import 'package:feohledger_mobile/l10n/email_change_messages.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations_de.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations_en.dart';
import 'package:feohledger_mobile/models/email_change.dart';

void main() {
  final en = AppLocalizationsEn();
  final de = AppLocalizationsDe();

  Map<String, dynamic> refusal(
    String code, [
    Map<String, dynamic> params = const {},
  ]) => {'code': code, 'message': 'server english', 'params': params};

  test('every email_change code the ask or cancel can answer is stated', () {
    // `email_change_invalid` and `email_changed_not_signed_out` belong to the
    // confirmation, which the phone does not do.
    final source = File(
      '../backend/app/api/account_email.py',
    ).readAsStringSync();
    final codes = RegExp(r'= "(email_change_[a-z_]+)"')
        .allMatches(source)
        .map((m) => m.group(1)!)
        .where((c) => c != 'email_change_invalid')
        .toSet();
    expect(codes, isNotEmpty);
    for (final code in codes) {
      final said = emailChangeRefusalMessage(en, refusal(code));
      expect(said, isNotNull, reason: code);
      expect(said, isNot('server english'), reason: code);
    }
  });

  test('a typed-address refusal belongs on its field', () {
    expect(isAddressRefusal(refusal('email_change_address_invalid')), isTrue);
    expect(isAddressRefusal(refusal('email_change_same_address')), isTrue);
    expect(isAddressRefusal(refusal('email_change_managed')), isFalse);
    expect(isAddressRefusal(null), isFalse);
  });

  test('a locked account reads the same from the status and the refusal', () {
    for (final code in [
      'account_proof_required',
      'email_change_managed',
      'email_change_ownership_open',
    ]) {
      expect(
        emailChangeRefusalMessage(en, refusal(code)),
        lockedAddressMessage(en, code),
      );
    }
    // A reason this build does not know: a workspace has to be asked.
    expect(lockedAddressMessage(en, 'something_new'), en.accountEmailManaged);
    expect(lockedAddressMessage(en, null), en.accountEmailManaged);
  });

  test('the step-up asks for what the server names', () {
    Map<String, dynamic> needs(List<String> n) => {
      ...refusal(kAccountStepUpRequired),
      'needs': n,
    };
    expect(
      emailChangeRefusalMessage(en, needs(['password'])),
      en.accountEmailStepUpPassword,
    );
    expect(
      emailChangeRefusalMessage(en, needs(['password', 'second_factor'])),
      en.accountEmailStepUpBoth,
    );
    expect(
      emailChangeRefusalMessage(de, needs(['second_factor'])),
      de.accountEmailStepUpCode,
    );
    expect(emailChangeRefusalMessage(en, needs(['retina'])), isNull);
  });

  test('a wrong password or code is one sentence in every workspace', () {
    for (final code in [
      'step_up_failed',
      'sensitive_step_up_failed',
      'step_up_sso_only',
    ]) {
      expect(
        emailChangeRefusalMessage(de, refusal(code)),
        de.accountEmailStepUpFailed,
      );
    }
  });

  test('the limiter wait is rounded up to whole minutes', () {
    String? wait(Object? s) => emailChangeRefusalMessage(
      en,
      refusal('rate_limited', {'retry_after_seconds': s}),
    );
    expect(wait(1), contains('1 minute '));
    expect(wait(61), contains('2 minutes'));
    expect(wait(3600), contains('60 minutes'));
    expect(wait(null), en.accountEmailRateLimited);
    expect(wait('soon'), en.accountEmailRateLimited);
  });

  test('an unknown code or a bare detail is left to the caller', () {
    expect(emailChangeRefusalMessage(en, refusal('brand_new')), isNull);
    expect(emailChangeRefusalMessage(en, 'Not found'), isNull);
    expect(emailChangeRefusalMessage(en, null), isNull);
  });
}
