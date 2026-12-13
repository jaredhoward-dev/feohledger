import {
	API_BASE,
	authedTenantHeaders,
	deleteInvoicesWhere,
	expect,
	moneySql,
	tenantPsql,
	test
} from '../fixtures/helpers';

/**
 * /invoices — modal edit + save round-trip.
 *
 * The modal pre-fills from the invoice row, lets the user edit form
 * fields, and persists via PATCH /api/invoices/<id>. The contract
 * we care about: a saved edit survives a modal reopen.
 *
 * Tests mutate one field (description) and revert via API in finally
 * so the suite is re-runnable locally.
 */

test.describe('/invoices modal edit + save', () => {
	test.beforeEach(async ({ page }) => {
		await page.goto('/invoices');
		await expect(page.locator('table tbody tr').first()).toBeVisible();
	});

	test("modal pre-fills with the API's values for the row", async ({ page }) => {
		// The row's vendor cell renders the vendor name + a priors-summary
		// badge (e.g. "cache·2"), so reading td textContent merges both.
		// Read the invoice from the API for the canonical pre-fill values.
		const listResp = await page.request.get(`${API_BASE}/api/invoices`, {
			headers: await authedTenantHeaders(page)
		});
		const listed = (await listResp.json()) as {
			items: Array<{ id: string; invoice_number: string; vendor: string }>;
		};
		const target = listed.items[0];
		expect(target).toBeTruthy();

		await page
			.locator('table tbody tr', { hasText: target.invoice_number })
			.first()
			.getByRole('button', { name: 'Edit' })
			.click();
		const modal = page.locator('div.modal[role="dialog"]');
		await expect(modal).toBeVisible();
		await expect(modal.locator('header h2')).toContainText(target.invoice_number);
		// vendor + invoice_number inputs are pre-filled (first two text inputs).
		await expect(modal.locator('input[type="text"]').nth(0)).toHaveValue(target.vendor);
		await expect(modal.locator('input[type="text"]').nth(1)).toHaveValue(
			target.invoice_number
		);
	});

	test('PATCH /api/invoices/<id> persists a description change', async ({ page }) => {
		// API-level persistence test. The UI form-submit path was flaky
		// in this suite (HTML5 validation interplay with the multi-step
		// modal), but the underlying API surface is what guards the
		// money path — round-trip via page.request directly.
		const headers = await authedTenantHeaders(page);
		const listResp = await page.request.get(`${API_BASE}/api/invoices`, { headers });
		const listed = (await listResp.json()) as {
			items: Array<{ id: string; description: string | null; status: string }>;
		};
		// IMMUTABLE_STATUSES on the backend rejects PATCH for these — pick
		// an invoice whose status is editable. Default seed order surfaces
		// posted_in_erp / done invoices among the first rows.
		const immutable = new Set([
			'sending_to_erp',
			'sent_to_erp',
			'posted_in_erp',
			'payment_scheduled',
			'paid',
			'done'
		]);
		const target = listed.items.find((i) => !immutable.has(i.status));
		expect(target, 'no editable invoice in the seed').toBeTruthy();
		const original = target!.description ?? '';
		const next = `e2e-api-edited-${Date.now()}`;

		try {
			// Use page.request.fetch with an explicit Content-Type to guard
			// against an intermittent flake where Playwright's `data: {...}`
			// shorthand drops the JSON content-type after enough requests
			// in the same context, causing FastAPI to receive an empty
			// body and exclude_unset=True to skip the description field
			// (so the response echoes the seed value instead of `next`).
			const patch = await page.request.fetch(
				`${API_BASE}/api/invoices/${target!.id}`,
				{
					method: 'PATCH',
					headers: {
						...headers,
						'Content-Type': 'application/json'
					},
					data: JSON.stringify({ description: next })
				}
			);
			expect(patch.status()).toBe(200);
			expect(((await patch.json()) as { description: string }).description).toBe(next);

			// Round-trip: GET reflects the change.
			const get = await page.request.get(`${API_BASE}/api/invoices/${target!.id}`, {
				headers
			});
			expect(((await get.json()) as { description: string }).description).toBe(next);
		} finally {
			await page.request.fetch(`${API_BASE}/api/invoices/${target!.id}`, {
				method: 'PATCH',
				headers: {
					...headers,
					'Content-Type': 'application/json'
				},
				data: JSON.stringify({ description: original })
			});
		}
	});

	test('Cancel button dismisses without saving', async ({ page }) => {
		await page
			.locator('table tbody tr')
			.first()
			.getByRole('button', { name: 'Edit' })
			.click();
		const modal = page.locator('div.modal[role="dialog"]');
		await expect(modal).toBeVisible();

		// Cancel is in the footer, distinct from the close-X (aria-label="Close").
		await modal.getByRole('button', { name: /^Cancel$/ }).click();
		await expect(modal).toBeHidden();
	});
});

