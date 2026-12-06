import { describe, expect, it } from 'vitest';
import {
	queueCurrencyChips,
	queueCurrencyFromUrl,
	runIdFromUrl,
	showQueueCurrencyChips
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
});

describe('queueCurrencyChips', () => {
	const roster = [
		{ currency: 'USD', count: 5 },
		{ currency: 'EUR', count: 2 },
		{ currency: null, count: 1 }
	];

	it('All counts the whole queue; one chip per coded currency, alphabetical', () => {
		expect(queueCurrencyChips(roster, '', 'All')).toEqual([
			{ key: '', label: 'All', count: 8 },
			{ key: 'EUR', label: 'EUR', count: 2 },
			{ key: 'USD', label: 'USD', count: 5 }
		]);
	});

	it('keeps an active currency the queue no longer holds, without a count', () => {
		expect(queueCurrencyChips(roster, 'GBP', 'All').map((c) => [c.key, c.count])).toEqual([
			['', 8],
			['EUR', 2],
			['GBP', undefined],
			['USD', 5]
		]);
	});

	it('shows the row only when there is a choice or a filter to clear', () => {
		const one = queueCurrencyChips([{ currency: 'USD', count: 3 }], '', 'All');
		expect(showQueueCurrencyChips(one, '')).toBe(false);
		expect(showQueueCurrencyChips(queueCurrencyChips(roster, '', 'All'), '')).toBe(true);
		const filtered = queueCurrencyChips([{ currency: 'USD', count: 3 }], 'USD', 'All');
		expect(showQueueCurrencyChips(filtered, 'USD')).toBe(true);
		expect(showQueueCurrencyChips(queueCurrencyChips([], '', 'All'), '')).toBe(false);
	});
});
