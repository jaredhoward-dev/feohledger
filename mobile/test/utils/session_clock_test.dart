// The pure half of the phone's session renewal (decisions §681, §779): when a
// foreground request should renew the token, and when a token has run out.
// Twin of the web's `frontend/src/lib/utils/sessionClock.test.ts`.
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';

import 'package:feohledger_mobile/utils/session_clock.dart';

String jwt(Map<String, Object?> payload) {
  String part(Object o) =>
      base64Url.encode(utf8.encode(jsonEncode(o))).replaceAll('=', '');
  return '${part({'alg': 'HS256', 'typ': 'JWT'})}.${part(payload)}.sig';
}

const t0 = 1_800_000_000; // server epoch seconds at mint
const idle = 30 * 60;
const absolute = 12 * 60 * 60;

SessionState stateAt(
  int ageSeconds, {
  TokenTimes times = const TokenTimes(
    exp: t0 + idle,
    sxp: t0 + absolute,
    rat: t0,
  ),
  int offsetSeconds = 0,
  int? tokenSeenAtMs,
  bool refused = false,
}) => sessionState(
  times: times,
  offsetSeconds: offsetSeconds,
  nowMs: (t0 + offsetSeconds + ageSeconds) * 1000,
  tokenSeenAtMs: tokenSeenAtMs ?? (t0 + offsetSeconds) * 1000,
  refused: refused,
);

void main() {
  group('readTokenTimes', () {
    test('reads exp, sxp and rat from the payload', () {
      final times = readTokenTimes(
        jwt({'exp': t0 + idle, 'sxp': t0 + absolute, 'rat': t0}),
      );
      expect(times?.exp, t0 + idle);
      expect(times?.sxp, t0 + absolute);
      expect(times?.rat, t0);
    });

    test('a legacy token carries neither sxp nor rat', () {
      final times = readTokenTimes(jwt({'exp': t0 + idle}));
      expect(times?.exp, t0 + idle);
      expect(times?.sxp, isNull);
      expect(times?.rat, isNull);
    });

    test('no exp, not a JWT, or no token: nothing to schedule', () {
      expect(readTokenTimes(jwt({'sub': 'u'})), isNull);
      expect(readTokenTimes('not-a-jwt'), isNull);
      expect(readTokenTimes('a.%%%.c'), isNull);
      expect(readTokenTimes(null), isNull);
    });
  });

  group('clockOffsetFor', () {
    test('is local receive time minus rat', () {
      final token = jwt({'exp': t0 + idle, 'rat': t0});
      expect(clockOffsetFor(token, (t0 + 90) * 1000), 90);
      expect(clockOffsetFor(token, (t0 - 120) * 1000), -120);
    });

    test('is 0 for a token with no rat', () {
      expect(clockOffsetFor(jwt({'exp': t0 + idle}), (t0 + 90) * 1000), 0);
    });
  });

  group('token-age thresholds', () {
    test('no renewal before the token is five minutes old', () {
      expect(stateAt(0).renew, isFalse);
      expect(stateAt(5 * 60 - 1).renew, isFalse);
    });

    test('renews from five minutes on', () {
      expect(stateAt(5 * 60).renew, isTrue);
      expect(stateAt(29 * 60).renew, isTrue);
    });

    test('a short-lived token renews at a third of its life', () {
      const times = TokenTimes(exp: t0 + 6 * 60, sxp: t0 + absolute, rat: t0);
      expect(stateAt(2 * 60 - 1, times: times).renew, isFalse);
      expect(stateAt(2 * 60, times: times).renew, isTrue);
    });

    test('expired at exp: no renewal, the session ends', () {
      final atExp = stateAt(idle);
      expect(atExp.expired, isTrue);
      expect(atExp.renew, isFalse);
      expect(stateAt(idle - 1).expired, isFalse);
    });

    test('deadlines are on the phone clock, shifted by the offset', () {
      // The phone runs 10 minutes fast: the token expires 10 minutes later
      // on its own clock, and its age still counts from the mint.
      final s = stateAt(5 * 60, offsetSeconds: 600);
      expect(s.renew, isTrue);
      expect(s.expiresAtMs, (t0 + idle + 600) * 1000);
    });
  });

  group('rat edges', () {
    test('without rat, age counts from when the phone saw the token', () {
      const legacy = TokenTimes(exp: t0 + idle, sxp: t0 + absolute);
      final seenAt = (t0 + 60) * 1000;
      expect(
        stateAt(6 * 60 - 1, times: legacy, tokenSeenAtMs: seenAt).renew,
        isFalse,
      );
      expect(
        stateAt(6 * 60, times: legacy, tokenSeenAtMs: seenAt).renew,
        isTrue,
      );
    });

    test(
      'with rat, a restored token is aged from its mint, not its restore',
      () {
        // Restored 26 minutes into its life: the next request renews at once.
        final s = stateAt(26 * 60, tokenSeenAtMs: (t0 + 26 * 60) * 1000);
        expect(s.renew, isTrue);
      },
    );
  });

  group('sxp edges', () {
    test('a token whose exp has reached sxp is final and never renews', () {
      const atDeadline = TokenTimes(exp: t0 + idle, sxp: t0 + idle, rat: t0);
      final s = stateAt(10 * 60, times: atDeadline);
      expect(s.isFinal, isTrue);
      expect(s.renew, isFalse);
    });

    test('one second short of sxp is still renewable', () {
      const near = TokenTimes(exp: t0 + idle, sxp: t0 + idle + 1, rat: t0);
      final s = stateAt(10 * 60, times: near);
      expect(s.isFinal, isFalse);
      expect(s.renew, isTrue);
    });

    test('a legacy token with no sxp can still renew', () {
      const legacy = TokenTimes(exp: t0 + idle, rat: t0);
      final s = stateAt(10 * 60, times: legacy);
      expect(s.isFinal, isFalse);
      expect(s.renew, isTrue);
    });
  });

  test('a refused session is final, never renews, and is not yet expired', () {
    final s = stateAt(10 * 60, refused: true);
    expect(s.isFinal, isTrue);
    expect(s.renew, isFalse);
    expect(s.expired, isFalse);
  });
}
