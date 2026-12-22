import { beforeEach, describe, expect, it, vi } from 'vitest';

// `adminStore.rolesLoaded` decides whether /admin?tab=roles draws DataTable's
// loading row or the settled table: until a roles load has settled the panel
// must not claim "No system roles." (the layout-stability spec measures the
// tab from that first paint). `#lib/api.ts` reaches `$app/env/public` through
// `#lib/tenant.ts`, which only SvelteKit resolves, so it is replaced with the
// one seam the roles path uses.
const get = vi.fn();
const post = vi.fn();
const patch = vi.fn();

vi.mock('#lib/api.ts', () => ({
	api: {
		get: (...args: unknown[]) => get(...args),
		post: (...args: unknown[]) => post(...args),
		patch: (...args: unknown[]) => patch(...args)
	}
}));
// The user and role writes run through the root second-factor prompt, whose
// store reads the i18n store (`$app/env`). The stand-in records the operation
// and answers like a server that demands a proof: the bare call first, then
// the resend with one.
const stepUpOps: string[] = [];
const PROOF = { code: '123456' };
vi.mock('#lib/stores/sensitiveStepUp.svelte.ts', () => ({
	withSensitiveStepUp: async (
		op: string,
		action: (stepUp?: { code: string }) => Promise<unknown>
	) => {
		stepUpOps.push(op);
		await action(undefined);
		return action(PROOF);
	}
}));

async function freshStore() {
	vi.resetModules();
	const mod = await import('./admin.svelte.ts');
	return mod.adminStore;
}

beforeEach(() => {
	get.mockReset();
	post.mockReset();
	patch.mockReset();
	stepUpOps.length = 0;
});

describe('adminStore roles load', () => {
	it('is not loaded until the first roles response settles', async () => {
		const store = await freshStore();
		let resolve!: (v: unknown) => void;
		get.mockReturnValueOnce(new Promise((r) => (resolve = r)));
		expect(store.rolesLoaded).toBe(false);
		const pending = store.fetchRoles();
		expect(store.rolesLoaded).toBe(false);
		resolve([{ id: 'r1', name: 'admin', description: null, is_system: true, permissions: [] }]);
		await pending;
		expect(store.rolesLoaded).toBe(true);
		expect(store.rolesErrored).toBe(false);
		expect(store.roles).toHaveLength(1);
	});

	it('counts a failed load as settled, with the error flag up', async () => {
		const store = await freshStore();
		get.mockRejectedValueOnce(new Error('boom'));
		await store.fetchRoles();
		expect(store.rolesLoaded).toBe(true);
		expect(store.rolesErrored).toBe(true);
	});
});

describe('adminStore role writes ask for a second factor (decisions §678)', () => {
	const role = {
		id: 'r9',
		name: 'Payments',
		description: null,
		is_system: false,
		permissions: ['payment.execute']
	};

	it('creates a role through the role_permissions_update prompt, resending with the proof', async () => {
		const store = await freshStore();
		post.mockResolvedValue(role);
		const data = { name: 'Payments', permissions: ['payment.execute'] };
		await store.createRole(data);
		expect(stepUpOps).toEqual(['role_permissions_update']);
		expect(post.mock.calls).toEqual([
			['/api/admin/roles', data],
			['/api/admin/roles', { ...data, step_up: PROOF }]
		]);
		expect(store.roles).toEqual([role]);
	});

	it('updates a role through the same prompt', async () => {
		const store = await freshStore();
		patch.mockResolvedValue(role);
		const changes = { permissions: ['payment.execute'] };
		await store.updateRole('r9', changes);
		expect(stepUpOps).toEqual(['role_permissions_update']);
		expect(patch.mock.calls).toEqual([
			['/api/admin/roles/r9', changes],
			['/api/admin/roles/r9', { ...changes, step_up: PROOF }]
		]);
	});
});

describe('adminStore.fetchAllUsers (decisions §873)', () => {
	const member = (n: number) => ({ id: `u${n}`, full_name: `Member ${n}`, is_active: true });
	const many = Array.from({ length: 130 }, (_, n) => member(n));
	const pageOf = (url: string) => {
		const q = new URLSearchParams(url.split('?')[1]);
		const size = Number(q.get('page_size'));
		const from = (Number(q.get('page')) - 1) * size;
		return { items: many.slice(from, from + size), total: many.length };
	};

	it('holds every member, past the first page', async () => {
		const store = await freshStore();
		get.mockImplementation(async (url: string) => pageOf(url));
		await store.fetchAllUsers();
		expect(store.users).toHaveLength(130);
		expect(store.users.at(-1)?.id).toBe('u129');
		expect(store.allUsersLoaded).toBe(true);
	});

	it('shows no part of the list while a page is outstanding or has failed', async () => {
		const store = await freshStore();
		get.mockImplementationOnce(async (url: string) => pageOf(url));
		get.mockRejectedValueOnce(new Error('down'));
		await expect(store.fetchAllUsers()).rejects.toThrow('down');
		expect(store.users).toEqual([]);
		expect(store.errored).toBe(true);
		expect(store.allUsersLoaded).toBe(false);
	});

	it('does not call a page another screen loaded the whole list', async () => {
		const store = await freshStore();
		get.mockImplementation(async (url: string) => pageOf(url));
		await store.fetchUsers();
		expect(store.users).toHaveLength(20);
		expect(store.allUsersLoaded).toBe(false);
		await store.fetchAllUsers();
		await store.fetchUsers({ search: 'x' });
		expect(store.allUsersLoaded).toBe(false);
	});
});
