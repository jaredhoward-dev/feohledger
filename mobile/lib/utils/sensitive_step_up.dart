/// The retry loop around an action the server may gate on a second factor —
/// `api/auth.require_sensitive_step_up` on the backend (decisions §678), the
/// mobile half of the web `lib/utils/sensitiveStepUp.ts`.
///
/// The first call goes out with no proof. When the server answers
/// `sensitive_step_up_required`, [StepUpAsk] collects an authenticator code
/// and the call is resent with it; a code that does not verify
/// (`sensitive_step_up_failed`) asks again, handing the prompt the server's
/// refusal so it can say why. Any other refusal — the account has no second
/// factor, MFA is off on the deployment, a validation or permission error —
/// reaches the caller unchanged. Cancelling throws [StepUpCancelled]: nothing
/// was saved.
///
/// Mobile offers the code only. A passkey ceremony is web-only (the MFA
/// screen never offers one either), so an account whose only factor is a
/// passkey is told to finish on the web (`stepUpHintAdminRoleGrant`).
///
/// No Flutter imports: the store calls it, and it is unit-testable as is.
library;

import 'package:feohledger_mobile/api/api_client.dart';

const kSensitiveStepUpRequired = 'sensitive_step_up_required';
const kSensitiveStepUpFailed = 'sensitive_step_up_failed';

/// The reader cancelled the second-factor prompt; nothing was sent with a
/// proof, and nothing was saved.
class StepUpCancelled implements Exception {
  const StepUpCancelled();
}

/// Ask the reader for a current authenticator code. [refusal] is the decoded
/// `detail` of the server's refusal of the LAST code (`null` on the first
/// ask), for the prompt to state. Resolves to the code, or `null` on cancel.
typedef StepUpAsk = Future<String?> Function(Object? refusal);

String? _refusalCode(ApiException e) {
  final detail = e.detail;
  if (detail is! Map) return null;
  final code = detail['code'];
  return code is String ? code : null;
}

/// Run [action] — first with no code, then with each code [ask] collects —
/// until it succeeds, is refused for a reason a code cannot fix, or the
/// reader cancels ([StepUpCancelled]).
Future<T> runWithStepUp<T>(
  Future<T> Function(String? code) action,
  StepUpAsk ask,
) async {
  try {
    return await action(null);
  } on ApiException catch (e) {
    if (_refusalCode(e) != kSensitiveStepUpRequired) rethrow;
  }
  Object? refusal;
  for (;;) {
    final code = await ask(refusal);
    if (code == null) throw const StepUpCancelled();
    try {
      return await action(code);
    } on ApiException catch (e) {
      final c = _refusalCode(e);
      if (c != kSensitiveStepUpFailed && c != kSensitiveStepUpRequired) {
        rethrow;
      }
      refusal = e.detail;
    }
  }
}
