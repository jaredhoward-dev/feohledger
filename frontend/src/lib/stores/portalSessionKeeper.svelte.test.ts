import { describe, expect, it, vi } from 'vitest';

// The portal keeper's wiring (decisions §780): `portalApi`'s token and the
// portal renew URL. `#lib/portalApi.ts` is stubbed because the real one reaches
// `$app/env/public` through `#lib/tenant.ts`, which only SvelteKit resolves.
const post = vi.fn();
const bounce = vi.fn();
let token: string | null = null;

vi.mock('#lib/portalApi.ts', () => ({
	PORTAL_TOKEN_KEY: 'portal_auth_token',
	portalApi: { post: (...args: unknown[]) => post(...args) },
	getPortalToken: () => token,
	setPortalToken: (t: string) => {
		token = t;
	},
	clearPortalToken: () => {
		token = null;
	},
	getPortalTokenClockOffset: () => 0,
	bounceToPortalLogin: (path: string) => bounce(path)
}));
vi.mock('#lib/api.ts', () => ({
	ApiError: class extends Error {},
	api: { post: vi.fn() },
	getToken: () => null,
	setToken: vi.fn(),
	clearToken: vi.fn(),
	getTokenClockOffset: () => 0
}));

import { portalLoginPath, portalSessionKeeper } from '#lib/stores/portalSessionKeeper.svelte.ts';

describe('portalSessionKeeper', () => {
	it('renews the portal token at POST /api/portal/auth/session/renew', async () => {
		const listeners = { addEventListener: vi.fn(), removeEventListener: vi.fn() };
		vi.stubGlobal('window', { ...listeners, location: { href: '', pathname: '/portal', search: '' } });
		vi.stubGlobal('document', { ...listeners, visibilityState: 'visible' });
		const now = Math.floor(Date.now() / 1000);
		const b64 = (o: unknown) => btoa(JSON.stringify(o)).replace(/=+$/, '');
		token = `${b64({ alg: 'HS256' })}.${b64({ exp: now + 1800, rat: now, sxp: now + 3600 })}.s`;
		post.mockResolvedValue({ access_token: 'renewed-supplier' });

		portalSessionKeeper.start();
		await portalSessionKeeper.staySignedIn();
		portalSessionKeeper.stop();
		vi.unstubAllGlobals();

		expect(post).toHaveBeenCalledWith('/api/portal/auth/session/renew', {});
		expect(token).toBe('renewed-supplier');
	});

	it("ends an expired session through portalApi's own bounce, keeping the page as next", () => {
		const listeners = { addEventListener: vi.fn(), removeEventListener: vi.fn() };
		const location = { href: '', pathname: '/portal/invoices', search: '?chat=1' };
		vi.stubGlobal('window', { ...listeners, location });
		vi.stubGlobal('document', { ...listeners, visibilityState: 'visible' });
		const now = Math.floor(Date.now() / 1000);
		const b64 = (o: unknown) => btoa(JSON.stringify(o)).replace(/=+$/, '');
		token = `${b64({ alg: 'HS256' })}.${b64({ exp: now - 60, rat: now - 1860, sxp: now + 3600 })}.s`;

		portalSessionKeeper.start();
		portalSessionKeeper.stop();
		vi.unstubAllGlobals();

		expect(token).toBeNull();
		expect(bounce).toHaveBeenCalledTimes(1);
		expect(bounce).toHaveBeenCalledWith('/portal/login?next=%2Fportal%2Finvoices%3Fchat%3D1');
		// Never a document load (decisions §785).
		expect(location.href).toBe('');
	});

	it('sends an ended session to the portal sign-in, back to a portal page only', () => {
		expect(portalLoginPath('/portal/invoices?chat=1')).toBe(
			'/portal/login?next=%2Fportal%2Finvoices%3Fchat%3D1'
		);
		expect(portalLoginPath('/invoices')).toBe('/portal/login');
	});
});