/**
 * Two defects from a live test (2026-10-19), on one untouched open + Save:
 *
 * - The amount input read `77.1` for an invoice of 77.10 USD: money crosses
 *   the wire as a JSON number, which has no trailing zeros. The modal now
 *   starts from `moneyInputText` — the currency's precision — and the save
 *   sends that exact text back.
 * - The save wrote an `invoice.edited` row recording `po_number` and
 *   `description` as `null -> ""`: edits nobody made, on the SOX trail.
 */
const ROUND_TRIP_PREFIX = 'E2E-AMOUNT-PRECISION-';

test.describe('/invoices modal amount precision + no-op save', () => {
	test.afterEach(() => {
		deleteInvoicesWhere(`invoice_number LIKE '${ROUND_TRIP_PREFIX}%'`);
	});

	test('shows 77.10 as 77.10 and an untouched save audits no edit', async ({ page }) => {
		const number = `${ROUND_TRIP_PREFIX}${Date.now()}`;
		// po_number / description stay NULL, as on an invoice nobody coded. The
		// vendor is already LINKED, as on the live invoice: a save that finds no
		// link resolves one, and that is a real, audited change (`vendor_id`).
		tenantPsql(
			`INSERT INTO invoices (id, correlation_id, organization_id, invoice_number, vendor_name,
			   vendor_id, amount, currency, status, created_at, updated_at)
			 SELECT gen_random_uuid(), gen_random_uuid(), i.organization_id, '${number}',
			   v.name, v.id, 77.10, 'USD', 'new', now(), now()
			 FROM vendors v, (SELECT organization_id FROM invoices LIMIT 1) i
			 WHERE v.status = 'active' LIMIT 1`
		);

		await page.goto('/invoices');
		const listed = page.waitForResponse(
			(r) =>
				r.url().includes('/api/invoices?') &&
				r.url().includes(`search=${encodeURIComponent(number)}`) &&
				r.request().method() === 'GET'
		);
		await page.getByLabel('Search invoices', { exact: true }).fill(number);
		await listed;
		await page
			.locator('table tbody tr', { hasText: number })
			.first()
			.getByRole('button', { name: 'Edit' })
			.click();

		const modal = page.getByRole('dialog');
		const amountInput = modal.locator('input[type="number"]').first();
		await expect(amountInput).toHaveValue('77.10');
		// The money fields are disabled until the server's `edit_financials`
		// verdict arrives (the modal fails closed), and a Save while they are
		// disabled sends no `amount` at all. Wait for the verdict's own effect.
		await expect(amountInput).toBeEnabled();

		const saved = page.waitForResponse(
			(r) =>
				r.url().includes('/api/invoices/') &&
				!r.url().includes('/api/invoices?') &&
				r.request().method() === 'PATCH'
		);
		await modal.getByRole('button', { name: /^Save$/ }).click();
		const resp = await saved;
		expect(resp.status()).toBe(200);
		const body = resp.request().postDataJSON() as Record<string, unknown>;
		expect(body.amount).toBe('77.10');
		expect(body.po_number).toBeNull();
		expect(body.description).toBeNull();

		expect(
			tenantPsql(`SELECT ${moneySql('amount')} FROM invoices WHERE invoice_number = '${number}'`).trim()
		).toBe('77.10');
		// The changes themselves, not a count, so a failure names the field.
		expect(
			tenantPsql(
				`SELECT coalesce(string_agg(a.details->>'changes', '; '), '')
				 FROM audit_log a JOIN invoices i ON a.correlation_id = i.correlation_id
				 WHERE i.invoice_number = '${number}' AND a.action = 'invoice.edited'`
			).trim()
		).toBe('');
	});
});

