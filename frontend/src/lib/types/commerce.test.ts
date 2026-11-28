import { describe, expect, it } from 'vitest';
import { en } from '#lib/i18n/locales/en.ts';
import { enSettings } from '#lib/i18n/locales/settings/en.ts';
import {
	buildCommercePayload,
	buildCommerceSecretUpdate,
	buildCommerceTestPayload,
	COMMERCE_SYNC_REASON_KEYS,
	COMMERCE_SYNC_STATUS_KEYS,
	commerceDestinationChanged,
	commerceSecretIsSaved,
	initialCommerceValues,
	missingCommerceFields,
	syncReasonKey,
	type CommerceProvider
} from './commerce';
import {
	COMMERCE_OAUTH_ERROR_KEYS,
	commerceOAuthErrorKey,
	commerceOAuthReturnText,
	commerceOAuthState,
	readCommerceOAuthReturn,
	withoutCommerceOAuthReturn
} from './commerceOAuth';

const shop: CommerceProvider = {
	key: 'shopx',
	label: 'Shop X',
	auth: 'credentials',
	regions: [],
	docs_url: 'https://example.invalid',
	supports_fractional_quantities: false,
	available: true,
	fields: [
		{
			name: 'shop_domain',
			label_key: 'org.commerce.field.shop_domain',
			secret: false,
			required: true,
			destination: true
		},
		{ name: 'access_token', label_key: 'org.commerce.field.access_token', secret: true, required: true },
		{
			name: 'environment',
			label_key: 'org.commerce.field.environment',
			secret: false,
			required: false,
			options: ['production', 'sandbox']
		}
	]
};

describe('the commerce connection form', () => {
	const stored = { provider: 'shopx', shop_domain: 'a.example.com', location_id: 'loc-1' };
	const sealed = ['access_token'];

	it('starts every secret blank and shows the stored configuration', () => {
		expect(initialCommerceValues(shop, stored)).toEqual({
			shop_domain: 'a.example.com',
			access_token: '',
			environment: 'production'
		});
		expect(commerceSecretIsSaved(shop, shop.fields[1], stored, sealed)).toBe(true);
		expect(commerceSecretIsSaved(shop, shop.fields[1], stored, [])).toBe(false);
	});

	it('stops calling a secret saved once a destination field moves', () => {
		const moved = { shop_domain: 'b.example.com', access_token: '', environment: 'production' };
		expect(commerceDestinationChanged(shop, moved, stored)).toBe(true);
		expect(commerceSecretIsSaved(shop, shop.fields[1], stored, sealed, moved)).toBe(false);
	});

	it('starts blank for another platform', () => {
		expect(initialCommerceValues(shop, { provider: 'mock' }).shop_domain).toBe('');
		expect(commerceSecretIsSaved(shop, shop.fields[1], { provider: 'mock' }, sealed)).toBe(false);
	});

	it('sends configuration to settings and secrets to the credentials endpoint', () => {
		const values = { shop_domain: 'a.example.com', access_token: 'tok', environment: 'sandbox' };
		expect(buildCommercePayload(shop, values)).toEqual({
			provider: 'shopx',
			shop_domain: 'a.example.com',
			environment: 'sandbox'
		});
		expect(buildCommerceSecretUpdate(shop, values)).toEqual({ set: { access_token: 'tok' } });
		expect(buildCommerceSecretUpdate(shop, { ...values, access_token: '' })).toBeNull();
		expect(
			buildCommerceSecretUpdate(shop, { ...values, access_token: '' }, { access_token: true })
		).toEqual({ clear: ['access_token'] });
		// A test carries what was typed; a blank secret is left to the server.
		expect(buildCommerceTestPayload(shop, values).access_token).toBe('tok');
		expect(buildCommerceTestPayload(shop, { ...values, access_token: '' })).not.toHaveProperty(
			'access_token'
		);
	});

	it('counts a kept sealed secret as filled, a removed one as missing', () => {
		const values = { shop_domain: 'a.example.com', access_token: '', environment: 'production' };
		expect(missingCommerceFields(shop, values, stored, sealed)).toEqual([]);
		expect(
			missingCommerceFields(shop, values, stored, sealed, { access_token: true }).map(
				(f) => f.name
			)
		).toEqual(['access_token']);
	});
});

