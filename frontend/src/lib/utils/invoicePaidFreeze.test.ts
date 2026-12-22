import { describe, expect, it } from 'vitest';
import { invoiceFieldFreeze } from './invoicePaidFreeze.ts';

const amounts = {
	code: 'invoice_amounts_have_payments',
	message: 'This invoice has a payment on record…',
};
const payee = {
	code: 'invoice_payee_has_payments',
	message: 'This invoice has a payment on record…',
};

describe('invoiceFieldFreeze (decisions §863)', () => {
	it('leaves money and payee open on an unpaid, unlocked invoice', () => {
		expect(invoiceFieldFreeze({ edit_amounts: null, edit_payee: null }, false)).toEqual({
			amounts: false,
			payee: false,
			paidNote: false,
		});
	});

	it('freezes money and payee and says why when the invoice has a payment', () => {
		expect(invoiceFieldFreeze({ edit_amounts: amounts, edit_payee: payee }, false)).toEqual({
			amounts: true,
			payee: true,
			paidNote: true,
		});
	});

	it('freezes each half from its own verdict', () => {
		expect(invoiceFieldFreeze({ edit_amounts: amounts, edit_payee: null }, false)).toMatchObject({
			amounts: true,
			payee: false,
			paidNote: true,
		});
		expect(invoiceFieldFreeze({ edit_amounts: null, edit_payee: payee }, false)).toMatchObject({
			amounts: false,
			payee: true,
			paidNote: true,
		});
	});

	it('fails closed until the verdicts arrive, without a note', () => {
		expect(invoiceFieldFreeze(undefined, false)).toEqual({ amounts: true, payee: true, paidNote: false });
		expect(invoiceFieldFreeze({}, false)).toEqual({ amounts: true, payee: true, paidNote: false });
	});

	it('leaves the approval lock to state itself', () => {
		expect(invoiceFieldFreeze({ edit_amounts: amounts, edit_payee: payee }, true)).toEqual({
			amounts: true,
			payee: true,
			paidNote: false,
		});
		expect(invoiceFieldFreeze({ edit_amounts: null, edit_payee: null }, true)).toEqual({
			amounts: true,
			payee: true,
			paidNote: false,
		});
	});
});
