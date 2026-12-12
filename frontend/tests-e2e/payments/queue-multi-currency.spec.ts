import {
	API_BASE,
	authedTenantHeaders,
	deleteInvoicesWhere,
	expect,
	loadMoreUntilRow,
	tenantPsql,
	test
} from '../fixtures/helpers';

/**
 * /payments Queue tab — the pay-bar must never sum across currencies.
 *
 * `docs/followups.md` item 13: `selectedTotal` / `selectedSavings` reduced
 * every selected row into ONE figure rendered in the org default currency,
 * while each row carries its own `currency` — so a EUR 100 + USD 100
 * selection read as a single meaningless number.
 *
 * The house rule (the same one `/cfo` applies with `unconverted_count` and
 * `/discounts` with `unconvertible_count`) is: be honest about what could not
 * be combined rather than render a wrong single number. No FX conversion is
 * invented on a read.
 *
 * There is a second, harder reason this matters:
 * `services/payment_runs.create_payment_run_for_invoices` **422s** a run
 * spanning more than one currency ("All invoices in a payment run must share
 * the same currency"), because `PaymentRun.total_amount` is one bare Numeric
 * with no currency of its own. So a mixed selection isn't merely unreadable —
 * it cannot be submitted at all, and the page says so before the request.
 */

async function createApprovedInvoice(
	page: import('@playwright/test').Page,
	invoiceNumber: string,
	currency: string,
	amount = 100.0
): Promise<string> {
	const resp = await page.request.post(`${API_BASE}/api/invoices`, {
		headers: await authedTenantHeaders(page),
		data: {
			vendor: 'E2E Multi-Currency Vendor',
			invoice_number: invoiceNumber,
			amount,
			currency
		}
	});
	expect(resp.status()).toBe(201);
	const body = (await resp.json()) as { id: string };
	const vendorId = tenantPsql(`SELECT id FROM vendors WHERE status='active' LIMIT 1`).trim();
	const sets = `status='approved'${vendorId ? `, vendor_id='${vendorId}'` : ''}`;
	tenantPsql(`UPDATE invoices SET ${sets} WHERE id='${body.id}'`);
	return body.id;
}

function hardDeleteInvoice(id: string): void {
	tenantPsql(
		`DELETE FROM workflow_steps WHERE instance_id IN (SELECT id FROM workflow_instances WHERE invoice_id='${id}')`
	);
	tenantPsql(`DELETE FROM workflow_instances WHERE invoice_id='${id}'`);
	tenantPsql(`DELETE FROM exceptions WHERE invoice_id='${id}'`);
	deleteInvoicesWhere(`id='${id}'`);
}

