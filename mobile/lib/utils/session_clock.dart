import 'dart:convert';

/// When the phone's session should renew, or has ended — the pure half of the
/// session renewal in `api/api_client.dart` (decisions §681, §779; twin of the
/// web's `utils/sessionClock.ts`).
///
/// The backend mints each access token for one idle window (`exp`), under an
/// absolute deadline set at sign-in (`sxp`), and stamps the mint time (`rat`).
/// `POST /api/auth/session/renew` re-mints the same session for another idle
/// window, never past `sxp`. The phone renews only on its user's own activity
/// — a request made while the app is in the foreground — never on a timer, or
/// a phone left on a desk would stay signed in for the whole absolute limit.
///
/// Every deadline here is in the PHONE's clock: the server's `exp` / `sxp`
/// shifted by the offset measured when the token arrived (local receive time
/// minus `rat`), so a phone whose clock is minutes off still renews on time.
///
/// The claims are read, never verified — the server verifies every request.
/// Nothing here grants access; a wrong value only mistimes a renewal.

/// The claims the renewal schedules on, in server epoch seconds.
class TokenTimes {
  /// This token's expiry: the idle deadline.
  final int exp;

  /// The session's absolute deadline, or `null` on a token minted before it.
  final int? sxp;

  /// When this token was minted, or `null` on a token minted before it.
  final int? rat;

  const TokenTimes({required this.exp, this.sxp, this.rat});
}

/// Renew after a foreground request once the token is this old (or a third of
/// its life, if that is sooner): a busy user costs one call per five minutes,
/// the same cadence as the web keeper.
const int kRenewAfterSeconds = 5 * 60;

/// Decode a JWT's payload without verifying it, or `null` if it is not one.
Map<String, dynamic>? jwtPayloadOf(String token) {
  final parts = token.split('.');
  if (parts.length < 2 || parts[1].isEmpty) return null;
  try {
    final decoded = utf8.decode(
      base64Url.decode(base64Url.normalize(parts[1])),
    );
    final parsed = jsonDecode(decoded);
    return parsed is Map<String, dynamic> ? parsed : null;
  } catch (_) {
    return null;
  }
}

int? _seconds(Object? value) {
  if (value is int) return value;
  if (value is double && value.isFinite) return value.round();
  return null;
}

/// The scheduling claims of [token], or `null` when it carries no `exp`.
TokenTimes? readTokenTimes(String? token) {
  if (token == null) return null;
  final payload = jwtPayloadOf(token);
  final exp = _seconds(payload?['exp']);
  if (exp == null) return null;
  return TokenTimes(
    exp: exp,
    sxp: _seconds(payload?['sxp']),
    rat: _seconds(payload?['rat']),
  );
}

/// Local clock minus server clock, in seconds, measured as [token] arrives
/// ([nowMs] is the local receive time). 0 when the token has no `rat`.
int clockOffsetFor(String token, int nowMs) {
  final rat = readTokenTimes(token)?.rat;
  return rat == null ? 0 : (nowMs / 1000 - rat).round();
}

/// What the renewal does now. Pure.
class SessionState {
  /// Local epoch ms at which the current token expires.
  final int expiresAtMs;

  /// True when nothing can move [expiresAtMs]: it is the absolute deadline,
  /// or the server refused to renew this session.
  final bool isFinal;

  /// The token has expired: end the session on this phone.
  final bool expired;

  /// Renew now: the token is old enough to be worth a call and can be moved.
  final bool renew;

  const SessionState({
    required this.expiresAtMs,
    required this.isFinal,
    required this.expired,
    required this.renew,
  });
}

/// Decide what the renewal does now. Pure.
///
/// [offsetSeconds] is local minus server seconds ([clockOffsetFor]);
/// [tokenSeenAtMs] is the local epoch ms the current token arrived, which
/// stands in for its mint time on a token with no `rat`; [refused] says the
/// server refused to renew this session (`session_renewal_refused`).
SessionState sessionState({
  required TokenTimes times,
  required int offsetSeconds,
  required int nowMs,
  required int tokenSeenAtMs,
  required bool refused,
}) {
  int toLocalMs(int serverSeconds) => (serverSeconds + offsetSeconds) * 1000;
  final expiresAtMs = toLocalMs(times.exp);
  final sxp = times.sxp;
  final atDeadline = sxp != null && times.exp >= sxp;
  // A legacy token (no `sxp`) can still be renewed: the server derives its
  // deadline. Only a known deadline, or a refusal, makes the expiry final.
  final isFinal = refused || atDeadline;
  final remainingMs = expiresAtMs - nowMs;
  if (remainingMs <= 0) {
    return SessionState(
      expiresAtMs: expiresAtMs,
      isFinal: isFinal,
      expired: true,
      renew: false,
    );
  }
  final rat = times.rat;
  final mintedAtMs = rat != null ? toLocalMs(rat) : tokenSeenAtMs;
  final lifetimeMs = expiresAtMs - mintedAtMs;
  final renewAfterMs = lifetimeMs < 0
      ? 0
      : (kRenewAfterSeconds * 1000 < lifetimeMs ~/ 3
            ? kRenewAfterSeconds * 1000
            : lifetimeMs ~/ 3);
  // The token's age counts from its mint, not from when this process saw it:
  // a session restored 26 minutes into a token must not wait five more.
  final renew = !isFinal && nowMs - mintedAtMs >= renewAfterMs;
  return SessionState(
    expiresAtMs: expiresAtMs,
    isFinal: isFinal,
    expired: false,
    renew: renew,
  );
}
