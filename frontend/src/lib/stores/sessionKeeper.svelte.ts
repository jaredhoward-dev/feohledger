/**
 * Keeps the signed-in session alive while its user works, and ends it on this
 * page when they have stopped (decisions §681).
 *
 * The backend's access token lives one idle window; `POST /api/auth/session/renew`
 * re-mints the same session for another, never past the absolute deadline set
 * at sign-in. This store:
 *
 * - **renews on the user's own input** (pointer, keys, wheel, touch) — never on
 *   a timer alone, so an unattended screen still locks after the idle window;
 * - **warns before an idle expiry** with a "Stay signed in" action (the
 *   `SessionExpiryDialog` in the root layout), and before an expiry nothing can
 *   move (the absolute limit, or a renewal the server refused because the
 *   workspace's sign-in rules changed) so a half-filled form can be saved;
 * - **ends the session on this page at expiry**: token cleared, then `/login`
 *   with `?next=` naming this page, so signing in again returns the user to
 *   it. That navigation is the client's own once-only sign-in bounce
 *   (`api/signInBounce.ts`, decisions §783, §785): a client-side `goto`, so it
 *   never cancels a navigation the browser already has in flight, and the
 *   one bounce a 401 in the same moment would also start. A page holding
 *   unsaved edits (`guardUnsavedChanges`) holds it in the app's own
 *   unsaved-changes dialog; the layout signs the app state out on arrival at
 *   sign-in (`auth.forgetEndedSession`).
 *
 * The timing decisions are pure (`utils/sessionClock.ts`); this file holds the
 * listeners, the one interval that re-evaluates them, and the network call.
 * Several tabs share the one stored token: a renewal in any tab moves every
 * tab's deadline, because each re-reads the token on every evaluation.
 *
 * One implementation, two sign-in surfaces (decisions §780): the keeper is
 * built by `createSessionKeeper` over a `SessionKeeperClient` — where the token
 * is stored, which client posts the renewal and to which URL, and where an
 * ended session signs in again. `sessionKeeper` below is the employee app's;
 * the supplier portal's is `portalSessionKeeper.svelte.ts`, over `portalApi`
 * and `POST /api/portal/auth/session/renew`.
 */
import {
	api,
	ApiError,
	bounceToLogin,
	clearToken,
	getToken,
	getTokenClockOffset,
	setToken
} from '#lib/api.ts';
import { loginPathFor } from '#lib/api/sessionRejection.ts';
import {
	readTokenTimes,
	sessionState,
	type WarningKind
} from '#lib/utils/sessionClock.ts';

/** `backend/app/api/refusals.py::SESSION_RENEWAL_REFUSED`. */
export const SESSION_RENEWAL_REFUSED = 'session_renewal_refused';

/** How often the state is re-evaluated. A countdown re-renders on its own. */
const TICK_MS = 15_000;
/** Input is sampled at most this often; a held key is one event, not hundreds. */
const ACTIVITY_SAMPLE_MS = 1_000;
/** A failed renewal (the network, a 5xx) is retried no sooner than this. */
const RETRY_AFTER_MS = 30_000;
const ACTIVITY_EVENTS = ['pointerdown', 'keydown', 'wheel', 'touchstart'] as const;

export interface SessionWarning {
	kind: WarningKind;
	/** Local epoch ms at which the session ends. */
	endsAtMs: number;
}

/** What a keeper needs from its sign-in surface. */
export interface SessionKeeperClient {
	/** The renewal endpoint, e.g. `/api/auth/session/renew`. */
	renewPath: string;
	/** The storage key the token lives under, so a renewal in another tab
	 *  (a `storage` event on this key) is picked up at once. */
	tokenStorageKey: string;
	getToken(): string | null;
	setToken(token: string): void;
	clearToken(): void;
	/** Seconds the local clock runs ahead of the server's (0 when unknown). */
	getClockOffset(): number;
	/** POST through the surface's own client: it adds the token and tenant
	 *  headers, ends the session on a 401, and throws `ApiError` otherwise. */
	post<T>(path: string, body: unknown): Promise<T>;
	/** Where an ended session signs in again, returning to `next`. */
	loginPath(reason: 'idle' | 'expired', next: string): string;
	/** Go to that sign-in path: the surface client's own once-only bounce
	 *  (`api/signInBounce.ts`), the one its 401s take, so a keeper expiry and
	 *  a refused call in the same moment navigate once between them. */
	bounce(path: string): void;
}