test.describe('/payments queue — mixed-currency selection', () => {
	test('shows a per-currency subtotal, never one summed figure', async ({ page }) => {
		const stamp = Date.now();
		const usdNumber = `E2E-FX-${stamp}-USD`;
		const eurNumber = `E2E-FX-${stamp}-EUR`;
		const created: string[] = [];
		try {
			created.push(await createApprovedInvoice(page, usdNumber, 'USD'));
			created.push(await createApprovedInvoice(page, eurNumber, 'EUR'));

			await page.goto('/payments');
			await page.locator('.tab', { hasText: 'Queue' }).click();

			const usdRow = page.locator('table tbody tr', { hasText: usdNumber });
			const eurRow = page.locator('table tbody tr', { hasText: eurNumber });
			await loadMoreUntilRow(page, usdRow);
			await loadMoreUntilRow(page, eurRow);
			await expect(usdRow).toBeVisible();
			await expect(eurRow).toBeVisible();

			// One currency: the bar reads exactly as it always did, but in the
			// ROW's own currency rather than the org default.
			await usdRow.locator('input[type="checkbox"]').check();
			const count = page.getByTestId('pay-bar-count');
			await expect(count).toContainText('1 selected');
			await expect(count).toContainText('$100.00');
			await expect(page.getByTestId('mixed-currency-warning')).toHaveCount(0);
			await expect(
				page.locator('.pay-bar').getByRole('button', { name: 'Review & Create Run' })
			).toBeEnabled();

			// Add a second currency: two subtotals side by side, and NOT "$200.00".
			await eurRow.locator('input[type="checkbox"]').check();
			await expect(count).toContainText('2 selected');
			await expect(count).toContainText('$100.00');
			await expect(count).toContainText('€100.00');
			await expect(count).not.toContainText('$200.00');
			await expect(count).not.toContainText('€200.00');

			// And the page refuses the run up front, because the backend would.
			await expect(page.getByTestId('mixed-currency-warning')).toBeVisible();
			await expect(
				page.locator('.pay-bar').getByRole('button', { name: 'Review & Create Run' })
			).toBeDisabled();

			// Narrowing back to one currency clears both.
			await eurRow.locator('input[type="checkbox"]').uncheck();
			await expect(page.getByTestId('mixed-currency-warning')).toHaveCount(0);
			await expect(count).toContainText('$100.00');
			await expect(
				page.locator('.pay-bar').getByRole('button', { name: 'Review & Create Run' })
			).toBeEnabled();
		} finally {
			for (const id of created) hardDeleteInvoice(id);
		}
	});

	test('the currency chips narrow the queue, and the URL carries the filter', async ({
		page
	}) => {
		// One run pays one currency, so the queue narrows to one: list, totals
		// and select-all all follow `/queue?currency=` (decisions §675), and
		// the chip writes `?currency=` so a reload or a shared link keeps it.
		const stamp = Date.now();
		const usdNumber = `E2E-FXCHIP-${stamp}-USD`;
		const eurNumber = `E2E-FXCHIP-${stamp}-EUR`;
		const created: string[] = [];
		try {
			created.push(await createApprovedInvoice(page, usdNumber, 'USD'));
			created.push(await createApprovedInvoice(page, eurNumber, 'EUR'));

			await page.goto('/payments');
			const chips = page.getByRole('navigation', { name: 'Filter the queue by currency' });
			await expect(chips).toBeVisible();
			await expect(chips.locator('.filter-chip', { hasText: /^All\s/ })).toHaveClass(/active/);

			const narrowed = page.waitForResponse(
				(r) => r.url().includes('/api/payments/queue?') && r.url().includes('currency=EUR')
			);
			await chips.locator('.filter-chip', { hasText: /^EUR\s/ }).click();
			await narrowed;
			await expect(page).toHaveURL(/[?&]currency=EUR/);

			const eurRow = page.locator('table tbody tr', { hasText: eurNumber });
			await loadMoreUntilRow(page, eurRow);
			await expect(eurRow).toBeVisible();
			await expect(page.locator('table tbody tr', { hasText: usdNumber })).toHaveCount(0);

			// A reload restores the filter from the URL.
			const restored = page.waitForResponse(
				(r) => r.url().includes('/api/payments/queue?') && r.url().includes('currency=EUR')
			);
			await page.reload();
			await restored;
			await expect(chips.locator('.filter-chip', { hasText: /^EUR\s/ })).toHaveClass(/active/);

			// All clears it, in the URL and the request.
			const widened = page.waitForResponse(
				(r) =>
					r.url().includes('/api/payments/queue?') &&
					r.url().includes('page_size=20') &&
					!r.url().includes('currency=')
			);
			await chips.locator('.filter-chip', { hasText: /^All\s/ }).click();
			await widened;
			await expect(page).not.toHaveURL(/[?&]currency=/);
		} finally {
			for (const id of created) hardDeleteInvoice(id);
		}
	});

	test('a No currency chip selects the rows that record no currency', async ({ page }) => {
		// Rows with no recorded currency (decisions §473) count toward "All";
		// their own chip, `?currency=none`, is how to reach them, since no ISO
		// code can name them. `none` is four letters, so it never reads as one.
		const stamp = Date.now();
		const usdNumber = `E2E-FXNONE-${stamp}-USD`;
		const noneNumber = `E2E-FXNONE-${stamp}-NONE`;
		const created: string[] = [];
		try {
			created.push(await createApprovedInvoice(page, usdNumber, 'USD'));
			const unknownId = await createApprovedInvoice(page, noneNumber, 'USD');
			created.push(unknownId);
			tenantPsql(`UPDATE invoices SET currency=NULL WHERE id='${unknownId}'`);

			await page.goto('/payments');
			const chips = page.getByRole('navigation', { name: 'Filter the queue by currency' });
			const noneChip = chips.locator('.filter-chip', { hasText: /^No currency\s/ });
			await expect(noneChip).toBeVisible();

			const narrowed = page.waitForResponse(
				(r) => r.url().includes('/api/payments/queue?') && r.url().includes('currency=none')
			);
			await noneChip.click();
			await narrowed;
			await expect(page).toHaveURL(/[?&]currency=none(&|$)/);

			const noneRow = page.locator('table tbody tr', { hasText: noneNumber });
			await loadMoreUntilRow(page, noneRow);
			await expect(noneRow).toBeVisible();
			await expect(page.locator('table tbody tr', { hasText: usdNumber })).toHaveCount(0);

			// A reload restores the filter from the URL.
			const restored = page.waitForResponse(
				(r) => r.url().includes('/api/payments/queue?') && r.url().includes('currency=none')
			);
			await page.reload();
			await restored;
			await expect(noneChip).toHaveClass(/active/);
		} finally {
			for (const id of created) hardDeleteInvoice(id);
		}
	});

	test('the review panel keeps the row currency the queue above it renders', async ({ page }) => {
		// The last screen before a payment run is staged. The queue row renders
		// `item.currency`; the review table below dropped it and formatted the
		// same figure under the ORG default, so a EUR payable was reviewed — and
		// signed off — as `$100.00`.
		//
		// Asserting the SYMBOL is the point: every other assertion in this file
		// and in the payments suite matches digits, and `$100.00` vs `€100.00`
		// are identical to a digits-only check. Before the fix this fails on the
		// `€` expectation with a `$` on screen.
		const stamp = Date.now();
		const eurNumber = `E2E-FXREV-${stamp}-EUR`;
		const created: string[] = [];
		try {
			created.push(await createApprovedInvoice(page, eurNumber, 'EUR'));

			await page.goto('/payments');
			await page.locator('.tab', { hasText: 'Queue' }).click();

			const eurRow = page.locator('table tbody tr', { hasText: eurNumber });
			await loadMoreUntilRow(page, eurRow);
			await eurRow.locator('input[type="checkbox"]').check();

			// The queue row itself has always been right — this is the baseline
			// the review panel had drifted from.
			await expect(eurRow).toContainText('€100.00');

			await page.locator('.pay-bar').getByRole('button', { name: 'Review & Create Run' }).click();

			const reviewRow = page.locator('.review-table tbody tr', { hasText: eurNumber });
			await expect(reviewRow).toBeVisible();
			await expect(reviewRow).toContainText('€100.00');
			await expect(reviewRow).not.toContainText('$');
		} finally {
			for (const id of created) hardDeleteInvoice(id);
		}
	});

	test('a same-currency selection still totals exactly (no regression)', async ({ page }) => {
		// The single-currency path is the one the old `sumMoney` reduce got
		// right; grouping must not break it. Two $100 invoices = $200.00.
		const stamp = Date.now();
		const a = `E2E-FXSUM-${stamp}-A`;
		const b = `E2E-FXSUM-${stamp}-B`;
		const created: string[] = [];
		try {
			created.push(await createApprovedInvoice(page, a, 'USD'));
			created.push(await createApprovedInvoice(page, b, 'USD'));

			await page.goto('/payments');
			await page.locator('.tab', { hasText: 'Queue' }).click();

			const rowA = page.locator('table tbody tr', { hasText: a });
			const rowB = page.locator('table tbody tr', { hasText: b });
			await loadMoreUntilRow(page, rowA);
			await loadMoreUntilRow(page, rowB);
			await rowA.locator('input[type="checkbox"]').check();
			await rowB.locator('input[type="checkbox"]').check();

			const count = page.getByTestId('pay-bar-count');
			await expect(count).toContainText('2 selected');
			await expect(count).toContainText('$200.00');
			await expect(page.getByTestId('mixed-currency-warning')).toHaveCount(0);
		} finally {
			for (const id of created) hardDeleteInvoice(id);
		}
	});
});
