import { describe, expect, it } from 'vitest';
import { fieldConfidences } from './extractionConfidence';

describe('fieldConfidences', () => {
	it("reads Claude's shape: plain values beside a confidence object (decisions §696)", () => {
		expect(
			fieldConfidences({
				invoice_number: 'INV-77',
				amount: '1200.00',
				due_date: '',
				po_number: 'PO-1',
				confidence: { invoice_number: 0.97, amount: 0.96, due_date: 0.0 },
				line_items: []
			})
		).toEqual({ invoice_number: 0.97, amount: 0.96 });
	});

	it('reads the per-field object shape older reads and other adapters store', () => {
		expect(
			fieldConfidences({
				invoice_number: { value: 'INV-77', confidence: 0.97 },
				due_date: { value: null, confidence: 0.0 },
				po_number: { value: '  ', confidence: 0.4 },
				line_items: []
			})
		).toEqual({ invoice_number: 0.97 });
	});

	it('gives no dot to a blank field or a non-numeric confidence', () => {
		expect(
			fieldConfidences({
				amount: '5.00',
				vendor_name: 'Acme',
				confidence: { amount: '0.9', vendor_name: 0.8 }
			})
		).toEqual({ vendor_name: 0.8 });
	});

	it('is empty for no raw answer', () => {
		expect(fieldConfidences(null)).toEqual({});
		expect(fieldConfidences(undefined)).toEqual({});
	});
});
