// @vitest-environment jsdom
import { flushSync, mount, unmount, type Component } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/** Every call a dialog makes goes through one held promise the test settles. */
const calls = vi.hoisted(() => ({
	send: vi.fn(),
	settle: undefined as undefined | { resolve: (v: unknown) => void; reject: (e: unknown) => void }
}));

// Vitest resolves `svelte` to its server build, which cannot mount. The dialogs
// here run in jsdom, so this file takes the browser build of the same package,
// by its real path: under any other it would be a second copy of the runtime.
const browserBuild = vi.hoisted(() => async (file: string) => {
	const { realpathSync } = await import('node:fs');
	return vi.importActual(`${realpathSync('node_modules/svelte')}/src/${file}`);
});
vi.mock('svelte', () => browserBuild('index-client.js'));
vi.mock('svelte/internal/init-operations', () => browserBuild('internal/init-operations.js'));
vi.mock('#lib/api.ts', () => ({ api: { post: calls.send }, ApiError: class ApiError extends Error {} }));
vi.mock('#lib/api/payments.ts', () => ({
	voidPayment: calls.send,
	retryVoidCardCancel: calls.send,
	recordPaymentOutside: calls.send,
	acceptPaymentSettlement: calls.send,
	retryRunErpSync: calls.send
}));
vi.mock('#lib/components/ui/Toast.svelte', () => ({ toast: vi.fn() }));
vi.mock('#lib/i18n/store.svelte.ts', async () => {
	const { EN_ALL } = await import('#lib/i18n/allMessages.ts');
	const { interpolate } = await import('#lib/i18n/interpolate.ts');
	return {
		ensureSlices: async () => {},
		hasMessage: (key: string) => key in EN_ALL,
		m: (key: string, params?: Record<string, string | number>) =>
			interpolate((EN_ALL as Record<string, string>)[key] ?? key, params, 'en')
	};
});

import ComplianceHoldModal from './ComplianceHoldModal.svelte';
import RecordOutsideModal from './RecordOutsideModal.svelte';
import RunErpSyncModal from './RunErpSyncModal.svelte';
import SettlementAcceptModal from './SettlementAcceptModal.svelte';
import VoidPaymentModal from './VoidPaymentModal.svelte';
import page from '../../../routes/payments/+page.svelte?raw';

/**
 * A payment dialog holds the only copy of its call's state, so it must not go
 * while the call runs: the answer would be lost (a voided payment whose card
 * is still spendable), and the row could be opened and sent again (decisions
 * §998). Escape, the backdrop and Cancel are all refused until the answer.
 */

const payment = {
	id: 'pay-1',
	invoice_number: 'INV-1',
	vendor_name: 'Acme Paper',
	amount: '1200.00',
	currency: 'EUR',
	settled_amount: '1150.00',
	settled_currency: 'EUR',
	status: 'submitted'
};
const item = {
	id: 'inv-1',
	invoice_number: 'INV-1',
	vendor_name: 'Acme Paper',
	amount: '100.00',
	currency: 'EUR'
};
const run = { id: 'run-1', payment_count: 1, total_amount: 100, currency: 'EUR' };

type Case = {
	name: string;
	component: unknown;
	props: Record<string, unknown>;
	/** The text field to fill before submitting, when there is one. */
	field?: string;
	id: string;
};

const CASES: Case[] = [
	{ name: 'VoidPaymentModal', component: VoidPaymentModal, props: { payment }, field: '[data-testid="void-reason"]', id: 'pay-1' },
	{ name: 'RecordOutsideModal', component: RecordOutsideModal, props: { item }, field: 'input[type="text"]', id: 'inv-1' },
	{ name: 'ComplianceHoldModal (release)', component: ComplianceHoldModal, props: { payment, mode: 'release' }, id: 'pay-1' },
	{ name: 'ComplianceHoldModal (dismiss)', component: ComplianceHoldModal, props: { payment, mode: 'dismiss' }, field: '[data-testid="compliance-reason"]', id: 'pay-1' },
	{ name: 'SettlementAcceptModal', component: SettlementAcceptModal, props: { payment }, field: '[data-testid="settlement-reason"]', id: 'pay-1' },
	{ name: 'RunErpSyncModal', component: RunErpSyncModal, props: { run }, id: 'run-1' }
];

