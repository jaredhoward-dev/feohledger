import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// The supplier portal client's 401 handling (decisions §782). A 401 on a
// request that CARRIED the supplier's token is a session that has ended: the
// token is forgotten, the app goes to `/portal/login?next=<the portal page and
// query it was on>` with a client-side `goto` (once per ended session, the
// employee client's `api/signInBounce.ts`), and the caller gets the shared `ApiError` with status
// 401 — the shape `#lib/api.ts` throws for an employee, and the one the session
// keeper (`stores/sessionKeeper.svelte.ts`) reads as "already over" rather than
// a renewal to retry. A 401 with no token sent, or on a sign-in request even
// when a stale token rode along (bad credentials at sign-in), is not a session
// expiry and is left for the page to show. Driven against the
// REAL modules with only their SvelteKit-only seams replaced (the
// `tokenStorage.test.ts` arrangement).
vi.mock('#lib/tenant.ts', () => ({
	getApiBase: () => 'http://api.test',
	getTenantSlug: () => 'acme',
	getTenantStorageKey: () => 'acme'
}));
vi.mock('#lib/entity.ts', () => ({ getSelectedEntityId: () => null }));
const goto = vi.fn();
vi.mock('$app/navigation', () => ({ goto: (...args: unknown[]) => goto(...args) }));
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
		location: {
			href: `http://acme.test${pathname}${search}`,
			pathname,
			search,
			replace: vi.fn(),
			assign: vi.fn()
		},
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

/** Let a bounce's promise chain settle, so the next one may start. */
const flush = () => new Promise((r) => setTimeout(r, 0));

beforeEach(async () => {
	await flush();
	goto.mockReset();
	goto.mockResolvedValue(undefined);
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
		expect(goto).toHaveBeenCalledWith(
			`/portal/login?next=${encodeURIComponent('/portal/invoices?status=paid&chat=7')}`,
			{ replace: true }
		);
		// A client-side navigation: never a document load, which would abort
		// whatever navigation the browser already had in flight (#868).
		expect(win.location.href).toBe('http://acme.test/portal/invoices?status=paid&chat=7');
		expect(win.location.replace).not.toHaveBeenCalled();
	});

	it('navigates once however many in-flight calls the ended session refuses', async () => {
		const win = browserAt('/portal/invoices');
		setPortalToken('supplier-jwt');
		let settle = () => {};
		goto.mockImplementationOnce(() => new Promise<void>((resolve) => (settle = resolve)));
		fetchMock.mockImplementation(
			async () =>
				new Response(JSON.stringify({ detail: 'Token expired' }), {
					status: 401,
					headers: { 'Content-Type': 'application/json' }
				})
		);

		// Fired together: every one of them carried the dead token.
		await Promise.allSettled([
			portalApi.get('/api/portal/invoices'),
			portalApi.get('/api/portal/summary'),
			portalApi.get('/api/portal/payments')
		]);
		expect(goto).toHaveBeenCalledTimes(1);

		// The bounce arrives; a refusal still landing on /portal/login starts nothing.
		win.location.pathname = '/portal/login';
		settle();
		await flush();
		setPortalToken('supplier-jwt');
		await portalApi.get('/api/portal/late').catch(() => undefined);
		expect(goto).toHaveBeenCalledTimes(1);
	});

	it('does the same for a file download (the remittance PDF)', async () => {
		const win = browserAt('/portal/payments', '?page=2');
		setPortalToken('supplier-jwt');
		respond({ detail: 'Token expired' }, 401);

		const err = await portalApi.download('/api/portal/payments/p1/remittance').catch((e) => e);

		expect(err).toBeInstanceOf(ApiError);
		expect((err as InstanceType<typeof ApiError>).status).toBe(401);
		expect(getPortalToken()).toBeNull();
		expect(goto).toHaveBeenCalledWith(
			`/portal/login?next=${encodeURIComponent('/portal/payments?page=2')}`,
			{ replace: true }
		);
		expect(win.location.replace).not.toHaveBeenCalled();
	});

	it('forgets the token but goes nowhere when the page is already the sign-in page', async () => {
		browserAt('/portal/login');
		setPortalToken('supplier-jwt');
		respond({ detail: 'Token expired' }, 401);

		await portalApi.get('/api/portal/auth/me').catch(() => undefined);

		expect(getPortalToken()).toBeNull();
		expect(goto).not.toHaveBeenCalled();
	});

	it('falls back to a document load only when the router cannot navigate', async () => {
		const win = browserAt('/portal/invoices');
		setPortalToken('supplier-jwt');
		goto.mockRejectedValueOnce(new Error('Cannot call goto(...) before the router is started'));
		respond({ detail: 'Token expired' }, 401);

		await portalApi.get('/api/portal/invoices').catch(() => undefined);
		await flush();

		expect(win.location.replace).toHaveBeenCalledWith(
			`/portal/login?next=${encodeURIComponent('/portal/invoices')}`
		);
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
		expect(goto).toHaveBeenCalledWith(
			`/portal/login?next=${encodeURIComponent('/portal/invoices?chat=7')}`,
			{ replace: true }
		);
		expect(win.location.href).toBe('http://acme.test/portal/invoices?chat=7');
	});
});

