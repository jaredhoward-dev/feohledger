/**
 * The session keeper's timing rules (decisions §681): renew only on the user's
 * own activity, warn before an idle expiry, warn earlier before an expiry no
 * renewal can move, end the session at expiry — all on the browser's clock,
 * corrected by the offset measured when the token arrived.
 */
import { describe, expect, it } from 'vitest';
import {
	FINAL_WARNING_SECONDS,
	IDLE_WARNING_SECONDS,
	RECENT_ACTIVITY_SECONDS,
	RENEW_AFTER_SECONDS,
	clockOffsetFor,
	formatCountdown,
	readTokenTimes,
	sessionState,
	type ClockInput,
	type TokenTimes,
	sessionHandleOf
} from './sessionClock';

const b64url = (o: unknown) =>
	btoa(JSON.stringify(o)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
const jwt = (claims: Record<string, unknown>) => `${b64url({ alg: 'HS256' })}.${b64url(claims)}.sig`;

const T0 = 1_800_000_000; // server seconds at mint
const IDLE = 30 * 60;
const times = (over: Partial<TokenTimes> = {}): TokenTimes => ({
	exp: T0 + IDLE,
	sxp: T0 + 12 * 3600,
	rat: T0,
	...over
});
/** Input for "now" `secondsAfterMint` seconds after the token was minted. */
function at(secondsAfterMint: number, over: Partial<ClockInput> = {}): ClockInput {
	return {
		times: times(),
		offsetSeconds: 0,
		nowMs: (T0 + secondsAfterMint) * 1000,
		lastActivityMs: null,
		tokenSeenAtMs: T0 * 1000,
		refused: false,
		...over
	};
}

describe('readTokenTimes', () => {
	it('reads exp, sxp and rat without verifying', () => {
		expect(readTokenTimes(jwt({ exp: 10, sxp: 20, rat: 5 }))).toEqual({ exp: 10, sxp: 20, rat: 5 });
	});
	it('reads a token minted before sxp / rat existed', () => {
		expect(readTokenTimes(jwt({ exp: 10 }))).toEqual({ exp: 10, sxp: null, rat: null });
	});
	it.each([null, '', 'not-a-jwt', 'a.%%%.c', jwt({ sub: 'x' }), jwt({ exp: 'soon' })])(
		'is null for %s',
		(token) => {
			expect(readTokenTimes(token as string | null)).toBeNull();
		}
	);
});

describe('sessionHandleOf', () => {
	it('is the same across a renewal and different for another session or account', () => {
		const first = jwt({ sub: 'u-1', jti: 's-1', exp: T0 + IDLE });
		const renewed = jwt({ sub: 'u-1', jti: 's-1', exp: T0 + 2 * IDLE, rat: T0 + 300 });
		expect(renewed).not.toBe(first);
		expect(sessionHandleOf(renewed)).toBe(sessionHandleOf(first));
		expect(sessionHandleOf(jwt({ sub: 'u-1', jti: 's-2' }))).not.toBe(sessionHandleOf(first));
		expect(sessionHandleOf(jwt({ sub: 'u-2', jti: 's-1' }))).not.toBe(sessionHandleOf(first));
	});

	it('is the token itself when it names no session, so two such never match', () => {
		const noJti = jwt({ sub: 'u-1' });
		expect(sessionHandleOf(noJti)).toBe(noJti);
		expect(sessionHandleOf(jwt({ jti: 's-1' }))).not.toBe(sessionHandleOf(jwt({ jti: 's-1', x: 1 })));
		expect(sessionHandleOf('not-a-jwt')).toBe('not-a-jwt');
	});
});

describe('clockOffsetFor', () => {
	it('is local receive time minus the server mint time', () => {
		expect(clockOffsetFor(jwt({ exp: T0 + 60, rat: T0 }), (T0 + 120) * 1000)).toBe(120);
		expect(clockOffsetFor(jwt({ exp: T0 + 60, rat: T0 }), (T0 - 90) * 1000)).toBe(-90);
	});
	it('is 0 when the token carries no mint time', () => {
		expect(clockOffsetFor(jwt({ exp: T0 }), 123_456)).toBe(0);
	});
});

describe('sessionState — renewal is driven by activity, not by time alone', () => {
	it('does not renew an idle session, however old its token', () => {
		for (const s of [RENEW_AFTER_SECONDS, IDLE - IDLE_WARNING_SECONDS - 1, IDLE - 1]) {
			expect(sessionState(at(s)).renew).toBe(false);
		}
	});

	it('renews once the token is old enough and the user is active now', () => {
		const justNow = (s: number) => (T0 + s - 5) * 1000;
		expect(
			sessionState(at(RENEW_AFTER_SECONDS - 1, { lastActivityMs: justNow(RENEW_AFTER_SECONDS - 1) }))
				.renew
		).toBe(false);
		expect(
			sessionState(at(RENEW_AFTER_SECONDS, { lastActivityMs: justNow(RENEW_AFTER_SECONDS) })).renew
		).toBe(true);
	});

	it('does not renew on stale input: the idle lock counts from the last input', () => {
		// A click at minute one, then silence. Renewing on it at minute five
		// would push the lock out to 35 minutes after that click.
		const stale = (T0 + 60) * 1000;
		expect(sessionState(at(RENEW_AFTER_SECONDS, { lastActivityMs: stale })).renew).toBe(false);
		expect(
			sessionState(at(RECENT_ACTIVITY_SECONDS + 61, { lastActivityMs: stale })).renew
		).toBe(false);
		expect(sessionState(at(IDLE - IDLE_WARNING_SECONDS, { lastActivityMs: stale })).warning).toBe(
			'idle'
		);
	});

	it('does not count activity from before this token arrived', () => {
		const before = (T0 - 10) * 1000;
		expect(sessionState(at(RENEW_AFTER_SECONDS * 2, { lastActivityMs: before })).renew).toBe(false);
	});

	it('times the token age from its mint, not from a page reload', () => {
		// Reloaded 26 minutes into the token; the user clicks a minute later.
		const reloaded = (T0 + 26 * 60) * 1000;
		const s = sessionState(
			at(27 * 60, { tokenSeenAtMs: reloaded, lastActivityMs: reloaded + 60_000 })
		);
		expect(s.renew).toBe(true);
		expect(s.warning).toBeNull();
	});

	it('renews a short-lived token after a third of its life', () => {
		const short = times({ exp: T0 + 6 * 60 });
		const active = (T0 + 2 * 60 - 1) * 1000;
		expect(sessionState(at(2 * 60, { times: short, lastActivityMs: active })).renew).toBe(true);
	});

	it('never renews a session at its absolute deadline or one the server refused', () => {
		const active = (T0 + 595) * 1000;
		const atDeadline = times({ sxp: T0 + IDLE });
		expect(sessionState(at(600, { times: atDeadline, lastActivityMs: active })).renew).toBe(false);
		expect(sessionState(at(600, { refused: true, lastActivityMs: active })).renew).toBe(false);
	});
});

describe('sessionState — warnings', () => {
	it('warns an idle user two minutes before the idle expiry, not before', () => {
		expect(sessionState(at(IDLE - IDLE_WARNING_SECONDS - 1)).warning).toBeNull();
		const s = sessionState(at(IDLE - IDLE_WARNING_SECONDS));
		expect(s.warning).toBe('idle');
		expect(s.expiresAtMs).toBe((T0 + IDLE) * 1000);
	});

	it('renews instead of warning a user who was active', () => {
		const s = sessionState(at(IDLE - 30, { lastActivityMs: (T0 + IDLE - 35) * 1000 }));
		expect(s.warning).toBeNull();
		expect(s.renew).toBe(true);
	});

	it('warns an active user whose renewals keep failing', () => {
		const s = sessionState(
			at(IDLE - 30, { lastActivityMs: (T0 + IDLE - 35) * 1000, renewFailing: true })
		);
		expect(s.warning).toBe('idle');
	});

	it('warns five minutes ahead of an expiry nothing can move', () => {
		const atDeadline = times({ sxp: T0 + IDLE });
		expect(sessionState(at(IDLE - FINAL_WARNING_SECONDS - 1, { times: atDeadline })).warning).toBeNull();
		expect(sessionState(at(IDLE - FINAL_WARNING_SECONDS, { times: atDeadline })).warning).toBe('final');
		expect(sessionState(at(IDLE - FINAL_WARNING_SECONDS, { refused: true })).warning).toBe('final');
	});

	it('treats a token without sxp as renewable (the server derives its deadline)', () => {
		const legacy = times({ sxp: null, rat: null });
		expect(sessionState(at(IDLE - 60, { times: legacy })).warning).toBe('idle');
	});
});

describe('sessionState — expiry', () => {
	it('expires at exp, and not a moment before', () => {
		expect(sessionState(at(IDLE - 1)).expired).toBe(false);
		expect(sessionState(at(IDLE)).expired).toBe(true);
	});

	it('times everything on the local clock, shifted by the measured offset', () => {
		// The laptop runs ten minutes fast: the server says "minted at T0", the
		// browser received it at T0 + 600 on its own clock.
		const offset = 600;
		const local = (s: number) => (T0 + offset + s) * 1000;
		const input = (s: number) => at(0, { nowMs: local(s), offsetSeconds: offset, tokenSeenAtMs: local(0) });
		expect(sessionState(input(IDLE - 1)).expired).toBe(false);
		expect(sessionState(input(IDLE - IDLE_WARNING_SECONDS)).warning).toBe('idle');
		expect(sessionState(input(IDLE)).expired).toBe(true);
	});
});

describe('formatCountdown', () => {
	it.each([
		[125_000, '2:05'],
		[60_000, '1:00'],
		[999, '0:01'],
		[0, '0:00'],
		[-5_000, '0:00']
	])('%i ms → %s', (ms, text) => {
		expect(formatCountdown(ms, 0)).toBe(text);
	});
});
