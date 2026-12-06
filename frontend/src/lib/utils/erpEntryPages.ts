/**
 * The two public pages an ERP's own app directory links to (decisions §692).
 *
 * Intuit asks every production QuickBooks Online app for a **Disconnect URL**
 * (where QuickBooks sends a user who removed the app inside QuickBooks) and a
 * **Connect/Reconnect URL** (where it sends one who wants to connect it again).
 * Both are registered once, for the whole platform, so neither can name a
 * workspace: they live on the apex and must also work on any workspace host.
 *
 * - {@link QBO_DISCONNECTED_PATH} is static and signed-out: it says what the
 *   disconnect did and how to connect again. It reads nothing from its URL.
 *   Intuit may append `?realmId=…`; the page drops the query unread, because a
 *   public page that turned a company id into a workspace would tell anyone
 *   which QuickBooks companies use FeohLedger, and where.
 * - {@link QBO_CONNECT_PATH} decides nothing itself. On the apex
 *   `apexRoute` sends it to `/find-workspace`, which carries it to the chosen
 *   workspace's sign-in as `?next=`; on a workspace host `tenantHostRoute`
 *   signs the user in and then opens the ERP settings with the reconnect
 *   intent ({@link erpReconnectSettingsPath}). Both live in
 *   `tenantHostRoute.ts`, the one owner of the root layout's navigations.
 *
 * The connect itself is never started by a link: the settings panel checks
 * the saved connection and offers the Connect button, and the admin presses
 * it (decisions §336 binds a connect to the browser that started it; a link
 * that started one would be a one-click consent screen anyone could send).
 *
 * Pure — no `$app/*`, no store — so the node vitest config reaches it.
 */

/** The ERP these pages are for: its catalogue key. */
export const QBO_PROVIDER = 'quickbooks_online';

/** Intuit's Disconnect URL: a static, signed-out landing page. */
export const QBO_DISCONNECTED_PATH = '/erp/quickbooks/disconnected';

/** Intuit's Connect/Reconnect URL: find the workspace, sign in, open settings. */
export const QBO_CONNECT_PATH = '/erp/quickbooks/connect';

/** The `/organization` query parameter carrying the reconnect intent. */
export const ERP_RECONNECT_PARAM = 'erp_reconnect';

/** Public on every host, signed in or not: the root layout renders it
 *  standalone, ahead of the tenant probe and the auth wall. */
export function isPublicErpPage(path: string): boolean {
	return withoutTrailingSlash(path) === QBO_DISCONNECTED_PATH;
}

/** `path` is QuickBooks' Connect/Reconnect entry (a trailing slash a proxy or
 *  a person adds still counts). */
export function isErpConnectPage(path: string): boolean {
	return withoutTrailingSlash(path) === QBO_CONNECT_PATH;
}

function withoutTrailingSlash(path: string): string {
	return path.length > 1 ? path.replace(/\/+$/, '') : path;
}

/** The ERP settings section, asked to check and offer the reconnect of
 *  `provider`. */
export function erpReconnectSettingsPath(provider: string = QBO_PROVIDER): string {
	const query = new URLSearchParams({ section: 'erp', [ERP_RECONNECT_PARAM]: provider });
	return `/organization?${query.toString()}`;
}

/** The longest catalogue key the intent is read for; anything longer is not
 *  one, and is dropped rather than looked up. */
const PROVIDER_KEY = /^[a-z0-9_]{1,64}$/;

/** The reconnect intent's provider key, or null when there is none (or it is
 *  not shaped like a catalogue key). The panel still checks the key against
 *  the catalogue before acting on it. */
export function readReconnectIntent(params: Pick<URLSearchParams, 'get'>): string | null {
	const raw = params.get(ERP_RECONNECT_PARAM);
	return raw && PROVIDER_KEY.test(raw) ? raw : null;
}

/** `href` without the reconnect intent (path + query + hash, the shape
 *  SvelteKit's `replaceState` takes), or null when it carries none. */
export function withoutReconnectIntent(href: string): string | null {
	const url = new URL(href);
	if (!url.searchParams.has(ERP_RECONNECT_PARAM)) return null;
	url.searchParams.delete(ERP_RECONNECT_PARAM);
	return `${url.pathname}${url.search}${url.hash}`;
}
