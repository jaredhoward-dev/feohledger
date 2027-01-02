import type { Page } from '@playwright/test';

import { API_BASE, authedTenantHeaders, deleteInvoicesWhere, expect, tenantPsql, test } from '../fixtures/helpers';

/**
 * `/invoices` — closing the modal mid-extraction must stop the poll.
 *
 * Regression: `InvoiceModal.pollForCompletion` runs for minutes (the backoff in
 * `utils/extractionWatch.ts`) and nothing disables Close while it does, so the loop routinely outlived
 * its own component. When it did, it kept polling a modal nobody could see and
 * then called the store's UNFILTERED `invoiceStore.fetch()`. The host had
 * already re-applied its filters on close, so seconds later the list silently
 * widened to every status while the chips still claimed a filter — and the
 * store's `lastParams` reset, so the next Load-more paged a different set. The
 * approve path avoided this hazard explicitly (see the comment in
 * `handleApprove`); the extraction poll did not.
 *
 * The fix is an `$effect` teardown flipping `pollCancelled`, re-checked after
 * every `await` in the poll, plus routing the refresh through a host-supplied
 * `onrefresh` callback that carries the page's own filters.
 *
 * The extraction itself is stubbed (the POST is fulfilled, and the detail GET
 * always answers `pending`) so the poll is held open deterministically — the
 * test is about the poll's lifetime, not about extraction.
 *
 * On the negative assertion: proving something does NOT happen needs a bounded
 * window, and here the window is the thing being asserted, not a workaround —
 * without the fix the very next tick fires ~2 s after close, well inside it.
 */

const PDF = {
	name: 'poll-orphan.pdf',
	mimeType: 'application/pdf',
	buffer: Buffer.from('%PDF-1.4 e2e extraction poll orphan')
};

async function createInvoiceWithFile(page: Page, invoiceNumber: string): Promise<string> {
	const headers = await authedTenantHeaders(page);
	const created = await page.request.post(`${API_BASE}/api/invoices`, {
		headers,
		data: {
			vendor: 'E2E Poll Orphan Vendor',
			invoice_number: invoiceNumber,
			amount: '77.00',
			currency: 'USD'
		}
	});
	expect(created.ok()).toBeTruthy();
	const id = ((await created.json()) as { id: string }).id;

	// The Extract control only renders when the invoice has a source file.
	const attached = await page.request.post(`${API_BASE}/api/invoices/${id}/file`, {
		headers,
		multipart: { file: PDF }
	});
	expect(attached.ok()).toBeTruthy();
	return id;
}

