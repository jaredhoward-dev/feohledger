import { API_BASE, authedTenantHeaders, deleteInvoicesWhere, deleteVendorsWhere, expect, tenantPsql, test } from '../fixtures/helpers';

/**
 * /tax — the 1099 admin WORKFLOW (not just the read-only report table):
 * per-vendor W-9 upload/edit, TIN verification, the 1099 PDF download, and
 * the "File 1099s" e-filing confirm-then-act flow. Complements
 * `dashboard.spec.ts`, which covers the report table itself.
 *
 * Setup mirrors `vendors/bank-change-fraud-controls.spec.ts`: a fresh vendor
 * + a `done` invoice (via the real CSV importer, exercising that endpoint
 * too) + a completed payment inserted directly (no payment-run UI needed to
 * get money "paid" for a 1099 test), then the vendor is flagged
 * `is_1099_eligible` via direct DB write — a human decision the UI itself
 * makes through `PATCH /api/tax/vendors/{id}/w9`, so a mock/API bypass here
 * is legitimate setup, not the behavior under test.
 *
 * The vendor starts with NO TIN: the W-9 test enters one through the modal.
 * Filing is refused whole while any vendor it would file lacks a usable TIN
 * (409 `tax_1099_vendor_missing_tin`, decisions §655 as amended in round 61),
 * and the batch is tenant-wide, so the filing test sets the TIN through the
 * W-9 PATCH first, and the refusal test files with it still blank. Every
 * eligible vendor this spec makes is deleted in `afterEach`; no other spec
 * against a real tenant flags a vendor 1099-eligible (the lean seed leaves
 * them all ineligible), so nothing else can join or refuse the batch.
 */

/** Structurally valid EIN — passes `check_format`, so the mock filing
 * adapter accepts the form (`tax_filing_adapters/mock_adapter.py`). */
const VALID_EIN = '12-3456789';

function currentYear(): number {
	return new Date().getFullYear();
}

/** The tenant's filings for this year: removed before and after each test so
 * a filing left behind can't answer the next submit `already_filed` before
 * the TIN gate runs. The idempotency key defaults to `org:year:form`. */
function deleteThisYearsFilings() {
	const year = currentYear();
	tenantPsql(`DELETE FROM tax_1099_filings WHERE tax_year=${year} AND idempotency_key LIKE '%${year}%'`);
}

interface VendorResp {
	id: string;
	name: string;
}

async function importCsvInvoice(
	page: import('@playwright/test').Page,
	vendorName: string,
	invoiceNumber: string,
	amount: string
) {
	const headers = await authedTenantHeaders(page);
	const csv = `invoice_number,vendor_name,amount,currency,status\n${invoiceNumber},${vendorName},${amount},USD,done`;
	const res = await page.request.post(`${API_BASE}/api/invoices/import-csv`, {
		headers,
		multipart: { file: { name: 'invoices.csv', mimeType: 'text/csv', buffer: Buffer.from(csv) } }
	});
	expect(res.status(), 'import invoice CSV').toBe(200);
	const body = (await res.json()) as { imported: number; skipped: number };
	expect(body.imported, JSON.stringify(body)).toBe(1);
}

