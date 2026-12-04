import { describe, expect, it } from 'vitest';
import { bulkOutcomeRows } from './bulkOutcome.ts';

describe('bulkOutcomeRows', () => {
	const loaded = new Map<string, string | null>([
		['a', 'INV-A'],
		['b', 'INV-B'],
		['c', 'INV-C']
	]);

	it('never counts a row a chain still holds as approved', () => {
		const out = bulkOutcomeRows(
			['a', 'b', 'c'],
			{
				updated: 2,
				skipped: [{ id: 'c', reason: 'You uploaded this invoice', code: 'approval_segregation', invoice_number: 'INV-C' }],
				partially_approved: [{ id: 'b', invoice_number: 'INV-B', next_level: 2, levels: 3 }]
			},
			loaded,
			(s) => `localized:${s.code}`
		);
		expect(out).toMatchObject({ done: 1, partial: 1, skipped: 1 });
		expect(out.rows).toEqual([
			{ id: 'c', invoiceNumber: 'INV-C', outcome: 'skipped', reason: 'localized:approval_segregation' },
			{ id: 'b', invoiceNumber: 'INV-B', outcome: 'partial', nextLevel: 2, levels: 3 },
			{ id: 'a', invoiceNumber: 'INV-A', outcome: 'done' }
		]);
	});

	it('names a row the page never loaded from the server, else leaves it unnamed', () => {
		const out = bulkOutcomeRows(
			['x', 'y'],
			{ updated: 1, skipped: [{ id: 'x', reason: 'gone', invoice_number: 'INV-X' }] },
			new Map(),
			(s) => s.reason
		);
		expect(out.rows).toEqual([
			{ id: 'x', invoiceNumber: 'INV-X', outcome: 'skipped', reason: 'gone' },
			{ id: 'y', invoiceNumber: null, outcome: 'done' }
		]);
	});

	it('treats a response without partially_approved (other targets) as all moved', () => {
		const out = bulkOutcomeRows(['a'], { updated: 1, skipped: [] }, loaded, (s) => s.reason);
		expect(out).toMatchObject({ done: 1, partial: 0, skipped: 0 });
	});
});
