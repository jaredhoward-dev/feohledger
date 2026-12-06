import { deleteInvoicesWhere, expect, tenantPsql, test } from '../fixtures/helpers';

/**
 * /invoices — bulk operations bar.
 *
 * Selecting any row reveals the bulk-bar with "X selected", a Clear
 * button, a Change Status dropdown, a Delete button, and an Export menu
 * (CSV/JSON/XML). System-managed statuses can't be selected (the row
 * checkbox is disabled), so this spec selects rows whose status is
 * known to be selectable (new / ready_for_review / approved / rejected).
 */

test.describe('/invoices bulk bar (acme admin)', () => {
	test.beforeEach(async ({ page }) => {
		await page.goto('/invoices');
		await expect(page.locator('table tbody tr').first()).toBeVisible();
	});

	test('bulk bar appears after selecting a row', async ({ page }) => {
		await expect(page.locator('.bulk-bar')).toHaveCount(0);
		// The bar's live region exists, empty, before the bar does: a region
		// inserted with its text is often not announced, so the first
		// selection would be silent (WCAG 4.1.3).
		const status = page.getByTestId('bulk-bar-status');
		await expect(status).toHaveAttribute('role', 'status');
		await expect(status).toHaveText('');
		// Pick the first row whose checkbox is enabled (i.e. not system-
		// managed). The seed always has at least one such row.
		const enabledCheckbox = page
			.locator('table tbody tr td.checkbox-col input[type="checkbox"]:not([disabled])')
			.first();
		await enabledCheckbox.check();

		await expect(page.locator('.bulk-bar')).toBeVisible();
		await expect(page.locator('.bulk-count')).toContainText('1 selected');
		await expect(status).toHaveText('1 selected');
	});

	test('Clear deselects everything and hides the bar', async ({ page }) => {
		const enabledCheckbox = page
			.locator('table tbody tr td.checkbox-col input[type="checkbox"]:not([disabled])')
			.first();
		await enabledCheckbox.check();
		await expect(page.locator('.bulk-bar')).toBeVisible();

		await page.locator('.bulk-bar button.bulk-clear').click();
		await expect(page.locator('.bulk-bar')).toHaveCount(0);
	});

	test('selecting two rows shows "2 selected"', async ({ page }) => {
		const enabled = page.locator(
			'table tbody tr td.checkbox-col input[type="checkbox"]:not([disabled])'
		);
		await enabled.nth(0).check();
		await enabled.nth(1).check();
		await expect(page.locator('.bulk-count')).toContainText('2 selected');
	});

	test('Change Status, Delete, and an Export menu of CSV/JSON/XML are present', async ({
		page
	}) => {
		await page
			.locator('table tbody tr td.checkbox-col input[type="checkbox"]:not([disabled])')
			.first()
			.check();

		const bar = page.locator('.bulk-bar');
		await expect(bar.getByRole('button', { name: 'Change Status' })).toBeVisible();
		await expect(bar.getByRole('button', { name: 'Delete' })).toBeVisible();
		// The three formats sit behind one Export menu button (ui/MenuButton).
		await bar.getByRole('button', { name: 'Export' }).click();
		const menu = bar.getByRole('menu', { name: 'Export' });
		await expect(menu.getByRole('menuitem')).toHaveText(['CSV', 'JSON', 'XML']);
	});

	test('Change Status dropdown opens with the valid transitions', async ({ page }) => {
		await page
			.locator('table tbody tr td.checkbox-col input[type="checkbox"]:not([disabled])')
			.first()
			.check();
		await page.getByRole('button', { name: 'Change Status' }).click();

		const dropdown = page.locator('.bulk-status-dropdown select');
		await expect(dropdown).toBeVisible();
		// The select has at least one option (whichever state the
		// selected row's status can transition to per VALID_TRANSITIONS).
		const optionCount = await dropdown.locator('option').count();
		expect(optionCount).toBeGreaterThan(0);
	});

	test('Change Status popover takes focus and closes on Escape, back to its trigger', async ({
		page
	}) => {
		await page
			.locator('table tbody tr td.checkbox-col input[type="checkbox"]:not([disabled])')
			.first()
			.check();
		const trigger = page.getByRole('button', { name: 'Change Status' });
		await expect(trigger).toHaveAttribute('aria-expanded', 'false');
		await trigger.click();

		// Opening moves focus into the popover, onto its picker.
		const select = page.locator('.bulk-status-dropdown select');
		await expect(select).toBeFocused();
		await expect(trigger).toHaveAttribute('aria-expanded', 'true');

		// Escape dismisses it — before, only an outside click did — and focus
		// returns to the trigger rather than dropping to the page.
		await page.keyboard.press('Escape');
		await expect(page.locator('.bulk-status-dropdown')).toHaveCount(0);
		await expect(trigger).toBeFocused();
		await expect(trigger).toHaveAttribute('aria-expanded', 'false');
	});
});

