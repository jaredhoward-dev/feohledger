/**
 * The OAuth consent callback's return parameters, for every settings section
 * that connects by consent. The one callback (`backend/app/api/erp_oauth.py`)
 * sends the browser back to `/organization?section=<block>` with
 * `<block>_connected=<provider>` or `<block>_error=<code>` (the ERP also with
 * `erp_choose_company`). A panel reads them ONCE on mount, then strips them so
 * a reload or a shared link does not repeat the message.
 *
 * The ERP panel (`erpConnection.ts`) and the commerce panel (`commerce.ts`)
 * both read through here, each naming its own parameters.
 *
 * Pure: no `$app`, no fetch, so vitest can reach it.
 */

/** What the callback said: connected, waiting for a company pick, or refused. */
export type OAuthReturn =
	| { kind: 'connected'; provider: string }
	| { kind: 'choose'; provider: string }
	| { kind: 'error'; code: string }
	| null;

/** The names one section's callback return uses. */
export interface OAuthReturnNames {
	connected: string;
	error: string;
	/** The ERP's "pick a company" return (decisions §355); absent elsewhere. */
	choose?: string;
}

/** Bounded so a crafted URL can't put a paragraph into the status line. */
export const RETURN_PARAM_LIMIT = 64;

export function oauthReturnParamList(names: OAuthReturnNames): string[] {
	return [names.connected, names.error, ...(names.choose ? [names.choose] : [])];
}

/** The return the URL carries; an error wins over a success. */
export function readOAuthReturnParams(
	params: Pick<URLSearchParams, 'get'>,
	names: OAuthReturnNames
): OAuthReturn {
	const error = params.get(names.error);
	if (error) return { kind: 'error', code: error.slice(0, RETURN_PARAM_LIMIT) };
	const connected = params.get(names.connected);
	if (connected) return { kind: 'connected', provider: connected.slice(0, RETURN_PARAM_LIMIT) };
	const choose = names.choose ? params.get(names.choose) : null;
	if (choose) return { kind: 'choose', provider: choose.slice(0, RETURN_PARAM_LIMIT) };
	return null;
}

/**
 * `url` without `names`' parameters (path + query + hash, the shape
 * SvelteKit's `replaceState` takes), or null when it carries none of them.
 */
export function withoutOAuthReturnParams(
	url: Pick<URL, 'href'>,
	names: OAuthReturnNames
): string | null {
	const list = oauthReturnParamList(names);
	const next = new URL(url.href);
	if (!list.some((p) => next.searchParams.has(p))) return null;
	for (const p of list) next.searchParams.delete(p);
	return `${next.pathname}${next.search}${next.hash}`;
}
