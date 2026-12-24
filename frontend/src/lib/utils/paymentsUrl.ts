/**
 * The `/payments` query parameters that are not plain strings: the `?run=`
 * deep link, the queue's `?currency=` filter and History's
 * `?needs_usd_figure=` and `?vendor_id=` filters. Pure, so the parsing and the
 * chip roster are unit-tested apart from the 5,000-line page.
 */

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * The payment run a `?run=<id>` link opens (a payment-run notice, the run
 * dialog's own address), or `null`. Only a UUID: the value goes into the
 * run dialog's request path, so anything else is dropped rather than sent.
 */
export function runIdFromUrl(params: Pick<URLSearchParams, 'get'>): string | null {
	return uuidParam(params, 'run');
}

function uuidParam(params: Pick<URLSearchParams, 'get'>, name: string): string | null {
	const raw = params.get(name)?.trim() ?? '';
	return UUID_RE.test(raw) ? raw.toLowerCase() : null;
}

/**
 * History's vendor filter (`?vendor_id=<id>`, the name the API uses too): the
 * payments of that vendor's invoices. `''` for every vendor. Only a UUID:
 * anything else would be a 422, so it reads as no filter.
 */
export const VENDOR_ID_PARAM = 'vendor_id';

export function vendorIdFromUrl(params: Pick<URLSearchParams, 'get'>): string {
	return uuidParam(params, VENDOR_ID_PARAM) ?? '';
}

/**
 * History's "no USD figure" filter (`?needs_usd_figure=true`): the completed
 * payments the 1099 leaves out for want of a US-dollar figure, resolved by
 * the server (`GET /api/payments?needs_usd_figure=true`, decisions §912).
 * Only the exact value `true` turns it on; `/tax` links here with it.
 */
export const NEEDS_USD_FIGURE_PARAM = 'needs_usd_figure';

export function needsUsdFigureFromUrl(params: Pick<URLSearchParams, 'get'>): boolean {
	return params.get(NEEDS_USD_FIGURE_PARAM) === 'true';
}

/**
 * The `?currency=` value that selects the invoices recording NO currency
 * (decisions §473) — the backend's `QUEUE_CURRENCY_NONE`. Four lower-case
 * letters, so it can never be read as an ISO 4217 code.
 */
export const QUEUE_CURRENCY_NONE = 'none';

/**
 * The queue's currency filter from `?currency=`: an upper-cased three-letter
 * code, {@link QUEUE_CURRENCY_NONE}, or `''` for every currency. The backend's
 * `/queue?currency=` takes the same shapes (`^[A-Za-z]{3}$`, case-insensitive,
 * or exactly `none`); anything else would be a 422, so it reads as no filter.
 */
export function queueCurrencyFromUrl(params: Pick<URLSearchParams, 'get'>): string {
	const raw = params.get('currency')?.trim() ?? '';
	if (raw === QUEUE_CURRENCY_NONE) return QUEUE_CURRENCY_NONE;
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

export interface QueueCurrencyChipLabels {
	/** The chip for every row. */
	all: string;
	/** The chip for the rows that record no currency. */
	none: string;
}

/**
 * The queue's currency chips: "All" with the whole queue's count, then one
 * chip per currency the queue holds, alphabetically, each with its count, then
 * "No currency" for the invoices that record none (the roster's `null` slice),
 * last as every unknown-currency group is (`currencyGroups`).
 *
 * An active filter missing from the roster (a shared link to a currency that
 * has since left the queue) still gets its chip, without a count, so the
 * pressed filter is never invisible.
 */
export function queueCurrencyChips(
	roster: readonly QueueCurrencyCount[],
	active: string,
	labels: QueueCurrencyChipLabels
): QueueCurrencyChip[] {
	const all = roster.reduce((sum, slice) => sum + slice.count, 0);
	const coded: QueueCurrencyChip[] = roster
		.filter((slice): slice is { currency: string; count: number } => !!slice.currency)
		.map((slice) => ({ key: slice.currency, label: slice.currency, count: slice.count }));
	if (active && active !== QUEUE_CURRENCY_NONE && !coded.some((chip) => chip.key === active)) {
		coded.push({ key: active, label: active });
	}
	coded.sort((a, b) => a.key.localeCompare(b.key));
	const unknown = roster
		.filter((slice) => !slice.currency)
		.reduce((sum, slice) => sum + slice.count, 0);
	const none: QueueCurrencyChip[] =
		unknown > 0
			? [{ key: QUEUE_CURRENCY_NONE, label: labels.none, count: unknown }]
			: active === QUEUE_CURRENCY_NONE
				? [{ key: QUEUE_CURRENCY_NONE, label: labels.none }]
				: [];
	return [{ key: '', label: labels.all, count: all }, ...coded, ...none];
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
