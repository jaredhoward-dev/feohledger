/**
 * How a vendor's list on /tax (`UsdFiguresModal`, decisions §910) meets the one
 * US-dollar figure form (`payments/UsdFigureModal`). Pure, so vitest reaches it
 * without a page.
 */
import type { Payment } from '#lib/types/payment.ts';
import type { VendorUsdFigure } from '#lib/types/tax.ts';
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

/** The list with one payment's figure as the server now holds it. */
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
					usd_reported_as_of: saved.usd_reported_as_of ?? null
				}
			: r
	);
}
