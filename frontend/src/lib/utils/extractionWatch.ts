/**
 * How long to keep checking on an extraction that is still running.
 *
 * Extraction runs on a small worker pool, so a batch of uploads queues: on a
 * 3-worker pool a 20-file batch can take minutes, and the last row stays
 * "Extracting" well past the minute the old fixed watcher (30 ticks, 2 s
 * apart) gave it. Both watchers (the invoice list's, after an upload, and the
 * invoice modal's, on a pending invoice) follow this one schedule: quick
 * checks first, when a single document usually finishes, then backing off so
 * a long queue costs a request every 15 s rather than every 2 s, and stopping
 * after ten minutes so a stuck job does not poll for as long as the tab is
 * open. A watcher that stops with work still pending SAYS so; it never just
 * goes quiet.
 */

export const EXTRACTION_WATCH_FIRST_DELAY_MS = 2_000;
export const EXTRACTION_WATCH_MAX_DELAY_MS = 15_000;
export const EXTRACTION_WATCH_BACKOFF = 1.5;
/** The total a watcher may spend waiting before it gives up and says so. */
export const EXTRACTION_WATCH_BUDGET_MS = 10 * 60_000;

/**
 * The waits between checks, in order. The sum never exceeds
 * `EXTRACTION_WATCH_BUDGET_MS`; the last wait is trimmed to land on it.
 */
export function extractionWatchDelays(): number[] {
	const delays: number[] = [];
	let delay = EXTRACTION_WATCH_FIRST_DELAY_MS;
	let spent = 0;
	while (spent < EXTRACTION_WATCH_BUDGET_MS) {
		const wait = Math.min(delay, EXTRACTION_WATCH_BUDGET_MS - spent);
		delays.push(wait);
		spent += wait;
		delay = Math.min(Math.round(delay * EXTRACTION_WATCH_BACKOFF), EXTRACTION_WATCH_MAX_DELAY_MS);
	}
	return delays;
}