describe('the sync status vocabulary', () => {
	it('has a catalogued label for every status and reason', () => {
		for (const key of [
			...Object.values(COMMERCE_SYNC_STATUS_KEYS),
			...Object.values(COMMERCE_SYNC_REASON_KEYS)
		]) {
			expect(en, key).toHaveProperty([key]);
		}
	});

	it('falls back for a reason this build predates', () => {
		expect(syncReasonKey('no_sku')).toBe('commerceSync.reason.no_sku');
		expect(syncReasonKey('shopify_throttle')).toBe('commerceSync.reason.other');
		expect(syncReasonKey(null)).toBeNull();
	});
});

describe('the commerce OAuth consent return (decisions §596, §605)', () => {
	const t = (key: string, params?: Record<string, string | number>) =>
		`${key}${params ? JSON.stringify(params) : ''}`;

	it('reads only the commerce parameters, an error winning', () => {
		expect(readCommerceOAuthReturn(new URLSearchParams('section=commerce&commerce_connected=shopx'))).toEqual({
			kind: 'connected',
			provider: 'shopx'
		});
		expect(
			readCommerceOAuthReturn(new URLSearchParams('commerce_connected=shopx&commerce_error=access_denied'))
		).toEqual({ kind: 'error', code: 'access_denied' });
		// The ERP's return is not the commerce panel's to show.
		expect(readCommerceOAuthReturn(new URLSearchParams('erp_error=state_expired'))).toBeNull();
		expect(readCommerceOAuthReturn(new URLSearchParams('section=commerce'))).toBeNull();
	});

	it('bounds a crafted code', () => {
		const ret = readCommerceOAuthReturn(new URLSearchParams(`commerce_error=${'x'.repeat(500)}`));
		expect(ret?.kind === 'error' && ret.code.length).toBe(64);
	});

	it('strips its parameters and keeps the rest, or says there was nothing', () => {
		const base = 'https://acme.test/organization';
		expect(
			withoutCommerceOAuthReturn(new URL(`${base}?section=commerce&commerce_error=x#top`))
		).toBe('/organization?section=commerce#top');
		expect(withoutCommerceOAuthReturn(new URL(`${base}?section=commerce&erp_error=x`))).toBeNull();
	});

	it('localizes each actionable code; anything else names the code', () => {
		expect(commerceOAuthReturnText({ kind: 'error', code: 'already_linked' }, null, t)).toBe(
			'org.commerce.oauth.error.alreadyLinked'
		);
		expect(commerceOAuthReturnText({ kind: 'error', code: 'unknown_provider' }, null, t)).toBe(
			'org.commerce.oauth.returnError{"code":"unknown_provider"}'
		);
		expect(commerceOAuthReturnText({ kind: 'connected', provider: 'shopx' }, null, t)).toBe(
			'org.commerce.oauth.returnConnected{"platform":"org.commerce.oauth.yourPlatform"}'
		);
		expect(commerceOAuthReturnText({ kind: 'connected', provider: 'shopx' }, 'Shop X', t)).toBe(
			'org.commerce.oauth.returnConnected{"platform":"Shop X"}'
		);
		expect(commerceOAuthReturnText(null, null, t)).toBe('');
		expect(commerceOAuthErrorKey('constructor')).toBeNull();
	});

	it('has an English sentence for every code it maps', () => {
		for (const key of Object.values(COMMERCE_OAUTH_ERROR_KEYS)) {
			expect(enSettings[key]).toBeTruthy();
		}
		for (const key of [
			'org.commerce.oauth.returnConnected',
			'org.commerce.oauth.returnError',
			'org.commerce.oauth.needsReconnect',
			'org.commerce.oauth.reconnect',
			'org.commerce.oauth.yourPlatform'
		] as const) {
			expect(enSettings[key]).toBeTruthy();
		}
	});

	it('reads the stored consent: reconnect only when the refresh was refused', () => {
		expect(commerceOAuthState(null)).toBe('none');
		expect(commerceOAuthState({ provider: 'shopx' })).toBe('none');
		expect(
			commerceOAuthState({ provider: 'shopx', oauth: { connected: true, needs_reconnect: false } })
		).toBe('connected');
		expect(
			commerceOAuthState({ provider: 'shopx', oauth: { connected: true, needs_reconnect: true } })
		).toBe('needs_reconnect');
		expect(commerceOAuthState({ oauth: { connected: true, needs_reconnect: true } })).toBe('none');
	});
});