describe("the portal session keeper's own expiry (decisions §785)", () => {
	it('takes the same once-only client-side bounce as a 401, never a document load', async () => {
		const win = browserAt('/portal/payments', '?status=paid');
		vi.stubGlobal('document', {
			addEventListener: vi.fn(),
			removeEventListener: vi.fn(),
			visibilityState: 'visible'
		});
		let settle = () => {};
		goto.mockImplementationOnce(() => new Promise<void>((resolve) => (settle = resolve)));
		// Signed in, then left idle past the 30-minute window, with the 12-hour
		// deadline still hours off. Only the clock is faked; timers stay real.
		setPortalToken(liveToken());
		vi.useFakeTimers({ toFake: ['Date'] });
		vi.setSystemTime(Date.now() + 31 * 60 * 1000);

		try {
			portalSessionKeeper.start();
		} finally {
			vi.useRealTimers();
		}

		expect(getPortalToken()).toBeNull();
		expect(goto).toHaveBeenCalledTimes(1);
		expect(goto).toHaveBeenCalledWith(
			`/portal/login?next=${encodeURIComponent('/portal/payments?status=paid')}`,
			{ replace: true }
		);
		// The document is left alone: setting it cancelled a navigation already
		// in flight (#868), and skipped the app's unsaved-changes dialog.
		expect(win.location.href).toBe('http://acme.test/portal/payments?status=paid');
		expect(win.location.replace).not.toHaveBeenCalled();

		// A page call the dead session refuses while that bounce is in flight
		// starts no second navigation: it is the client's one bounce.
		setPortalToken('supplier-jwt');
		respond({ detail: 'Token expired' }, 401);
		await portalApi.get('/api/portal/payments').catch(() => undefined);
		expect(goto).toHaveBeenCalledTimes(1);

		settle();
		await flush();
		portalSessionKeeper.stop();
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

describe('portalApi on a 401 from a sign-in request with a stale token stored', () => {
	for (const [path, body] of [
		['/api/portal/auth/login', { email: 'a@b.test', password: 'wrong' }],
		['/api/portal/auth/mfa/challenge', { challenge_token: 'c', code: '000000' }]
	] as const) {
		it(`${path}: the credentials error reaches the form, no session ends`, async () => {
			browserAt('/portal/login', '?next=%2Fportal%2Finvoices');
			setPortalToken('stale-supplier-jwt');
			respond({ detail: 'Invalid credentials' }, 401);

			const err = await portalApi.post(path, body).catch((e: unknown) => e);

			expect(err).toBeInstanceOf(ApiError);
			expect((err as Error).message).toBe('Invalid credentials');
			expect(goto).not.toHaveBeenCalled();
			// Not this request's to forget: the next sign-in replaces it.
			expect(getPortalToken()).toBe('stale-supplier-jwt');
		});
	}
});
