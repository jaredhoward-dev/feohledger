import { render } from 'svelte/server';
import { describe, expect, it, vi } from 'vitest';

// Nothing here calls the server; the client's own imports need a browser app.
vi.mock('#lib/api.ts', () => ({ api: {}, ApiError: class ApiError extends Error {} }));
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

import CorridorQuotesModal from './CorridorQuotesModal.svelte';
import RecordOutsideModal from './RecordOutsideModal.svelte';
import RunErpSyncModal from './RunErpSyncModal.svelte';
import VoidPaymentModal from './VoidPaymentModal.svelte';
import ComplianceHoldModal from './ComplianceHoldModal.svelte';
import SettlementAcceptModal from './SettlementAcceptModal.svelte';
import page from '../../../routes/payments/+page.svelte?raw';
import type { Payment } from '#lib/types/payment.ts';
import { localToday } from '#lib/types/paymentExecution.ts';

/**
 * The /payments dialogs fetched when their row action is pressed (decisions
 * §998). What each does once open is the e2e suite's (`record-outside`,
 * `corridor-quotes`, `recovery-exits`); these pin the state each opens in,
 * which it now derives from its props instead of an `open…()` in the page.
 */

const noop = () => {};
const item = {
	id: 'inv-1',
	invoice_number: 'INV-1',
	vendor_name: 'Acme Paper',
	amount: '100.00',
	payable_amount: '90.00',
	currency: 'EUR'
};

describe('RecordOutsideModal', () => {
	const open = (extra: Record<string, unknown> = {}) =>
		render(RecordOutsideModal, {
			props: { item: { ...item, ...extra }, onclose: noop, onrecorded: noop }
		}).body;

	it('opens on what a payment today would move, with today as the date', () => {
		const html = open();
		expect(html).toContain('€90.00');
		expect(html).not.toContain('€100.00');
		expect(html).toContain(`value="${localToday()}"`);
		expect(html).not.toContain('record-prefilled-from-erp');
	});

	it('opens on the reference and date the ERP reported, in the currency it stated', () => {
		const html = open({
			erp_reported_payment: {
				exception_id: 'exc-1',
				erp_name: 'Xero',
				method: 'check',
				reference: 'CHK-77',
				paid_on: '2026-12-01',
				amount: '88.00',
				amount_currency: 'USD'
			}
		});
		expect(html).toContain('record-prefilled-from-erp');
		expect(html).toContain('value="CHK-77"');
		expect(html).toContain('value="2026-12-01"');
		expect(html).toContain('$88.00');
	});
});

describe('CorridorQuotesModal', () => {
	it('opens on the advisory notice, waiting for the comparison', () => {
		const html = render(CorridorQuotesModal, { props: { item, onclose: noop } }).body;
		expect(html.indexOf('quotes-advisory')).toBeGreaterThan(-1);
		expect(html.indexOf('quotes-advisory')).toBeLessThan(html.indexOf('quotes-loading'));
		expect(html).not.toContain('quotes-ranking');
	});
});

describe('RunErpSyncModal', () => {
	it('opens on the confirmation, with no result claimed', () => {
		const html = render(RunErpSyncModal, {
			props: {
				run: { id: 'run-12345678', payment_count: 3, total_amount: 500, currency: 'GBP' },
				onclose: noop,
				onsynced: noop
			}
		}).body;
		expect(html).toContain('£500.00');
		expect(html).toContain('erp-sync-warning');
		expect(html).toContain('erp-sync-confirm');
		expect(html).not.toContain('erp-sync-outcome');
	});
});

const payment = (extra: Partial<Payment> = {}) =>
	({
		id: 'pay-1',
		invoice_number: 'INV-1',
		vendor_name: 'Acme Paper',
		amount: '1200.00',
		currency: 'EUR',
		status: 'submitted',
		...extra
	}) as Payment;

describe('VoidPaymentModal', () => {
	const open = (status: string) =>
		render(VoidPaymentModal, {
			props: {
				payment: payment({ status } as Partial<Payment>),
				onclose: noop,
				onchanged: noop
			}
		}).body;

	it('states the hold a settled payment’s void opens, in place of the re-pay warning', () => {
		expect(open('completed')).toContain('void-settled-hold');
		expect(open('completed')).not.toContain('void-repay-warning');
		expect(open('submitted')).toContain('void-repay-warning');
		expect(open('submitted')).not.toContain('void-settled-hold');
	});

	it('opens on the reason, with no card verdict claimed', () => {
		const html = open('submitted');
		expect(html).toContain('void-confirm');
		expect(html).not.toContain('void-card-close');
	});
});

describe('ComplianceHoldModal', () => {
	const open = (mode: 'release' | 'dismiss') =>
		render(ComplianceHoldModal, {
			props: { payment: payment(), mode, onclose: noop, onresolved: noop }
		}).body;

	it('asks for a reason to dismiss, and none to release', () => {
		expect(open('dismiss')).toContain('data-testid="compliance-reason"');
		expect(open('release')).not.toContain('data-testid="compliance-reason"');
	});
});

describe('SettlementAcceptModal', () => {
	it('states each figure in the currency the server gave it', () => {
		const html = render(SettlementAcceptModal, {
			props: {
				payment: payment({ settled_amount: '1150.00', settled_currency: 'USD' }),
				onclose: noop,
				onaccepted: noop
			}
		}).body;
		expect(html).toContain('€1,200.00');
		expect(html).toContain('$1,150.00');
	});
});

describe('the page', () => {
	it.each([
		'RecordOutsideModal',
		'CorridorQuotesModal',
		'RunErpSyncModal',
		'VoidPaymentModal',
		'ComplianceHoldModal',
		'SettlementAcceptModal'
	])(
		'fetches %s only when it is opened',
		(name) => {
			const path = `#lib/components/payments/${name}.svelte`;
			expect(page).toContain(`import('${path}')`);
			// A static import would put it back in the route's own weight.
			expect(page).not.toMatch(new RegExp(`from ['"]${path}['"]`));
		}
	);
});
