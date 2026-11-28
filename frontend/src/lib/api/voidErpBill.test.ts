import { beforeEach, describe, expect, it, vi } from 'vitest';
import invoiceModalSource from '#lib/components/modals/InvoiceModal.svelte?raw';
import voidModalSource from '#lib/components/modals/VoidErpBillModal.svelte?raw';

/**
 * The invoice's own ERP bill void (decisions §595): the client call, and the
 * two seams in the modals that make it safe — the control is offered from the
 * server's `void_erp` verdict alone, and the dialog sends the bill the reader
 * saw as the void's idempotency key. `#lib/api.ts` reaches `$app/*`, so it is
 * replaced with the one seam the call uses. The click-through is
 * `tests-e2e/invoices/void-erp.spec.ts`.
 */
const post = vi.fn();

vi.mock('#lib/api.ts', () => ({
	api: { post: (...args: unknown[]) => post(...args) }
}));

beforeEach(() => {
	post.mockReset();
});

describe('voidErpBill', () => {
	it('posts the bill the reader saw and the reason to the invoice door', async () => {
		const { voidErpBill } = await import('./invoices.ts');
		post.mockResolvedValueOnce({
			invoice_id: 'inv-1',
			erp_document_id: 'BILL-9',
			invoice_status: 'approved',
			replayed: false
		});
		const result = await voidErpBill('inv-1', 'BILL-9', 'Sent with the wrong amount');
		expect(post).toHaveBeenCalledWith('/api/invoices/inv-1/void-erp', {
			erp_document_id: 'BILL-9',
			reason: 'Sent with the wrong amount'
		});
		expect(result.invoice_status).toBe('approved');
	});

	it('lets a coded refusal reach the caller unchanged', async () => {
		const { voidErpBill } = await import('./invoices.ts');
		const refusal = Object.assign(new Error('changed'), { code: 'erp_void_bill_changed' });
		post.mockRejectedValueOnce(refusal);
		await expect(voidErpBill('inv-1', 'BILL-9', 'x')).rejects.toBe(refusal);
	});
});

describe('the void control in the invoice modal', () => {
	it('is offered from the server verdict, hidden when there is no bill', () => {
		expect(invoiceModalSource).toContain('let voidErpVerdict = $derived(verdicts?.void_erp);');
		expect(invoiceModalSource).toMatch(/voidErpVerdict\?\.code !== ERP_VOID_NO_BILL/);
		expect(invoiceModalSource).toMatch(
			/data-testid="void-erp"[\s\S]*?disabled=\{!isAllowed\(voidErpVerdict\)\}/
		);
		// The refusal is stated next to the disabled button, from the verdict.
		expect(invoiceModalSource).toMatch(/refusalText\(voidErpRefusal, m\)/);
	});

	it('hands the dialog the bill the invoice holds', () => {
		expect(invoiceModalSource).toMatch(
			/<VoidErpBillModal[\s\S]*?erpDocumentId=\{invoice\.erp_document_id\}/
		);
	});
});

describe('VoidErpBillModal', () => {
	it('sends the bill it was given, with the trimmed reason, and needs a reason', () => {
		expect(voidModalSource).toContain('voidErpBill(invoiceId, erpDocumentId, text)');
		expect(voidModalSource).toContain('const text = reason.trim();');
		expect(voidModalSource).toMatch(/disabled=\{voiding \|\| !reason\.trim\(\)\}/);
	});

	it('states a refusal in the dialog rather than closing it', () => {
		expect(voidModalSource).toMatch(/voidError = errorMessage\(err/);
		expect(voidModalSource).toContain('role="alert"');
	});
});
