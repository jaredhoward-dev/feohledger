import { API_BASE, authedTenantHeaders, deleteInvoicesWhere, deleteVendorsWhere, expect, tenantPsql, test } from '../fixtures/helpers';

/**
 * /tax — recording the US-dollar figure of a payment made in another currency
 * (decisions §901, §910), from the vendor's row: the list, the form over it,
 * and the row's totals afterwards. The form itself, its refusals and its
 * confirm are `payments/usd-figure.spec.ts`'s: it is the same dialog.
 *
 * The vendor is left 1099-INELIGIBLE: `vendor-actions.spec.ts` files the whole
 * tenant's batch, which an eligible vendor with no figure would refuse.
 */

const year = new Date().getFullYear();

test.describe('/tax — US-dollar figures', () => {
	let vendorId: string;
	let vendorName: string;
	let invoiceNumber: string;

	test.beforeEach(async ({ page }) => {
		const stamp = Date.now();
		vendorName = `E2E USD Figure Vendor ${stamp}`;
		invoiceNumber = `E2E-USDFIG-${stamp}`;
		const headers = await authedTenantHeaders(page);
		const vendorRes = await page.request.post(`${API_BASE}/api/vendors`, {
			headers,
			data: { name: vendorName }
		});
		expect(vendorRes.status(), 'create vendor').toBe(201);
		vendorId = ((await vendorRes.json()) as { id: string }).id;

		const csv = `invoice_number,vendor_name,amount,currency,status\n${invoiceNumber},${vendorName},3000.00,CAD,done`;
		const imported = await page.request.post(`${API_BASE}/api/invoices/import-csv`, {
			headers,
			multipart: { file: { name: 'invoices.csv', mimeType: 'text/csv', buffer: Buffer.from(csv) } }
		});
		expect(imported.status(), 'import invoice CSV').toBe(200);
		// A completed payment with no dollar leg, in the invoice's CAD. It takes
		// the invoice's entity, as every payment writer stamps it.
		tenantPsql(
			`INSERT INTO payments (id, invoice_id, entity_id, amount, method, status, completed_at, created_at, updated_at)
			 SELECT gen_random_uuid(), id, entity_id, 3000.00, 'wire', 'completed', now(), now(), now()
			 FROM invoices WHERE invoice_number='${invoiceNumber}'`
		);
	});

	test.afterEach(async () => {
		tenantPsql(
			`DELETE FROM payments WHERE invoice_id IN (SELECT id FROM invoices WHERE vendor_name='${vendorName}')`
		);
		deleteInvoicesWhere(`vendor_name='${vendorName}'`);
		deleteVendorsWhere(`id='${vendorId}'`);
	});

	test('records a figure from the row, counts it, and lists it for correction', async ({ page }) => {
		await page.goto('/tax');
		const row = page.locator('tbody tr', { hasText: vendorName });
		await expect(row.getByTestId('tax-row-unconverted')).toBeVisible();

		await row.getByRole('button', { name: `Record US-dollar figures for ${vendorName}` }).click();
		const list = page.getByRole('dialog', {
			name: `US-dollar figures for ${vendorName}, ${year}`
		});
		const entry = list.getByTestId('usd-figure-row').filter({ hasText: invoiceNumber });
		await expect(entry).toContainText('No US-dollar figure');

		await entry
			.getByRole('button', { name: `Record the US-dollar figure for ${invoiceNumber}` })
			.click();
		const form = page.getByRole('dialog', { name: 'US-dollar figure for the 1099' });
		await expect(form.getByTestId('usd-figure-paid')).toContainText('3,000');
		const asOf = form.getByTestId('usd-figure-as-of');
		const today = await asOf.getAttribute('max');
		expect(today).toMatch(/^\d{4}-\d{2}-\d{2}$/);
		await form.getByTestId('usd-figure-amount').fill('2190.00');
		await form.getByTestId('usd-figure-source').fill('Bank of Canada daily rate');
		await asOf.fill(today!);
		await form.getByTestId('usd-figure-submit').click();

		// Back on the list, on the payment's own button, with the figure shown.
		await expect(form).toHaveCount(0);
		await expect(entry.getByTestId('usd-figure-recorded')).toContainText('$2,190.00');
		await expect(entry.getByTestId('usd-figure-recorded')).toContainText(
			'Bank of Canada daily rate'
		);
		const change = entry.getByRole('button', {
			name: `Change the US-dollar figure for ${invoiceNumber}`
		});
		await expect(change).toBeFocused();

		// Escape closes the form only, and it opened on the recorded figure.
		await change.click();
		await expect(form.getByTestId('usd-figure-amount')).toHaveValue('2190.00');
		await page.keyboard.press('Escape');
		await expect(form).toHaveCount(0);
		await expect(list).toBeVisible();

		await list.getByRole('button', { name: 'Close' }).click();
		await expect(list).toHaveCount(0);
		await expect(row.getByTestId('tax-row-unconverted')).toHaveCount(0);
		await expect(row.locator('.ytd-reportable')).toContainText('$2,190.00');

		// Still reachable with nothing missing, from Manage.
		await row.getByRole('button', { name: 'Manage' }).click();
		await page
			.getByRole('dialog', { name: `Tax details — ${vendorName}` })
			.getByRole('button', { name: 'USD figures' })
			.click();
		await expect(list.getByTestId('usd-figure-recorded')).toContainText('$2,190.00');
	});
});
