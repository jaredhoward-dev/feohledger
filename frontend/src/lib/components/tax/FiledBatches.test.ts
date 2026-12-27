import { render } from 'svelte/server';
import { describe, expect, it, vi } from 'vitest';

import type { Filing1099Summary } from '#lib/types/tax.ts';
import FiledBatches from './FiledBatches.svelte';

// The real store imports `$app/env`; the English text comes from the catalogues.
vi.mock('#lib/i18n/store.svelte.ts', async () => {
	const { EN_ALL } = await import('#lib/i18n/allMessages.ts');
	const { interpolate } = await import('#lib/i18n/interpolate.ts');
	return {
		m: (key: keyof typeof EN_ALL, params?: Record<string, string | number>) =>
			interpolate(EN_ALL[key], params, 'en')
	};
});
vi.mock('#lib/api/tax.ts', () => ({ check1099FilingStatus: vi.fn() }));

const filing = (over: Partial<Filing1099Summary>): Filing1099Summary => ({
	filing_id: 'f1',
	year: 2026,
	form_type: '1099-NEC',
	provider: 'mock',
	status: 'accepted',
	confirmation_number: 'C-1',
	submitted_count: 3,
	accepted_count: 3,
	rejected_count: 0,
	submitted_at: '2027-01-20T12:00:00+00:00',
	attempt: 1,
	replaces_filing_id: null,
	replaces_submitted_at: null,
	...over
});

const text = (filings: Filing1099Summary[], canManage = true) =>
	render(FiledBatches, { props: { filings, canManage, onchanged: async () => {} } })
		.body.replace(/<!--.*?-->|<[^>]*>/g, ' ')
		.replace(/\s+/g, ' ')
		.trim();

describe('FiledBatches', () => {
	it('says a pending batch awaits an answer, and never that 0 forms were accepted', () => {
		const said = text([filing({ status: 'pending', accepted_count: 0 })]);
		expect(said).toContain('Awaiting answer');
		expect(said).toContain('3 forms sent');
		expect(said).toContain('Check status');
		expect(said).not.toMatch(/0 of 3|accepted/i);
	});

	it('offers the check only for a pending batch, and only to who may file', () => {
		expect(text([filing({ status: 'pending' })], false)).not.toContain('Check status');
		for (const status of ['accepted', 'partial', 'rejected']) {
			expect(text([filing({ status })])).not.toContain('Check status');
		}
	});

	it('names the rejected batch a re-sent one replaces', () => {
		const said = text([
			filing({ status: 'rejected', accepted_count: 0, rejected_count: 3 }),
			filing({
				filing_id: 'f2',
				submitted_at: '2027-01-25T12:00:00+00:00',
				attempt: 2,
				replaces_filing_id: 'f1',
				replaces_submitted_at: '2027-01-20T12:00:00+00:00'
			})
		]);
		expect(said).toContain('0 of 3 forms accepted, 3 rejected');
		expect(said).toMatch(
			/Replaces the batch sent [^,]*20[^,]*,? ?\d*, which the filing partner rejected/
		);
		expect(said.match(/Replaces the batch/g)).toHaveLength(1);
	});

	it('says what an older batch cannot be compared by, and nothing for the rest', () => {
		expect(text([filing({ amounts_kept: 'form_totals' })])).toContain(
			'checked against each form’s total only'
		);
		expect(text([filing({ amounts_kept: 'incomplete' })])).toContain('can’t be shown');
		for (const amounts_kept of ['boxes', null, undefined]) {
			expect(text([filing({ amounts_kept })])).not.toContain('Sent before');
		}
	});

	it('says a rejection named no form, only where forms are left open', () => {
		const said = text([filing({ status: 'partial', unresolved_count: 2 })]);
		expect(said).toContain('rejected a form without saying which. 2 forms may not');
		expect(text([filing({ status: 'partial', unresolved_count: 0 })])).not.toContain('which');
	});

	it('shows a status this build does not know as it came', () => {
		expect(text([filing({ status: 'transmitted' })])).toContain('transmitted');
	});
});
