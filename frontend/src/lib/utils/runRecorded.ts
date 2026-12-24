import type { MessageKey } from '#lib/i18n/messages.ts';

/** The recorded counts `GET /api/payments/runs/` and `/runs/{id}` both carry
 *  (`schemas/payment.py::PaymentRunResponse`, decisions §909). */
export interface RunRecordedCounts {
	/** Settled payments FeohLedger made whose invoice has a bill in the
	 *  connected accounting system. */
	payments_recordable?: number;
	/** Those the accounting system confirmed; `null` when nothing here writes
	 *  payments back, so no claim is made. */
	payments_recorded?: number | null;
	/** Those whose outcome was never stored (paid before it was kept). */
	payments_record_unknown?: number;
}

/** How many of the run's recordable payments reached the books, clamped. */
export function runRecordedCount(run: RunRecordedCounts): number {
	return Math.min(run.payments_recordable ?? 0, run.payments_recorded ?? 0);
}

/**
 * What a run says about its settled payments reaching the books, or `null` to
 * say nothing: no accounting system, nothing recordable, or not one payment
 * whose outcome is known ("0 of 12 recorded" would then be false).
 */
export function runRecordedMessage(
	run: RunRecordedCounts
): { key: MessageKey; params?: Record<string, number> } | null {
	const total = run.payments_recordable ?? 0;
	const unknown = run.payments_record_unknown ?? 0;
	if (run.payments_recorded == null || total === 0 || unknown >= total) return null;
	const recorded = runRecordedCount(run);
	if (recorded === total) return { key: 'payments.runs.recorded.all' };
	if (unknown > 0) {
		return { key: 'payments.runs.recorded.someUnknown', params: { recorded, total, unknown } };
	}
	return { key: 'payments.runs.recorded.some', params: { recorded, total } };
}
