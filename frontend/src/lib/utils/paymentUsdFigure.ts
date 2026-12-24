/**
 * Recording a completed payment's US-dollar figure for the 1099
 * (`PUT /api/payments/{id}/usd-reported-amount`, decisions §901): how a
 * History row offers the action (from the server's verdict, §912), and the
 * request body built from the dialog's three fields. Pure, so both are unit-tested without a page.
 */
import { ROLE_NOT_PERMITTED, type ActionRefusal } from '#lib/api/actionVerdicts.ts';
import type { PaymentUsdFigureBody } from '#lib/api/payments.ts';
import type { MessageKey } from '#lib/i18n/messages.ts';
import type { Payment } from '#lib/types/payment.ts';

/** `RecordUsdFigureRequest.rate_source`'s `max_length`. */
export const USD_FIGURE_SOURCE_MAX = 200;

/**
 * The refusals that mean the action does not apply to this row at all, so it
 * is not shown: the reader's role, a payment that has not completed, and one
 * that already states its dollar figure (a dollar leg, or a dollar invoice).
 * Any other refusal is about a figure the reader can see on the row (a
 * correction in a filed tax year), so the action stays, disabled, with the
 * reason (frontend/docs/ui-patterns.md § Whether to offer an action).
 */
const NOT_APPLICABLE = new Set([
	ROLE_NOT_PERMITTED,
	'payment_usd_figure_not_completed',
	'payment_usd_figure_established'
]);

export type UsdFigureOffer =
	| { show: false }
	| {
			show: true;
			/** A figure is recorded: the action corrects it. */
			correcting: boolean;
			/** `null` when the action may be pressed, else why not. */
			refusal: ActionRefusal;
	  };

/**
 * How a History row offers the US-dollar figure, from the server's verdict on
 * the row (`usd_figure_refusal`: the permission, then
 * `payment_usd_figure.usd_figure_write_refusal`, the rule the `PUT` applies;
 * decisions §912). Never the rule restated: a row without the verdict offers
 * nothing (fail closed, like the row's other actions).
 */
export function usdFigureOffer(
	p: Pick<Payment, 'usd_figure_refusal' | 'usd_reported_amount'>
): UsdFigureOffer {
	const refusal = p.usd_figure_refusal;
	if (refusal === undefined) return { show: false };
	if (refusal !== null && NOT_APPLICABLE.has(refusal.code)) return { show: false };
	return { show: true, correcting: hasRecordedUsdFigure(p), refusal };
}

/** Whether the payment already carries a recorded figure (the dialog then
 *  corrects it). */
export function hasRecordedUsdFigure(p: Pick<Payment, 'usd_reported_amount'>): boolean {
	return p.usd_reported_amount !== null && p.usd_reported_amount !== undefined;
}

/** What the dialog needs of a payment: a whole History row has it, and so
 *  does an entry of a vendor's list on /tax. */
export type UsdFigurePayment = Pick<
	Payment,
	| 'id'
	| 'invoice_number'
	| 'vendor_name'
	| 'amount'
	| 'currency'
	| 'completed_at'
	| 'usd_reported_amount'
	| 'usd_reported_rate_source'
	| 'usd_reported_as_of'
>;

export interface UsdFigureInput {
	/** The amount field's exact text. */
	amount: string;
	source: string;
	/** `YYYY-MM-DD`, or `''` when no date is chosen. */
	asOf: string;
}

export type UsdFigureField = 'amount' | 'source' | 'asOf';

export type UsdFigureResult =
	| { ok: true; body: PaymentUsdFigureBody }
	| { ok: false; errors: Partial<Record<UsdFigureField, MessageKey>> };

// Dollars and cents, at most 13 integer digits: what the server's
// `usd_amount` accepts. Plain digits only, so `1e3` is not sent.
const AMOUNT = /^\d{1,13}(\.\d{1,2})?$/;
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

/**
 * The request body, or one error key per field that cannot be sent. The
 * amount goes as the exact text typed, never through a float. `today` is the
 * reader's calendar day (`localToday()`): the server refuses a rate dated
 * after tomorrow (UTC), which a local "today or earlier" always satisfies.
 * The rate date's window around the payment is the server's to state.
 */
export function usdFigureBody(input: UsdFigureInput, today: string): UsdFigureResult {
	const errors: Partial<Record<UsdFigureField, MessageKey>> = {};
	const amount = input.amount.trim();
	if (!AMOUNT.test(amount) || /^[0.]+$/.test(amount)) {
		errors.amount = 'payments.usdFigure.amountInvalid';
	}
	const source = input.source.trim();
	if (!source || source.length > USD_FIGURE_SOURCE_MAX) {
		errors.source = 'payments.usdFigure.sourceRequired';
	}
	if (!ISO_DATE.test(input.asOf) || input.asOf > today) {
		errors.asOf = 'payments.usdFigure.dateInvalid';
	}
	if (Object.keys(errors).length > 0) return { ok: false, errors };
	return { ok: true, body: { usd_amount: amount, rate_source: source, rate_as_of: input.asOf } };
}

/**
 * The body that confirms a figure refused as `payment_usd_figure_implausible`,
 * or `null` when there is nothing to confirm. `refused` is the exact body the
 * server judged: the confirm stands only while the form still states it, so a
 * figure edited since (even while the call was running) is never acknowledged.
 */
export function usdFigureConfirmBody(
	input: UsdFigureInput,
	today: string,
	refused: PaymentUsdFigureBody | null
): PaymentUsdFigureBody | null {
	if (!refused) return null;
	const now = usdFigureBody(input, today);
	const same =
		now.ok &&
		now.body.usd_amount === refused.usd_amount &&
		now.body.rate_source === refused.rate_source &&
		now.body.rate_as_of === refused.rate_as_of;
	return same ? { ...refused, acknowledge_implausible: true } : null;
}
