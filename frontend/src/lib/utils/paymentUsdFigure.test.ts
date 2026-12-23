import { describe, expect, it } from 'vitest';

import {
	USD_FIGURE_SOURCE_MAX,
	canRecordUsdFigure,
	hasRecordedUsdFigure,
	usdFigureBody,
	usdFigureConfirmBody
} from './paymentUsdFigure';

describe('canRecordUsdFigure', () => {
	it('offers a completed payment in another currency', () => {
		expect(canRecordUsdFigure({ status: 'completed', currency: 'CAD' })).toBe(true);
	});

	it('offers a completed payment whose currency is unknown', () => {
		expect(canRecordUsdFigure({ status: 'completed', currency: null })).toBe(true);
		expect(canRecordUsdFigure({ status: 'completed' })).toBe(true);
	});

	it('does not offer a payment in US dollars, however the code is cased', () => {
		expect(canRecordUsdFigure({ status: 'completed', currency: 'USD' })).toBe(false);
		expect(canRecordUsdFigure({ status: 'completed', currency: ' usd ' })).toBe(false);
	});

	it('does not offer a payment that has not completed', () => {
		for (const status of ['pending', 'processing', 'failed', 'cancelled'] as const) {
			expect(canRecordUsdFigure({ status, currency: 'CAD' })).toBe(false);
		}
	});
});

describe('hasRecordedUsdFigure', () => {
	it('reads a recorded figure, in either wire shape', () => {
		expect(hasRecordedUsdFigure({ usd_reported_amount: '2190.00' })).toBe(true);
		expect(hasRecordedUsdFigure({ usd_reported_amount: 2190 })).toBe(true);
	});

	it('reads null or absent as none', () => {
		expect(hasRecordedUsdFigure({ usd_reported_amount: null })).toBe(false);
		expect(hasRecordedUsdFigure({})).toBe(false);
	});
});

describe('usdFigureBody', () => {
	const today = '2026-07-10';
	const good = { amount: '2190.5', source: ' Bank of Canada daily rate ', asOf: '2026-07-01' };

	it('sends the amount as typed, the source trimmed and the date', () => {
		expect(usdFigureBody(good, today)).toEqual({
			ok: true,
			body: {
				usd_amount: '2190.5',
				rate_source: 'Bank of Canada daily rate',
				rate_as_of: '2026-07-01'
			}
		});
	});

	it('keeps a figure a float cannot hold exactly', () => {
		const result = usdFigureBody({ ...good, amount: '9999999999999.99' }, today);
		expect(result.ok && result.body.usd_amount).toBe('9999999999999.99');
	});

	it.each(['', '0', '0.00', '-5', '1.234', '1e3', '12345678901234', 'abc', '.5'])(
		'refuses the amount %j',
		(amount) => {
			const result = usdFigureBody({ ...good, amount }, today);
			expect(result).toEqual({
				ok: false,
				errors: { amount: 'payments.usdFigure.amountInvalid' }
			});
		}
	);

	it('refuses a blank or over-long source', () => {
		for (const source of ['', '   ', 'x'.repeat(USD_FIGURE_SOURCE_MAX + 1)]) {
			const result = usdFigureBody({ ...good, source }, today);
			expect(result).toEqual({
				ok: false,
				errors: { source: 'payments.usdFigure.sourceRequired' }
			});
		}
		expect(usdFigureBody({ ...good, source: 'x'.repeat(USD_FIGURE_SOURCE_MAX) }, today).ok).toBe(
			true
		);
	});

	it('refuses a missing, malformed or future rate date, and takes today', () => {
		for (const asOf of ['', '07/01/2026', '2026-07-11']) {
			const result = usdFigureBody({ ...good, asOf }, today);
			expect(result).toEqual({ ok: false, errors: { asOf: 'payments.usdFigure.dateInvalid' } });
		}
		expect(usdFigureBody({ ...good, asOf: today }, today).ok).toBe(true);
	});

	it('confirms only the exact figure the server judged', () => {
		const asked = usdFigureBody(good, today);
		if (!asked.ok) throw new Error('the figure should be sendable');
		expect(asked.body).not.toHaveProperty('acknowledge_implausible');
		expect(usdFigureConfirmBody(good, today, null)).toBeNull();
		expect(usdFigureConfirmBody(good, today, asked.body)).toEqual({
			...asked.body,
			acknowledge_implausible: true
		});
		// Any field edited since, the call still running or not, withdraws it.
		for (const edit of [{ amount: '1.00' }, { source: 'Another bank' }, { asOf: '2026-01-02' }]) {
			expect(usdFigureConfirmBody({ ...good, ...edit }, today, asked.body)).toBeNull();
		}
		expect(usdFigureConfirmBody({ ...good, amount: '' }, today, asked.body)).toBeNull();
	});

	it('names every field that is wrong at once', () => {
		const result = usdFigureBody({ amount: '', source: '', asOf: '' }, today);
		expect(result.ok).toBe(false);
		if (!result.ok) expect(Object.keys(result.errors).sort()).toEqual(['amount', 'asOf', 'source']);
	});
});
