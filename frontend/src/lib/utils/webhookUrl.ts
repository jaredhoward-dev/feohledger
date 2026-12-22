/**
 * The per-tenant inbound webhook URL a tenant registers at its provider:
 * the payment processor's (`POST /api/payments/webhook/{tenant_slug}/{provider}`)
 * and the card issuer's (`POST /api/cards/webhook/{tenant_slug}/{provider}`,
 * decisions §830). One builder for both panels (decisions §842).
 *
 * The provider calls the API, not the web app, so the origin is the API's:
 * `apiBase` is `getApiBase()` (the platform API on a platform host, `''` on a
 * vanity domain, where the API is same-origin and `pageOrigin` stands in).
 * The tenant is named by the path, never by a sub-domain of the host.
 *
 * Returns `''` while the slug or provider is not known yet, so a caller
 * renders nothing instead of a URL that would register the wrong route.
 */
export type WebhookFamily = 'payments' | 'cards';

export function tenantWebhookUrl(
	apiBase: string,
	pageOrigin: string,
	family: WebhookFamily,
	slug: string,
	provider: string
): string {
	const origin = (apiBase || pageOrigin).replace(/\/+$/, '');
	if (!origin || !slug || !provider) return '';
	return `${origin}/api/${family}/webhook/${encodeURIComponent(slug)}/${encodeURIComponent(provider)}`;
}
