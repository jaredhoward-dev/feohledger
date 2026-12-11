import { beforeEach, describe, expect, it, vi } from 'vitest';

// The workspaces store against a stubbed api client (`#lib/api.ts` reaches
// `$app/env/public`, which only SvelteKit resolves): `api.get` and the token
// the list is remembered against.
let token: string | null = 'token-a';
const get = vi.fn();

vi.mock('#lib/api.ts', () => ({
	api: { get: (...args: unknown[]) => get(...args) },
	getToken: () => token
}));
// `#lib/tenant.ts` reads the build's platform domains from `$app/env/public`.
vi.mock('#lib/tenant.ts', () => ({
	isPlatformWorkspaceHost: (hostname: string) => hostname.endsWith('.example.com')
}));

/** A JWT-shaped token: only its payload is read, and never verified. */
function jwt(claims: Record<string, unknown>): string {
	const part = (value: unknown) =>
		btoa(JSON.stringify(value)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
	return `${part({ alg: 'HS256' })}.${part(claims)}.signature`;
}

const { workspaces } = await import('./workspaces.svelte.ts');

const ACME = {
	name: 'Acme Corp',
	slug: 'acme',
	sign_in_url: 'https://acme.example.com/login',
	current: true,
	is_owner: true,
	role_names: ['admin']
};
const GLOBEX = {
	name: 'Globex',
	slug: 'globex',
	sign_in_url: 'https://globex.example.com/login',
	current: false,
	is_owner: false,
	role_names: []
};

/** A request the test settles when it chooses. */
function pending() {
	let resolve!: (value: unknown) => void;
	let reject!: (reason: unknown) => void;
	const promise = new Promise((res, rej) => {
		resolve = res;
		reject = rej;
	});
	return { promise, resolve, reject };
}

beforeEach(() => {
	token = 'token-a';
	get.mockReset();
	workspaces.reset();
});

describe('workspaces store', () => {
	it('reads the listing once and keeps it for the session', async () => {
		get.mockResolvedValue([ACME, GLOBEX]);
		expect(workspaces.status).toBe('idle');
		expect(workspaces.several).toBe(false);

		await workspaces.ensureLoaded();
		expect(get).toHaveBeenCalledExactlyOnceWith('/api/auth/memberships');
		expect(workspaces.status).toBe('ready');
		expect(workspaces.current?.slug).toBe('acme');
		expect(workspaces.others.map((w) => w.slug)).toEqual(['globex']);
		expect(workspaces.several).toBe(true);

		// Every later page asks again; none of them reaches the network.
		await workspaces.ensureLoaded();
		await workspaces.ensureLoaded();
		expect(get).toHaveBeenCalledTimes(1);
	});

	it('shares one request between callers that ask together', async () => {
		const request = pending();
		get.mockReturnValue(request.promise);
		const first = workspaces.ensureLoaded();
		const second = workspaces.ensureLoaded();
		expect(workspaces.status).toBe('loading');
		request.resolve([ACME]);
		await Promise.all([first, second]);
		expect(get).toHaveBeenCalledTimes(1);
		expect(workspaces.status).toBe('ready');
	});

	it('has nowhere to switch to with one workspace', async () => {
		get.mockResolvedValue([ACME]);
		await workspaces.ensureLoaded();
		expect(workspaces.several).toBe(false);
		expect(workspaces.others).toEqual([]);
	});

	it('says a failed read failed, and does not repeat it until asked to', async () => {
		get.mockRejectedValue(new Error('network'));
		await workspaces.ensureLoaded();
		expect(workspaces.status).toBe('error');
		expect(workspaces.all).toEqual([]);
		expect(workspaces.several).toBe(false);

		// An effect calling again must not loop on the failure.
		await workspaces.ensureLoaded();
		expect(get).toHaveBeenCalledTimes(1);

		get.mockResolvedValue([ACME, GLOBEX]);
		await workspaces.reload();
		expect(get).toHaveBeenCalledTimes(2);
		expect(workspaces.status).toBe('ready');
		expect(workspaces.several).toBe(true);
	});

	it('reads again for a different session, and never shows it the last one\'s list', async () => {
		get.mockResolvedValue([ACME, GLOBEX]);
		await workspaces.ensureLoaded();
		expect(workspaces.several).toBe(true);

		// Signed out and in again in this tab — as an identity-provider session
		// this time, which is told its own workspace alone.
		token = 'token-b';
		const request = pending();
		get.mockReturnValue(request.promise);
		const load = workspaces.ensureLoaded();
		expect(workspaces.all).toEqual([]);
		expect(workspaces.several).toBe(false);
		request.resolve([ACME]);
		await load;
		expect(get).toHaveBeenCalledTimes(2);
		expect(workspaces.all.map((w) => w.slug)).toEqual(['acme']);
	});

	it('keeps the list when the session keeper renews the token', async () => {
		// A renewal issues a new token for the SAME session: same account, same
		// session handle, later expiry. That is not a new sign-in.
		token = jwt({ sub: 'u-1', jti: 'session-1', exp: 1000 });
		get.mockResolvedValue([ACME, GLOBEX]);
		await workspaces.ensureLoaded();
		token = jwt({ sub: 'u-1', jti: 'session-1', exp: 2000 });
		await workspaces.ensureLoaded();
		expect(get).toHaveBeenCalledTimes(1);
		expect(workspaces.several).toBe(true);

		// Another session of the same account (signed in again, perhaps by
		// another method) is told its own list.
		token = jwt({ sub: 'u-1', jti: 'session-2', exp: 2000 });
		get.mockResolvedValue([ACME]);
		await workspaces.ensureLoaded();
		expect(get).toHaveBeenCalledTimes(2);
		expect(workspaces.several).toBe(false);

		// And another account that somehow carried the same handle is not it.
		token = jwt({ sub: 'u-2', jti: 'session-2', exp: 2000 });
		await workspaces.ensureLoaded();
		expect(get).toHaveBeenCalledTimes(3);
	});

	it('links only to workspace hosts of the platform', async () => {
		get.mockResolvedValue([ACME, { ...GLOBEX, sign_in_url: 'https://globex.evil.example/login' }]);
		await workspaces.ensureLoaded();
		expect(workspaces.others).toHaveLength(1);
		expect(workspaces.others[0].sign_in_url).toBeNull();
	});

	it('drops an answer that belongs to a session since replaced', async () => {
		const stale = pending();
		get.mockReturnValueOnce(stale.promise);
		const first = workspaces.ensureLoaded();

		token = 'token-b';
		get.mockResolvedValueOnce([ACME]);
		await workspaces.ensureLoaded();
		expect(workspaces.all.map((w) => w.slug)).toEqual(['acme']);

		stale.resolve([ACME, GLOBEX]);
		await first;
		expect(workspaces.all.map((w) => w.slug)).toEqual(['acme']);
		expect(workspaces.status).toBe('ready');
	});

	it('holds nothing for a signed-out page and asks for nothing', async () => {
		get.mockResolvedValue([ACME, GLOBEX]);
		await workspaces.ensureLoaded();
		token = null;
		await workspaces.ensureLoaded();
		expect(workspaces.status).toBe('idle');
		expect(workspaces.all).toEqual([]);
		expect(get).toHaveBeenCalledTimes(1);
	});
});