test.describe('/invoices extraction poll does not outlive the modal', () => {
	let invoiceId: string | null = null;

	test.afterEach(() => {
		if (!invoiceId) return;
		tenantPsql(
			`DELETE FROM workflow_steps WHERE instance_id IN (SELECT id FROM workflow_instances WHERE invoice_id='${invoiceId}')`
		);
		tenantPsql(`DELETE FROM workflow_instances WHERE invoice_id='${invoiceId}'`);
		tenantPsql(`DELETE FROM exceptions WHERE invoice_id='${invoiceId}'`);
		deleteInvoicesWhere(`id='${invoiceId}'`);
		invoiceId = null;
	});

	test('closing mid-extraction stops the poll and leaves the list filtered', async ({ page }) => {
		const number = `E2E-POLLSTOP-${Date.now()}`;
		invoiceId = await createInvoiceWithFile(page, number);
		const detailPath = `/api/invoices/${invoiceId}`;

		// Hold the invoice at `pending` forever so the poll never completes on
		// its own — the modal must be what stops it.
		let pollCount = 0;
		await page.route(
			(url) => url.pathname === detailPath,
			async (route) => {
				if (route.request().method() !== 'GET') return route.continue();
				pollCount++;
				const upstream = await route.fetch();
				const body = (await upstream.json()) as Record<string, unknown>;
				await route.fulfill({
					status: 200,
					contentType: 'application/json',
					body: JSON.stringify({ ...body, status: 'pending' })
				});
			}
		);
		await page.route(
			(url) => url.pathname === `${detailPath}/extract`,
			(route) =>
				route.fulfill({
					status: 200,
					contentType: 'application/json',
					body: JSON.stringify({ id: invoiceId, status: 'pending' })
				})
		);

		await page.goto('/invoices');
		await expect(page.locator('table tbody tr').first()).toBeVisible();

		// Filter the list down to this one invoice. The filter is the thing the
		// orphaned refresh used to throw away.
		const filtered = page.waitForResponse(
			(r) =>
				r.url().includes('/api/invoices?') &&
				r.url().includes(`search=${encodeURIComponent(number)}`) &&
				r.request().method() === 'GET'
		);
		await page.getByLabel('Search invoices', { exact: true }).fill(number);
		await filtered;
		await expect(page.locator('table tbody tr')).toHaveCount(1);

		// Open it and start the extraction.
		await page.locator('table tbody tr', { hasText: number }).first().click();
		// Scoped to the modal: the list's "Extracting" quick chip also matches a
		// loose 'Extract' name.
		const extract = page.getByTestId('invoice-modal-actions').getByRole('button', { name: 'Extract', exact: true });
		await expect(extract).toBeVisible();
		await extract.click();

		// Positive signal that the poll loop is genuinely running before we close.
		await expect.poll(() => pollCount, { timeout: 15_000 }).toBeGreaterThan(0);

		// Arm the negative wait BEFORE closing so nothing is missed in between:
		// after teardown neither a further detail poll nor an unfiltered list
		// GET may happen. (The host's own close refetch carries `search=`, so it
		// doesn't match.)
		const strayRequest = page
			.waitForRequest(
				(r) => {
					if (r.method() !== 'GET') return false;
					const url = new URL(r.url());
					if (url.pathname === detailPath) return true;
					return url.pathname === '/api/invoices' && !url.searchParams.get('search');
				},
				{ timeout: 7_000 }
			)
			.then(() => true)
			.catch(() => false);

		await page.getByRole('button', { name: 'Close' }).click();

		expect(
			await strayRequest,
			'the extraction poll kept running (or refreshed the list unfiltered) after the modal closed'
		).toBe(false);

		// The user-visible consequence: the filter the chips/search still claim
		// is the filter the list is actually showing.
		await expect(page.locator('table tbody tr')).toHaveCount(1);
	});
});

/**
 * A finished extraction hands the modal the server's new version.
 *
 * The extraction rewrites the invoice (and so its `updated_at`) behind the
 * modal. `pollForCompletion` used to copy the extracted fields but keep the
 * version the modal opened with, so the reader's very next Save was refused as
 * "changed after you loaded it" for a change they had asked for themselves.
 * The extraction POST is stubbed and the server-side write is made by SQL, so
 * the poll's first tick reads a real, moved version.
 */
test.describe('/invoices extraction hands the modal the new version', () => {
	let invoiceId: string | null = null;

	test.afterEach(() => {
		if (!invoiceId) return;
		tenantPsql(
			`DELETE FROM workflow_steps WHERE instance_id IN (SELECT id FROM workflow_instances WHERE invoice_id='${invoiceId}')`
		);
		tenantPsql(`DELETE FROM workflow_instances WHERE invoice_id='${invoiceId}'`);
		tenantPsql(`DELETE FROM exceptions WHERE invoice_id='${invoiceId}'`);
		deleteInvoicesWhere(`id='${invoiceId}'`);
		invoiceId = null;
	});

	test('saving after an in-modal extraction is not refused as stale', async ({ page }) => {
		const number = `E2E-EXTRACT-VERSION-${Date.now()}`;
		invoiceId = await createInvoiceWithFile(page, number);
		const detailPath = `/api/invoices/${invoiceId}`;

		await page.route(
			(url) => url.pathname === `${detailPath}/extract`,
			(route) =>
				route.fulfill({
					status: 200,
					contentType: 'application/json',
					body: JSON.stringify({ id: invoiceId, status: 'pending' })
				})
		);

		await page.goto('/invoices');
		const filtered = page.waitForResponse(
			(r) =>
				r.url().includes('/api/invoices?') &&
				r.url().includes(`search=${encodeURIComponent(number)}`) &&
				r.request().method() === 'GET'
		);
		await page.getByLabel('Search invoices', { exact: true }).fill(number);
		await filtered;
		await page.locator('table tbody tr', { hasText: number }).first().click();

		const modal = page.getByRole('dialog');
		const extract = modal.getByRole('button', { name: 'Extract', exact: true });
		await expect(extract).toBeVisible();

		// The extraction's own write: it moves the version the modal opened with.
		tenantPsql(
			`UPDATE invoices SET description = 'extracted', updated_at = now() WHERE id = '${invoiceId}'`
		);
		const polled = page.waitForResponse(
			(r) => new URL(r.url()).pathname === detailPath && r.request().method() === 'GET'
		);
		await extract.click();
		await polled;

		const saved = page.waitForResponse(
			(r) => new URL(r.url()).pathname === detailPath && r.request().method() === 'PATCH'
		);
		await modal.getByRole('button', { name: 'Save', exact: true }).click();
		expect((await saved).status()).toBe(200);
		await expect(page.getByText('This invoice was changed after you loaded it.')).toHaveCount(0);
	});
});

