/**
 * An exchange rate a displayed figure was worked out at, as the backend's
 * display reads list them in `fx_rates[]` (decisions §920).
 */
export interface DisplayFxRate {
	source_currency: string;
	target_currency: string;
	/** A rate, not money: an exact decimal string. */
	rate: string;
	/** The moment the provider says the rate is of (ISO timestamp). */
	as_of: string;
	/** The provider is unreachable and this is its last good rate. */
	stale: boolean;
}
