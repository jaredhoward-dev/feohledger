/// The address change's refusals and locked states in the reader's language
/// (`/api/auth/account/email`, backend decisions §952; decisions §974): the
/// mobile half of the web `utils/emailChange.ts` and of the `email_change_*`
/// rows of `api/codedRefusals.ts`.
library;

import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/models/email_change.dart';

/// The sentence for a session or account that may not change its address
/// (`GET`'s `reason`). A reason this build does not know reads as the one
/// that is always true: a workspace has to be asked.
String lockedAddressMessage(AppLocalizations l, String? reason) =>
    switch (reason) {
      'account_proof_required' => l.accountEmailNeedsProof,
      'email_change_ownership_open' => l.accountEmailOwnershipOpen,
      _ => l.accountEmailManaged,
    };

String? _code(Object? detail) {
  final c = detail is Map ? detail['code'] : null;
  return c is String ? c : null;
}

/// A refusal of the typed address, which belongs on its field.
bool isAddressRefusal(Object? detail) => const {
  'email_change_address_invalid',
  'email_change_same_address',
}.contains(_code(detail));

/// What the account step-up asks for, in the phone's words: it takes the
/// password and an authenticator code, and a passkey only on the web.
String accountStepUpHint(AppLocalizations l, List<AccountProof> needs) {
  final password = needs.contains(AccountProof.password);
  final second = needs.contains(AccountProof.secondFactor);
  if (password && second) return l.accountEmailStepUpBoth;
  return second ? l.accountEmailStepUpCode : l.accountEmailStepUpPassword;
}

/// The sentence for a refused ask or cancel, or null for a `detail` with no
/// code this build knows (the caller falls back to the store's own text).
String? emailChangeRefusalMessage(AppLocalizations l, Object? detail) {
  if (detail is! Map) return null;
  switch (_code(detail)) {
    case 'email_change_address_invalid':
      return l.accountEmailAddressInvalid;
    case 'email_change_same_address':
      return l.accountEmailSameAddress;
    case 'email_change_managed':
    case 'email_change_ownership_open':
    case 'account_proof_required':
      return lockedAddressMessage(l, _code(detail));
    case 'email_change_unavailable':
      return l.accountEmailUnavailable;
    case kAccountStepUpRequired:
      final needs = accountProofsFromRefusal(detail);
      return needs == null ? null : accountStepUpHint(l, needs);
    // A wrong password or code. The server's sentences are written for a
    // factor change; an SSO-only workspace's names a passkey the phone
    // cannot offer.
    case 'step_up_failed':
    case 'sensitive_step_up_failed':
    case 'step_up_sso_only':
      return l.accountEmailStepUpFailed;
    case 'sensitive_step_up_no_factor':
      return l.codedRefusalSensitiveStepUpNoFactor;
    case 'rate_limited':
      final params = detail['params'];
      final seconds = params is Map ? params['retry_after_seconds'] : null;
      if (seconds is! int || seconds <= 0) return l.accountEmailRateLimited;
      // Rounded UP: never told to come back before the server allows it.
      return l.accountEmailRateLimitedMinutes((seconds + 59) ~/ 60);
  }
  return null;
}
