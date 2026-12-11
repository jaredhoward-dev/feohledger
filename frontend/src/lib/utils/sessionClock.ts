/**
 * When the signed-in session should renew, warn, or end — the pure half of the
 * session keeper (`stores/sessionKeeper.svelte.ts`, decisions §681).
 *
 * The backend mints each access token for one idle window (`exp`), under an
 * absolute deadline set at sign-in (`sxp`), and stamps the mint time (`rat`).
 * `POST /api/auth/session/renew` re-mints the same session for another idle
 * window, never past `sxp`. The client renews only on the user's own activity —
 * never on a timer alone, or an unattended screen would stay signed in for
 * the whole absolute limit — and warns shortly before the session ends.
 *
 * Every deadline here is in the BROWSER's clock: the server's `exp` / `sxp`
 * shifted by the offset measured when the token arrived (local receive time
 * minus `rat`), so a laptop whose clock is minutes off still warns on time.
 *
 * The claims are read, never verified — the server verifies every request.
 * Nothing here grants access; a wrong value only mistimes a prompt.
 */

/** The claims the keeper schedules on, in server epoch seconds. */
export interface TokenTimes {
	/** This token's expiry: the idle deadline. */
	exp: number;
	/** The session's absolute deadline, or `null` on a token minted before it. */
	sxp: number | null;
	/** When this token was minted, or `null` on a token minted before it. */
	rat: number | null;
}

/** Renew on activity once the token is this old (or a third of its life,
 *  if that is sooner): a busy user costs one call per five minutes. */
export const RENEW_AFTER_SECONDS = 5 * 60;
/** Warn this long before an idle expiry. WCAG 2.2.1 asks for at least 20 s. */
export const IDLE_WARNING_SECONDS = 2 * 60;
/** Warn this long before an expiry no renewal can move (the absolute limit, or
 *  a renewal the server refused): long enough to finish and save a form. */
export const FINAL_WARNING_SECONDS = 5 * 60;
/** Input counts toward a renewal only this soon after it happened (the
 *  keeper re-evaluates every 15 s and on every sampled input). Stale input
 *  must not renew: a click at minute one followed by silence would otherwise
 *  renew at minute five and stretch the idle lock to 35 minutes. */
export const RECENT_ACTIVITY_SECONDS = 20;

/** Decode a JWT's payload without verifying it, or `null` if it is not one. */
function payloadOf(token: string): Record<string, unknown> | null {
	const part = token.split('.')[1];
	if (!part) return null;
	try {
		const b64 = part.replace(/-/g, '+').replace(/_/g, '/');
		const padded = b64 + '='.repeat((4 - (b64.length % 4)) % 4);
		const parsed: unknown = JSON.parse(atob(padded));
		return parsed && typeof parsed === 'object' ? (parsed as Record<string, unknown>) : null;
	} catch {
		return null;
	}
}

/**
 * What stays the same about a session while its token is renewed: the account
 * (`sub`) and the session handle (`jti`), which `POST /api/auth/session/renew`
 * carries over to the token it issues. For remembering something "for this
 * sign-in" (the workspaces store) without forgetting it at every renewal. A
 * cache key only — nothing is verified here and nothing is granted by it. A
 * token that names neither is its own handle, so two such tokens never match.
 */
export function sessionHandleOf(token: string): string {
	const p = payloadOf(token);
	const sub = typeof p?.sub === 'string' ? p.sub : '';
	const jti = typeof p?.jti === 'string' ? p.jti : '';
	return sub && jti ? `${sub}:${jti}` : token;
}

const num = (v: unknown): number | null =>
	typeof v === 'number' && Number.isFinite(v) ? v : null;

/** The scheduling claims of `token`, or `null` when it carries no `exp`. */
export function readTokenTimes(token: string | null): TokenTimes | null {
	if (!token) return null;
	const p = payloadOf(token);
	const exp = num(p?.exp);
	if (exp === null) return null;
	return { exp, sxp: num(p?.sxp), rat: num(p?.rat) };
}

/** Local clock minus server clock, in seconds, measured as `token` arrives
 *  (`nowMs` is the local receive time). 0 when the token has no `rat`. */
