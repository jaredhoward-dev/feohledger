/**
 * What the invoice modal may edit on an invoice that has a payment row
 * (backend decisions §857, §863).
 *
 * A payment, in any status (a voided one included), freezes the invoice's
 * money (header amounts, tax rate, currency, line figures) and its payee
 * (vendor, payment method); GL coding, notes and descriptions stay open. The
 * server states the freeze as two verdicts of `GET /review-actions`,
 * `edit_amounts` and `edit_payee`, each `null` or the very refusal `PATCH` /
 * `PUT /line-items` would answer. This reads them beside the approval lock
 * (`edit_financials`), which freezes the same fields and more, and restates
 * no rule of its own.
 */
import { isAllowed, type ActionRefusal } from '#lib/api/actionVerdicts.ts';

export interface PaidFreezeVerdicts {
	edit_amounts?: ActionRefusal;
	edit_payee?: ActionRefusal;
}

export interface InvoiceFieldFreeze {
	/** Header money, tax rate, currency, and each line's quantity, unit price,
	 *  tax and total; adding or removing a line too. */
	amounts: boolean;
	/** The vendor and the payment method. */
	payee: boolean;
	/** Whether the payment freeze (not the approval lock) is why: the modal
	 *  then says so beside the fields. */
	paidNote: boolean;
}

/**
 * Which money and payee fields are frozen, from the server's verdicts.
 * `financiallyLocked` is the modal's reading of `edit_financials`. **Fails
 * closed:** verdicts not yet answered (or a response without the key) freeze
 * the fields, as an unanswered `edit_financials` does; the note is shown only
 * for a refusal the server actually gave.
 */
export function invoiceFieldFreeze(
	verdicts: PaidFreezeVerdicts | undefined,
	financiallyLocked: boolean
): InvoiceFieldFreeze {
	const amountsRefused = !!verdicts?.edit_amounts;
	const payeeRefused = !!verdicts?.edit_payee;
	return {
		amounts: financiallyLocked || !isAllowed(verdicts?.edit_amounts),
		payee: financiallyLocked || !isAllowed(verdicts?.edit_payee),
		paidNote: !financiallyLocked && (amountsRefused || payeeRefused),
	};
}
