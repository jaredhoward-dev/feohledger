/// What the sign-in screen starts with after the person chose another
/// workspace in the switcher: that workspace and their own e-mail address,
/// never a password.
///
/// Entering another workspace is a sign-in on that workspace, so the switch
/// ends the session and hands the sign-in screen these two values. They are
/// held in memory only, for the moment between the session ending and the
/// screen opening, and are taken once: a later visit to the sign-in screen
/// (a plain sign-out, an expired session) starts empty.
class SignInPrefill {
  final String workspace;
  final String? email;

  const SignInPrefill({required this.workspace, this.email});

  static SignInPrefill? _pending;

  /// Set by the switch, before the session ends.
  static void offer(SignInPrefill prefill) => _pending = prefill;

  /// The pending values, handed over once.
  static SignInPrefill? take() {
    final prefill = _pending;
    _pending = null;
    return prefill;
  }
}
