import { describe, expect, it } from 'vitest';
import { apexRoute, tenantHostRoute, type TenantHostState } from './tenantHostRoute.ts';

const SIGNED_OUT: TenantHostState = {
	path: '/',
	search: '',
	loggedIn: false,
	userLoaded: false,
	mustChangePassword: false
};
const SIGNED_IN: TenantHostState = { ...SIGNED_OUT, loggedIn: true, userLoaded: true };

describe('tenantHostRoute', () => {
	// The race this module exists to end: the page's own redirect to `/` and
	// the auth wall's `/login?next=/find-workspace` both fired. One answer now.
	it('sends a signed-out /find-workspace straight to /login, with no next back to it', () => {
		expect(tenantHostRoute({ ...SIGNED_OUT, path: '/find-workspace' })).toEqual({
			kind: 'goto',
			to: '/login'
		});
	});

	it('sends a signed-in /find-workspace home, loaded account or not', () => {
		expect(tenantHostRoute({ ...SIGNED_IN, path: '/find-workspace' })).toEqual({
			kind: 'goto',
			to: '/'
		});
		expect(
			tenantHostRoute({ ...SIGNED_IN, userLoaded: false, path: '/find-workspace' })
		).toEqual({ kind: 'goto', to: '/' });
	});

	it('walls any other signed-out path, carrying it as next', () => {
		expect(tenantHostRoute({ ...SIGNED_OUT, path: '/invoices/42', search: '?tab=lines' })).toEqual({
			kind: 'goto',
			to: '/login?next=%2Finvoices%2F42%3Ftab%3Dlines'
		});
		expect(tenantHostRoute({ ...SIGNED_OUT, path: '/' })).toEqual({ kind: 'goto', to: '/login' });
	});

	it('walls a Stripe redirect return without copying its client secret into next', () => {
		const action = tenantHostRoute({
			...SIGNED_OUT,
			path: '/billing',
			search: '?setup_intent=seti_x&redirect_status=succeeded&setup_intent_client_secret=seti_x_secret_y'
		});
		expect(action).toEqual({
			kind: 'goto',
			to: '/login?next=%2Fbilling%3Fsetup_intent%3Dseti_x%26redirect_status%3Dsucceeded'
		});
	});

	it('leaves the sign-in steps alone when signed out', () => {
		expect(tenantHostRoute({ ...SIGNED_OUT, path: '/login' })).toEqual({ kind: 'stay' });
		expect(tenantHostRoute({ ...SIGNED_OUT, path: '/login/mfa' })).toEqual({ kind: 'stay' });
	});

	it('loads the account before deciding anything else', () => {
		expect(
			tenantHostRoute({ ...SIGNED_IN, userLoaded: false, path: '/invoices' })
		).toEqual({ kind: 'loadUser' });
	});

	it('forces the password change, carrying the page as next', () => {
		expect(
			tenantHostRoute({ ...SIGNED_IN, mustChangePassword: true, path: '/vendors' })
		).toEqual({ kind: 'goto', to: '/change-password?next=%2Fvendors' });
		expect(
			tenantHostRoute({ ...SIGNED_IN, mustChangePassword: true, path: '/change-password' })
		).toEqual({ kind: 'stay' });
	});

	it('stays put for a signed-in user on an app page', () => {
		expect(tenantHostRoute({ ...SIGNED_IN, path: '/invoices' })).toEqual({ kind: 'stay' });
	});

	// The workspace switcher's link (`/login?resume=1`, decisions §NEW-D-3).
	describe('a sign-in page asked to resume', () => {
		it('carries a signed-in, loaded visitor straight in', () => {
			expect(tenantHostRoute({ ...SIGNED_IN, path: '/login', search: '?resume=1' })).toEqual({
				kind: 'goto',
				to: '/'
			});
		});

		it('goes to the validated next, and never to an off-origin one', () => {
			expect(
				tenantHostRoute({ ...SIGNED_IN, path: '/login', search: '?resume=1&next=%2Fvendors' })
			).toEqual({ kind: 'goto', to: '/vendors' });
			for (const next of ['https://evil.example/', '//evil.example', '/\\evil.example', '/login']) {
				expect(
					tenantHostRoute({
						...SIGNED_IN,
						path: '/login',
						search: `?resume=1&next=${encodeURIComponent(next)}`
					})
				).toEqual({ kind: 'goto', to: '/' });
			}
		});

		it('shows the form to a signed-out visitor, marker or not', () => {
			expect(tenantHostRoute({ ...SIGNED_OUT, path: '/login', search: '?resume=1' })).toEqual({
				kind: 'stay'
			});
		});

		it('loads the account first: an unproven token forwards nobody', () => {
			expect(
				tenantHostRoute({ ...SIGNED_IN, userLoaded: false, path: '/login', search: '?resume=1' })
			).toEqual({ kind: 'loadUser' });
		});

		it('still forces a pending password change first', () => {
			expect(
				tenantHostRoute({
					...SIGNED_IN,
					mustChangePassword: true,
					path: '/login',
					search: '?resume=1'
				})
			).toEqual({ kind: 'goto', to: '/change-password' });
		});

		it('forwards from exactly /login, the only path the switcher marks', () => {
			expect(tenantHostRoute({ ...SIGNED_IN, path: '/login/', search: '?resume=1' })).toEqual({
				kind: 'stay'
			});
		});

		it('leaves a bare /login, the other sign-in steps and any other value alone', () => {
			expect(tenantHostRoute({ ...SIGNED_IN, path: '/login' })).toEqual({ kind: 'stay' });
			expect(tenantHostRoute({ ...SIGNED_IN, path: '/login', search: '?resume=0' })).toEqual({
				kind: 'stay'
			});
			expect(tenantHostRoute({ ...SIGNED_IN, path: '/login/mfa', search: '?resume=1' })).toEqual({
				kind: 'stay'
			});
		});
	});

	// QuickBooks' Connect/Reconnect URL (decisions §692).
	it('signs a visitor in on the way to the QuickBooks connect, dropping Intuit\'s query', () => {
		expect(
			tenantHostRoute({ ...SIGNED_OUT, path: '/erp/quickbooks/connect', search: '?realmId=123' })
		).toEqual({ kind: 'goto', to: '/login?next=%2Ferp%2Fquickbooks%2Fconnect' });
	});

	it('opens the ERP settings with the reconnect intent once signed in and loaded', () => {
		expect(
			tenantHostRoute({ ...SIGNED_IN, userLoaded: false, path: '/erp/quickbooks/connect' })
		).toEqual({ kind: 'loadUser' });
		expect(
			tenantHostRoute({ ...SIGNED_IN, path: '/erp/quickbooks/connect', search: '?realmId=123' })
		).toEqual({
			kind: 'goto',
			to: '/organization?section=erp&erp_reconnect=quickbooks_online'
		});
	});

	it('forces a pending password change before the connect, carrying it as next', () => {
		expect(
			tenantHostRoute({ ...SIGNED_IN, mustChangePassword: true, path: '/erp/quickbooks/connect' })
		).toEqual({ kind: 'goto', to: '/change-password?next=%2Ferp%2Fquickbooks%2Fconnect' });
	});
});