/**
 * Opening an invoice that is still Extracting watches it.
 *
 * The modal used to open such a row as an editable form that never updated:
 * no banner, no poll, and every field open to typing the AI was about to
 * overwrite. Now it says the read is running, holds the fields disabled, and
 * refills them when the read lands. The read itself is made by SQL, so the
 * watch's next tick sees a real change.
 */
test.describe('/invoices opening a row mid-extraction', () => {
	let invoiceId: string | null = null;

	test.afterEach(() => {
		if (!invoiceId) return;
		tenantPsql(
			`DELETE FROM workflow_steps WHERE instance_id IN (SELECT id FROM workflow_instances WHERE invoice_id='${invoiceId}')`
		);
		tenantPsql(`DELETE FROM workflow_instances WHERE invoice_id='${invoiceId}'`);
		tenantPsql(`DELETE FROM exceptions WHERE invoice_id='${invoiceId}'`);
		deleteInvoicesWhere(`id='${invoiceId}'`);
		invoiceId = null;
	});

	test('shows a banner, disables the fields, and refills when the read lands', async ({ page }) => {
		const number = `E2E-OPEN-PENDING-${Date.now()}`;
		invoiceId = await createInvoiceWithFile(page, number);
		tenantPsql(`UPDATE invoices SET status = 'pending', updated_at = now() WHERE id = '${invoiceId}'`);

		await page.goto(`/invoices?id=${invoiceId}`);
		const modal = page.locator('div.modal[role="dialog"]');
		await expect(modal).toBeVisible();
		await expect(modal.getByTestId('extraction-banner')).toBeVisible();
		const description = modal.getByLabel('Description', { exact: true });
		await expect(description).toBeDisabled();

		// The extraction's own write: the read lands back in draft. The watch's
		// next tick (2 s, then 3 s, … — `utils/extractionWatch.ts`) picks it up.
		tenantPsql(
			`UPDATE invoices SET status = 'new', description = 'read by the AI', updated_at = now() WHERE id = '${invoiceId}'`
		);

		await expect(description).toHaveValue('read by the AI');
		await expect(description).toBeEnabled();
		await expect(modal.getByTestId('extraction-banner')).toHaveCount(0);

		// The refill is the server's copy, not an edit of the user's: closing
		// asks nothing (a dialog here would be auto-dismissed and keep it open).
		await modal.getByRole('button', { name: 'Close' }).click();
		await expect(modal).toBeHidden();
	});

	// Decisions §996: an edit saved during the read used to be accepted and
	// then replaced when the read landed.
	test('the server refuses an edit while a read is under way, and takes it after', async ({
		page
	}) => {
		invoiceId = await createInvoiceWithFile(page, `E2E-EDIT-READING-${Date.now()}`);
		// A worker's live claim, so nothing in the running stack picks the read up.
		tenantPsql(
			`UPDATE invoices SET status = 'pending', pending_since = now(), updated_at = now() WHERE id = '${invoiceId}'`
		);
		tenantPsql(
			`INSERT INTO extraction_jobs (invoice_id, organization_id, options, pending_since, attempts, claimed_at, lease_token, lease_expires_at)
			 SELECT id, organization_id, '{}'::jsonb, pending_since, 1, now(), gen_random_uuid(), now() + interval '10 minutes'
			 FROM invoices WHERE id = '${invoiceId}'`
		);
		const headers = await authedTenantHeaders(page);
		const edit = () =>
			page.request.patch(`${API_BASE}/api/invoices/${invoiceId}`, {
				headers,
				data: { description: 'typed by a person' }
			});

		const refused = await edit();
		expect(refused.status()).toBe(409);
		expect((await refused.json()).detail.code).toBe('invoice_still_extracting');

		tenantPsql(`DELETE FROM extraction_jobs WHERE invoice_id = '${invoiceId}'`);
		tenantPsql(`UPDATE invoices SET status = 'new', updated_at = now() WHERE id = '${invoiceId}'`);
		expect((await edit()).status()).toBe(200);
	});
});