export interface SessionKeeper {
	readonly warning: SessionWarning | null;
	readonly renewing: boolean;
	readonly renewError: boolean;
	start(): void;
	stop(): void;
	staySignedIn(): Promise<void>;
	acknowledgeFinal(): void;
}

/** Build a keeper over one sign-in surface's client. Each keeper holds its
 *  own state; a layout starts the one its surface signed in to. */
export function createSessionKeeper(client: SessionKeeperClient): SessionKeeper {
	let warning = $state<SessionWarning | null>(null);
	/** The `final` warning the user dismissed, by deadline: asked once, not every tick. */
	let dismissedFinalAt: number | null = null;
	let renewing = $state(false);
	let renewError = $state(false);

	let running = false;
	let interval: ReturnType<typeof setInterval> | null = null;
	let lastActivityMs: number | null = null;
	let lastSampleMs = 0;
	/** The token the state below was measured against. */
	let seenToken: string | null = null;
	let tokenSeenAtMs = 0;
	/** The server refused to renew THIS token's session. */
	let refusedToken: string | null = null;
	let lastFailureMs: number | null = null;
	let inFlight: Promise<boolean> | null = null;

	function noteActivity(): void {
		// While the idle warning is up, only the dialog's own answers renew
		// (`staySignedIn`: its button, Escape, the backdrop). Treating any input as
		// the answer renewed on the very pointerdown that was aimed at "Sign out"
		// and unmounted the dialog under the press, so the click never landed and
		// "Sign out" kept the session alive; a Tab to reach a button did the same.
		if (warning?.kind === 'idle') return;
		const now = Date.now();
		if (now - lastSampleMs < ACTIVITY_SAMPLE_MS) return;
		lastSampleMs = now;
		lastActivityMs = now;
		evaluate();
	}

	/** Clear the stored session and go to sign-in, coming back here after.
	 *  `idle` says "signed out after inactivity" on the sign-in page; a session
	 *  that hit a limit no renewal could move, or whose renewals kept failing,
	 *  ends with the plain `expired` instead — the inactivity sentence would be
	 *  false there.
	 *
	 *  A client-side bounce, not a document load (decisions §785): the keeper's
	 *  tick can fire while the user's own click is mid-navigation, and setting
	 *  `window.location` there cancelled it (the race #868 met on a 401). An
	 *  unsaved-changes guard can hold the bounce; if the reader stays, the page
	 *  stays mounted with the token gone, as after a 401's bounce. */
	function endHere(reason: 'idle' | 'expired' = 'idle'): void {
		stop();
		client.clearToken();
		warning = null;
		client.bounce(client.loginPath(reason, window.location.pathname + window.location.search));
	}

	/**
	 * Renew now. Resolves true when a new token is stored. A 401 is the session
	 * already over — `api.ts` clears it and goes to `/login` itself; a coded
	 * refusal marks this session final (warned before it ends); anything else
	 * is retried on the next evaluation after `RETRY_AFTER_MS`.
	 */
	function renew(): Promise<boolean> {
		if (inFlight) return inFlight;
		const presented = client.getToken();
		if (!presented) return Promise.resolve(false);
		renewing = true;
		inFlight = (async () => {
			try {
				const res = await client.post<{ access_token: string }>(client.renewPath, {});
				// Another tab may have signed out (or in as someone else) meanwhile.
				if (client.getToken() !== presented) return false;
				client.setToken(res.access_token);
				lastFailureMs = null;
				renewError = false;
				evaluate();
				return true;
			} catch (err) {
				if (err instanceof ApiError && err.code === SESSION_RENEWAL_REFUSED) {
					refusedToken = presented;
				} else if (!(err instanceof ApiError && err.status === 401)) {
					lastFailureMs = Date.now();
					renewError = true;
				}
				evaluate();
				return false;
			} finally {
				renewing = false;
				inFlight = null;
			}
		})();
		return inFlight;
	}

	function evaluate(): void {
		if (!running) return;
		const token = client.getToken();
		const times = readTokenTimes(token);
		if (!token || !times) {
			// Signed out (here or in another tab): the layout's auth wall takes over.
			warning = null;
			return;
		}
		const now = Date.now();
		if (token !== seenToken) {
			seenToken = token;
			tokenSeenAtMs = now;
			renewError = false;
			lastFailureMs = null;
			dismissedFinalAt = null;
		}
		const state = sessionState({
			times,
			offsetSeconds: client.getClockOffset(),
			nowMs: now,
			lastActivityMs,
			tokenSeenAtMs,
			refused: refusedToken === token,
			renewFailing: lastFailureMs !== null
		});
		if (state.expired) {
			endHere(state.final || lastFailureMs !== null ? 'expired' : 'idle');
			return;
		}
		const mayRetry = lastFailureMs === null || now - lastFailureMs >= RETRY_AFTER_MS;
		if (state.renew && mayRetry && !inFlight) void renew();

		if (state.warning === 'final' && dismissedFinalAt === state.expiresAtMs) {
			warning = null;
		} else if (state.warning) {
			warning = { kind: state.warning, endsAtMs: state.expiresAtMs };
		} else {
			warning = null;
		}
	}

	function onStorage(e: StorageEvent): void {
		if (e.key === null || e.key === client.tokenStorageKey) evaluate();
	}

	function onVisible(): void {
		// A tab coming back from the background (a sleeping laptop) catches up at
		// once rather than at its next tick — an expired session ends before the
		// stale page can be read.
		if (document.visibilityState === 'visible') evaluate();
	}

	/** Start keeping the session. Idempotent; the layout calls it while signed in. */
	function start(): void {
		if (running || typeof window === 'undefined') return;
		running = true;
		for (const type of ACTIVITY_EVENTS) {
			window.addEventListener(type, noteActivity, { capture: true, passive: true });
		}
		window.addEventListener('storage', onStorage);
		document.addEventListener('visibilitychange', onVisible);
		interval = setInterval(evaluate, TICK_MS);
		evaluate();
	}

	/** Stop: signed out, or on a page of the other sign-in surface. */
	function stop(): void {
		if (!running) return;
		running = false;
		for (const type of ACTIVITY_EVENTS) {
			window.removeEventListener(type, noteActivity, { capture: true });
		}
		window.removeEventListener('storage', onStorage);
		document.removeEventListener('visibilitychange', onVisible);
		if (interval) clearInterval(interval);
		interval = null;
		warning = null;
		lastActivityMs = null;
		seenToken = null;
		refusedToken = null;
		lastFailureMs = null;
		renewError = false;
	}

	return {
		get warning(): SessionWarning | null {
			return warning;
		},
		get renewing(): boolean {
			return renewing;
		},
		/** The last renewal failed for a reason other than the session ending. */
		get renewError(): boolean {
			return renewError;
		},
		start,
		stop,
		/** "Stay signed in": renew now, whatever the token's age. */
		async staySignedIn(): Promise<void> {
			lastActivityMs = Date.now();
			await renew();
		},
		/** Dismiss the final warning; it is not shown again for this deadline. */
		acknowledgeFinal(): void {
			if (warning?.kind === 'final') dismissedFinalAt = warning.endsAtMs;
			warning = null;
		}
	};
}

/** The employee app's keeper: `#lib/api.ts`'s token, `POST /api/auth/session/renew`,
 *  `/login` through `api.ts`'s own bounce. Unchanged in behaviour by the
 *  parameterisation (§780). */
export const sessionKeeper = createSessionKeeper({
	renewPath: '/api/auth/session/renew',
	tokenStorageKey: 'auth_token',
	getToken,
	setToken,
	clearToken,
	getClockOffset: getTokenClockOffset,
	post: (path, body) => api.post(path, body),
	loginPath: (reason, next) => loginPathFor(reason, next),
	// Read at the call, not here: the shared `/login` bounce lives in `api.ts`.
	bounce: (path) => bounceToLogin(path)
});