describe('apexRoute', () => {
	it('sends a sign-in to find-workspace', () => {
		expect(apexRoute('/login')).toEqual({ kind: 'goto', to: '/find-workspace' });
		expect(apexRoute('/login/mfa')).toEqual({ kind: 'goto', to: '/find-workspace' });
	});

	it('sends the QuickBooks connect to find-workspace, carrying it as next', () => {
		expect(apexRoute('/erp/quickbooks/connect')).toEqual({
			kind: 'goto',
			to: '/find-workspace?next=%2Ferp%2Fquickbooks%2Fconnect'
		});
	});

	it('takes a trailing slash on the connect entry as the entry', () => {
		expect(apexRoute('/erp/quickbooks/connect/')).toEqual({
			kind: 'goto',
			to: '/find-workspace?next=%2Ferp%2Fquickbooks%2Fconnect'
		});
		expect(tenantHostRoute({ ...SIGNED_OUT, path: '/erp/quickbooks/connect/' })).toEqual({
			kind: 'goto',
			to: '/login?next=%2Ferp%2Fquickbooks%2Fconnect'
		});
	});

	it('leaves every other apex page to the layout', () => {
		for (const path of ['/', '/find-workspace', '/signup', '/erp/quickbooks/disconnected', '/loginx']) {
			expect(apexRoute(path)).toEqual({ kind: 'stay' });
		}
	});
});
