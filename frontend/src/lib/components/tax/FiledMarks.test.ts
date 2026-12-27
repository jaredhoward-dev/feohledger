import { render } from 'svelte/server';
import { describe, expect, it, vi } from 'vitest';

import FiledMarks from './FiledMarks.svelte';

// The real store imports `$app/env`; the English text comes from the catalogues.
vi.mock('#lib/i18n/store.svelte.ts', async () => {
	const { EN_ALL } = await import('#lib/i18n/allMessages.ts');
	const { interpolate } = await import('#lib/i18n/interpolate.ts');
	return {
		m: (key: keyof typeof EN_ALL, params?: Record<string, string | number>) =>
			interpolate(EN_ALL[key], params, 'en')
	};
});

const text = (row: Record<string, unknown>) =>
	render(FiledMarks, { props: { row, currency: 'USD' } as never })
		.body.replace(/<!--.*?-->|<[^>]*>/g, ' ')
		.replace(/\s+/g, ' ')
		.trim();

describe('FiledMarks', () => {
	it('names each form owed, with no amount claimed as filed', () => {
		const said = text({ forms_owed_after_filing: ['1099-NEC', '1099-MISC'] });
		expect(said).toContain('Form owed');
		expect(said).toContain('1099-NEC: not filed');
		expect(said).toContain('1099-MISC: not filed');
		expect(said).not.toMatch(/\$|differs/);
	});

	it('states the filed and the current amount of each form that differs', () => {
		const said = text({
			forms_owed_after_filing: [],
			filed_amount_differences: [
				{ form_type: '1099-NEC', filed_amount: '2100.00', current_amount: '5000.00' },
				{ form_type: '1099-MISC', filed_amount: '700.00', current_amount: '0' }
			]
		});
		expect(said).toContain('Filed amount differs');
		expect(said).toContain('1099-NEC: filed $2,100.00, now $5,000.00');
		expect(said).toContain('1099-MISC: filed $700.00, now $0.00');
		expect(said).not.toContain('Form owed');
	});

	it('names the boxes when money moved between them, and not a lone box', () => {
		const moved = text({
			filed_amount_differences: [
				{
					form_type: '1099-MISC',
					filed_amount: '5000.00',
					current_amount: '5000.00',
					boxes: [
						{ box: 'MISC-1', filed_amount: '5000.00', current_amount: '4000.00' },
						{ box: 'MISC-6', filed_amount: '0', current_amount: '1000.00' }
					]
				}
			]
		});
		expect(moved).toContain('MISC-1: filed $5,000.00, now $4,000.00');
		expect(moved).toContain('MISC-6: filed $0.00, now $1,000.00');

		const lone = text({
			filed_amount_differences: [
				{
					form_type: '1099-NEC',
					filed_amount: '2100.00',
					current_amount: '5000.00',
					boxes: [{ box: 'NEC-1', filed_amount: '2100.00', current_amount: '5000.00' }]
				}
			]
		});
		expect(lone).toContain('1099-NEC: filed $2,100.00, now $5,000.00');
		expect(lone).not.toContain('NEC-1');
	});

	it('says a form of unknown outcome is not known to be filed, never owed', () => {
		const said = text({ forms_unresolved: ['1099-NEC'] });
		expect(said).toContain('1099-NEC: sent, but it is not known whether it was filed');
		expect(said).not.toContain('Form owed');
	});

	it('shows both kinds on one vendor', () => {
		const said = text({
			forms_owed_after_filing: ['1099-MISC'],
			filed_amount_differences: [
				{ form_type: '1099-NEC', filed_amount: '2100.00', current_amount: '5000.00' }
			]
		});
		expect(said).toContain('1099-MISC: not filed');
		expect(said).toContain('1099-NEC: filed $2,100.00, now $5,000.00');
	});

	it('says nothing for an unmarked vendor or a response from before the marks', () => {
		expect(text({ forms_owed_after_filing: [], filed_amount_differences: [] })).toBe('');
		expect(text({})).toBe('');
	});
});
