/**
 * The History tab's one date per payment (decisions §777, §790): which
 * timestamp the cell prints and the qualifier that says what that day is.
 * Pure, so the rule is unit-tested apart from the payments page.
 *
 * The date is always the one `sort=date` orders by (`completed_at` for a
 * `completed` payment, else `created_at`); only the words beside it change.
 * Never a day the payment does not record: a payment that has not been paid
 * shows the day it was created and says so.
 */

import type { MessageKey } from '#lib/i18n/messages.ts';

/** A payment still on its way to being paid. Anything else that is not
 *  `completed` is terminal and unpaid (failed, cancelled, voided). */
const IN_FLIGHT_PAYMENT_STATUSES = new Set(['pending', 'submitted', 'processing', 'pending_compliance']);

export type PaymentDateQualifier =
	/** A paid day: no qualifier. */
	| null
	/** In flight: the created day, "Created, not yet paid". */
	| 'createdOn'
	/** Terminal and unpaid: the created day, a bare "Created". */
	| 'created'
	/** A run's card leg whose card was issued but whose charge has not cleared:
	 *  `completed_at` is the issue day, and no money has moved yet (§543). */
	| 'cardNotCharged'
	/** A card leg whose charge cleared: `completed_at` is still the day the
	 *  card was issued, not the day the vendor charged it. */
	| 'cardIssued';

export interface PaymentDateFields {
	status: string;
	created_at: string;
	completed_at?: string | null;
	card_charge_settled?: boolean | null;
}

export interface PaymentDate {
	/** ISO timestamp to format. */
	at: string;
	qualifier: PaymentDateQualifier;
}

export function paymentHistoryDate(p: PaymentDateFields): PaymentDate {
	if (p.status === 'completed' && p.completed_at) {
		if (p.card_charge_settled === false) return { at: p.completed_at, qualifier: 'cardNotCharged' };
		if (p.card_charge_settled === true) return { at: p.completed_at, qualifier: 'cardIssued' };
		return { at: p.completed_at, qualifier: null };
	}
	return {
		at: p.created_at,
		qualifier: IN_FLIGHT_PAYMENT_STATUSES.has(p.status) ? 'createdOn' : 'created'
	};
}

/** The message key for a qualifier, `null` for a paid day. */
export function paymentDateQualifierKey(q: PaymentDateQualifier): MessageKey | null {
	switch (q) {
		case 'createdOn':
			return 'payments.history.createdOn';
		case 'created':
			return 'payments.history.created';
		case 'cardNotCharged':
			return 'payments.history.cardNotCharged';
		case 'cardIssued':
			return 'payments.history.cardIssued';
		default:
			return null;
	}
}
