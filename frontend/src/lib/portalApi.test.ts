import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// The supplier portal client's 401 handling (decisions §782). A 401 on a
// request that CARRIED the supplier's token is a session that has ended: the
// token is forgotten, the browser goes to `/portal/login?next=<the portal page
// and query it was on>`, and the caller gets the shared `ApiError` with status
// 401 — the shape `#lib/api.ts` throws for an employee, and the one the session
// keeper (`stores/sessionKeeper.svelte.ts`) reads as "already over" rather than
// a renewal to retry. A 401 with no token sent (bad credentials at sign-in) is
// not a session expiry and is left for the page to show. Driven against the
// REAL modules with only their SvelteKit-only seams replaced (the
// `tokenStorage.test.ts` arrangement).
vi.mock('#lib/tenant.ts', () => ({
	getApiBase: () => 'http://api.test',
	getTenantSlug: () => 'acme',
	getTenantStorageKey: () => 'acme'
}));
vi.mock('#lib/entity.ts', () => ({ getSelectedEntityId: () => null }));
vi.mock('#lib/i18n/store.svelte.ts', () => ({
	m: (key: string) => key,
	localeReady: () => Promise.resolve()
}));

const { ApiError } = await import('#lib/api.ts');
const { getPortalToken, portalApi, setPortalToken } = await import('#lib/portalApi.ts');
const { portalSessionKeeper } = await import('#lib/stores/portalSessionKeeper.svelte.ts');

const fetchMock = vi.fn();

function respond(body: unknown, status: number) {
	fetchMock.mockResolvedValueOnce(
		new Response(JSON.stringify(body), {
			status,
			headers: { 'Content-Type': 'application/json' }
		})
	);
}

/** A browser on `pathname + search`, with working storage. */
function browserAt(pathname: string, search = '') {
	const data = new Map<string, string>();
	const win = {
		localStorage: {
			getItem: (k: string) => data.get(k) ?? null,
			setItem: (k: string, v: string) => void data.set(k, v),
			removeItem: (k: string) => void data.delete(k)
		},
		location: { href: `http://acme.test${pathname}${search}`, pathname, search },
		addEventListener: vi.fn(),
		removeEventListener: vi.fn()
	};
	vi.stubGlobal('window', win);
	return win;
}

/** A supplier token the keeper can read the timing claims of. */
function liveToken(): string {
	const now = Math.floor(Date.now() / 1000);
	const b64 = (o: unknown) => btoa(JSON.stringify(o)).replace(/=+$/, '');
	return `${b64({ alg: 'HS256' })}.${b64({ exp: now + 1800, rat: now, sxp: now + 3600 })}.s`;
}

beforeEach(() => {
	fetchMock.mockReset();
	vi.stubGlobal('fetch', fetchMock);
});

afterEach(() => {
	vi.unstubAllGlobals();
});

describe('portalApi on a 401 to a signed-in supplier', () => {
	it('throws the shared ApiError with status 401, not a bare Error', async () => {
		browserAt('/portal/invoices');
		setPortalToken('supplier-jwt');
		respond({ detail: 'Token expired' }, 401);

		const err = await portalApi.get('/api/portal/invoices').catch((e: unknown) => e);

		expect(err).toBeInstanceOf(ApiError);
		expect((err as InstanceType<typeof ApiError>).status).toBe(401);
	});

	it('forgets the token and returns to the same portal page and query after sign-in', async () => {
		const win = browserAt('/portal/invoices', '?status=paid&chat=7');
		setPortalToken('supplier-jwt');
		respond({ detail: 'Token expired' }, 401);

		await portalApi.get('/api/portal/invoices').catch(() => undefined);

		expect(getPortalToken()).toBeNull();
		expect(win.location.href).toBe(
			`/portal/login?next=${encodeURIComponent('/portal/invoices?status=paid&chat=7')}`
		);
	});

	it('does the same for a file download (the remittance PDF)', async () => {
		const win = browserAt('/portal/payments', '?page=2');
		setPortalToken('supplier-jwt');
		respond({ detail: 'Token expired' }, 401);

		const err = await portalApi.download('/api/portal/payments/p1/remittance').catch((e) => e);

		expect(err).toBeInstanceOf(ApiError);
		expect((err as InstanceType<typeof ApiError>).status).toBe(401);
		expect(getPortalToken()).toBeNull();
		expect(win.location.href).toBe(
			`/portal/login?next=${encodeURIComponent('/portal/payments?page=2')}`
		);
	});

	it('bounces to the bare sign-in when the page is not a portal page to return to', async () => {
		const win = browserAt('/portal/login');
		setPortalToken('supplier-jwt');
		respond({ detail: 'Token expired' }, 401);

		await portalApi.get('/api/portal/auth/me').catch(() => undefined);

		expect(win.location.href).toBe('/portal/login');
	});

	it('lets the session keeper read the 401 as an ended session, not a failed renewal', async () => {
		const win = browserAt('/portal/invoices', '?chat=7');
		vi.stubGlobal('document', {
			addEventListener: vi.fn(),
			removeEventListener: vi.fn(),
			visibilityState: 'visible'
		});
		setPortalToken(liveToken());
		respond({ detail: 'Token expired' }, 401);

		portalSessionKeeper.start();
		await portalSessionKeeper.staySignedIn();
		portalSessionKeeper.stop();

		expect(fetchMock).toHaveBeenCalledWith(
			'http://api.test/api/portal/auth/session/renew',
			expect.objectContaining({ method: 'POST' })
		);
		// A bare `Error` here read as "renewal failed, retry" and raised the
		// keeper's renew-error state over a session that was already gone.
		expect(portalSessionKeeper.renewError).toBe(false);
		expect(win.location.href).toBe(`/portal/login?next=${encodeURIComponent('/portal/invoices?chat=7')}`);
	});
});

describe('portalApi on a 401 with no token sent', () => {
	it('is not a session expiry: no bounce, the refusal surfaces to the page', async () => {
		const win = browserAt('/portal/login', '?next=%2Fportal%2Finvoices');
		respond({ detail: 'Invalid credentials' }, 401);

		const err = await portalApi
			.post('/api/portal/auth/login', { email: 'a@b.test', password: 'x' })
			.catch((e: unknown) => e);

		expect(err).toBeInstanceOf(ApiError);
		expect((err as InstanceType<typeof ApiError>).status).toBe(401);
		expect((err as Error).message).toBe('Invalid credentials');
		expect(win.location.href).toBe('http://acme.test/portal/login?next=%2Fportal%2Finvoices');
	});
});
