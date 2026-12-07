// How the invoice modal's Activity list names a changed field and shows its
// before / after values (production sandbox finding F18: the list printed raw
// column names — `tax_rate`, `vendor_id` — and a vendor's UUID).
//
// `details.changes` on `invoice.edited` / `invoice.line_items_edited` /
// approve-with-corrections rows is keyed by the backend's column name
// (`api/invoices.py` PATCH: every `InvoiceUpdate` field plus `vendor_id`;
// the line-items PUT: `line_item_count`, `line_items_total`, `gl_accounts`).
// Every one of them has a label here; `invoiceChangeLabels.test.ts` holds the
// list complete. An id-valued field shows whether it is linked, never the id,
// which means nothing to a reader.

import type { MessageKey } from '#lib/i18n/messages.ts';

type Translate = (key: MessageKey, params?: Record<string, string | number>) => string;

export const INVOICE_CHANGE_FIELD_KEYS: Record<string, MessageKey> = {
	vendor_name: 'invoices.modal.field.vendorName',
	vendor_id: 'invoices.modal.activity.field.vendorRecord',
	invoice_number: 'invoices.modal.field.invoiceNumberLabel',
	amount: 'invoices.modal.field.amountLabel',
	currency: 'invoices.modal.field.currency',
	invoice_date: 'invoices.modal.field.invoiceDate',
	received_date: 'invoices.modal.activity.field.receivedDate',
	due_date: 'invoices.modal.field.dueDateLabel',
	payment_terms: 'invoices.modal.field.paymentTerms',
	po_number: 'invoices.modal.field.poNumber',
	subtotal: 'invoices.modal.activity.field.subtotal',
	tax_amount: 'invoices.modal.activity.field.taxAmount',
	discount_amount: 'invoices.modal.activity.field.discountAmount',
	shipping_amount: 'invoices.modal.activity.field.shippingAmount',
	remit_to_address: 'invoices.modal.activity.field.remitToAddress',
	bill_to_address: 'invoices.modal.activity.field.billToAddress',
	vendor_address: 'invoices.modal.field.vendorAddress',
	vendor_tax_id: 'invoices.modal.field.vendorTaxId',
	ship_to_address: 'invoices.modal.field.shipToAddress',
	tax_rate: 'invoices.modal.field.taxRate',
	payment_method: 'invoices.modal.field.paymentMethod',
	reference_number: 'invoices.modal.field.referenceNumber',
	description: 'invoices.modal.field.description',
	notes: 'invoices.modal.activity.field.notes',
	gl_account: 'invoices.modal.field.glAccountLabel',
	cost_center: 'invoices.modal.field.costCenter',
	department: 'invoices.modal.field.department',
	project: 'invoices.modal.field.project',
	line_item_count: 'invoices.modal.activity.field.lineItemCount',
	line_items_total: 'invoices.modal.activity.field.lineItemsTotal',
	gl_accounts: 'invoices.modal.activity.field.glAccounts'
};

/** Fields whose value is a record id: shown as linked / not linked. */
const ID_FIELDS = new Set(['vendor_id']);

/** The field's label in the reader's language; an unknown column (a field
 *  newer than this build) keeps its own name rather than vanishing. */
export function invoiceChangeFieldLabel(field: string, t: Translate): string {
	return Object.hasOwn(INVOICE_CHANGE_FIELD_KEYS, field)
		? t(INVOICE_CHANGE_FIELD_KEYS[field])
		: field;
}

/** One side of a change, as the list prints it. `null` is the em dash the
 *  list already used for "no value"; an id is "linked" / "not linked". */
export function invoiceChangeValue(field: string, value: unknown, t: Translate): string | null {
	if (ID_FIELDS.has(field)) {
		return t(value ? 'invoices.modal.activity.linked' : 'invoices.modal.activity.notLinked');
	}
	if (value === null || value === undefined || value === '') return null;
	if (Array.isArray(value)) return value.join(', ');
	return String(value);
}