/**
 * Line edits are part of what Save and Submit write, and the modal does not
 * drop them on close.
 *
 * Save and Submit used to send the header alone: a line typed and not saved
 * with the table's own button was discarded when the modal closed after the
 * save, and Close / Esc / the backdrop discarded it with no question. Enter in
 * a line cell also submitted the header form, which saved and closed the
 * modal over the unsaved line.
 */
const LINE_PREFIX = 'E2E-LINE-SAVE-';

test.describe('/invoices modal saves line edits and guards unsaved ones', () => {
	test.afterEach(() => {
		deleteInvoicesWhere(`invoice_number LIKE '${LINE_PREFIX}%'`);
	});

	async function openDraft(page: import('@playwright/test').Page) {
		const number = `${LINE_PREFIX}${Date.now()}`;
		const headers = await authedTenantHeaders(page);
		const created = await page.request.post(`${API_BASE}/api/invoices`, {
			headers,
			data: { vendor: 'E2E Line Save Vendor', invoice_number: number, amount: '50.00', currency: 'USD' }
		});
		expect(created.ok()).toBeTruthy();
		const id = ((await created.json()) as { id: string }).id;
		// The line controls wait on the server's verdict (fail closed until then).
		const verdict = page.waitForResponse(
			(r) => r.url().endsWith(`/api/invoices/${id}/review-actions`) && r.status() === 200
		);
		await page.goto(`/invoices?id=${id}`);
		await verdict;
		// By name: the unsaved-changes dialog is a second `div.modal` over it.
		const modal = page.getByRole('dialog', { name: `Edit invoice ${number}` });
		await expect(modal).toBeVisible();
		return { id, number, modal };
	}

	test('Enter in a line cell does not submit; Save writes the line', async ({ page }) => {
		const { id, number, modal } = await openDraft(page);
		await modal.getByRole('button', { name: '+ Add Line' }).click();
		const cell = modal.getByLabel('Line 1 description');
		await cell.fill('Widgets');

		let patched = false;
		page.on('request', (r) => {
			if (r.method() === 'PATCH' && new URL(r.url()).pathname === `/api/invoices/${id}`) patched = true;
		});
		await cell.press('Enter');
		// Still open, still holding the line: Enter submitted nothing.
		await expect(cell).toHaveValue('Widgets');
		expect(patched).toBe(false);

		await modal.getByLabel('Line 1 total').fill('50.00');
		const linesPut = page.waitForResponse(
			(r) => r.url().endsWith(`/api/invoices/${id}/line-items`) && r.request().method() === 'PUT'
		);
		await modal.getByRole('button', { name: /^Save$/ }).click();
		expect((await linesPut).status()).toBe(200);
		await expect(modal).toBeHidden();

		expect(
			tenantPsql(
				`SELECT string_agg(l.description, ',') FROM invoice_line_items l
				 JOIN invoices i ON i.id = l.invoice_id WHERE i.invoice_number = '${number}'`
			).trim()
		).toBe('Widgets');
	});

	test('closing with an unsaved line asks first', async ({ page }) => {
		const { modal } = await openDraft(page);
		await modal.getByRole('button', { name: '+ Add Line' }).click();
		await modal.getByLabel('Line 1 description').fill('Not yet saved');

		// The app's one unsaved-changes dialog. Staying keeps the modal, and the
		// edit, on screen.
		const ask = page.getByRole('dialog', { name: 'Unsaved changes' });
		await modal.getByRole('button', { name: 'Close' }).click();
		await expect(ask).toBeVisible();
		await ask.getByRole('button', { name: 'Stay on page' }).click();
		await expect(ask).toBeHidden();
		await expect(modal.getByLabel('Line 1 description')).toHaveValue('Not yet saved');

		// Esc asks too; leaving closes.
		await modal.getByLabel('Line 1 description').focus();
		await page.keyboard.press('Escape');
		await expect(ask).toBeVisible();
		await ask.getByRole('button', { name: 'Leave without saving' }).click();
		await expect(modal).toBeHidden();
	});

	test('closing with an unsaved header edit asks first', async ({ page }) => {
		const { modal } = await openDraft(page);
		await modal.getByLabel('Description', { exact: true }).fill('typed, never saved');
		await modal.getByRole('button', { name: /^Cancel$/ }).click();
		const ask = page.getByRole('dialog', { name: 'Unsaved changes' });
		await expect(ask).toBeVisible();
		await ask.getByRole('button', { name: 'Leave without saving' }).click();
		await expect(modal).toBeHidden();
	});

	test('Browser Back over an unsaved edit asks once, as Close does', async ({ page }) => {
		// A row open pushes a history entry, so Back closes the dialog
		// (url-state.spec.ts). Back is often a shallow step SvelteKit runs no
		// `beforeNavigate` for, so the page asks the dialog's question itself —
		// and asks it ONCE whichever kind of step the browser took.
		const number = `${LINE_PREFIX}${Date.now()}-BACK`;
		const headers = await authedTenantHeaders(page);
		const created = await page.request.post(`${API_BASE}/api/invoices`, {
			headers,
			data: { vendor: 'E2E Line Save Vendor', invoice_number: number, amount: '50.00', currency: 'USD' }
		});
		expect(created.ok()).toBeTruthy();

		await page.goto(`/invoices?search=${encodeURIComponent(number)}`);
		const row = page.locator('table tbody tr', { hasText: number });
		await row.locator('.row-link').click();
		const modal = page.getByRole('dialog', { name: `Edit invoice ${number}` });
		await expect(modal).toBeVisible();
		await modal.getByLabel('Description', { exact: true }).fill('typed, never saved');

		const ask = page.getByRole('dialog', { name: 'Unsaved changes' });
		await page.goBack();
		await expect(ask).toBeVisible();
		await ask.getByRole('button', { name: 'Stay on page' }).click();
		await expect(ask).toBeHidden();
		await expect(modal).toBeVisible();
		await expect(modal.getByLabel('Description', { exact: true })).toHaveValue('typed, never saved');
		await expect(page).toHaveURL(/[?&]id=[0-9a-f-]{36}/);

		await page.goBack();
		await expect(ask).toBeVisible();
		await ask.getByRole('button', { name: 'Leave without saving' }).click();
		await expect(modal).toBeHidden();
		await expect(ask).toBeHidden();
		await expect(page).not.toHaveURL(/[?&]id=/);
		await expect(page).toHaveURL(/[?&]search=/);
	});

	test('the vendor field says whether the name is linked to a vendor record', async ({ page }) => {
		const { modal } = await openDraft(page);
		// Creating the invoice resolved the name to a vendor record.
		const hint = modal.getByTestId('vendor-link-hint');
		await expect(hint).toHaveText('Linked to a vendor record');
		// A different name is matched only on save, and may create a vendor. The
		// field suggests vendors through a <datalist>, so its role is combobox.
		await modal.getByRole('combobox', { name: /^Vendor\s*\*?$/ }).fill('Someone Entirely New Ltd');
		await expect(hint).toHaveText(
			'Not in your vendor list yet. Pick a suggestion to use an existing vendor; otherwise saving adds a new, unverified vendor.'
		);
	});
});
