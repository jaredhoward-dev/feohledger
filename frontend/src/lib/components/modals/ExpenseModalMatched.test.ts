// @vitest-environment jsdom
import { flushSync, mount, unmount, type Component } from 'svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';

// Vitest resolves `svelte` to its server build, which cannot mount; see
// `components/payments/dialogBusyClose.test.ts`.
const browserBuild = vi.hoisted(() => async (file: string) => {
	const { realpathSync } = await import('node:fs');
	return vi.importActual(`${realpathSync('node_modules/svelte')}/src/${file}`);
});
vi.mock('svelte', () => browserBuild('index-client.js'));
vi.mock('svelte/internal/init-operations', () => browserBuild('internal/init-operations.js'));
vi.mock('#lib/api/expenses.ts', () => ({
	createExpense: vi.fn(),
	updateExpense: vi.fn(),
	uploadReceipt: vi.fn(),
	receiptUrl: vi.fn()
}));
vi.mock('#lib/stores/auth.svelte.ts', () => ({
	auth: { user: { id: 'u-1' }, hasAnyRole: () => true }
}));
vi.mock('#lib/stores/orgSettings.svelte.ts', () => ({
	orgCurrency: { currency: 'USD', ensureLoaded: async () => {} }
}));
vi.mock('#lib/stores/entity.svelte.ts', () => ({ entityStore: { entities: [] } }));
vi.mock('#lib/components/ui/Toast.svelte', () => ({ toast: vi.fn() }));
vi.mock('#lib/i18n/store.svelte.ts', async () => {
	const { EN_ALL } = await import('#lib/i18n/allMessages.ts');
	const { interpolate } = await import('#lib/i18n/interpolate.ts');
	return {
		ensureSlices: async () => {},
		hasMessage: (key: string) => key in EN_ALL,
		locale: () => 'en',
		m: (key: string, params?: Record<string, string | number>) =>
			interpolate((EN_ALL as Record<string, string>)[key] ?? key, params, 'en')
	};
});

import ExpenseModal from './ExpenseModal.svelte';

/** An expense matched to a card transaction keeps its currency and payment
 *  method; the server refuses to change either (decisions §1014). */
const line = {
	id: 'e-1',
	report_id: null,
	expense_date: '2026-06-01',
	merchant: 'Hotel',
	category: null,
	description: null,
	amount: '100.00',
	currency: 'USD',
	gl_account_id: null,
	receipt_file_key: null,
	payment_method: 'corporate_card',
	status: 'draft',
	reimbursable: true,
	mileage_miles: null,
	created_by_user_id: 'u-1'
};

let mounted: Record<string, unknown> | undefined;
afterEach(async () => {
	if (mounted) await unmount(mounted);
	mounted = undefined;
	document.body.innerHTML = '';
});

function open(card_transaction_id: string | null) {
	mounted = mount(ExpenseModal as unknown as Component<Record<string, unknown>>, {
		target: document.body,
		props: {
			expense: { ...line, card_transaction_id },
			glAccounts: [],
			onclose: () => {},
			onsaved: () => {}
		}
	});
	flushSync();
	const method = [...document.querySelectorAll('select')].find((s) =>
		[...s.options].some((o) => o.value === 'corporate_card')
	);
	return {
		method: method?.disabled,
		currency: document.querySelector<HTMLInputElement>('[data-testid="expense-currency"]')?.disabled,
		merchant: document.querySelector<HTMLInputElement>('input[type="text"]')?.disabled,
		note: document.querySelector('[data-testid="expense-card-matched"]')?.textContent ?? null
	};
}

describe('the expense dialog on a line matched to a card transaction', () => {
	it('locks the currency and payment method, and says why', () => {
		const seen = open('t-1');
		expect(seen).toMatchObject({ method: true, currency: true, merchant: false });
		expect(seen.note).toContain('Unmatch it before changing');
	});

	it('leaves both editable on an unmatched line', () => {
		expect(open(null)).toEqual({ method: false, currency: false, merchant: false, note: null });
	});
});
