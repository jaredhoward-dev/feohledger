import { describe, expect, it } from 'vitest';
import { invoiceLineTotal, withEditedFigure } from './invoiceLineTotal.ts';

describe('invoiceLineTotal', () => {
	it('is quantity × unit price, exactly', () => {
		// The sandbox bill's lines (journey F17).
		expect(invoiceLineTotal(6, '48.50')).toBe('291.00');
		expect(invoiceLineTotal(4, '79.99')).toBe('319.96');
		// A float product would read 0.30000000000000004.
		expect(invoiceLineTotal('3', '0.10')).toBe('0.30');
	});

	it('adds the line tax when one is entered', () => {
		expect(invoiceLineTotal(2, '10.00', '1.45')).toBe('21.45');
		expect(invoiceLineTotal(2, '10.00', '')).toBe('20.00');
	});

	it('gives no total when a figure is missing or unreadable', () => {
		expect(invoiceLineTotal(null, '10.00')).toBeNull();
		expect(invoiceLineTotal(2, null)).toBeNull();
		expect(invoiceLineTotal(2, 'abc')).toBeNull();
		expect(invoiceLineTotal(2, '10.00', 'x')).toBeNull();
	});
});

describe('withEditedFigure', () => {
	const blank = { quantity: 1, unit_price: null, tax: null, total: null };

	it('fills a blank total as the figures are keyed, and keeps following them', () => {
		let line = withEditedFigure(blank, 'quantity', 6);
		expect(line.total).toBeNull();
		line = withEditedFigure(line, 'unit_price', '48.50');
		expect(line.total).toBe('291.00');
		line = withEditedFigure(line, 'quantity', 7);
		expect(line.total).toBe('339.50');
	});

	it('keeps a total that was typed or read', () => {
		const read = { quantity: 6, unit_price: '48.50', tax: null, total: '300.00' };
		expect(withEditedFigure(read, 'quantity', 7).total).toBe('300.00');
		const typed = withEditedFigure(
			{ quantity: 6, unit_price: '48.50', tax: null, total: '291.00' },
			'total',
			'290.00'
		);
		expect(typed.total).toBe('290.00');
		expect(withEditedFigure(typed, 'quantity', 5).total).toBe('290.00');
	});

	it('clears a followed total when a figure is cleared', () => {
		const line = { quantity: 6, unit_price: '48.50', tax: null, total: '291.00' };
		expect(withEditedFigure(line, 'unit_price', null).total).toBeNull();
	});
});