/**
 * Bulk "Rejected" must collect the reason the endpoint requires.
 *
 * `POST /api/invoices/bulk/status` answers 422 for a `rejected` target with no
 * `reason` (rejections route through `review.reject_invoice`, which records it
 * on the audit row and the `review_rejected` exception). The picker offered
 * Rejected for a `ready_for_review` selection and posted `{ids, status}` only,
 * so every bulk reject was a guaranteed error toast and no row ever moved.
 */
test.describe('/invoices bulk reject', () => {
	const MARKER = `E2E-BULKREJ-${Date.now()}`;

	test.beforeEach(() => {
		tenantPsql(
			`INSERT INTO invoices (id, correlation_id, organization_id, invoice_number, vendor_name, amount, currency, status, created_at, updated_at)
			 VALUES (gen_random_uuid(), gen_random_uuid(), (SELECT organization_id FROM invoices LIMIT 1),
			         '${MARKER}', 'E2E Bulk Reject Vendor', 42.00, 'USD', 'ready_for_review', now(), now())`
		);
	});

	// The reject raises a `review_rejected` exception; `deleteInvoicesWhere`
	// owns that child along with the rest of the graph.
	test.afterEach(() => deleteInvoicesWhere(`invoice_number = '${MARKER}'`));

	test('asks for a reason, sends it, and the invoice is rejected', async ({ page }) => {
		await page.goto('/invoices');
		await expect(page.locator('table tbody tr').first()).toBeVisible();
		const searched = page.waitForResponse(
			(r) => r.url().includes('/api/invoices?') && r.url().includes(`search=${MARKER}`)
		);
		await page.getByLabel('Search invoices', { exact: true }).fill(MARKER);
		await searched;
		const row = page.locator('table tbody tr', { hasText: MARKER });
		await expect(row).toHaveCount(1);

		await row.locator('td.checkbox-col input[type="checkbox"]').check();
		await page.getByRole('button', { name: 'Change Status' }).click();
		await page.locator('.bulk-status-dropdown select').selectOption('rejected');

		const reason = page.getByRole('textbox', { name: 'Reason for rejecting the selected invoices' });
		const apply = page.locator('.bulk-status-dropdown').getByRole('button', { name: 'Apply' });
		await expect(reason).toBeVisible();
		// Nothing to send yet — the server would refuse it.
		await expect(apply).toBeDisabled();

		await reason.fill('Duplicate of an invoice already paid');
		await expect(apply).toBeEnabled();
		const posted = page.waitForResponse(
			(r) => r.url().includes('/api/invoices/bulk/status') && r.request().method() === 'POST'
		);
		await apply.click();
		const res = await posted;
		expect(res.status()).toBe(200);
		expect(res.request().postDataJSON()).toMatchObject({
			status: 'rejected',
			reason: 'Duplicate of an invoice already paid'
		});
		expect(((await res.json()) as { updated: number }).updated).toBe(1);

		const status = tenantPsql(`SELECT status FROM invoices WHERE invoice_number = '${MARKER}'`);
		expect(status.trim()).toBe('rejected');
	});

	test('a non-reject target shows no reason field', async ({ page }) => {
		await page.goto('/invoices');
		await expect(page.locator('table tbody tr').first()).toBeVisible();
		const searched = page.waitForResponse(
			(r) => r.url().includes('/api/invoices?') && r.url().includes(`search=${MARKER}`)
		);
		await page.getByLabel('Search invoices', { exact: true }).fill(MARKER);
		await searched;
		const row = page.locator('table tbody tr', { hasText: MARKER });
		await row.locator('td.checkbox-col input[type="checkbox"]').check();
		await page.getByRole('button', { name: 'Change Status' }).click();
		await page.locator('.bulk-status-dropdown select').selectOption('approved');
		await expect(page.locator('.bulk-status-dropdown input')).toHaveCount(0);
		await expect(
			page.locator('.bulk-status-dropdown').getByRole('button', { name: 'Apply' })
		).toBeEnabled();
	});
});

