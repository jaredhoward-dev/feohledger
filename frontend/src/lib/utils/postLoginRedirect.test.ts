import { describe, expect, it } from 'vitest';
import {
	nextFromParams,
	postLoginTarget,
	rememberNextForSso,
	safeNextPath,
	portalLoginPath,
	safePortalNextPath,
	SSO_NEXT_KEY,
	takeNextForSso,
	withNext,
	withPortalNext,
	type NextStorage
} from './postLoginRedirect.ts';

function memoryStorage(seed: Record<string, string> = {}): NextStorage & { data: Map<string, string> } {
	const data = new Map(Object.entries(seed));
	return {
		data,
		getItem: (k) => data.get(k) ?? null,
		setItem: (k, v) => void data.set(k, v),
		removeItem: (k) => void data.delete(k)
	};
}

describe('safeNextPath', () => {
	it.each([
		'/invoices/3f6c2a10-1b2c-4d5e-8f90-123456789abc',
		'/invoices?status=pending&sort=-amount',
		'/payments#queue',
		'/profile?section=mfa',
		'/?tab=aging',
		'/vendors/%2F%2Fnot-a-host'
	])('accepts the same-origin path %s', (path) => {
		expect(safeNextPath(path)).toBe(path);
	});

	it.each([
		['protocol-relative', '//evil.example/x'],
		['backslash host', '/\\evil.example'],
		['backslash anywhere', '/invoices\\..\\..\\evil'],
		['absolute http', 'https://evil.example/invoices'],
		['javascript scheme', 'javascript:alert(1)'],
		['scheme without slashes', 'http:evil.example'],
		['relative without slash', 'invoices'],
		['tab-smuggled host', '/\t/evil.example'],
		['newline-smuggled host', '/\n/evil.example'],
		['dot segments collapsing to //', '/.//evil.example'],
		['dot-dot collapsing to //', '/a/..//evil.example'],
		['the login page', '/login'],
		['a login sub-page', '/login/mfa'],
		['login with a query', '/login?next=/invoices'],
		['percent-encoded login', '/%6Cogin'],
		['upper-case login', '/LOGIN/mfa'],
		['the dashboard itself', '/'],
		['empty', ''],
		['a bare slash-slash', '//'],
		['too long', '/' + 'a'.repeat(2048)],
		['malformed percent-escape in a login check', '/%E0%A4%A']
	])('refuses %s', (_label, path) => {
		expect(safeNextPath(path)).toBeNull();
	});

	it.each([null, undefined, 42, {}, ['/invoices']])('refuses a non-string (%s)', (v) => {
		expect(safeNextPath(v)).toBeNull();
	});
});

describe('nextFromParams / postLoginTarget', () => {
	it('reads ?next= through the same gate', () => {
		expect(nextFromParams(new URLSearchParams('next=%2Finvoices%2F42'))).toBe('/invoices/42');
		expect(nextFromParams(new URLSearchParams('next=https%3A%2F%2Fevil.example'))).toBeNull();
		expect(nextFromParams(new URLSearchParams(''))).toBeNull();
	});

	it('falls back to the dashboard', () => {
		expect(postLoginTarget('/invoices/42')).toBe('/invoices/42');
		expect(postLoginTarget('//evil.example')).toBe('/');
		expect(postLoginTarget(null)).toBe('/');
	});
});

describe('withNext', () => {
	it('appends an encoded next', () => {
		expect(withNext('/login', '/invoices?status=pending')).toBe(
			'/login?next=%2Finvoices%3Fstatus%3Dpending'
		);
	});

	it('joins onto an existing query', () => {
		expect(withNext('/login?reason=other_workspace', '/invoices')).toBe(
			'/login?reason=other_workspace&next=%2Finvoices'
		);
	});

	it('adds nothing for an unsafe, absent or default destination', () => {
		expect(withNext('/login', '//evil.example')).toBe('/login');
		expect(withNext('/login', null)).toBe('/login');
		expect(withNext('/login', '/')).toBe('/login');
		expect(withNext('/login', '/login/mfa')).toBe('/login');
	});

	it('round-trips through the reader', () => {
		const href = withNext('/login/mfa', '/invoices/42?tab=activity');
		const params = new URL(href, 'https://acme.example').searchParams;
		expect(nextFromParams(params)).toBe('/invoices/42?tab=activity');
	});
});

describe('the SSO stash', () => {
	it('stores, then takes and clears', () => {
		const s = memoryStorage();
		rememberNextForSso('/invoices/42', s);
		expect(s.data.get(SSO_NEXT_KEY)).toBe('/invoices/42');
		expect(takeNextForSso(s)).toBe('/invoices/42');
		expect(s.data.has(SSO_NEXT_KEY)).toBe(false);
		expect(takeNextForSso(s)).toBeNull();
	});

	it('clears a stale value when the new attempt has no destination', () => {
		const s = memoryStorage({ [SSO_NEXT_KEY]: '/payments' });
		rememberNextForSso(null, s);
		expect(s.data.has(SSO_NEXT_KEY)).toBe(false);
	});

	it('never stores an unsafe destination', () => {
		const s = memoryStorage();
		rememberNextForSso('https://evil.example', s);
		expect(s.data.has(SSO_NEXT_KEY)).toBe(false);
	});

	it('re-validates what it reads back (storage is writable by any script)', () => {
		const s = memoryStorage({ [SSO_NEXT_KEY]: '//evil.example' });
		expect(takeNextForSso(s)).toBeNull();
		expect(s.data.has(SSO_NEXT_KEY)).toBe(false);
	});

	it('survives storage that throws or is absent', () => {
		const throwing: NextStorage = {
			getItem: () => {
				throw new Error('blocked');
			},
			setItem: () => {
				throw new Error('blocked');
			},
			removeItem: () => {
				throw new Error('blocked');
			}
		};
		expect(() => rememberNextForSso('/invoices', throwing)).not.toThrow();
		expect(takeNextForSso(throwing)).toBeNull();
		expect(() => rememberNextForSso('/invoices', null)).not.toThrow();
		expect(takeNextForSso(null)).toBeNull();
	});
});

