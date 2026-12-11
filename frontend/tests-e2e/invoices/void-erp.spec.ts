import {
	API_BASE,
	authedTenantHeaders,
	deleteInvoicesWhere,
	expect,
	tenantPsql,
	test
} from '../fixtures/helpers';

/**
 * "Void Bill in ERP" in the invoice modal (decisions §595): a bill a push
 * created, with no flag on it, is voided from the invoice, which returns to
 * `approved` so its approval can be recalled. Offered from the server's
 * `void_erp` verdict (`GET /api/invoices/{id}/review-actions`); the local mock
 * ERP reads every bill open and voids it.
 *
 * Every refusal, the repeat, the payment-path hold and the re-lock:
 * `backend/tests/test_erp_bill_void_from_invoice.py`.
 */

const PREFIX = 'E2E-VOIDERP';

async function createPosted(page: import('@playwright/test').Page, number: string) {
	const res = await page.request.post(`${API_BASE}/api/invoices`, {
		headers: await authedTenantHeaders(page),
		data: { vendor: 'E2E Void Vendor', invoice_number: number, amount: '41.07', currency: 'USD' }
	});
	expect(res.status()).toBe(201);
	const id = ((await res.json()) as { id: string }).id;
	// The stage is the fixture, not the push that leads there.
	tenantPsql(
		`UPDATE invoices SET status='posted_in_erp', approved_by='Approver', approval_date=CURRENT_DATE,` +
			` erp_document_id='E2E-VOID-BILL' WHERE id='${id}'`
	);
	return id;
}

async function openWithVerdict(page: import('@playwright/test').Page, id: string, number: string) {
	const verdict = page.waitForResponse(
		(r) => r.url().endsWith(`/api/invoices/${id}/review-actions`) && r.status() === 200
	);
	await page.goto(`/invoices?id=${id}`);
	await verdict;
	const modal = page.getByRole('dialog', { name: `Edit invoice ${number}` });
	await expect(modal.locator('header h2')).toContainText(number);
	return modal;
}

test.describe('invoice modal — void a pushed bill in the ERP', () => {
	test.afterEach(() => deleteInvoicesWhere(`invoice_number LIKE '${PREFIX}-%'`));

	test('voids the bill and returns the invoice to approved, audited', async ({ page }) => {
		const number = `${PREFIX}-OK-${Date.now()}`;
		const id = await createPosted(page, number);
		const modal = await openWithVerdict(page, id, number);

		const open = modal.getByTestId('void-erp');
		await expect(open).toBeEnabled();
		await open.click();

		const dialog = page.getByRole('dialog', { name: 'Void this bill in the accounting system?' });
		await expect(dialog).toBeVisible();
		await expect(dialog).toContainText('E2E-VOID-BILL');
		const confirm = dialog.getByTestId('void-erp-confirm');
		// A reason is required: blank and whitespace-only keep it disabled.
		await expect(confirm).toBeDisabled();
		await dialog.getByTestId('void-erp-reason').fill('   ');
		await expect(confirm).toBeDisabled();
		await dialog.getByTestId('void-erp-reason').fill('Sent with the wrong amount');

		const voided = page.waitForResponse(
			(r) => r.request().method() === 'POST' && r.url().endsWith(`/api/invoices/${id}/void-erp`)
		);
		await confirm.click();
		expect((await voided).status()).toBe(201);
		await expect(dialog).toHaveCount(0);
		await expect(modal).toHaveCount(0);

		expect(
			tenantPsql(`SELECT status || '|' || coalesce(erp_document_id, '') FROM invoices WHERE id='${id}'`).trim()
		).toBe('approved|');
		expect(
			tenantPsql(
				`SELECT details->>'reason' FROM audit_log WHERE entity_id='${id}' AND action='invoice.erp_bill_voided'`
			).trim()
		).toBe('Sent with the wrong amount');
	});

	test('Cancel closes only the reason dialog and voids nothing', async ({ page }) => {
		const number = `${PREFIX}-CANCEL-${Date.now()}`;
		const id = await createPosted(page, number);
		const modal = await openWithVerdict(page, id, number);

		await modal.getByTestId('void-erp').click();
		const dialog = page.getByRole('dialog', { name: 'Void this bill in the accounting system?' });
		await dialog.getByRole('button', { name: 'Cancel' }).click();
		await expect(dialog).toHaveCount(0);
		await expect(modal).toBeVisible();
		expect(tenantPsql(`SELECT status FROM invoices WHERE id='${id}'`).trim()).toBe('posted_in_erp');
	});

	test('an invoice with no bill in the ERP offers no void', async ({ page }) => {
		const number = `${PREFIX}-NONE-${Date.now()}`;
		const id = await createPosted(page, number);
		tenantPsql(`UPDATE invoices SET status='approved', erp_document_id=NULL WHERE id='${id}'`);
		const modal = await openWithVerdict(page, id, number);
		await expect(modal.getByTestId('void-erp')).toHaveCount(0);
	});
});