/**
 * Bulk approve states each row's outcome, and never calls a row a multi-level
 * chain still holds "approved". `BulkStatusResponse.partially_approved` lists
 * those rows (signed, not approved), and every skip carries its coded reason,
 * stated in the reader's language in the results list above the table.
 *
 * The POST is stubbed so the three outcomes land together deterministically;
 * the rows and their list are real.
 */
test.describe('/invoices bulk approve outcomes', () => {
	const MARKER = `E2E-BULKOUT-${Date.now()}`;
	const numbers = [`${MARKER}-A`, `${MARKER}-B`, `${MARKER}-C`];

	test.beforeEach(() => {
		for (const number of numbers) {
			tenantPsql(
				`INSERT INTO invoices (id, correlation_id, organization_id, invoice_number, vendor_name, amount, currency, status, created_at, updated_at)
				 VALUES (gen_random_uuid(), gen_random_uuid(), (SELECT organization_id FROM invoices LIMIT 1),
				         '${number}', 'E2E Bulk Outcome Vendor', 42.00, 'USD', 'ready_for_review', now(), now())`
			);
		}
	});

	test.afterEach(() => deleteInvoicesWhere(`invoice_number LIKE '${MARKER}%'`));

	test('lists approved, partially approved and skipped rows, with the reason', async ({ page }) => {
		const ids = Object.fromEntries(
			numbers.map((n) => [n, tenantPsql(`SELECT id FROM invoices WHERE invoice_number = '${n}'`).trim()])
		);
		await page.route('**/api/invoices/bulk/status', (route) =>
			route.fulfill({
				status: 200,
				contentType: 'application/json',
				body: JSON.stringify({
					updated: 2,
					skipped: [
						{
							id: ids[numbers[2]],
							invoice_number: numbers[2],
							reason: 'Segregation of duties',
							code: 'approval_segregation',
							params: { named_others: 1 }
						}
					],
					partially_approved: [
						{ id: ids[numbers[1]], invoice_number: numbers[1], next_level: 2, levels: 3 }
					]
				})
			})
		);
		await page.goto('/invoices');
		await expect(page.locator('table tbody tr').first()).toBeVisible();
		const searched = page.waitForResponse(
			(r) => r.url().includes('/api/invoices?') && r.url().includes(`search=${MARKER}`)
		);
		await page.getByLabel('Search invoices', { exact: true }).fill(MARKER);
		await searched;
		const rows = page.locator('table tbody tr', { hasText: MARKER });
		await expect(rows).toHaveCount(3);
		for (let i = 0; i < 3; i++) await rows.nth(i).locator('td.checkbox-col input[type="checkbox"]').check();

		await page.getByRole('button', { name: 'Change Status' }).click();
		await page.locator('.bulk-status-dropdown select').selectOption('approved');
		await page.locator('.bulk-status-dropdown').getByRole('button', { name: 'Apply' }).click();

		await expect(
			page.locator('.toast-text', { hasText: '1 approved · 1 awaiting more sign-offs · 1 skipped' })
		).toBeVisible();
		const outcome = page.getByTestId('bulk-outcome');
		await expect(outcome).toBeVisible();
		await expect(outcome.locator('[data-outcome="skipped"]')).toContainText(numbers[2]);
		await expect(outcome.locator('[data-outcome="skipped"]')).toContainText(
			'Skipped: You created or changed this invoice, so someone else must approve it. 1 other named approver can approve it.'
		);
		await expect(outcome.locator('[data-outcome="partial"]')).toContainText(
			`${numbers[1]}`
		);
		await expect(outcome.locator('[data-outcome="partial"]')).toContainText(
			'Your sign-off is recorded; awaiting approval level 2 of 3'
		);
		await expect(outcome.locator('[data-outcome="done"]')).toContainText(numbers[0]);
		await expect(outcome.locator('[data-outcome="done"]')).toContainText('Approved');

		await outcome.getByRole('button', { name: 'Dismiss' }).click();
		await expect(outcome).toHaveCount(0);
	});
});

