/**
 * The per-row outcome of `POST /api/invoices/bulk/status`, for the invoices
 * page's results list.
 *
 * The server answers with a count (`updated`), the rows it skipped (each with
 * its coded reason) and, for an approval, the rows a multi-level chain still
 * holds (`partially_approved`: signed, not approved). Every other requested
 * id moved. A partially approved row is part of `updated` but is never
 * reported as approved.
 */

export interface BulkStatusSkipRow {
	id: string;
	reason: string;
	code?: string | null;
	params?: Record<string, unknown>;
	invoice_number?: string | null;
}

export interface BulkStatusPartialRow {
	id: string;
	invoice_number?: string | null;
	next_level: number;
	levels: number;
}

export interface BulkStatusResult {
	updated: number;
	skipped: BulkStatusSkipRow[];
	partially_approved?: BulkStatusPartialRow[];
}

export type BulkOutcome = 'done' | 'partial' | 'skipped';

export interface BulkOutcomeRow {
	id: string;
	invoiceNumber: string | null;
	outcome: BulkOutcome;
	/** The skip's reason, already in the reader's language. */
	reason?: string;
	nextLevel?: number;
	levels?: number;
}

/**
 * One row per requested id, skipped and partial rows first (they are what
 * the reader has to act on), then the rows that moved, each in request order.
 * `localize` states a skip in the reader's language (`localizeApiDetail`).
 */
export function bulkOutcomeRows(
	requested: readonly string[],
	res: BulkStatusResult,
	loadedNumbers: ReadonlyMap<string, string | null>,
	localize: (skip: BulkStatusSkipRow) => string
): { rows: BulkOutcomeRow[]; done: number; partial: number; skipped: number } {
	const skipped = new Map((res.skipped ?? []).map((s) => [s.id, s]));
	const partial = new Map((res.partially_approved ?? []).map((p) => [p.id, p]));
	const name = (id: string, fromServer?: string | null) =>
		fromServer ?? loadedNumbers.get(id) ?? null;
	const rows: BulkOutcomeRow[] = [];
	// A skip for an id the client never sent (cannot happen today) still shows.
	const ids = [...requested, ...[...skipped.keys()].filter((id) => !requested.includes(id))];
	for (const id of ids) {
		const skip = skipped.get(id);
		if (skip) {
			rows.push({ id, invoiceNumber: name(id, skip.invoice_number), outcome: 'skipped', reason: localize(skip) });
		}
	}
	for (const id of ids) {
		const p = partial.get(id);
		if (p && !skipped.has(id)) {
			rows.push({
				id,
				invoiceNumber: name(id, p.invoice_number),
				outcome: 'partial',
				nextLevel: p.next_level,
				levels: p.levels
			});
		}
	}
	for (const id of requested) {
		if (!skipped.has(id) && !partial.has(id)) {
			rows.push({ id, invoiceNumber: name(id), outcome: 'done' });
		}
	}
	const counts = { done: 0, partial: 0, skipped: 0 };
	for (const row of rows) counts[row.outcome] += 1;
	return { rows, ...counts };
}