test.describe('/tax — vendor tax workflow (admin/ap_manager)', () => {
	let vendorId: string;
	let vendorName: string;

	test.beforeEach(async ({ page }) => {
		vendorName = `E2E 1099 Vendor ${Date.now()}`;
		const headers = await authedTenantHeaders(page);

		const vendorRes = await page.request.post(`${API_BASE}/api/vendors`, {
			headers,
			data: { name: vendorName }
		});
		expect(vendorRes.status(), 'create vendor').toBe(201);
		const vendor = (await vendorRes.json()) as VendorResp;
		vendorId = vendor.id;

		const invoiceNumber = `E2E-1099-${Date.now()}`;
		await importCsvInvoice(page, vendorName, invoiceNumber, '2400.00');

		// The imported invoice is the only one this run created for this
		// vendor, so it's safe to look it up by invoice_number for the
		// payment FK.
		const invRow = tenantPsql(
			`SELECT id FROM invoices WHERE invoice_number='${invoiceNumber}'`
		).trim();
		// A 1099 is filed in dollars: the payment below counts only through the
		// invoice-currency rung of `payment_reporting_amount_sql` (no
		// `source_amount`), so the invoice must be USD or the whole batch is
		// refused `tax_1099_batch_unconverted`.
		expect(
			tenantPsql(`SELECT currency FROM invoices WHERE id='${invRow}'`).trim(),
			'imported invoice currency'
		).toBe('USD');

		// A completed ACH payment dated this year — `build_1099_report`
		// buckets by `completed_at` year, and only `completed` payments +
		// non-card rails count toward the reportable YTD total.
		tenantPsql(
			`INSERT INTO payments (id, invoice_id, amount, method, status, completed_at, created_at, updated_at)
			 VALUES (gen_random_uuid(), '${invRow}', 2400.00, 'ach', 'completed', now(), now(), now())`
		);

		// Flag the vendor 1099-eligible — the human judgement call
		// `PATCH .../w9` makes; over the year's threshold ($2,000 from 2026) it becomes
		// "reportable" and shows up in the filing batch.
		tenantPsql(`UPDATE vendors SET is_1099_eligible=true WHERE id='${vendorId}'`);

		deleteThisYearsFilings();
	});

	test.afterEach(async () => {
		tenantPsql(`DELETE FROM payments WHERE invoice_id IN (SELECT id FROM invoices WHERE vendor_name='${vendorName}')`);
		deleteInvoicesWhere(`vendor_name='${vendorName}'`);
		deleteThisYearsFilings();
		// `deleteVendorsWhere` owns the vendor's child graph. Vendor create
		// runs synchronous sanctions screening by default
		// (`FEOH_VENDOR_SCREENING_ENABLED`), and that FK does not cascade, so
		// a bare vendor delete would 500 on it.
		deleteVendorsWhere(`id='${vendorId}'`);
	});

	test('uploads a W-9, verifies a TIN, and downloads the 1099 PDF from the vendor tax modal', async ({ page }) => {
		await page.goto('/tax');

		await expect(page.getByRole('cell', { name: vendorName })).toBeVisible({ timeout: 15_000 });

		const row = page.locator('tbody tr', { hasText: vendorName });
		// Reportable + over threshold + no W-9 → the row-flag styling and the
		// "Missing" W-9 chip should be showing before we fix it.
		await expect(row.getByText('Missing').first()).toBeVisible();

		await row.getByRole('button', { name: 'Manage' }).click();
		const modal = page.getByRole('dialog', { name: `Tax details — ${vendorName}` });
		await expect(modal).toBeVisible();

		// --- W-9 upload ---
		// `setInputFiles` sets the hidden `<input>` directly — never click the
		// "Choose file…" trigger button first, which would call the native
		// file-picker `.click()` and hang the test on an unhandled OS dialog.
		await modal.locator('input[type="file"]').setInputFiles({
			name: 'w9.pdf',
			mimeType: 'application/pdf',
			buffer: Buffer.from('%PDF-1.4 fake w9 for e2e\n%%EOF')
		});
		await modal.getByRole('button', { name: 'Upload W-9' }).click();
		// The status-row chip carries the received date; the section title
		// above it reads the same "W-9 on file" prefix with no date, so match
		// the parenthesized date to disambiguate.
		await expect(modal.getByText(/W-9 on file \(/)).toBeVisible({ timeout: 10_000 });

		// --- TIN verify ---
		const tinInput = modal.getByPlaceholder('XX-XXXXXXX');
		await tinInput.fill(VALID_EIN);
		await modal.getByRole('button', { name: 'Verify TIN' }).click();
		// "TIN verified" also appears on the status-row chip, so scope to the
		// verdict paragraph the verify action itself renders.
		await expect(modal.locator('.tin-result')).toHaveText('TIN verified', { timeout: 10_000 });

		// --- 1099 PDF download ---
		const download = page.waitForEvent('download');
		await modal.getByRole('button', { name: /Download \d{4} 1099 PDF/ }).click();
		const dl = await download;
		expect(dl.suggestedFilename()).toMatch(/\.pdf$/);

		await modal.getByRole('button', { name: 'Close' }).click();
		await expect(modal).not.toBeVisible();

		// The table row reflects the mutations without a page reload.
		await expect(row.getByText('On file')).toBeVisible();
		await expect(row.getByText('Verified')).toBeVisible();
	});

	test('files 1099s via the arm-then-confirm flow and shows the result', async ({ page }) => {
		// The TIN a preparer keys from the vendor's W-9, through the same route
		// the tax modal's W-9 form saves with. Without it the batch is refused.
		const w9Res = await page.request.patch(`${API_BASE}/api/tax/vendors/${vendorId}/w9`, {
			headers: await authedTenantHeaders(page),
			data: { tax_id: VALID_EIN }
		});
		expect(w9Res.status(), 'set the vendor TIN').toBe(200);

		await page.goto('/tax');
		await expect(page.getByRole('cell', { name: vendorName })).toBeVisible({ timeout: 15_000 });

		const fileButton = page.getByRole('button', { name: 'File 1099s' });
		await expect(fileButton).toBeEnabled();
		await fileButton.click();

		const modal = page.getByRole('dialog', { name: /File 1099s for \d{4}/ });
		await expect(modal).toBeVisible();
		await expect(modal.getByText(/eligible vendors will be filed/)).toBeVisible();
		await expect(modal.getByText(/cannot be undone/)).toBeVisible();

		// First click arms; the destructive action must not fire on one click.
		const submit = modal.getByRole('button', { name: /File \d+ 1099s for \d{4}/ });
		await submit.click();
		await expect(modal.getByRole('button', { name: 'Confirm — submit to the IRS' })).toBeVisible();

		await modal.getByRole('button', { name: 'Confirm — submit to the IRS' }).click();
		// The dialog's own result line, anchored: the success toast says the
		// same thing in other words, and while a dialog is open the toast region
		// is hosted inside it (`docs/ui-patterns.md` § Toast).
		await expect(
			modal.getByText(
				/^(\d+ of \d+ forms accepted|Already filed — showing the stored confirmation for this year\.)$/
			)
		).toBeVisible({ timeout: 15_000 });
	});

	test('refuses the whole batch while a vendor to be filed has no TIN, and files nothing', async ({
		page
	}) => {
		// The beforeEach vendor is eligible, over the threshold and has no TIN —
		// the only such vendor in the tenant, so the refusal counts exactly one.
		await page.goto('/tax');
		await expect(page.getByRole('cell', { name: vendorName })).toBeVisible({ timeout: 15_000 });

		await page.getByRole('button', { name: 'File 1099s' }).click();
		const modal = page.getByRole('dialog', { name: /File 1099s for \d{4}/ });
		await expect(modal).toBeVisible();

		await modal.getByRole('button', { name: /File \d+ 1099s for \d{4}/ }).click();
		const refused = page.waitForResponse(
			(r) => r.url().includes('/api/tax/1099/file') && r.request().method() === 'POST'
		);
		await modal.getByRole('button', { name: 'Confirm — submit to the IRS' }).click();
		const res = await refused;
		expect(res.status()).toBe(409);
		expect(((await res.json()) as { detail: { code: string } }).detail.code).toBe(
			'tax_1099_vendor_missing_tin'
		);

		// The localised refusal (`refusal.tax1099VendorMissingTin`), in the
		// dialog, not the server's English fallback.
		await expect(
			modal.getByRole('alert').filter({
				hasText:
					'1 vendor to be filed has no TIN on file, so the IRS could not match its 1099. Add the TIN, then file.'
			})
		).toBeVisible();
		await expect(modal.getByText(/forms accepted|Already filed/)).toHaveCount(0);

		// Refused before the idempotency slot is claimed: no filing row, so the
		// retry once the TIN is on file is a real submit, not `already_filed`.
		expect(
			tenantPsql(`SELECT count(*) FROM tax_1099_filings WHERE tax_year=${currentYear()}`).trim()
		).toBe('0');
	});
});
