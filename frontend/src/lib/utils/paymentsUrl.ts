/**
 * The `/payments` query parameters that are not plain strings: the `?run=`
 * deep link and the queue's `?currency=` filter. Pure, so the parsing and the
 * chip roster are unit-tested apart from the 5,000-line page.
 */

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * The payment run a `?run=<id>` link opens (a payment-run notice, the run
 * dialog's own address), or `null`. Only a UUID: the value goes into the
 * run dialog's request path, so anything else is dropped rather than sent.
 */
export function runIdFromUrl(params: Pick<URLSearchParams, 'get'>): string | null {
	const raw = params.get('run')?.trim() ?? '';
	return UUID_RE.test(raw) ? raw.toLowerCase() : null;
}

/**
 * The queue's currency filter from `?currency=`: an upper-cased three-letter
 * code, or `''` for every currency. The backend's `/queue?currency=` takes
 * the same shape (`^[A-Za-z]{3}$`, case-insensitive); anything else would be a
 * 422, so it reads as no filter.
 */
export function queueCurrencyFromUrl(params: Pick<URLSearchParams, 'get'>): string {
	const raw = params.get('currency')?.trim() ?? '';
	return /^[A-Za-z]{3}$/.test(raw) ? raw.toUpperCase() : '';
}

/** One currency's slice of the whole (unfiltered) queue. */
export interface QueueCurrencyCount {
	/** `null` groups the invoices that record no currency (decisions §473). */
	currency: string | null;
	count: number;
}

export interface QueueCurrencyChip {
	key: string;
	label: string;
	count?: number;
}

/**
 * The queue's currency chips: "All" with the whole queue's count, then one
 * chip per currency the queue holds, alphabetically, each with its count.
 *
 * Invoices with no recorded currency count towards "All" but get no chip of
 * their own: there is no code to filter on. An active filter whose currency
 * is not in the roster (a shared link to a currency that has since left the
 * queue) still gets its chip, without a count, so the pressed filter is never
 * invisible.
 */
export function queueCurrencyChips(
	roster: readonly QueueCurrencyCount[],
	active: string,
	allLabel: string
): QueueCurrencyChip[] {
	const all = roster.reduce((sum, slice) => sum + slice.count, 0);
	const coded: QueueCurrencyChip[] = roster
		.filter((slice): slice is { currency: string; count: number } => !!slice.currency)
		.map((slice) => ({ key: slice.currency, label: slice.currency, count: slice.count }));
	if (active && !coded.some((chip) => chip.key === active)) {
		coded.push({ key: active, label: active });
	}
	coded.sort((a, b) => a.key.localeCompare(b.key));
	return [{ key: '', label: allLabel, count: all }, ...coded];
}

/**
 * Whether the currency chips are worth showing: only when there is a choice
 * (two or more currencies) or a filter is already applied (so it can be
 * cleared). A one-currency queue would get a row of two chips that both mean
 * "everything".
 */
export function showQueueCurrencyChips(chips: readonly QueueCurrencyChip[], active: string): boolean {
	return active !== '' || chips.length > 2;
}
