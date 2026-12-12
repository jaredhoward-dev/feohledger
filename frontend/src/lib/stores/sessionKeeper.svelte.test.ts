import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// The keeper is built over a client (decisions §780): the employee app's
// (`sessionKeeper`) and the supplier portal's (`portalSessionKeeper`) differ
// only in that client. These pin that each renews against its OWN token and
// endpoint, and that a coded refusal is handled the same way on both.

const employeePost = vi.fn();
const employeeBounce = vi.fn();

vi.mock('#lib/api.ts', () => {
	class ApiError extends Error {
		status: number;
		code: string | null;
		constructor(message: string, status: number, code: string | null = null) {
			super(message);
			this.status = status;
			this.code = code;
		}
	}
	let token: string | null = null;
	return {
		ApiError,
		api: { post: (...args: unknown[]) => employeePost(...args) },
		getToken: () => token,
		setToken: (t: string) => {
			token = t;
		},
		clearToken: () => {
			token = null;
		},
		getTokenClockOffset: () => 0,
		bounceToLogin: (path: string) => employeeBounce(path)
	};
});

import { ApiError, setToken as setEmployeeToken } from '#lib/api.ts';
import {
	createSessionKeeper,
	sessionKeeper,
	SESSION_RENEWAL_REFUSED,
	type SessionKeeperClient
} from '#lib/stores/sessionKeeper.svelte.ts';

function jwt(claims: Record<string, number>): string {
	const b64 = (o: unknown) => btoa(JSON.stringify(o)).replace(/=+$/, '');
	return `${b64({ alg: 'HS256' })}.${b64(claims)}.sig`;
}

function freshToken(): string {
	const now = Math.floor(Date.now() / 1000);
	return jwt({ exp: now + 1800, rat: now, sxp: now + 12 * 3600 });
}

function fakeClient() {
	let token: string | null = freshToken();
	const client = {
		renewPath: '/api/portal/auth/session/renew',
		tokenStorageKey: 'portal_auth_token',
		getToken: vi.fn((): string | null => token),
		setToken: vi.fn((t: string) => {
			token = t;
		}),
		clearToken: vi.fn(() => {
			token = null;
		}),
		getClockOffset: () => 0,
		post: vi.fn<(path: string, body: unknown) => Promise<any>>(),
		loginPath: vi.fn((_reason: 'idle' | 'expired', next: string) => `/portal/login?next=${next}`),
		bounce: vi.fn<(path: string) => void>()
	};
	// Type-checks the fake against the real interface the keeper takes.
	const asClient: SessionKeeperClient = client;
	void asClient;
	return client;
}

beforeEach(() => {
	const listeners = { addEventListener: vi.fn(), removeEventListener: vi.fn() };
	vi.stubGlobal('window', {
		...listeners,
		location: { href: '', pathname: '/portal/invoices', search: '' }
	});
	vi.stubGlobal('document', { ...listeners, visibilityState: 'visible' });
	employeePost.mockReset();
	employeeBounce.mockReset();
});

afterEach(() => {
	vi.unstubAllGlobals();
});

describe('createSessionKeeper', () => {
	it('renews through its own client, at its own endpoint, and stores the new token', async () => {
		const renewed = freshToken() + 'x';
		const client = fakeClient();
		client.post.mockResolvedValue({ access_token: renewed });
		const keeper = createSessionKeeper(client);
		keeper.start();
		await keeper.staySignedIn();
		keeper.stop();

		expect(client.post).toHaveBeenCalledWith('/api/portal/auth/session/renew', {});
		expect(client.setToken).toHaveBeenCalledWith(renewed);
		expect(employeePost).not.toHaveBeenCalled();
		expect(keeper.renewError).toBe(false);
	});

	it('reads a coded refusal as final, not as a failure to retry', async () => {
		const client = fakeClient();
		client.post.mockRejectedValue(
			new ApiError('refused', 403, SESSION_RENEWAL_REFUSED)
		);
		const keeper = createSessionKeeper(client);
		keeper.start();
		await keeper.staySignedIn();

		expect(client.setToken).not.toHaveBeenCalled();
		expect(keeper.renewError).toBe(false);
		keeper.stop();
	});

	it('does not store a renewal when another tab changed the token meanwhile', async () => {
		const client = fakeClient();
		client.post.mockImplementation(async () => {
			client.getToken.mockReturnValue('someone-else');
			return { access_token: 'late' };
		});
		const keeper = createSessionKeeper(client);
		keeper.start();
		await keeper.staySignedIn();
		keeper.stop();
		expect(client.setToken).not.toHaveBeenCalled();
	});
});

