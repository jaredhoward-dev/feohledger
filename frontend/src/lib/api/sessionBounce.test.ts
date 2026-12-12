import { beforeEach, describe, expect, it, vi } from 'vitest';

// `api.ts::endSessionIfRejected`'s bounce to `/login` (decisions §783): a
// client-side SvelteKit `goto`, once per ended session, with the page the
// session ended on kept as `next` and the token gone. Driven against the REAL
// `api.ts` with its SvelteKit-only seams replaced (the `expenses.test.ts`
// arrangement); `$app/navigation`'s `goto` is the spy under test.
const goto = vi.fn();
vi.mock('$app/navigation', () => ({ goto: (...args: unknown[]) => goto(...args) }));
vi.mock('#lib/tenant.ts', () => ({
	getApiBase: () => 'http://api.test',
	getTenantSlug: () => 'acme'
}));
vi.mock('#lib/entity.ts', () => ({ getSelectedEntityId: () => null }));
vi.mock('#lib/i18n/store.svelte.ts', () => ({
	m: (key: string) => key,
	localeReady: () => Promise.resolve()
}));

const fetchMock = vi.fn();
const replace = vi.fn();
let stored: Map<string, string>;
let location: { pathname: string; search: string; replace: typeof replace };

function refuse(status: number, detail?: unknown) {
	return new Response(JSON.stringify(detail === undefined ? {} : { detail }), {
		status,
		headers: { 'Content-Type': 'application/json' }
	});
}

/** A fresh `api.ts` module, so no bounce state leaks between tests. */
async function freshApi() {
	vi.resetModules();
	return import('#lib/api.ts');
}

/** A `goto` the test settles when it chooses. */
function pendingGoto() {
	let settle = { resolve: () => {}, reject: (_e: unknown) => {} };
	goto.mockImplementationOnce(
		() =>
			new Promise<void>((resolve, reject) => {
				settle = { resolve, reject };
			})
	);
	return {
		resolve: () => settle.resolve(),
		reject: (e: unknown) => settle.reject(e)
	};
}

/** Let the bounce's promise chain run. */
const flush = () => new Promise((r) => setTimeout(r, 0));

beforeEach(() => {
	goto.mockReset();
	goto.mockResolvedValue(undefined);
	fetchMock.mockReset();
	replace.mockReset();
	vi.stubGlobal('fetch', fetchMock);
	stored = new Map([
		['auth_token', 'jwt-dead'],
		['auth_token_clock', '0']
	]);
	location = { pathname: '/invoices', search: '?status=new', replace };
	vi.stubGlobal('window', {
		location,
		localStorage: {
			getItem: (k: string) => stored.get(k) ?? null,
			setItem: (k: string, v: string) => void stored.set(k, v),
			removeItem: (k: string) => void stored.delete(k)
		}
	});
});

describe('the session-expiry bounce', () => {
	it('clears the token and goes to /login client-side, keeping the page as next', async () => {
		const { api } = await freshApi();
		fetchMock.mockResolvedValueOnce(refuse(401));

		await expect(api.get('/api/invoices')).rejects.toMatchObject({ status: 401 });

		expect(stored.has('auth_token')).toBe(false);
		expect(stored.has('auth_token_clock')).toBe(false);
		expect(goto).toHaveBeenCalledTimes(1);
		expect(goto).toHaveBeenCalledWith('/login?next=%2Finvoices%3Fstatus%3Dnew', {
			replace: true
		});
		expect(replace).not.toHaveBeenCalled();
	});

	it('navigates once however many in-flight calls the dead session refuses', async () => {
		const { api } = await freshApi();
		const nav = pendingGoto();
		fetchMock.mockImplementation(async () => refuse(401));

		// Fired together: every one of them carries the dead token.
		const calls = [api.get('/api/a'), api.get('/api/b'), api.get('/api/c')];
		await Promise.allSettled(calls);
		expect(goto).toHaveBeenCalledTimes(1);

		// The bounce arrives; a refusal still landing on /login starts nothing.
		location.pathname = '/login';
		location.search = '?next=%2Finvoices%3Fstatus%3Dnew';
		nav.resolve();
		await flush();
		stored.set('auth_token', 'jwt-dead');
		await api.get('/api/late').catch(() => undefined);
		expect(goto).toHaveBeenCalledTimes(1);
	});

	it('bounces again for a later session once the first bounce has settled', async () => {
		const { api, setToken } = await freshApi();
		fetchMock.mockImplementation(async () => refuse(401));

		await api.get('/api/a').catch(() => undefined);
		await flush();
		// Signed in again (on a page an unsaved-changes prompt kept open), and
		// that session ends too.
		setToken('jwt-next');
		await api.get('/api/b').catch(() => undefined);

		expect(goto).toHaveBeenCalledTimes(2);
	});

	it('states the other-workspace reason beside next', async () => {
		const { api } = await freshApi();
		fetchMock.mockResolvedValueOnce(
			refuse(403, { code: 'token_tenant_mismatch', message: 'x', params: {} })
		);
		// The token for another workspace is revoked there, best-effort.
		fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }));

		await api.get('/api/invoices').catch(() => undefined);

		expect(stored.has('auth_token')).toBe(false);
		expect(goto).toHaveBeenCalledWith(
			'/login?reason=other_workspace&next=%2Finvoices%3Fstatus%3Dnew',
			{ replace: true }
		);
	});

	it('falls back to a document load only when the router cannot navigate', async () => {
		const { api } = await freshApi();
		const nav = pendingGoto();
		fetchMock.mockResolvedValueOnce(refuse(401));

		await api.get('/api/invoices').catch(() => undefined);
		expect(replace).not.toHaveBeenCalled();
		nav.reject(new Error('Cannot call goto(...) before the router is started'));
		await flush();

		expect(replace).toHaveBeenCalledWith('/login?next=%2Finvoices%3Fstatus%3Dnew');
	});

	it('leaves an anonymous 401 (wrong credentials) to the caller: no bounce', async () => {
		const { api } = await freshApi();
		stored.clear();
		fetchMock.mockResolvedValueOnce(refuse(401));

		await expect(api.post('/api/auth/login', {})).rejects.toMatchObject({ status: 401 });

		expect(goto).not.toHaveBeenCalled();
		expect(replace).not.toHaveBeenCalled();
	});
});
