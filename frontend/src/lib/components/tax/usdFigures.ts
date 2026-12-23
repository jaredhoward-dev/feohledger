/**
 * How a vendor's list on /tax (`UsdFiguresModal`, decisions §910) meets the one
 * US-dollar figure form (`payments/UsdFigureModal`). Pure, so vitest reaches it
 * without a page.
 */
import type { MessageKey } from '#lib/i18n/messages.ts';
import type { Payment } from '#lib/types/payment.ts';
import type { VendorUsdFigure } from '#lib/types/tax.ts';
import { isPositiveAmount } from '#lib/utils/money.ts';
import type { UsdFigurePayment } from '#lib/utils/paymentUsdFigure.ts';

/** A list entry as the payment the form opens on. */
export function asFormPayment(row: VendorUsdFigure, vendorName: string): UsdFigurePayment {
	return {
		id: row.payment_id,
		invoice_number: row.invoice_number,
		vendor_name: vendorName,
		amount: row.amount,
		currency: row.currency,
		completed_at: row.completed_at,
		usd_reported_amount: row.usd_reported_amount,
		usd_reported_rate_source: row.usd_reported_rate_source,
		usd_reported_as_of: row.usd_reported_as_of
	};
}

/** What to say of a recorded figure: where it counts is the backend's answer
 *  (`usd_on_1099` / `usd_paid_by_card`), and unknown until the list is read. */
export function recordedFigureKey(
	row: Pick<VendorUsdFigure, 'usd_on_1099' | 'usd_paid_by_card'>
): MessageKey {
	if (row.usd_on_1099 === null || row.usd_paid_by_card === null) return 'tax.usdFigures.recorded';
	if (!isPositiveAmount(row.usd_paid_by_card)) return 'tax.usdFigures.recordedOnForm';
	return isPositiveAmount(row.usd_on_1099)
		? 'tax.usdFigures.recordedSplit'
		: 'tax.usdFigures.recordedByCard';
}

/** The list with one payment's figure as the server now holds it. The answer
 *  to a save does not say where the figure counts, so that is unknown again. */
export function withSaved(
	rows: readonly VendorUsdFigure[],
	saved: Pick<
		Payment,
		'id' | 'usd_reported_amount' | 'usd_reported_rate_source' | 'usd_reported_as_of'
	>
): VendorUsdFigure[] {
	return rows.map((r) =>
		r.payment_id === saved.id
			? {
					...r,
					usd_reported_amount:
						saved.usd_reported_amount == null ? null : String(saved.usd_reported_amount),
					usd_reported_rate_source: saved.usd_reported_rate_source ?? null,
					usd_reported_as_of: saved.usd_reported_as_of ?? null,
					usd_on_1099: null,
					usd_paid_by_card: null
				}
			: r
	);
}