/** A token whose idle window closed a minute ago, under a 12-hour deadline
 *  still hours away: an idle expiry. */
function idleExpiredToken(): string {
	const now = Math.floor(Date.now() / 1000);
	return jwt({ exp: now - 60, rat: now - 1860, sxp: now + 6 * 3600 });
}

/** A token that reached its 12-hour deadline: nothing could have renewed it. */
function finalExpiredToken(): string {
	const now = Math.floor(Date.now() / 1000);
	return jwt({ exp: now - 60, rat: now - 1860, sxp: now - 60 });
}

describe('createSessionKeeper at expiry (decisions §785)', () => {
	it('clears the token and takes the client bounce to sign-in, never a document load', () => {
		const client = fakeClient();
		client.getToken.mockReturnValue(idleExpiredToken());
		(window.location as { search: string }).search = '?status=paid';
		const keeper = createSessionKeeper(client);
		keeper.start();

		expect(client.clearToken).toHaveBeenCalledTimes(1);
		expect(client.loginPath).toHaveBeenCalledWith('idle', '/portal/invoices?status=paid');
		expect(client.bounce).toHaveBeenCalledTimes(1);
		expect(client.bounce).toHaveBeenCalledWith('/portal/login?next=/portal/invoices?status=paid');
		// The document is left alone: setting it cancelled whatever navigation
		// the browser already had in flight (#868).
		expect(window.location.href).toBe('');
		expect(keeper.warning).toBeNull();

		// Ended means stopped: its listeners are gone, so no later tick or input
		// starts a second bounce.
		expect(window.removeEventListener).toHaveBeenCalledWith('storage', expect.any(Function));
		keeper.stop();
	});

	it('ends a session at its 12-hour deadline as expired, not idle', () => {
		const client = fakeClient();
		client.getToken.mockReturnValue(finalExpiredToken());
		const keeper = createSessionKeeper(client);
		keeper.start();

		expect(client.loginPath).toHaveBeenCalledWith('expired', '/portal/invoices');
		expect(client.bounce).toHaveBeenCalledTimes(1);
		keeper.stop();
	});

	it('does not bounce a live session', () => {
		const client = fakeClient();
		const keeper = createSessionKeeper(client);
		keeper.start();
		keeper.stop();
		expect(client.bounce).not.toHaveBeenCalled();
		expect(client.clearToken).not.toHaveBeenCalled();
	});
});

describe('sessionKeeper (employee)', () => {
	it('still renews the employee token at POST /api/auth/session/renew', async () => {
		setEmployeeToken(freshToken());
		employeePost.mockResolvedValue({ access_token: 'renewed-employee' });
		sessionKeeper.start();
		await sessionKeeper.staySignedIn();
		sessionKeeper.stop();
		expect(employeePost).toHaveBeenCalledWith('/api/auth/session/renew', {});
	});

	it('ends an expired session through api.ts\'s /login bounce, with reason and next', () => {
		setEmployeeToken(idleExpiredToken());
		(window.location as { pathname: string; search: string }).pathname = '/invoices';
		(window.location as { pathname: string; search: string }).search = '?status=new';
		sessionKeeper.start();
		sessionKeeper.stop();

		expect(employeeBounce).toHaveBeenCalledTimes(1);
		expect(employeeBounce).toHaveBeenCalledWith(
			`/login?reason=idle&next=${encodeURIComponent('/invoices?status=new')}`
		);
		expect(window.location.href).toBe('');
	});
});
