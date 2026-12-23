import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// The portal store's Privacy Policy acknowledgement (`docs/decisions.md` §500),
// driven against a stubbed `#lib/portalApi.ts` (the real one reaches
// `$app/env/public` through `#lib/tenant.ts`, which only SvelteKit resolves).
const get = vi.fn();
const post = vi.fn();
let token: string | null = 'tok';

vi.mock('#lib/portalApi.ts', () => ({
	portalApi: {
		get: (...args: unknown[]) => get(...args),
		post: (...args: unknown[]) => post(...args)
	},
	setPortalToken: (t: string) => {
		token = t;
	},
	clearPortalToken: () => {
		token = null;
	},
	hasPortalToken: () => token !== null
}));

const goto = vi.fn();
vi.mock('$app/navigation', () => ({ goto: (...args: unknown[]) => goto(...args) }));

const SUPPLIER = {
	id: 'vu-1',
	email: 'supplier@portal.test',
	full_name: 'Portal Demo User',
	must_change_password: false,
	mfa_enabled: false,
	vendor_id: 'v-1',
	vendor_name: 'Tech Hardware Corp',
	vendor_status: 'active'
};

async function freshStore() {
	vi.resetModules();
	token = 'tok';
	return (await import('./portalAuth.svelte.ts')).portalAuth;
}

describe('portalAuth.acknowledgeLegal — the Privacy Policy re-prompt', () => {
	beforeEach(() => {
		get.mockReset();
		post.mockReset();
	});

	it('posts only the Privacy Policy version this build carries and takes the answer as the profile', async () => {
		const { ACKNOWLEDGED_PORTAL_VERSIONS } = await import('#lib/legal/acceptance.ts');
		const portalAuth = await freshStore();
		get.mockResolvedValueOnce({ ...SUPPLIER, legal_acceptance_required: true });
		await portalAuth.fetchUser();
		expect(portalAuth.user?.legal_acceptance_required).toBe(true);

		post.mockResolvedValueOnce({ ...SUPPLIER, legal_acceptance_required: false });
		await portalAuth.acknowledgeLegal();

		expect(post).toHaveBeenCalledWith(
			'/api/portal/auth/legal-acknowledgement',
			ACKNOWLEDGED_PORTAL_VERSIONS
		);
		// No Terms: a Supplier User is not a party to them (§499).
		expect(Object.keys(post.mock.calls[0][1] as object)).toEqual(['accepted_privacy_version']);
		expect(portalAuth.user?.legal_acceptance_required).toBe(false);
		// No second /me: the endpoint's answer is the profile.
		expect(get).toHaveBeenCalledTimes(1);
	});

	it('a call the server-side gate refuses puts the step up on a loaded profile (§505)', async () => {
		const portalAuth = await freshStore();
		const { portalAcceptanceRefusal } = await import('#lib/api/acceptanceRefusal.ts');
		get.mockResolvedValueOnce({ ...SUPPLIER, legal_acceptance_required: false });
		await portalAuth.fetchUser();

		// What `portalApi.ts` does on any refused response.
		portalAcceptanceRefusal.notice(403, 'privacy_acknowledgement_required');

		expect(portalAuth.user?.legal_acceptance_required).toBe(true);
		expect(portalAuth.user?.vendor_id).toBe(SUPPLIER.vendor_id);
	});

	it('a refused acknowledgement is thrown for the step to state and leaves the step up', async () => {
		const portalAuth = await freshStore();
		get.mockResolvedValueOnce({ ...SUPPLIER, legal_acceptance_required: true });
		await portalAuth.fetchUser();

		const refusal = Object.assign(new Error('stale'), {
			status: 422,
			code: 'privacy_acknowledgement_required'
		});
		post.mockRejectedValueOnce(refusal);
		await expect(portalAuth.acknowledgeLegal()).rejects.toBe(refusal);
		expect(portalAuth.user?.legal_acceptance_required).toBe(true);
	});
});

