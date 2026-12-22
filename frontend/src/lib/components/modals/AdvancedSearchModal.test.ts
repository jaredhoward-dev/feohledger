import { render } from 'svelte/server';
import { describe, expect, it, vi } from 'vitest';

vi.mock('$app/env', () => ({ browser: false }));

import AdvancedSearchModal from './AdvancedSearchModal.svelte';
import {
	EMPTY_ADVANCED_FILTERS,
	advancedSearchParams,
	type AdvancedSearchFilters
} from '#lib/types/invoice.ts';

/**
 * The amount range names its currency (decisions §855): a currency field,
 * blank for every currency, and both bounds are `<MoneyInput>`s stepping at
 * that currency's places. Applying the filters is a browser interaction; the
 * request it builds is the invoices page's `buildParams`.
 */

function html(filters: Partial<AdvancedSearchFilters> = {}): string {
	return render(AdvancedSearchModal, {
		props: {
			filters: { ...EMPTY_ADVANCED_FILTERS, ...filters },
			onclose: () => {},
			onapply: () => {}
		}
	}).body;
}

function tag(body: string, testid: string): string {
	const found = body.match(new RegExp(`<input\\b[^>]*data-testid="${testid}"[^>]*>`));
	if (!found) throw new Error(`no input ${testid}`);
	return found[0];
}

describe('AdvancedSearchModal amount range', () => {
	it('carries the chosen currency into the field and steps the bounds at its places', () => {
		const body = html({ currency: 'KWD', amount_min: '1.250' });
		expect(tag(body, 'advanced-currency')).toMatch(/value="KWD"/);
		for (const id of ['advanced-amount-min', 'advanced-amount-max']) {
			const input = tag(body, id);
			expect(input, id).toMatch(/step="0\.001"/);
			expect(input, id).toMatch(/class="money-input/);
		}
	});

	it('leaves the currency blank and optional, stepping at two places', () => {
		const body = html();
		const currency = tag(body, 'advanced-currency');
		expect(currency).not.toMatch(/value="[A-Z]/);
		expect(currency).not.toMatch(/\brequired\b/);
		expect(tag(body, 'advanced-amount-min')).toMatch(/step="0\.01"/);
		expect(tag(body, 'advanced-amount-max')).toMatch(/step="0\.01"/);
	});

	it('shows a bound as the text it holds, trailing zeros and all', () => {
		const body = html({ currency: 'KWD', amount_min: '0', amount_max: '9999999999999.999' });
		expect(tag(body, 'advanced-amount-min')).toMatch(/value="0"/);
		expect(tag(body, 'advanced-amount-max')).toMatch(/value="9999999999999\.999"/);
	});

	it('starts every advanced filter blank, the currency included', () => {
		expect(EMPTY_ADVANCED_FILTERS.currency).toBe('');
	});
});

describe('advancedSearchParams', () => {
	const params = (f: Partial<AdvancedSearchFilters>) =>
		advancedSearchParams({ ...EMPTY_ADVANCED_FILTERS, ...f });

	it('sends the bounds as the text typed, verbatim', () => {
		expect(params({ currency: 'KWD', amount_min: '1.005', amount_max: '2.250' })).toEqual({
			currency: 'KWD',
			amount_min: '1.005',
			amount_max: '2.250'
		});
		// Past 2^53 a number would round the fils away (…998); the text does not.
		expect(params({ amount_max: '9999999999999.999' }).amount_max).toBe('9999999999999.999');
	});

	it('sends a 0 bound: set means not blank, not truthy', () => {
		expect(params({ amount_min: '0', amount_max: '0.000' })).toEqual({
			amount_min: '0',
			amount_max: '0.000'
		});
	});

	it('sends nothing for blank filters', () => {
		expect(params({})).toEqual({});
		expect(params({ amount_min: ' ', amount_max: '' })).toEqual({});
	});
});
