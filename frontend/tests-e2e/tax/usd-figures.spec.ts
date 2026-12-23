import type { Locator, Page } from '@playwright/test';

import { expectNoA11yViolations } from '../a11y/axe-helper';
import {
	API_BASE,
	authedTenantHeaders,
	deleteInvoicesWhere,
	deleteVendorsWhere,
	expect,
	signInAndWait,
	tenantPsql,
	test
} from '../fixtures/helpers';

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

	test.afterEach(async ({ page }) => {
		// Saving a figure re-reads the report, which some tests answer through
		// `route.fetch()`. That re-read can still be in flight when the last
		// assertion resolves, and the teardown then disposes the response under
		// the handler. Retire the handlers first, as `a11y/target-size.spec.ts`
		// explains.
		await page.unrouteAll({ behavior: 'ignoreErrors' });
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
		await expect(entry.getByTestId('usd-figure-recorded')).toContainText('counts toward the 1099');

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
		// The button that opened the list is gone, so focus is on the row's other.
		await expect(row.getByRole('button', { name: 'Manage' })).toBeFocused();

		// Still reachable with nothing missing, from Manage.
		await row.getByRole('button', { name: 'Manage' }).click();
		await page
			.getByRole('dialog', { name: `Tax details — ${vendorName}` })
			.getByRole('button', { name: 'USD figures' })
			.click();
		await expect(list.getByTestId('usd-figure-recorded')).toContainText('$2,190.00');
	});

	const listDialog = (page: Page) =>
		page.getByRole('dialog', { name: `US-dollar figures for ${vendorName}, ${year}` });
	const vendorRow = (page: Page) => page.locator('tbody tr', { hasText: vendorName });
	const recordButton = (row: Locator) =>
		row.getByRole('button', { name: `Record US-dollar figures for ${vendorName}` });

	function recordFigure(method = 'wire') {
		tenantPsql(
			`UPDATE payments SET method='${method}', usd_reported_amount=2190.00,
			 usd_reported_rate_source='Bank of Canada daily rate',
			 usd_reported_as_of=CURRENT_DATE, usd_reported_at=now()
			 WHERE invoice_id IN (SELECT id FROM invoices WHERE invoice_number='${invoiceNumber}')`
		);
	}

	async function openFromManage(page: Page) {
		await vendorRow(page).getByRole('button', { name: 'Manage' }).click();
		const manage = page.getByRole('dialog', { name: `Tax details — ${vendorName}` });
		await manage.getByRole('button', { name: 'USD figures' }).click();
		return manage;
	}

	/** The list's answer, patched on its way in. */
	async function patchList(page: Page, patch: Record<string, unknown>) {
		await page.route('**/api/tax/vendors/*/usd-figures?*', async (route) => {
			const response = await route.fetch();
			await route.fulfill({ response, json: { ...(await response.json()), ...patch } });
		});
	}

	test('a card payment is not said to be on the 1099', async ({ page }) => {
		recordFigure('card');
		await page.goto('/tax');
		await openFromManage(page);
		const said = listDialog(page).getByTestId('usd-figure-recorded');
		await expect(said).toContainText('$2,190.00 is not on the 1099');
		await expect(said).not.toContainText('counts toward');
	});

	test('a filed year offers no correction, says why, and still takes a first figure', async ({
		page
	}) => {
		await page.route('**/api/tax/1099-report?*', async (route) => {
			const response = await route.fetch();
			await route.fulfill({
				response,
				json: { ...(await response.json()), filing_in_force: true }
			});
		});
		await page.goto('/tax');
		await recordButton(vendorRow(page)).click();
		const list = listDialog(page);
		await expect(list.getByTestId('usd-figures-year-filed')).toContainText(
			`1099s for ${year} have been filed`
		);
		const entry = list.getByTestId('usd-figure-row');
		await entry.getByRole('button', { name: /^Record/ }).click();
		const asOf = page.getByTestId('usd-figure-as-of');
		await page.getByTestId('usd-figure-amount').fill('2190.00');
		await page.getByTestId('usd-figure-source').fill('Bank of Canada daily rate');
		await asOf.fill((await asOf.getAttribute('max'))!);
		await page.getByTestId('usd-figure-submit').click();

		await expect(entry.getByTestId('usd-figure-recorded')).toBeVisible();
		await expect(entry.getByRole('button')).toHaveCount(0);
		// Its button went with the figure; focus stays in the dialog, on it.
		await expect(entry).toBeFocused();
	});

	test('what was typed in Manage is still there after the list closes', async ({ page }) => {
		await page.goto('/tax');
		await vendorRow(page).getByRole('button', { name: 'Manage' }).click();
		const manage = page.getByRole('dialog', { name: `Tax details — ${vendorName}` });
		await manage.getByLabel('TIN / EIN / SSN').fill('12-3456789');
		await manage.getByLabel('Tax classification').selectOption('partnership');
		await manage.getByRole('button', { name: 'USD figures' }).click();
		await listDialog(page).getByRole('button', { name: 'Close' }).click();

		await expect(listDialog(page)).toHaveCount(0);
		await expect(manage.getByLabel('TIN / EIN / SSN')).toHaveValue('12-3456789');
		await expect(manage.getByLabel('Tax classification')).toHaveValue('partnership');
		await expect(manage.getByRole('button', { name: 'USD figures' })).toBeFocused();
	});

	test('payments of another entity are stated, with a figure and without', async ({ page }) => {
		await patchList(page, {
			payments: [],
			missing_count: 0,
			other_entity_missing_count: 1,
			other_entity_recorded_count: 2
		});
		await page.goto('/tax');
		await recordButton(vendorRow(page)).click();
		const list = listDialog(page);
		await expect(list.getByTestId('usd-figures-other-entities')).toContainText(
			'1 more payment without a figure belongs to another entity'
		);
		await expect(list.getByTestId('usd-figures-other-entities-recorded')).toContainText(
			'2 payments with a recorded figure belong to another entity'
		);
		await expect(list.getByTestId('usd-figures-empty')).toHaveCount(0);
	});

	test('a list that fails to load says so and can be tried again', async ({ page }) => {
		let fail = true;
		await page.route('**/api/tax/vendors/*/usd-figures?*', (route) =>
			fail ? route.fulfill({ status: 500, json: { detail: 'e2e: down' } }) : route.fallback()
		);
		await page.goto('/tax');
		await recordButton(vendorRow(page)).click();
		const list = listDialog(page);
		await expect(list.getByTestId('usd-figures-error')).toBeVisible();
		await expect(list.getByTestId('usd-figures-empty')).toHaveCount(0);
		fail = false;
		await list.getByTestId('usd-figures-error').getByRole('button').click();
		await expect(list.getByTestId('usd-figure-row')).toContainText(invoiceNumber);
	});

	test('a report that fails to refresh after a save stays on screen', async ({ page }) => {
		await page.goto('/tax');
		const row = vendorRow(page);
		await recordButton(row).click();
		await page.route('**/api/tax/1099-report?*', (route) =>
			route.fulfill({ status: 500, json: { detail: 'e2e: down' } })
		);
		const entry = listDialog(page).getByTestId('usd-figure-row');
		await entry.getByRole('button', { name: /^Record/ }).click();
		const asOf = page.getByTestId('usd-figure-as-of');
		await page.getByTestId('usd-figure-amount').fill('2190.00');
		await page.getByTestId('usd-figure-source').fill('Bank of Canada daily rate');
		await asOf.fill((await asOf.getAttribute('max'))!);
		await page.getByTestId('usd-figure-submit').click();
		await expect(entry.getByTestId('usd-figure-recorded')).toBeVisible();
		await listDialog(page).getByRole('button', { name: 'Close' }).click();
		await expect(page.getByTestId('tax-load-error')).toBeVisible();
		await expect(row).toBeVisible();
	});

	test('a CFO, who has no Manage, reaches a recorded figure from the row', async ({
		page,
		tenantCfo
	}) => {
		recordFigure();
		await signInAndWait(page, tenantCfo);
		await page.goto('/tax');
		const row = vendorRow(page);
		await expect(row.getByRole('button', { name: 'Manage' })).toHaveCount(0);
		const open = row.getByRole('button', { name: `USD figures for ${vendorName}` });
		await open.click();
		await expect(listDialog(page).getByTestId('usd-figure-recorded')).toContainText('$2,190.00');
		await listDialog(page).getByRole('button', { name: 'Close' }).click();
		await expect(open).toBeFocused();
	});

	test('a reader without payment.record_external sees the count and no action', async ({
		page
	}) => {
		await page.route(
			(url) => url.pathname === '/api/auth/me',
			async (route) => {
				if (route.request().method() !== 'GET') return route.fallback();
				const response = await route.fetch();
				const body = (await response.json()) as { permissions?: string[] };
				const permissions = (body.permissions ?? []).filter(
					(p) => p !== 'payment.record_external'
				);
				await route.fulfill({ response, json: { ...body, permissions } });
			}
		);
		await page.goto('/tax');
		const row = vendorRow(page);
		await expect(row.getByTestId('tax-row-unconverted')).toBeVisible();
		await expect(recordButton(row)).toHaveCount(0);
		await row.getByRole('button', { name: 'Manage' }).click();
		const manage = page.getByRole('dialog', { name: `Tax details — ${vendorName}` });
		await expect(manage).toBeVisible();
		await expect(manage.getByRole('button', { name: 'USD figures' })).toHaveCount(0);
	});

	test('the list fits a phone and passes the accessibility scan', async ({ page }) => {
		await page.setViewportSize({ width: 390, height: 844 });
		await page.goto('/tax');
		await recordButton(vendorRow(page)).click();
		const list = listDialog(page);
		await expect(list.getByTestId('usd-figure-row')).toContainText(invoiceNumber);
		await expectNoA11yViolations(page);
		const sideways = await list.evaluate((el) => el.scrollWidth - el.clientWidth);
		expect(sideways, 'the dialog does not scroll sideways').toBeLessThanOrEqual(0);
	});
});
