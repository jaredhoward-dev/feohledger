/// The account step-up's own sentences in the reader's language, the same for
/// every action that asks for one (decisions §1013). An action's other
/// refusals are stated from its own file (`email_change_messages.dart`).
library;

import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/models/account_step_up.dart';

/// What the account step-up asks for, in the phone's words: it takes the
/// password and an authenticator code, and a passkey only on the web.
String accountStepUpHint(AppLocalizations l, List<AccountProof> needs) {
  final password = needs.contains(AccountProof.password);
  final second = needs.contains(AccountProof.secondFactor);
  if (password && second) return l.accountStepUpBoth;
  return second ? l.accountStepUpCode : l.accountStepUpPassword;
}

/// The sentence for a refusal `require_account_step_up` or its limiter
/// raises, or null for any other `detail`.
String? accountStepUpRefusalMessage(AppLocalizations l, Object? detail) {
  if (detail is! Map) return null;
  // One sentence for a wrong password or code. The server's are written for
  // a factor change; an SSO-only workspace's names a passkey the phone
  // cannot offer.
  if (isWrongAccountProof(detail)) return l.accountStepUpFailed;
  switch (detail['code']) {
    case kAccountStepUpRequired:
      final needs = accountProofsFromRefusal(detail);
      return needs == null ? null : accountStepUpHint(l, needs);
    case 'sensitive_step_up_no_factor':
      return l.codedRefusalSensitiveStepUpNoFactor;
    case 'rate_limited':
      final params = detail['params'];
      final seconds = params is Map ? params['retry_after_seconds'] : null;
      if (seconds is! int || seconds <= 0) return l.accountStepUpRateLimited;
      // Rounded UP: never told to come back before the server allows it.
      return l.accountStepUpRateLimitedMinutes((seconds + 59) ~/ 60);
  }
  return null;
}
