import {
	API_BASE,
	authedTenantHeaders,
	deleteInvoicesWhere,
	expect,
	tenantPsql,
	test
} from '../fixtures/helpers';

/**
 * A bill the AI could not read, keyed in by hand, reaches review (sandbox
 * journey F02, decisions §697).
 *
 * It used to stay `failed` for good: the save went through, Submit for review
 * starts from a draft only, and the status field is read-only. The save that
 * keys it now takes it to draft on the server; the modal follows, stays open
 * and offers Submit for review. Backend half:
 * `backend/tests/test_invoice_clerk_entry.py` (the edge, its audit row, the
 * bulk door and the once-approved refusal).
 *
 * The same form also suggests existing vendors as the name is typed (F04),
 * and carries the invoice date and currency (F03).
 */

const PREFIX = 'E2E-FAILREAD';

async function createAtFailedRead(page: import('@playwright/test').Page, number: string) {
	const res = await page.request.post(`${API_BASE}/api/invoices`, {
		headers: await authedTenantHeaders(page),
		data: { vendor: 'E2E Failread Vendor', invoice_number: number, amount: '42.17', currency: 'USD' }
	});
	expect(res.status()).toBe(201);
	const id = ((await res.json()) as { id: string }).id;
	// The state an extraction failure leaves: `failed`, never approved.
	tenantPsql(`UPDATE invoices SET status='failed' WHERE id='${id}'`);
	return id;
}

async function openWithVerdict(page: import('@playwright/test').Page, id: string, number: string) {
	const verdict = page.waitForResponse(
		(r) => r.url().endsWith(`/api/invoices/${id}/review-actions`) && r.status() === 200
	);
	await page.goto(`/invoices?id=${id}`);
	await verdict;
	const modal = page.locator('div.modal[role="dialog"]');
	await expect(modal.locator('header h2')).toContainText(number);
	return modal;
}

test.describe('invoice modal — a failed read keyed in by hand', () => {
	test.afterEach(() => deleteInvoicesWhere(`invoice_number LIKE '${PREFIX}-%'`));

	test('saving the keyed fields makes it a draft with Submit for review on offer', async ({
		page
	}) => {
		const number = `${PREFIX}-${Date.now()}`;
		const id = await createAtFailedRead(page, number);
		const modal = await openWithVerdict(page, id, number);

		await expect(modal.getByTestId('invoice-modal-status')).toHaveValue('Failed');
		await expect(modal.getByTestId('failed-read-hint')).toContainText(
			"The AI couldn't read this document."
		);
		await expect(modal.locator('.btn-submit')).toHaveCount(0);

		await modal.getByTestId('invoice-date').fill('2026-11-30');
		const patch = page.waitForRequest(
			(r) => r.method() === 'PATCH' && r.url().endsWith(`/api/invoices/${id}`)
		);
		const saved = page.waitForResponse(
			(r) => r.request().method() === 'PATCH' && r.url().endsWith(`/api/invoices/${id}`)
		);
		await modal.getByRole('button', { name: 'Save', exact: true }).click();
		const body = (await patch).postDataJSON() as Record<string, unknown>;
		expect(body.invoice_date).toBe('2026-11-30');
		// The stored currency is not echoed back (decisions §697: an echo is no edit).
		expect(body).not.toHaveProperty('currency');
		const response = await saved;
		expect(response.status()).toBe(200);
		expect(((await response.json()) as { status: string }).status).toBe('new');

		// The dialog stays open on the next step.
		await expect(modal.getByTestId('invoice-modal-status')).toHaveValue('New');
		await expect(modal.getByTestId('failed-read-hint')).toHaveCount(0);
		await expect(modal.locator('.btn-submit')).toBeVisible();
		expect(tenantPsql(`SELECT status FROM invoices WHERE id='${id}'`).trim()).toBe('new');
	});

	test('the vendor field suggests the vendors already on file', async ({ page }) => {
		const number = `${PREFIX}-V-${Date.now()}`;
		const id = await createAtFailedRead(page, number);
		const modal = await openWithVerdict(page, id, number);

		const suggestions = page.waitForResponse(
			(r) => r.url().includes('/api/invoices/vendor-suggestions') && r.status() === 200
		);
		await modal.getByTestId('invoice-vendor').fill('E2E Failread');
		await suggestions;
		await expect(modal.getByTestId('invoice-vendor-options').locator('option')).toHaveAttribute(
			'value',
			'E2E Failread Vendor'
		);
		await modal.getByTestId('invoice-vendor').fill('E2E Failread Vendor');
		await expect(modal.getByTestId('vendor-link-hint')).toHaveText('Linked to a vendor record');
	});
});
