import { describe, expect, it } from 'vitest';
import {
	EXTRACTION_WATCH_BUDGET_MS,
	EXTRACTION_WATCH_FIRST_DELAY_MS,
	EXTRACTION_WATCH_MAX_DELAY_MS,
	extractionWatchDelays
} from './extractionWatch.ts';

describe('extractionWatchDelays', () => {
	const delays = extractionWatchDelays();

	it('starts with a quick check', () => {
		expect(delays[0]).toBe(EXTRACTION_WATCH_FIRST_DELAY_MS);
	});

	it('backs off without ever shrinking or passing the cap', () => {
		for (let i = 1; i < delays.length - 1; i++) {
			expect(delays[i]).toBeGreaterThanOrEqual(delays[i - 1]);
			expect(delays[i]).toBeLessThanOrEqual(EXTRACTION_WATCH_MAX_DELAY_MS);
		}
		expect(delays.at(-2)).toBe(EXTRACTION_WATCH_MAX_DELAY_MS);
	});

	it('spends exactly the budget, far past the old one-minute watcher', () => {
		const total = delays.reduce((a, b) => a + b, 0);
		expect(total).toBe(EXTRACTION_WATCH_BUDGET_MS);
		expect(total).toBeGreaterThan(60_000);
	});

	it('is bounded in request count', () => {
		// Ten minutes at the 15 s cap is ~40 checks, plus the ramp.
		expect(delays.length).toBeLessThan(60);
	});
});