const el = <T extends HTMLElement>(selector: string) => {
	const found = document.querySelector<T>(selector);
	if (!found) throw new Error(`nothing matches ${selector}`);
	return found;
};
const cancelButton = () => el<HTMLButtonElement>('.modal-footer .btn-cancel');
const actionButton = () => el<HTMLButtonElement>('.modal-footer button:not(.btn-cancel)');

let mounted: Record<string, unknown> | undefined;
let onclose = vi.fn();
let landed = vi.fn();

function open(c: Case) {
	mounted = mount(c.component as Component<Record<string, unknown>>, {
		target: document.body,
		props: { ...c.props, onclose, onchanged: landed, onrecorded: landed, onresolved: landed, onaccepted: landed, onsynced: landed }
	});
	flushSync();
	if (c.field) {
		const field = el<HTMLInputElement>(c.field);
		field.value = 'REF-1';
		field.dispatchEvent(new Event('input', { bubbles: true }));
		flushSync();
	}
}

/** Submits as the browser would, and once more past the disabled button. */
function submit() {
	actionButton().click();
	flushSync();
	document
		.querySelector('form')
		?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
	flushSync();
}

function tryEveryWayOut() {
	const dialog = el('[role="dialog"]');
	dialog.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
	el('.backdrop').click();
	cancelButton().click();
	flushSync();
}

async function answer(settle: () => void) {
	settle();
	await new Promise((r) => setTimeout(r, 0));
	flushSync();
}

beforeEach(() => {
	onclose = vi.fn();
	landed = vi.fn();
	calls.send.mockReset();
	calls.send.mockImplementation(
		() => new Promise((resolve, reject) => (calls.settle = { resolve, reject }))
	);
});

afterEach(async () => {
	if (mounted) await unmount(mounted);
	mounted = undefined;
	document.body.innerHTML = '';
});

describe.each(CASES)('$name', (c) => {
	it('closes by each way out before the call, naming its own row', () => {
		open(c);
		tryEveryWayOut();
		expect(onclose.mock.calls).toEqual([[c.id], [c.id], [c.id]]);
	});

	it('refuses every way out while the call runs, sends once, and keeps focus in the dialog', async () => {
		open(c);
		actionButton().focus();
		submit();
		expect(calls.send).toHaveBeenCalledTimes(1);
		expect(cancelButton().disabled).toBe(true);

		tryEveryWayOut();
		expect(onclose).not.toHaveBeenCalled();

		// A refused call gives the ways out back, with the dialog still there.
		await answer(() => calls.settle!.reject(new Error('refused')));
		expect(landed).not.toHaveBeenCalled();
		expect(el('[role="dialog"]').contains(document.activeElement)).toBe(true);
		cancelButton().click();
		expect(onclose.mock.calls).toEqual([[c.id]]);
	});
});

describe('VoidPaymentModal, card not closed', () => {
	it('shows the verdict after a mid-call Escape, and holds through the card retry too', async () => {
		open(CASES[0]);
		submit();
		tryEveryWayOut();
		await answer(() =>
			calls.settle!.resolve({ ...payment, void_card_disposition: 'not_closed_retryable' })
		);
		expect(onclose).not.toHaveBeenCalled();
		el('[data-testid="void-card-warning"]');

		el('[data-testid="void-card-retry"]').click();
		flushSync();
		expect(calls.send).toHaveBeenCalledTimes(2);
		tryEveryWayOut();
		expect(onclose).not.toHaveBeenCalled();

		await answer(() => calls.settle!.resolve({ ...payment, void_card_disposition: 'closed' }));
		cancelButton().click();
		expect(onclose.mock.calls).toEqual([['pay-1']]);
	});
});

describe('the page', () => {
	it.each([
		['closeRecordOutside', 'recordTarget', 'recordTarget?.id'],
		['closeVoid', 'voidTarget', 'voidTarget?.id'],
		['closeCompliance', 'complianceTarget', 'complianceTarget?.payment.id'],
		['closeSettlement', 'settlementTarget', 'settlementTarget?.id'],
		['closeErpSync', 'erpSyncTarget', 'erpSyncTarget?.id']
	])('%s clears only the dialog opened on that row', (fn, target, id) => {
		expect(page).toContain(
			`function ${fn}(id: string) {\n\t\tif (${id} === id) ${target} = null;\n\t}`
		);
		expect(page).toContain(`onclose={${fn}}`);
	});
});