describe('a provider client secret never rides through sign-in', () => {
	// Stripe returns from a redirect confirmation to
	// `/billing?setup_intent=…&redirect_status=…&setup_intent_client_secret=…`.
	// If the session expired meanwhile, the auth wall builds `next` from that
	// URL; the single-use secret must not be copied into `/login?next=`, the
	// MFA / change-password hops, or the SSO stash.
	const returned =
		'/billing?setup_intent=seti_x&redirect_status=succeeded&setup_intent_client_secret=seti_x_secret_y';

	it('is dropped by the gate, keeping the rest of the destination', () => {
		expect(safeNextPath(returned)).toBe('/billing?setup_intent=seti_x&redirect_status=succeeded');
		expect(safeNextPath('/pay?payment_intent=pi_x&payment_intent_client_secret=pi_x_secret#top')).toBe(
			'/pay?payment_intent=pi_x#top'
		);
	});

	it('never reaches the sign-in URL or the SSO stash', () => {
		const href = withNext('/login', returned);
		expect(href).not.toContain('client_secret');
		expect(nextFromParams(new URL(href, 'https://acme.example').searchParams)).toBe(
			'/billing?setup_intent=seti_x&redirect_status=succeeded'
		);
		const storage = memoryStorage();
		rememberNextForSso(returned, storage);
		expect(storage.data.get(SSO_NEXT_KEY)).toBe('/billing?setup_intent=seti_x&redirect_status=succeeded');
		// A stash written by anything else is cleaned on the way out too.
		expect(takeNextForSso(memoryStorage({ [SSO_NEXT_KEY]: returned }))).not.toContain('client_secret');
	});

	it('leaves a destination with no secret byte-identical', () => {
		expect(safeNextPath('/invoices?status=pending&x=1')).toBe('/invoices?status=pending&x=1');
	});

	it('refuses a bare root once the secret is gone', () => {
		expect(safeNextPath('/?setup_intent_client_secret=s')).toBeNull();
	});
});

describe('safePortalNextPath', () => {
	it('keeps a portal page with its query (the AP-reply email deep link)', () => {
		const id = '3f0c1f8e-6a1b-4c2d-9e8f-0123456789ab';
		expect(safePortalNextPath(`/portal/invoices?chat=${id}`)).toBe(`/portal/invoices?chat=${id}`);
		expect(safePortalNextPath('/portal')).toBe('/portal');
	});

	it('refuses anything outside the portal, the portal sign-in, and what safeNextPath refuses', () => {
		for (const raw of [
			'/invoices',
			'/portalx',
			'/portal-evil',
			'/portal/login',
			'/portal/login?next=/portal',
			'/PORTAL/LOGIN',
			'/%70ortal/login',
			'//evil.example/portal',
			'/\\evil.example/portal',
			'/portal\\..\\..\\invoices',
			'/portal/../invoices',
			'https://evil.example/portal',
			'javascript:alert(1)//portal',
			null
		]) {
			expect(safePortalNextPath(raw), String(raw)).toBeNull();
		}
	});
});

describe('withPortalNext', () => {
	it('carries a portal destination through the forced password change', () => {
		const id = '3f0c1f8e-6a1b-4c2d-9e8f-0123456789ab';
		expect(withPortalNext('/portal/change-password', `/portal/invoices?chat=${id}`)).toBe(
			`/portal/change-password?next=${encodeURIComponent(`/portal/invoices?chat=${id}`)}`
		);
	});

	it('adds nothing for an absent, unsafe or non-portal destination', () => {
		for (const raw of [null, undefined, '', '/invoices', '//evil.example/portal', '/portal/login']) {
			expect(withPortalNext('/portal/change-password', raw), String(raw)).toBe(
				'/portal/change-password'
			);
		}
	});
});

describe('portalLoginPath', () => {
	// Where an ended supplier session goes: `portalApi`'s refused-token bounce
	// and the portal session keeper both build it here (decisions §782).
	it('returns the supplier to the portal page and query they were on', () => {
		expect(portalLoginPath('/portal/invoices?status=paid&chat=7')).toBe(
			`/portal/login?next=${encodeURIComponent('/portal/invoices?status=paid&chat=7')}`
		);
	});

	it('drops an open-redirect or non-portal destination instead of carrying it', () => {
		for (const raw of [
			'https://evil.example/portal',
			'//evil.example/portal',
			'/\\evil.example/portal',
			'/portal\\..\\invoices',
			'/invoices',
			'/portal/login',
			null
		]) {
			expect(portalLoginPath(raw), String(raw)).toBe('/portal/login');
		}
	});
});
