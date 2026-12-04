import { describe, test, expect } from 'vitest';
import { interpolate } from './interpolate';
import { SUPPORTED_LOCALES } from './locale';
import { loadAllMessages } from './allMessages';
import paymentsSource from '../../routes/payments/+page.svelte?raw';

/** Every regex metacharacter, backslash included, matched literally. */
function escapeRegExp(text: string): string {
	return text.replace(/[\\^$.*+?()[\]{}|]/g, '\\$&');
}

/**
 * The payments pay bar and review panel show a NET total: applied credits and
 * an accepted early-payment discount come off. Whether the discount comes off
 * depends on the day the run books (the server's UTC date), so the total is a
 * figure for a day and every label that shows it names that day, from the
 * server's `payable_as_of`. Before, the bar read "{n} selected — {total}",
 * which the operator could only read as true on any day.
 *
 * A truncated select-all ("first 5,000 of 7,000") says the total covers the
 * rows selected, in place of "All matching selected".
 */
const DATED_TOTAL_KEYS = {
	'payments.queue.selected': ['{n}', '{total}', '{date}'],
	'payments.queue.total': ['{amount}', '{date}'],
	'payments.queue.totalAsOfNote': ['{date}'],
	'payments.queue.selectAllTruncatedNote': ['{shown}', '{total}'],
} as const;

describe('payments totals state the day they are for', () => {
	for (const loc of SUPPORTED_LOCALES) {
		test(`${loc}: every total label carries its placeholders`, async () => {
			const dict = (await loadAllMessages(loc)) as Record<string, string>;
			for (const [key, placeholders] of Object.entries(DATED_TOTAL_KEYS)) {
				for (const ph of placeholders) {
					expect(dict[key], `${loc} ${key}`).toContain(ph);
				}
			}
		});
	}

	test('en renders the date beside the total', async () => {
		const en = (await loadAllMessages('en')) as Record<string, string>;
		expect(interpolate(en['payments.queue.total'], { amount: '$980.00', date: 'Dec 14, 2026' })).toBe(
			'Total if paid on Dec 14, 2026: $980.00'
		);
		expect(
			interpolate(en['payments.queue.selected'], { n: 2, total: '$980.00', date: 'Dec 14, 2026' })
		).toBe('2 selected — $980.00 if paid on Dec 14, 2026');
		expect(
			interpolate(en['payments.queue.selectAllTruncatedNote'], { shown: '5,000', total: '7,000' })
		).toBe('First 5,000 of 7,000 selected — the total covers these 5,000');
	});

	test('the page passes the server-reported day, not a client clock', () => {
		// Each dated label is rendered with `date: totalsAsOf`, which reads the
		// responses' `payable_as_of`.
		for (const key of ['payments.queue.selected', 'payments.queue.total', 'payments.queue.totalAsOfNote']) {
			const call = new RegExp(`m\\('${escapeRegExp(key)}',[\\s\\S]{0,200}?date: totalsAsOf`);
			expect(paymentsSource, key).toMatch(call);
		}
		expect(paymentsSource).toMatch(/payable_as_of/);
		expect(paymentsSource).toMatch(/selectedAllQueueMatching \? selectAllPayableAsOf : queuePayableAsOf/);
	});
});