test.describe('/invoices bulk bar at phone width (375px)', () => {
	test.use({ viewport: { width: 375, height: 740 } });

	test('the bar is the shared toolbar, fits the screen, and never covers the pagination', async ({
		page
	}) => {
		await page.goto('/invoices');
		await expect(page.locator('table tbody tr').first()).toBeVisible();
		await page
			.locator('table tbody tr td.checkbox-col input[type="checkbox"]:not([disabled])')
			.first()
			.check();

		// The shared <BulkBar>: a named toolbar, one button size throughout.
		const bar = page.getByRole('toolbar', { name: 'Bulk actions' });
		await expect(bar).toBeVisible();
		await expect(bar.locator('button.bulk-clear')).toHaveClass(/\bbtn-cancel\b/);
		await expect(bar.locator('button.bulk-delete-btn')).toHaveClass(/\bbtn-danger\b/);

		// No horizontal overflow: neither the page nor the wrapped bar.
		const widths = await page.evaluate(() => {
			const box = document.querySelector('.bulk-bar')!.getBoundingClientRect();
			return {
				scroll: document.documentElement.scrollWidth,
				viewport: window.innerWidth,
				left: box.left,
				right: box.right
			};
		});
		expect(widths.scroll).toBeLessThanOrEqual(widths.viewport);
		expect(widths.left).toBeGreaterThanOrEqual(0);
		expect(widths.right).toBeLessThanOrEqual(widths.viewport);

		// The page reserves the bar's height under the list, so the pagination
		// row scrolls clear of the fixed bar and still takes the click.
		const pagination = page.locator('.load-more-row').first();
		await pagination.scrollIntoViewIfNeeded();
		await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
		const [rowBox, barBox] = await Promise.all([pagination.boundingBox(), bar.boundingBox()]);
		expect(rowBox, 'the pagination row renders').not.toBeNull();
		expect(barBox).not.toBeNull();
		expect(rowBox!.y + rowBox!.height).toBeLessThanOrEqual(barBox!.y);
		const loadMore = pagination.locator('button.btn-load-more');
		if ((await loadMore.count()) > 0) {
			// `trial` runs every actionability check, the hit test included,
			// without loading the next page.
			await loadMore.click({ trial: true });
		}
	});
});

test.describe('/invoices advanced-filter button', () => {
	test('says how many advanced filters are set, to a screen reader too', async ({ page }) => {
		await page.goto('/invoices');
		await expect(page.locator('table tbody tr').first()).toBeVisible();
		const toggle = page.getByRole('button', { name: 'Advanced search', exact: true });
		await expect(toggle).not.toHaveAttribute('aria-describedby');

		await toggle.click();
		const dialog = page.locator('div.modal[role="dialog"][aria-label="Advanced search"]');
		await expect(dialog).toBeVisible();
		await dialog.getByLabel('Vendor', { exact: true }).fill('Acme');
		await dialog.locator('button.btn-apply').click();
		await expect(dialog).toHaveCount(0);

		await expect(toggle).toHaveAttribute('aria-describedby', 'advanced-filters-set');
		await expect(toggle).toHaveAccessibleDescription('1 filter set');
	});
});
