import { goto } from '$app/navigation';

/**
 * The bounce to a sign-in page once a session has ended, shared by both
 * clients of the backend: `#lib/api.ts` (employee, to `/login`, decisions
 * §783) and `#lib/portalApi.ts` (supplier, to `/portal/login`, §782). Each
 * client's one instance is also its session keeper's way out at an idle or
 * 12-hour expiry (`stores/sessionKeeper.svelte.ts` `endHere`, §785), so a
 * keeper expiry and a 401 landing together navigate once.
 *
 * A client-side navigation, not a document load. The refusal that ends a
 * session arrives on a background call: a poll, a page's own load, the session
 * keeper's renewal. A document load fired from there (`window.location.href =
 * …`, as both clients once did) cancels whatever navigation the browser
 * already has in flight, so a page whose session went bad aborted the very
 * load it was in the middle of (`net::ERR_ABORTED`, PR #868). The keeper's
 * own expiry, fired by its tick, did the same until §785. A SvelteKit
 * `goto` changes the route inside the running app, and so never aborts a
 * navigation it did not start. `replace`, because the page the session died
 * on is no place to come Back to: it would only bounce again.
 *
 * Once per ended session: every call still in flight on that page answers 401
 * too, and each would otherwise queue a navigation of its own. So nothing
 * starts while a bounce is in flight, and nothing starts once the page is the
 * sign-in page itself (`signInPage`, matched exactly) — a refusal landing
 * after the bounce arrived has nowhere further to send anyone (and would only
 * nest the sign-in page in `next`). Pages under it (the employee MFA step, an
 * SSO callback whose new token is refused) still bounce, to reach the form. A
 * later expiry, after the user signs in again, bounces as the first did.
 *
 * Signing the account out of the app's state is the layout's job once the
 * sign-in page is reached (`auth.forgetEndedSession` /
 * `portalAuth.forgetEndedSession`), not this function's: here the session's
 * page may still be on screen, and an unsaved-changes guard
 * (`stores/unsavedChanges.svelte.ts`) can hold the navigation so the reader
 * keeps their edits. A full reload used to reset every store as a side
 * effect; now the next sign-in in this document opens the app as a fresh
 * document instead (`auth.openApp` / `portalAuth.openApp`).
 *
 * `goto` is the SvelteKit router's, and it refuses (rejects) where there is no
 * started router to navigate with — a call made before the app has mounted, or
 * a route chunk a newer deploy has removed. Only then does this fall back to a
 * document load, `location.replace`: nothing of the app is running to abort,
 * and the user must still reach sign-in rather than sit on a dead session.
 */
export function createSignInBounce(signInPage: string): (path: string) => void {
	let bounce: Promise<void> | null = null;
	return (path: string) => {
		if (bounce || window.location.pathname === signInPage) return;
		bounce = goto(path, { replace: true })
			.catch(() => window.location.replace(path))
			.finally(() => {
				bounce = null;
			});
	};
}

/**
 * Whether `path` (an API path, query allowed) is one of `endpoints`: the
 * requests that sign someone in. Their 401 answers the credentials sent in
 * the body — a wrong password, a stale MFA challenge — never the stored
 * session, so a client must not read it as a session expiry even when a stale
 * token rode along on the request: doing so cleared the token, bounced, and
 * hid the form's own error behind a generic "Unauthorized".
 */
export function isSignInRequest(path: string, endpoints: readonly string[]): boolean {
	const bare = path.split('?', 1)[0];
	return endpoints.includes(bare);
}

/**
 * Whether a layout should sign its app state out of an ended session
 * (`auth.forgetEndedSession` / `portalAuth.forgetEndedSession`, each a no-op
 * unless the state still reads signed in with no token stored) on arriving at
 * `path`, having last been at `previousPath` (`null` on the first run).
 *
 * On a sign-in page, always: the bounce has arrived. Anywhere else, only once
 * the route has changed. An unsaved-changes guard can cancel the bounce (the
 * reader chose Stay), and the page the session ended on then stays mounted,
 * signed in, so its edits can still be copied out; signing it out there would
 * unmount exactly what the guard is protecting. But once the reader leaves
 * that page for any other, nothing is left to protect, and a state still
 * signed in with no token would sit on a page where every call is refused
 * anonymously and nothing bounces again. Signing it out there hands the page
 * to the layout's own auth wall, which carries it to sign-in as `?next=`.
 */
export function forgetsEndedSessionAt(
	path: string,
	previousPath: string | null,
	isSignInPage: (pathname: string) => boolean
): boolean {
	if (isSignInPage(path)) return true;
	return previousPath !== null && previousPath !== path;
}
