/**
 * The supplier portal's session keeper (decisions §780): the employee keeper
 * (`sessionKeeper.svelte.ts`, §681) built over the portal's own client — the
 * `portal_auth_token`, `POST /api/portal/auth/session/renew` through
 * `portalApi` (tenant header; a 401 clears the token, bounces to the sign-in
 * and throws `ApiError` status 401, §782), and `/portal/login` with `?next=`
 * naming the page an ended session was on, reached through `portalApi`'s own
 * once-only client-side bounce (§783, §785). Same timing, same
 * warnings, same `session_renewal_refused` handling; only the surface differs.
 * The portal layout starts it while a supplier is signed in.
 */
import {
	bounceToPortalLogin,
	clearPortalToken,
	getPortalToken,
	getPortalTokenClockOffset,
	PORTAL_TOKEN_KEY,
	portalApi,
	setPortalToken
} from '#lib/portalApi.ts';
import { portalLoginPath } from '#lib/utils/postLoginRedirect.ts';
import { createSessionKeeper } from '#lib/stores/sessionKeeper.svelte.ts';

/** `/portal/login`, returning to `next` when it is a portal page — the same
 *  path `portalApi` bounces a refused token to. The portal's sign-in page shows
 *  no idle notice, so both reasons land on the same page. */
export { portalLoginPath };

export const portalSessionKeeper = createSessionKeeper({
	renewPath: '/api/portal/auth/session/renew',
	tokenStorageKey: PORTAL_TOKEN_KEY,
	getToken: getPortalToken,
	setToken: setPortalToken,
	clearToken: clearPortalToken,
	getClockOffset: getPortalTokenClockOffset,
	post: (path, body) => portalApi.post(path, body),
	loginPath: (_reason, next) => portalLoginPath(next),
	bounce: (path) => bounceToPortalLogin(path)
});