/**
 * A failed extraction says why and takes the reader to it.
 *
 * The toast used to say only "Extraction failed — check the activity log", so
 * the reader had to hunt for the log (a section of the same modal) and was
 * never told the cause. Now it carries the failure row's reason, localized from
 * its `details.reason_code`, and a "Show" button that focuses that row in the
 * Activity list. The row shows the same reason, never the raw `details.error`,
 * which is provider text that can quote the document (decisions §358).
 *
 * The read itself is stubbed: the POST is fulfilled, the failure is written by
 * SQL (status) and the audit row is appended to the real audit-log response,
 * the shape `run_extraction` writes.
 */
test.describe('/invoices failed extraction toast', () => {
	let invoiceId: string | null = null;

	test.afterEach(() => {
		if (!invoiceId) return;
		tenantPsql(
			`DELETE FROM workflow_steps WHERE instance_id IN (SELECT id FROM workflow_instances WHERE invoice_id='${invoiceId}')`
		);
		tenantPsql(`DELETE FROM workflow_instances WHERE invoice_id='${invoiceId}'`);
		tenantPsql(`DELETE FROM exceptions WHERE invoice_id='${invoiceId}'`);
		deleteInvoicesWhere(`id='${invoiceId}'`);
		invoiceId = null;
	});

	test('says why, and Show focuses the failure in the Activity list', async ({ page }) => {
		const number = `E2E-EXTRACT-FAILED-${Date.now()}`;
		invoiceId = await createInvoiceWithFile(page, number);
		const detailPath = `/api/invoices/${invoiceId}`;
		// A failed invoice offers Re-extract: the reported scenario.
		tenantPsql(`UPDATE invoices SET status = 'failed', updated_at = now() WHERE id = '${invoiceId}'`);

		await page.route(
			(url) => url.pathname === `${detailPath}/extract`,
			(route) =>
				route.fulfill({
					status: 200,
					contentType: 'application/json',
					body: JSON.stringify({ id: invoiceId, status: 'pending' })
				})
		);
		// Once Re-extract is pressed, the audit log carries the new failure row.
		let failed = false;
		const rawError = 'Claude API error 529: overloaded_error IBAN DE89370400440532013000';
		await page.route(
			(url) => url.pathname === `${detailPath}/audit-log`,
			async (route) => {
				const upstream = await route.fetch();
				const rows = (await upstream.json()) as Record<string, unknown>[];
				if (failed) {
					rows.unshift({
						id: '00000000-0000-4000-8000-00000000fa11',
						actor_name: null,
						action: 'invoice.extraction_failed',
						details: { error: rawError, reason_code: 'timed_out' },
						created_at: new Date().toISOString()
					});
				}
				await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(rows) });
			}
		);

		await page.goto(`/invoices?id=${invoiceId}`);
		const modal = page.locator('div.modal[role="dialog"]');
		await expect(modal).toBeVisible();
		const reExtract = modal.getByRole('button', { name: 'Re-extract', exact: true });
		await expect(reExtract).toBeVisible();
		failed = true;
		await reExtract.click();

		const reason = 'Reading the file took too long and was stopped. Try again in a few minutes.';
		const toast = page.getByTestId('toast').filter({ hasText: 'Extraction failed.' });
		await expect(toast).toContainText(reason);
		const show = toast.getByRole('button', { name: 'Show', exact: true });
		await expect(show).toBeVisible();

		// Keyboard: the action is a real button, reachable and operable.
		await show.focus();
		await page.keyboard.press('Enter');

		const entry = modal.getByTestId('invoice-activity-extraction-failed');
		await expect(entry).toBeFocused();
		await expect(entry).toHaveAttribute('data-revealed', '');
		await expect(entry.getByTestId('invoice-activity-extraction-reason')).toHaveText(`— ${reason}`);
		await expect(modal.getByText(rawError)).toHaveCount(0);
		// Used, so gone — and focus stayed on the entry, not handed elsewhere.
		await expect(toast).toHaveCount(0);
		await expect(entry).toBeFocused();
	});
});
