import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';

import MoneyInput from './MoneyInput.svelte';

/**
 * The step comes from the amount's currency (decisions §838, §850): three
 * places for the dinar family, two for everything else, a missing or unknown
 * code included. Everything the caller writes on the field passes through.
 */

function tag(props: Record<string, unknown>): string {
	const html = render(MoneyInput, { props: props as never }).body;
	const open = html.match(/<input\b[^>]*>/);
	if (!open) throw new Error(`no input rendered: ${html}`);
	return open[0];
}

describe('MoneyInput', () => {
	it('steps a three-decimal currency at 0.001', () => {
		expect(tag({ currency: 'KWD', value: '12.345' })).toMatch(/step="0\.001"/);
		expect(tag({ currency: 'bhd' })).toMatch(/step="0\.001"/);
	});

	it('steps every other currency, and none, at 0.01', () => {
		for (const currency of ['USD', 'JPY', 'EUR', '', null, undefined, 'XYZ']) {
			expect(tag({ currency }), String(currency)).toMatch(/step="0\.01"/);
		}
	});

	it('is a decimal number field with the shared class', () => {
		const input = tag({ currency: 'USD' });
		expect(input).toMatch(/type="number"/);
		expect(input).toMatch(/inputmode="decimal"/);
		expect(input).toMatch(/class="money-input(?: svelte-[\w-]+)?"/);
	});

	it('passes the caller attributes through unchanged', () => {
		const input = tag({
			currency: 'USD',
			id: 'matrix-min-0',
			name: 'amount',
			min: '0',
			required: true,
			disabled: true,
			placeholder: 'No minimum',
			class: 'li-input right',
			'aria-label': 'Unit price, line 1',
			'data-testid': 'invoice-subtotal'
		});
		expect(input).toMatch(/id="matrix-min-0"/);
		expect(input).toMatch(/name="amount"/);
		expect(input).toMatch(/min="0"/);
		expect(input).toMatch(/\srequired(=""|\s|\/?>)/);
		expect(input).toMatch(/\sdisabled(=""|\s|\/?>)/);
		expect(input).toMatch(/placeholder="No minimum"/);
		expect(input).toMatch(/class="money-input li-input right(?: svelte-[\w-]+)?"/);
		expect(input).toMatch(/aria-label="Unit price, line 1"/);
		expect(input).toMatch(/data-testid="invoice-subtotal"/);
	});

	it('sets min to one step with minStep', () => {
		expect(tag({ currency: 'OMR', minStep: true })).toMatch(/min="0\.001"/);
		expect(tag({ currency: 'USD', minStep: true })).toMatch(/min="0\.01"/);
	});

	it('marks an error invalid and describes the input by it', () => {
		const html = render(MoneyInput, {
			props: { currency: 'USD', error: 'Enter an amount', testid: 'amt' } as never
		}).body;
		const input = html.match(/<input\b[^>]*>/)![0];
		expect(input).toMatch(/aria-invalid="true"/);
		const described = input.match(/aria-describedby="([^"]+)"/)?.[1];
		expect(described).toBeTruthy();
		expect(html).toContain(`id="${described}"`);
		expect(html).toContain('Enter an amount');
	});

	it('renders no error attributes without an error, and keeps a caller note', () => {
		const input = tag({ currency: 'USD', describedBy: 'note-1' });
		expect(input).not.toMatch(/aria-invalid/);
		expect(input).toMatch(/aria-describedby="note-1"/);
		expect(tag({ currency: 'USD' })).not.toMatch(/aria-describedby/);
	});
});
