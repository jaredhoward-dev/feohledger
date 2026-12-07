import { describe, expect, it } from 'vitest';
import { en } from '#lib/i18n/locales/en.ts';
import type { MessageKey } from '#lib/i18n/messages.ts';
import {
	INVOICE_CHANGE_FIELD_KEYS,
	invoiceChangeFieldLabel,
	invoiceChangeValue
} from './invoiceChangeLabels.ts';

const t = (key: MessageKey) => (en as Record<string, string>)[key] ?? key;

// The columns the backend writes into `details.changes`: every field of
// `backend/app/schemas/invoice.py::InvoiceUpdate` that is stored on the row
// (the PATCH diff), `vendor_id` (re-linked when the vendor name is saved),
// and the line-items PUT's three summary keys. A field added to InvoiceUpdate
// must be added here and labelled, or the Activity list shows a raw column
// name again (sandbox finding F18).
const DIFFED_FIELDS = [
	'vendor_name', 'invoice_number', 'amount', 'currency', 'invoice_date', 'received_date',
	'due_date', 'payment_terms', 'po_number', 'subtotal', 'tax_amount', 'discount_amount',
	'shipping_amount', 'remit_to_address', 'bill_to_address', 'vendor_address', 'vendor_tax_id',
	'ship_to_address', 'tax_rate', 'payment_method', 'reference_number', 'description', 'notes',
	'gl_account', 'cost_center', 'department', 'project', 'vendor_id', 'line_item_count',
	'line_items_total', 'gl_accounts'
];

describe('invoice change labels', () => {
	it('labels every field the backend diffs, in words, never the column name', () => {
		for (const field of DIFFED_FIELDS) {
			const label = invoiceChangeFieldLabel(field, t);
			expect(label, field).not.toBe(field);
			expect(label, field).not.toMatch(/_/);
			expect(en, field).toHaveProperty(INVOICE_CHANGE_FIELD_KEYS[field]);
		}
	});

	it('shows a vendor link as linked / not linked, never the id', () => {
		const id = '3f1c2b9e-1111-4c5d-9e8f-123456789abc';
		expect(invoiceChangeValue('vendor_id', id, t)).toBe('linked');
		expect(invoiceChangeValue('vendor_id', null, t)).toBe('not linked');
	});

	it('keeps ordinary values, with null as no value and lists joined', () => {
		expect(invoiceChangeValue('tax_rate', '8.25', t)).toBe('8.25');
		expect(invoiceChangeValue('notes', null, t)).toBeNull();
		expect(invoiceChangeValue('gl_accounts', ['6000', '6100'], t)).toBe('6000, 6100');
	});

	it('keeps an unknown column readable rather than dropping it', () => {
		expect(invoiceChangeFieldLabel('brand_new_field', t)).toBe('brand_new_field');
	});
});
