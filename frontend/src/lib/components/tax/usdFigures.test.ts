import { describe, expect, it } from 'vitest';

import type { VendorUsdFigure } from '#lib/types/tax.ts';
import { hasRecordedUsdFigure } from '#lib/utils/paymentUsdFigure.ts';
import { asFormPayment, withSaved } from './usdFigures.ts';

function row(overrides: Partial<VendorUsdFigure> = {}): VendorUsdFigure {
	return {
		payment_id: 'p1',
		invoice_id: 'i1',
		invoice_number: 'INV-CAD',
		amount: '3000.00',
		currency: 'CAD',
		completed_at: '2026-07-01T00:00:00+00:00',
		reference: null,
		usd_reported_amount: null,
		usd_reported_rate_source: null,
		usd_reported_as_of: null,
		...overrides
	};
}

const SAVED = {
	usd_reported_amount: '2190.00',
	usd_reported_rate_source: 'Bank of Canada',
	usd_reported_as_of: '2026-07-01'
};

describe('a vendor’s US-dollar figures', () => {
	it('opens the form on the payment, not the list entry, with its own currency', () => {
		const payment = asFormPayment(row({ currency: null }), 'Contractor');
		expect(payment).toMatchObject({ id: 'p1', vendor_name: 'Contractor', amount: '3000.00' });
		// An invoice naming no currency stays unnamed: never a borrowed dollar.
		expect(payment.currency).toBeNull();
		expect(hasRecordedUsdFigure(payment)).toBe(false);
	});

	it('opens a recorded figure as a correction', () => {
		const payment = asFormPayment(row(SAVED), 'Contractor');
		expect(hasRecordedUsdFigure(payment)).toBe(true);
		expect(payment).toMatchObject(SAVED);
	});

	it('puts what the server saved on its own payment only', () => {
		const [one, two] = withSaved([row(), row({ payment_id: 'p2' })], { id: 'p1', ...SAVED });
		expect(one).toEqual(row(SAVED));
		expect(two).toEqual(row({ payment_id: 'p2' }));
	});
});
