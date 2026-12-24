import { describe, expect, it } from 'vitest';
import {
	NEEDS_USD_FIGURE_PARAM,
	needsUsdFigureFromUrl,
	QUEUE_CURRENCY_NONE,
	queueCurrencyChips,
	queueCurrencyFromUrl,
	runIdFromUrl,
	showQueueCurrencyChips,
	VENDOR_ID_PARAM,
	vendorIdFromUrl
} from './paymentsUrl.ts';

const RUN = '3f2b8c1e-9a4d-4e5f-8a7b-1c2d3e4f5a6b';
const q = (s: string) => new URLSearchParams(s);

describe('runIdFromUrl', () => {
	it('reads a run id', () => {
		expect(runIdFromUrl(q(`tab=runs&run=${RUN}`))).toBe(RUN);
		expect(runIdFromUrl(q(`run=${RUN.toUpperCase()}`))).toBe(RUN);
	});

	it('drops anything that is not a UUID, so it never reaches a request path', () => {
		expect(runIdFromUrl(q(''))).toBeNull();
		expect(runIdFromUrl(q('run='))).toBeNull();
		expect(runIdFromUrl(q('run=../../admin'))).toBeNull();
		expect(runIdFromUrl(q(`run=${RUN}x`))).toBeNull();
	});
});

describe('needsUsdFigureFromUrl', () => {
	it('is on only for the exact value the page writes', () => {
		expect(needsUsdFigureFromUrl(q('tab=history&needs_usd_figure=true'))).toBe(true);
		expect(needsUsdFigureFromUrl(q(`${NEEDS_USD_FIGURE_PARAM}=true`))).toBe(true);
	});

	it('reads anything else as off', () => {
		for (const raw of ['', 'needs_usd_figure=', 'needs_usd_figure=1', 'needs_usd_figure=TRUE']) {
			expect(needsUsdFigureFromUrl(q(raw))).toBe(false);
		}
	});

	it('is the parameter the tax page links with', async () => {
		const { readFileSync } = await import('node:fs');
		const tax = readFileSync(new URL('../../routes/tax/+page.svelte', import.meta.url), 'utf8');
		expect(tax).toContain(`href="/payments?tab=history&${NEEDS_USD_FIGURE_PARAM}=true"`);
	});
});

describe('vendorIdFromUrl', () => {
	it('reads a vendor id, lower-cased', () => {
		expect(VENDOR_ID_PARAM).toBe('vendor_id');
		expect(vendorIdFromUrl(q(`tab=history&vendor_id=${RUN}`))).toBe(RUN);
		expect(vendorIdFromUrl(q(`vendor_id=${RUN.toUpperCase()}`))).toBe(RUN);
	});

	it('reads anything else as no filter (the server would 422 it)', () => {
		for (const raw of ['', 'vendor_id=', 'vendor_id=Acme', `vendor_id=${RUN}x`]) {
			expect(vendorIdFromUrl(q(raw))).toBe('');
		}
	});
});

describe('queueCurrencyFromUrl', () => {
	it('reads a three-letter code, upper-cased', () => {
		expect(queueCurrencyFromUrl(q('currency=eur'))).toBe('EUR');
		expect(queueCurrencyFromUrl(q('currency=USD'))).toBe('USD');
	});

	it('reads anything else as no filter (the server would 422 it)', () => {
		expect(queueCurrencyFromUrl(q(''))).toBe('');
		expect(queueCurrencyFromUrl(q('currency=EU'))).toBe('');
		expect(queueCurrencyFromUrl(q('currency=EURO'))).toBe('');
		expect(queueCurrencyFromUrl(q('currency=12a'))).toBe('');
	});

	it('reads the no-currency value exactly, never as a code', () => {
		expect(queueCurrencyFromUrl(q('currency=none'))).toBe(QUEUE_CURRENCY_NONE);
		expect(queueCurrencyFromUrl(q('currency=%20none%20'))).toBe(QUEUE_CURRENCY_NONE);
		// The server takes only the exact sentinel; anything else would 422.
		expect(queueCurrencyFromUrl(q('currency=NONE'))).toBe('');
		expect(queueCurrencyFromUrl(q('currency=non'))).toBe('NON');
	});
});

describe('queueCurrencyChips', () => {
	const roster = [
		{ currency: 'USD', count: 5 },
		{ currency: 'EUR', count: 2 },
		{ currency: null, count: 1 }
	];

	const labels = { all: 'All', none: 'No currency' };

	it('All counts the whole queue; one chip per coded currency, alphabetical, then No currency', () => {
		expect(queueCurrencyChips(roster, '', labels)).toEqual([
			{ key: '', label: 'All', count: 8 },
			{ key: 'EUR', label: 'EUR', count: 2 },
			{ key: 'USD', label: 'USD', count: 5 },
			{ key: QUEUE_CURRENCY_NONE, label: 'No currency', count: 1 }
		]);
	});

	it('gives No currency no chip when every row records one', () => {
		const coded = roster.filter((slice) => slice.currency !== null);
		expect(queueCurrencyChips(coded, '', labels).map((c) => c.key)).toEqual(['', 'EUR', 'USD']);
	});

	it('keeps an active No currency filter the queue no longer holds, without a count', () => {
		const coded = roster.filter((slice) => slice.currency !== null);
		const chips = queueCurrencyChips(coded, QUEUE_CURRENCY_NONE, labels);
		expect(chips.map((c) => [c.key, c.count])).toEqual([
			['', 7],
			['EUR', 2],
			['USD', 5],
			[QUEUE_CURRENCY_NONE, undefined]
		]);
		expect(showQueueCurrencyChips(chips, QUEUE_CURRENCY_NONE)).toBe(true);
	});

	it('offers the choice when one currency sits beside rows that record none', () => {
		const chips = queueCurrencyChips(
			[
				{ currency: 'USD', count: 3 },
				{ currency: null, count: 2 }
			],
			'',
			labels
		);
		expect(showQueueCurrencyChips(chips, '')).toBe(true);
	});

	it('keeps an active currency the queue no longer holds, without a count', () => {
		expect(queueCurrencyChips(roster, 'GBP', labels).map((c) => [c.key, c.count])).toEqual([
			['', 8],
			['EUR', 2],
			['GBP', undefined],
			['USD', 5],
			[QUEUE_CURRENCY_NONE, 1]
		]);
	});

	it('shows the row only when there is a choice or a filter to clear', () => {
		const one = queueCurrencyChips([{ currency: 'USD', count: 3 }], '', labels);
		expect(showQueueCurrencyChips(one, '')).toBe(false);
		expect(showQueueCurrencyChips(queueCurrencyChips(roster, '', labels), '')).toBe(true);
		const filtered = queueCurrencyChips([{ currency: 'USD', count: 3 }], 'USD', labels);
		expect(showQueueCurrencyChips(filtered, 'USD')).toBe(true);
		expect(showQueueCurrencyChips(queueCurrencyChips([], '', labels), '')).toBe(false);
	});
});