export function clockOffsetFor(token: string, nowMs: number): number {
	const rat = readTokenTimes(token)?.rat ?? null;
	return rat === null ? 0 : Math.round(nowMs / 1000 - rat);
}

export type WarningKind = 'idle' | 'final';

export interface SessionState {
	/** Local epoch ms at which the current token expires. */
	expiresAtMs: number;
	/** True when nothing can move `expiresAtMs`: it is the absolute deadline,
	 *  or the server refused to renew this session. */
	final: boolean;
	/** The warning to show now, or `null`. */
	warning: WarningKind | null;
	/** The token has expired: end the session on this page. */
	expired: boolean;
	/** Renew now: the user was active since the token was minted and it is
	 *  old enough to be worth a call. */
	renew: boolean;
}

export interface ClockInput {
	times: TokenTimes;
	/** Local minus server seconds (`clockOffsetFor`). */
	offsetSeconds: number;
	nowMs: number;
	/** Local epoch ms of the user's last input, or `null` if none yet. */
	lastActivityMs: number | null;
	/** Local epoch ms the current token arrived (or the page loaded with it). */
	tokenSeenAtMs: number;
	/** The server refused to renew this session (`session_renewal_refused`). */
	refused: boolean;
	/** The last renewal attempt failed for another reason (the network, a
	 *  5xx): the user is warned as if idle, so a failing renewal can never
	 *  end the session without a prompt. */
	renewFailing?: boolean;
}

/** Decide what the keeper does now. Pure. */
export function sessionState(input: ClockInput): SessionState {
	const { times, offsetSeconds, nowMs, lastActivityMs, tokenSeenAtMs, refused } = input;
	const renewFailing = input.renewFailing ?? false;
	const toLocalMs = (serverSeconds: number) => (serverSeconds + offsetSeconds) * 1000;
	const expiresAtMs = toLocalMs(times.exp);
	const atDeadline = times.sxp !== null && times.exp >= times.sxp;
	// A legacy token (no `sxp`) can still be renewed: the server derives its
	// deadline. Only a known deadline, or a refusal, makes the expiry final.
	const final = refused || atDeadline;
	const remainingMs = expiresAtMs - nowMs;

	if (remainingMs <= 0) {
		return { expiresAtMs, final, warning: null, expired: true, renew: false };
	}

	const mintedAtMs = times.rat !== null ? toLocalMs(times.rat) : tokenSeenAtMs;
	const lifetimeMs = Math.max(expiresAtMs - mintedAtMs, 0);
	const renewAfterMs = Math.min(RENEW_AFTER_SECONDS * 1000, lifetimeMs / 3);
	// Recent input since THIS token arrived — input the last renewal already
	// answered does not count twice, and old input does not count at all, so
	// a session ends at most one idle window after its user's last input.
	const recentlyActive =
		lastActivityMs !== null &&
		lastActivityMs > Math.max(mintedAtMs, tokenSeenAtMs) &&
		nowMs - lastActivityMs <= RECENT_ACTIVITY_SECONDS * 1000;
	// The token's age counts from its mint, not from when this page saw it: a
	// page reloaded 26 minutes into a token must not wait five more minutes.
	const renew = !final && recentlyActive && nowMs - mintedAtMs >= renewAfterMs;

	let warning: WarningKind | null = null;
	if (final) {
		if (remainingMs <= FINAL_WARNING_SECONDS * 1000) warning = 'final';
	} else if (remainingMs <= IDLE_WARNING_SECONDS * 1000 && (!recentlyActive || renewFailing)) {
		// Activity this close to expiry renews instead (above) — only a user who
		// has stopped working, or whose renewal keeps failing, is asked.
		warning = 'idle';
	}
	return { expiresAtMs, final, warning, expired: false, renew };
}

/** `m:ss` until `targetMs`, never negative — the countdown in the warning. */
export function formatCountdown(targetMs: number, nowMs: number): string {
	const total = Math.max(0, Math.ceil((targetMs - nowMs) / 1000));
	const minutes = Math.floor(total / 60);
	const seconds = total % 60;
	return `${minutes}:${String(seconds).padStart(2, '0')}`;
}
