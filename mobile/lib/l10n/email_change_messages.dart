/// The address change's refusals and locked states in the reader's language
/// (`/api/auth/account/email`, backend decisions §952; decisions §974): the
/// mobile half of the web `utils/emailChange.ts` and of the `email_change_*`
/// rows of `api/codedRefusals.ts`.
library;

import 'package:feohledger_mobile/l10n/account_step_up_messages.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';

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
  }
  // The ask is behind the account step-up, whose refusals are its own.
  return accountStepUpRefusalMessage(l, detail);
}