// A supplier session `portalApi.ts` ended without a reload (decisions §782,
// §783): its bounce is a client-side `goto`, so the portal layout signs the
// store out once `/portal/login` shows, and the next sign-in opens the portal
// in a fresh document — a different supplier must see nothing of the last.
describe('portalAuth.forgetEndedSession / openApp — a session ended without a reload', () => {
	let assign: ReturnType<typeof vi.fn>;
	beforeEach(() => {
		get.mockReset();
		post.mockReset();
		goto.mockReset();
		assign = vi.fn();
		vi.stubGlobal('window', { location: { href: '', assign } });
	});

	it('signs the store out once the token is gone', async () => {
		const portalAuth = await freshStore();
		get.mockResolvedValueOnce(SUPPLIER);
		await portalAuth.fetchUser();

		token = null; // what `portalApi.ts::endPortalSession` did before bouncing
		portalAuth.forgetEndedSession();

		expect(portalAuth.user).toBeNull();
		expect(portalAuth.loggedIn).toBe(false);
	});

	it('is a no-op while a token is held', async () => {
		const portalAuth = await freshStore();
		get.mockResolvedValueOnce(SUPPLIER);
		await portalAuth.fetchUser();

		portalAuth.forgetEndedSession();

		expect(portalAuth.user?.id).toBe(SUPPLIER.id);
		expect(portalAuth.loggedIn).toBe(true);
	});

	it('opens the portal with goto in a document no session ended in', async () => {
		const portalAuth = await freshStore();
		portalAuth.openApp('/portal/invoices');
		expect(goto).toHaveBeenCalledWith('/portal/invoices');
		expect(assign).not.toHaveBeenCalled();
	});

	it('opens the next supplier session in a fresh document once one ended here', async () => {
		const portalAuth = await freshStore();
		get.mockResolvedValueOnce(SUPPLIER);
		await portalAuth.fetchUser();
		token = null;
		portalAuth.forgetEndedSession();

		// Another supplier signs in on this page.
		post.mockResolvedValueOnce({ access_token: 'tok-2', token_type: 'bearer' });
		get.mockResolvedValueOnce({ ...SUPPLIER, id: 'vu-2', vendor_id: 'v-2' });
		await portalAuth.login('other@portal.test', 'pw');
		portalAuth.openApp('/portal/invoices?chat=7');

		expect(assign).toHaveBeenCalledWith('/portal/invoices?chat=7');
		expect(goto).not.toHaveBeenCalled();
	});
});

describe('portalAuth.login — known-client proof (decisions §892)', () => {
	beforeEach(() => {
		get.mockReset();
		post.mockReset();
		const items = new Map<string, string>();
		const store = {
			getItem: (k: string) => items.get(k) ?? null,
			setItem: (k: string, v: string) => void items.set(k, v),
			removeItem: (k: string) => void items.delete(k)
		};
		vi.stubGlobal('localStorage', store);
		vi.stubGlobal('window', { localStorage: store }); // safeStorage reads window.localStorage
	});
	afterEach(() => vi.unstubAllGlobals());

	it('keeps the proof a sign-in returns and sends it on the next one for that address', async () => {
		const portalAuth = await freshStore();
		post.mockResolvedValueOnce({
			access_token: 't1',
			token_type: 'bearer',
			known_client: 'proof-1'
		});
		get.mockResolvedValueOnce(SUPPLIER);
		await portalAuth.login('supplier@portal.test', 'pw');
		expect(post.mock.calls[0][1]).toMatchObject({ known_client: undefined });

		post.mockResolvedValueOnce({ access_token: 't2', token_type: 'bearer' });
		get.mockResolvedValueOnce(SUPPLIER);
		await portalAuth.login('Supplier@Portal.test', 'pw');
		expect(post.mock.calls[1][1]).toMatchObject({ known_client: 'proof-1' });

		post.mockResolvedValueOnce({ access_token: 't3', token_type: 'bearer' });
		get.mockResolvedValueOnce({ ...SUPPLIER, email: 'other@portal.test' });
		await portalAuth.login('other@portal.test', 'pw');
		expect(post.mock.calls[2][1]).toMatchObject({ known_client: undefined });
	});

	it('keeps the proof an MFA challenge returns too', async () => {
		const portalAuth = await freshStore();
		post.mockResolvedValueOnce({ mfa_challenge_token: 'ch', known_client: 'proof-2' });
		expect(await portalAuth.login('supplier@portal.test', 'pw')).toEqual({
			kind: 'mfa',
			challenge: 'ch'
		});
		post.mockResolvedValueOnce({ access_token: 't2', token_type: 'bearer' });
		get.mockResolvedValueOnce(SUPPLIER);
		await portalAuth.login('supplier@portal.test', 'pw');
		expect(post.mock.calls[1][1]).toMatchObject({ known_client: 'proof-2' });
	});
});
