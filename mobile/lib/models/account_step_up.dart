/// The ACCOUNT step-up (`api/auth.require_account_step_up`, backend decisions
/// §703): which proofs it asks for and what the reader typed for them. The
/// mobile half of the web `utils/accountStepUp.ts`; the dialog that collects
/// them is `widgets/step_up_dialog.dart` (decisions §1013).
library;

/// One proof of the account step-up: the account's password, plus its second
/// factor when it has one.
enum AccountProof { password, secondFactor }

const kAccountStepUpRequired = 'account_step_up_required';

/// The refusals that mean the password or code sent did not verify.
const _wrongProofCodes = {
  'step_up_failed',
  'sensitive_step_up_failed',
  // How the server answers any wrong proof in an SSO-only workspace.
  'step_up_sso_only',
};

/// What the reader typed for one attempt, only the proofs that were asked
/// for: null, never empty, for the others. A class and not a record, so
/// that printing one never prints a password.
class StepUpProof {
  final String? password;
  final String? code;

  const StepUpProof({this.password, this.code});
}

/// What to ask for before the server has said, read off `/api/auth/me`: the
/// password when the account has one that signs in here, and a code when it
/// has an authenticator app or no usable password. A passkey-only second
/// factor is not on `/me`; the server's `needs` adds it on the first try.
List<AccountProof> initialAccountProofs({
  required bool passwordUsable,
  required bool mfaEnabled,
}) => [
  if (passwordUsable) AccountProof.password,
  if (mfaEnabled || !passwordUsable) AccountProof.secondFactor,
];

/// The proofs a `403 account_step_up_required` lists in `needs`, or null for
/// any other refusal or one naming no proof this build knows.
List<AccountProof>? accountProofsFromRefusal(Object? detail) {
  if (detail is! Map || detail['code'] != kAccountStepUpRequired) return null;
  Object? needs = detail['needs'];
  final params = detail['params'];
  if (needs is! List && params is Map) needs = params['needs'];
  if (needs is! List) return null;
  final out = <AccountProof>[
    if (needs.contains('password')) AccountProof.password,
    if (needs.contains('second_factor')) AccountProof.secondFactor,
  ];
  return out.isEmpty ? null : out;
}

/// Whether a refusal's `detail` says the proof itself was wrong.
bool isWrongAccountProof(Object? detail) =>
    detail is Map && _wrongProofCodes.contains(detail['code']);
