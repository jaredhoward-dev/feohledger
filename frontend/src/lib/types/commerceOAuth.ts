/**
 * The commerce OAuth consent's return and reconnect state (decisions §596,
 * §605). Its own module, apart from `commerce.ts`, because its sentences live
 * in the settings catalogue slice, which only the organisation settings panel
 * loads; the goods-receipt page reaches `commerce.ts` without it
 * (`src/lib/i18n/slices.test.ts`).
 *
 * Pure: no `$app`, no fetch, so vitest can reach it.
 */
import type { MessageKey } from '#lib/i18n/messages.ts';
import type { StoredCommerceConfig } from '#lib/types/commerce.ts';
import {
	readOAuthReturnParams,
	withoutOAuthReturnParams,
	type OAuthReturn,
	type OAuthReturnNames
} from '#lib/types/oauthReturn.ts';

// --------------------------------------------------------------------------- //
// OAuth consent: the callback's return and the reconnect state (decisions §596, §605)
// --------------------------------------------------------------------------- //

/** The parameters the shared OAuth callback returns a commerce consent with. */
const COMMERCE_OAUTH_RETURN: OAuthReturnNames = {
	connected: 'commerce_connected',
	error: 'commerce_error'
};

/** `?commerce_connected=` / `?commerce_error=`, or null. */
export function readCommerceOAuthReturn(params: Pick<URLSearchParams, 'get'>): OAuthReturn {
	return readOAuthReturnParams(params, COMMERCE_OAUTH_RETURN);
}

/** `url` without the commerce return parameters, or null when it has none. */
export function withoutCommerceOAuthReturn(url: Pick<URL, 'href'>): string | null {
	return withoutOAuthReturnParams(url, COMMERCE_OAUTH_RETURN);
}

/**
 * The callback's `commerce_error` codes an admin can act on, each with its own
 * sentence (`backend/app/api/commerce.py::complete_oauth_connect` and the
 * callback's state refusals). Any other code (`missing_code`,
 * `unknown_provider`, `invalid_state`, one this build does not know) reads as
 * the generic sentence naming the code.
 */
export const COMMERCE_OAUTH_ERROR_KEYS = {
	state_expired: 'org.commerce.oauth.error.stateExpired',
	access_denied: 'org.commerce.oauth.error.accessDenied',
	browser_mismatch: 'org.commerce.oauth.error.browserMismatch',
	not_authorized: 'org.commerce.oauth.error.notAuthorized',
	provider_unavailable: 'org.commerce.oauth.error.providerUnavailable',
	token_exchange_failed: 'org.commerce.oauth.error.tokenExchangeFailed',
	no_external_tenant: 'org.commerce.oauth.error.noExternalTenant',
	already_linked: 'org.commerce.oauth.error.alreadyLinked',
	connection_not_saved: 'org.commerce.oauth.error.connectionNotSaved'
} as const satisfies Record<string, MessageKey>;

export function commerceOAuthErrorKey(code: string): MessageKey | null {
	return Object.hasOwn(COMMERCE_OAUTH_ERROR_KEYS, code)
		? COMMERCE_OAUTH_ERROR_KEYS[code as keyof typeof COMMERCE_OAUTH_ERROR_KEYS]
		: null;
}

/** Where the stored platform's OAuth consent stands. A key-based connection
 *  (no `oauth`) is `none`. */
export type CommerceOAuthState = 'connected' | 'needs_reconnect' | 'none';

export function commerceOAuthState(
	stored: StoredCommerceConfig | null | undefined
): CommerceOAuthState {
	const oauth = stored?.provider ? stored.oauth : undefined;
	if (!oauth || typeof oauth !== 'object') return 'none';
	if (oauth.needs_reconnect) return 'needs_reconnect';
	return oauth.connected ? 'connected' : 'none';
}

type Translate = (key: MessageKey, params?: Record<string, string | number>) => string;

/**
 * The status-line sentence for the callback's return, or '' for none.
 * `platformName` names the platform a success is about, when the catalogue
 * knows it (else the generic "your commerce platform").
 */
export function commerceOAuthReturnText(
	ret: OAuthReturn,
	platformName: string | null,
	t: Translate
): string {
	if (!ret || ret.kind === 'choose') return '';
	if (ret.kind === 'connected') {
		const platform = platformName ?? t('org.commerce.oauth.yourPlatform');
		return t('org.commerce.oauth.returnConnected', { platform });
	}
	// An error does not say which platform it was for, so it names none.
	const key = commerceOAuthErrorKey(ret.code);
	return key ? t(key) : t('org.commerce.oauth.returnError', { code: ret.code });
}
