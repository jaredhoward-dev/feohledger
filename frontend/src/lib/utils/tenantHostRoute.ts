/**
 * Where the root layout sends a visitor on a workspace host — the one owner of
 * that decision.
 *
 * `/find-workspace` once made this decision a second time. On a workspace host
 * the page redirected itself to `/` from its own `onMount`, while the root
 * layout's auth wall — which runs as soon as the tenant probe resolves — sent a
 * signed-out visitor to `/login?next=/find-workspace`. Two `goto`s raced from
 * the same tick, and whichever SvelteKit settled last won: either `/` (then a
 * second hop to a bare `/login`), or a sign-in that, once completed, returned
 * the user to `/find-workspace` only for it to bounce them again. Now the page
 * makes no navigation of its own and this function answers for every path, so
 * there is exactly one navigation and it is decided once the tenant probe and
 * the stored token are both known (`hasTenant` is the readiness signal; the
 * token is read synchronously when the auth store is created).
 *
 * Pure — no `$app/*`, no store — so the node vitest config reaches it.
 */

import {
	nextFromParams,
	postLoginTarget,
	wantsResume,
	withNext
} from '#lib/utils/postLoginRedirect.ts';
import {
	QBO_CONNECT_PATH,
	erpReconnectSettingsPath,
	isErpConnectPage
} from '#lib/utils/erpEntryPages.ts';

/** "Find your workspace": a page for the apex only. */
export const FIND_WORKSPACE_PATH = '/find-workspace';

export interface TenantHostState {
	/** `page.url.pathname`. */
	path: string;
	/** `page.url.search`, carried through sign-in as `?next=`. */
	search: string;
	loggedIn: boolean;
	/** The account has been loaded (`auth.user` is set). */
	userLoaded: boolean;
	mustChangePassword: boolean;
}

export type TenantHostAction =
	| { kind: 'goto'; to: string }
	/** Signed in, account not loaded: start the load, navigate nowhere yet. */
	| { kind: 'loadUser' }
	| { kind: 'stay' };

/**
 * The action for a workspace host. Callers handle the portal and legal
 * subtrees before asking (they own their own routing).
 */
export function tenantHostRoute(s: TenantHostState): TenantHostAction {
	// A workspace host already IS a workspace: its sign-in is `/login`, and its
	// home is `/`. Never `?next=/find-workspace` — that would only send the user
	// back here after signing in.
	if (s.path === FIND_WORKSPACE_PATH) {
		return { kind: 'goto', to: s.loggedIn ? '/' : '/login' };
	}

	// The page asked for, carried through sign-in. The connect entry's query
	// is Intuit's (a realmId), not ours: never carried.
	const asked = isErpConnectPage(s.path) ? QBO_CONNECT_PATH : s.path + s.search;

	if (!s.loggedIn && !s.path.startsWith('/login')) {
		return { kind: 'goto', to: withNext('/login', asked) };
	}

	if (s.loggedIn && !s.userLoaded) return { kind: 'loadUser' };

	if (s.loggedIn && s.mustChangePassword && s.path !== '/change-password') {
		return { kind: 'goto', to: withNext('/change-password', asked) };
	}

	// The workspace switcher's link into a workspace this browser is already
	// signed in to (`/login?resume=1`, decisions §741): no form, straight
	// in. Nothing crosses from the workspace the visitor came from: a session
	// is stored per origin, so the one used here is this host's own. That
	// the account has loaded (`userLoaded`) does not show the session is for
	// this workspace, because the profile call does not read the workspace;
	// every workspace-scoped call does, and refuses a session issued for
	// another one, so a mismatched session opens nothing. The destination is
	// the validated same-origin `next`, else the dashboard. A bare `/login`
	// keeps showing the form: a signed-in visitor may be there to sign in as
	// someone else.
	if (s.loggedIn && s.path === '/login' && wantsResume(s.search)) {
		return {
			kind: 'goto',
			to: postLoginTarget(nextFromParams(new URLSearchParams(s.search)))
		};
	}

	// QuickBooks' Connect/Reconnect URL, signed in at last: the ERP settings,
	// asked to check the saved connection and offer the reconnect. The query
	// Intuit may add (a realmId) is not carried: the settings read the
	// connection from the server, never from a link (decisions §692).
	if (s.loggedIn && isErpConnectPage(s.path)) {
		return { kind: 'goto', to: erpReconnectSettingsPath() };
	}

	return { kind: 'stay' };
}

export type ApexAction = { kind: 'goto'; to: string } | { kind: 'stay' };

/**
 * Where the root layout sends a visitor on the platform apex, which has no
 * workspace and so no sign-in of its own. A `/login` (a bookmark, a typed URL,
 * a legal page's "Sign in") goes to "find your workspace"; QuickBooks'
 * Connect/Reconnect URL goes there too, carrying itself as `?next=` so the
 * workspace the visitor names signs them in and opens its ERP settings.
 */
export function apexRoute(path: string): ApexAction {
	if (path === '/login' || path.startsWith('/login/')) {
		return { kind: 'goto', to: FIND_WORKSPACE_PATH };
	}
	if (isErpConnectPage(path)) {
		return { kind: 'goto', to: withNext(FIND_WORKSPACE_PATH, QBO_CONNECT_PATH) };
	}
	return { kind: 'stay' };
}
