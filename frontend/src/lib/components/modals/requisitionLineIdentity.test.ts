// @vitest-environment jsdom
import { flushSync, mount, unmount, type Component } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const calls = vi.hoisted(() => ({ create: vi.fn(), update: vi.fn() }));

// The browser build of the installed `svelte`, as `dialogBusyClose.test.ts`
// explains: vitest resolves the server build, which cannot mount.
const browserBuild = vi.hoisted(() => async (file: string) => {
	const { realpathSync } = await import('node:fs');
	return vi.importActual(`${realpathSync('node_modules/svelte')}/src/${file}`);
});
vi.mock('svelte', () => browserBuild('index-client.js'));
vi.mock('svelte/internal/init-operations', () => browserBuild('internal/init-operations.js'));
vi.mock('$app/navigation', () => ({ goto: vi.fn() }));
vi.mock('#lib/tenant.ts', () => ({ getTenantStorageKey: () => null }));
vi.mock('#lib/api.ts', () => ({ api: {}, ApiError: class ApiError extends Error {} }));
vi.mock('#lib/api/requisitions.ts', () => ({
	createRequisition: calls.create,
	updateRequisition: calls.update
}));
vi.mock('#lib/stores/auth.svelte.ts', () => ({
	// The clerk: may edit a draft, is offered no budget picker.
	auth: { hasAnyRole: (...roles: string[]) => roles.includes('ap_clerk') }
}));
vi.mock('#lib/stores/orgSettings.svelte.ts', () => ({
	orgCurrency: { currency: 'USD', ensureLoaded: async () => {} }
}));
vi.mock('#lib/components/ui/Toast.svelte', () => ({ toast: vi.fn() }));
vi.mock('#lib/i18n/store.svelte.ts', async () => {
	const { EN_ALL } = await import('#lib/i18n/allMessages.ts');
	const { interpolate } = await import('#lib/i18n/interpolate.ts');
	return {
		ensureSlices: async () => {},
		hasMessage: (key: string) => key in EN_ALL,
		i18n: { locale: 'en' },
		m: (key: string, params?: Record<string, string | number>) =>
			interpolate((EN_ALL as Record<string, string>)[key] ?? key, params, 'en')
	};
});

import RequisitionModal from './RequisitionModal.svelte';

/**
 * `PATCH /api/requisitions/{id}` replaces every line, so the form must send back
 * what it does not edit. It dropped a punch-out line's SKU on any save, a title
 * fix included: the PO, its receipt and the stock push then had no SKU, and the
 * dropped code made the save an edit of the lines, which refuses the person who
 * made it as an approver (decisions §1020).
 */
const line = {
	id: 'line-1',
	line_number: 1,
	catalog_item_id: 'cat-1',
	item_code: 'AB-4471',
	description: 'Toner',
	quantity: 2,
	unit_price: '12.50',
	total: '25.00',
	gl_account_id: 'gl-1',
	uom: 'EA'
};
const draft = {
	id: 'req-1',
	requisition_number: 'REQ-1',
	title: 'Punch-out cart',
	status: 'draft',
	currency: 'USD',
	budget_id: null,
	line_items: [line, { ...line, id: 'line-2', line_number: 2, item_code: null, catalog_item_id: null }]
};

let mounted: Record<string, unknown> | undefined;

function open(requisition: unknown) {
	mounted = mount(RequisitionModal as unknown as Component<Record<string, unknown>>, {
		target: document.body,
		props: { requisition, glAccounts: [], onclose: vi.fn(), onsaved: vi.fn() }
	});
	flushSync();
}

async function save() {
	document
		.querySelector('form')!
		.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
	await new Promise((r) => setTimeout(r, 0));
	flushSync();
}

beforeEach(() => {
	calls.update.mockReset().mockResolvedValue(draft);
	calls.create.mockReset().mockResolvedValue(draft);
});
afterEach(async () => {
	if (mounted) await unmount(mounted);
	mounted = undefined;
	document.body.innerHTML = '';
});

describe('RequisitionModal keeps what a line orders', () => {
	it('sends every line back with its item code and catalog item', async () => {
		open(draft);
		await save();
		expect(calls.update).toHaveBeenCalledTimes(1);
		const [id, body] = calls.update.mock.calls[0];
		expect(id).toBe('req-1');
		expect(body.line_items).toEqual([
			{
				line_number: 1,
				description: 'Toner',
				quantity: 2,
				unit_price: '12.50',
				gl_account_id: 'gl-1',
				uom: 'EA',
				item_code: 'AB-4471',
				catalog_item_id: 'cat-1'
			},
			expect.objectContaining({ line_number: 2, item_code: null, catalog_item_id: null })
		]);
	});

	it('shows the SKU on the one line that has it', () => {
		open(draft);
		const shown = [...document.querySelectorAll('.line-sku')].map((n) => n.textContent);
		expect(shown).toEqual(['SKU AB-4471']);
	});
});
