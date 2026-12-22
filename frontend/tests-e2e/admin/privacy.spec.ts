import type { Page } from '@playwright/test';

import {
	API_BASE,
	currentTenantSlug,
	deleteVendorsWhere,
	expect,
	signInAndWait,
	TENANT_ROOT_URL,
	test
} from '../fixtures/helpers';
import { expectNoA11yViolations } from '../a11y/axe-helper';

/**
 * /admin/privacy — GDPR/CCPA DSAR export + right-to-erasure (admin only).
 *
 * Surfaces the existing backend endpoints (`backend/app/api/privacy.py`):
 *  - POST /api/privacy/dsar     → portable PII bundle for a subject
 *  - POST /api/privacy/erasure  → irreversible PII redaction (confirm: true required)
 *  - GET  /api/privacy/requests → PII-free request history
 *
 * Exercises a `vendor_contact` subject (a Vendor row) end to end: DSAR export
 * shows the bundle, then erasure redacts it — asserting both the UI's
 * confirm-then-act gate (checkbox required, armed two-click) and the real
 * effect on the vendor row via a follow-up API read.
 */

interface VendorSummary {
	id: string;
	name: string;
	email: string | null;
}

async function apiHeaders(page: import('@playwright/test').Page) {
	const token = await page.evaluate(() => localStorage.getItem('auth_token'));
	return {
		Authorization: `Bearer ${token}`,
		'X-Tenant-Slug': currentTenantSlug(),
		'Content-Type': 'application/json'
	};
}

/** Create a throwaway vendor via the API so erasure has something disposable
 *  to act on — this spec must not touch seeded demo data other tests rely on. */
async function createVendor(page: import('@playwright/test').Page, name: string): Promise<string> {
	const headers = await apiHeaders(page);
	const resp = await page.request.post(`${API_BASE}/api/vendors`, {
		headers,
		data: {
			name,
			email: `${name.toLowerCase().replace(/\s+/g, '.')}@example.test`,
			tax_id: `99-${Date.now()}`
		}
	});
	expect(resp.ok()).toBe(true);
	const vendor = (await resp.json()) as VendorSummary;
	createdVendorIds.push(vendor.id);
	return vendor.id;
}

/** Every vendor this file created, by id: erasure redacts the name, so a
 *  name-based sweep would miss exactly the rows the erasure tests touch. */
const createdVendorIds: string[] = [];

test.afterEach(() => {
	if (createdVendorIds.length === 0) return;
	deleteVendorsWhere(`id IN (${createdVendorIds.map((id) => `'${id}'`).join(', ')})`);
	createdVendorIds.length = 0;
});

test.describe('/admin/privacy (admin)', () => {
	test.use({ storageState: { cookies: [], origins: [] } });

	test.beforeEach(async ({ page }) => {
		await signInAndWait(page);
	});

	test('exports a DSAR bundle for a vendor contact', async ({ page }) => {
		const name = `E2E Privacy Vendor ${Date.now()}`;
		const vendorId = await createVendor(page, name);

		await page.goto('/admin/privacy');
		await expect(page.getByRole('heading', { name: 'Privacy & DSAR' })).toBeVisible();

		await page.getByLabel('Subject type').selectOption('vendor_contact');
		await page.getByLabel('Identifier').fill(vendorId);
		await page.getByRole('button', { name: 'Export data (DSAR)' }).click();

		const dsarModal = page.getByRole('dialog', { name: 'Data export' });
		await expect(dsarModal).toBeVisible({ timeout: 10_000 });
		const bundle = dsarModal.getByTestId('dsar-bundle');
		await expect(bundle).toBeVisible();
		await expect(bundle).toContainText(name);
		// The summary is built from the response's typed record_counts, not
		// server prose (decisions §360): a fresh vendor has no invoices yet.
		const summary = dsarModal.getByTestId('dsar-summary');
		await expect(summary.locator('[data-section="related_invoices"]')).toHaveText('0 invoices');
		// Nothing was cut, so there is no truncation notice (decisions §369).
		await expect(dsarModal.getByTestId('dsar-truncated-notice')).toHaveCount(0);
		await dsarModal.getByRole('button', { name: 'Close' }).click();
		await expect(dsarModal).toBeHidden();

		// The request lands in the history table.
		await expect(page.getByText('DSAR export').first()).toBeVisible();
	});

	test('offers the complete bundle as a download, and says when the view was cut', async ({
		page
	}) => {
		const name = `E2E Bundle Vendor ${Date.now()}`;
		const vendorId = await createVendor(page, name);

		// A vendor past the 1000-row cap is too heavy to seed per run, so the
		// cut is simulated on the REAL response (only the two flags change);
		// the download itself is the real, uncapped route. The cap and the
		// bundle's completeness are pinned server-side in
		// backend/tests/test_privacy_full_bundle.py.
		await page.route('**/api/privacy/dsar', async (route) => {
			const response = await route.fetch();
			const json = await response.json();
			await route.fulfill({
				response,
				json: { ...json, complete: false, truncated_sections: ['related_invoices'] }
			});
		});

		await page.goto('/admin/privacy');
		await page.getByLabel('Subject type').selectOption('vendor_contact');
		await page.getByLabel('Identifier').fill(vendorId);
		await page.getByRole('button', { name: 'Export data (DSAR)' }).click();

		const dsarModal = page.getByRole('dialog', { name: 'Data export' });
		await expect(dsarModal).toBeVisible({ timeout: 10_000 });
		await expect(dsarModal.getByTestId('dsar-truncated-notice')).toContainText(
			'1 section holds more records'
		);
		// A masked export's download IS everything held, so no masking caveat.
		await expect(dsarModal.getByTestId('dsar-truncated-notice')).toContainText(
			'to give the subject everything held'
		);
		await expect(dsarModal.getByTestId('dsar-bundle-masked')).toHaveCount(0);

		const [download] = await Promise.all([
			page.waitForEvent('download'),
			dsarModal.getByRole('button', { name: 'Download complete bundle' }).click()
		]);
		expect(download.suggestedFilename()).toMatch(/^dsar-[0-9a-f-]+\.json$/);
		const path = await download.path();
		const { readFile } = await import('node:fs/promises');
		const bundle = JSON.parse(await readFile(path, 'utf-8'));
		expect(bundle.complete).toBe(true);
		expect(bundle.data.vendor.name).toBe(name);
		expect(bundle.data.related_invoices.truncated).toBe(false);
	});

	test('after an unmasked disclosure, says the download masks banking and the view does not', async ({
		page
	}) => {
		const name = `E2E Unmasked Bundle Vendor ${Date.now()}`;
		const vendorId = await createVendor(page, name);

		// The unmask itself needs a step-up and is exercised end to end in
		// privacy-unmasked-step-up.spec.ts. Here only its flag (plus a cut, so the
		// truncation notice renders) is set on the REAL response: what is under
		// test is the copy. `GET /dsar/{id}/bundle` is always masked (decisions
		// §369), so "download for everything held" would be untrue here.
		await page.route('**/api/privacy/dsar', async (route) => {
			const response = await route.fetch();
			const json = await response.json();
			await route.fulfill({
				response,
				json: {
					...json,
					banking_disclosure: 'unmasked',
					complete: false,
					truncated_sections: ['related_invoices']
				}
			});
		});

		await page.goto('/admin/privacy');
		await page.getByLabel('Subject type').selectOption('vendor_contact');
		await page.getByLabel('Identifier').fill(vendorId);
		await page.getByRole('button', { name: 'Export data (DSAR)' }).click();

		const dsarModal = page.getByRole('dialog', { name: 'Data export' });
		await expect(dsarModal).toBeVisible({ timeout: 10_000 });

		const notice = dsarModal.getByTestId('dsar-truncated-notice');
		await expect(notice).toContainText('1 section holds more records');
		await expect(notice).toContainText(
			'it masks bank details, so the unmasked bank details are only in this view'
		);
		await expect(notice).not.toContainText('to give the subject everything held');

		// Beside the button, and tied to it, so the caveat is read with it.
		const note = dsarModal.getByTestId('dsar-bundle-masked');
		await expect(note).toHaveText(
			'The downloaded file masks bank details. The unmasked copy is the one shown here.'
		);
		const download = dsarModal.getByRole('button', { name: 'Download complete bundle' });
		await expect(download).toHaveAccessibleDescription(
			'The downloaded file masks bank details. The unmasked copy is the one shown here.'
		);
	});

	test('erasure requires the acknowledgement checkbox and is a real, irreversible redaction', async ({
		page
	}) => {
		const name = `E2E Erase Vendor ${Date.now()}`;
		const vendorId = await createVendor(page, name);

		await page.goto('/admin/privacy');
		await page.getByLabel('Subject type').selectOption('vendor_contact');
		await page.getByLabel('Identifier').fill(vendorId);
		await page.getByRole('button', { name: 'Erase data…' }).click();

		const eraseModal = page.getByRole('dialog', { name: 'Erase subject data' });
		await expect(eraseModal).toBeVisible();
		await expect(eraseModal.getByText(name)).toHaveCount(0); // identifier shown is the UUID, not the name
		await expect(eraseModal.locator('.mono')).toHaveText(vendorId);
		// Approvals wait on members only.
		await expect(eraseModal.getByTestId('erase-handover')).toHaveCount(0);

		const confirmBtn = eraseModal.getByRole('button', { name: 'Erase permanently' });
		// Gated: unchecked acknowledgement disables the destructive control.
		await expect(confirmBtn).toBeDisabled();

		await eraseModal.getByLabel(/I understand this action is permanent/).check();
		await expect(confirmBtn).toBeEnabled();

		// First click arms (two-step confirm), doesn't erase yet.
		await confirmBtn.click();
		await expect(eraseModal.getByRole('button', { name: 'Click again to confirm' })).toBeVisible();

		// Second click actually erases.
		await eraseModal.getByRole('button', { name: 'Click again to confirm' }).click();
		await expect(eraseModal).toBeHidden({ timeout: 10_000 });
		await expect(page.getByText(/^Erased: \d+ fields? redacted, \d+ documents? deleted\.$/)).toBeVisible({
			timeout: 10_000
		});

		// Verify the real effect server-side. `vendor.name` is DELIBERATELY
		// preserved by erasure (it's denormalised onto every Invoice's
		// `vendor_name` money field — see backend/docs/privacy.md § What is
		// redacted vs. preserved) — only contact PII (email/phone/address/
		// tax_id/bank_details) is redacted. Asserting the name changed would
		// be asserting behavior the backend explicitly does not have.
		const headers = await apiHeaders(page);
		const vendorResp = await page.request.get(`${API_BASE}/api/vendors/${vendorId}`, { headers });
		expect(vendorResp.ok()).toBe(true);
		const vendor = (await vendorResp.json()) as VendorSummary;
		expect(vendor.name).toBe(name);
		expect(vendor.email).toBeNull();

		// Re-running erasure on the same subject is a safe no-op, surfaced in
		// the history as "Already erased" rather than a second real redaction.
		await page.reload();
		await page.getByLabel('Subject type').selectOption('vendor_contact');
		await page.getByLabel('Identifier').fill(vendorId);
		await page.getByRole('button', { name: 'Erase data…' }).click();
		await page.getByLabel(/I understand this action is permanent/).check();
		const confirmBtn2 = page.getByRole('button', { name: 'Erase permanently' });
		await confirmBtn2.click();
		await page.getByRole('button', { name: 'Click again to confirm' }).click();
		await expect(page.getByText('This subject was already erased')).toBeVisible({
			timeout: 10_000
		});
	});

	test('lists past requests', async ({ page }) => {
		await page.goto('/admin/privacy');
		await expect(page.getByRole('heading', { name: 'Request history', level: 2 })).toBeVisible();
		// Loading resolves either to rows or the explicit empty state — never stuck.
		await expect(page.getByTestId('privacy-loading')).toHaveCount(0, { timeout: 10_000 });
	});
});

/**
 * An erasure waiting on open records (decisions §754). The history row says
 * what holds it, with counts from the stored record, how each kind is
 * cleared, and offers to ask again; a deferral the erasure was later carried
 * out for no longer reads as waiting. The list is mocked: what the server
 * stores is pinned in `backend/tests/test_erasure_open_records.py`.
 */
test.describe('/admin/privacy (a deferred erasure)', () => {
	const SUBJECT = '0b9f7c1e-5a52-4c8e-9f0a-3d1c2b4a5e6f';
	const OTHER = '7e1d2c3b-4a59-4f6e-8d7c-9b0a1f2e3d4c';
	const THIRD = '3c2b1a09-8f7e-4d6c-a5b4-c3d2e1f0a9b8';
	const row = (over: Record<string, unknown>) => ({
		request_type: 'erasure',
		subject_type: 'user',
		subject_id: SUBJECT,
		requested_by: null,
		fields_redacted: 0,
		record_counts: null,
		note: null,
		created_at: '2026-12-01T10:00:00Z',
		completed_at: null,
		...over
	});

	test.beforeEach(async ({ page }) => {
		await page.route('**/api/privacy/requests', async (route) => {
			await route.fulfill({
				json: {
					total: 4,
					requests: [
						row({
							id: 'r3',
							status: 'deferred',
							record_counts: {
								held_by: {
									open_invoices: 2,
									open_receiving: 1,
									open_quality_inspections: 2,
									open_approvals: 1,
									open_approval_steps: 1,
									workflow_approver: 1,
									open_payment_runs: 1,
									open_expenses: 1,
									open_expense_preapprovals: 2,
									open_requisitions: 1,
									open_vendor_changes: 1,
									open_vendor_reviews: 1,
									open_portal_logins: 1,
									open_intake_requests: 1
								}
							}
						}),
						row({ id: 'r4', status: 'deferred', subject_id: THIRD, record_counts: null }),
						row({
							id: 'r2',
							status: 'completed',
							subject_id: OTHER,
							fields_redacted: 4,
							completed_at: '2026-11-20T10:00:00Z'
						}),
						row({
							id: 'r1',
							status: 'superseded',
							subject_id: OTHER,
							record_counts: { held_by: { open_invoices: 1 } },
							completed_at: '2026-11-20T10:00:00Z'
						})
					]
				}
			});
		});
		await page.goto('/admin/privacy');
	});

	test('says what it waits on, how each is cleared, and which hold has no way out', async ({
		page
	}) => {
		const notes = page.getByTestId('erasure-deferred');
		await expect(notes).toHaveCount(2);
		// A waiting row with no counts on record promises no list: the retry alone.
		const bare = page.locator('tbody tr', { hasText: THIRD }).getByTestId('erasure-deferred');
		await expect(bare.getByRole('button', { name: `Try again for ${THIRD}` })).toBeVisible();
		await expect(bare).not.toContainText('Nothing has been erased.');
		const note = page.locator('tbody tr', { hasText: SUBJECT }).getByTestId('erasure-deferred');
		await expect(note).toContainText('Nothing has been erased.');
		await expect(note).toContainText('2 unpaid invoices they entered, changed or approved.');
		await expect(note).toContainText('Pay or close them');
		await expect(note).toContainText('1 unfinished payment run they created.');
		await expect(note).toContainText('or you override this erasure');
		// The deferral the erasure was later carried out for is closed.
		const closed = page.locator('tbody tr', { hasText: 'Carried out later' });
		await expect(closed).toHaveCount(1);
		await expect(closed.getByTestId('erasure-deferred')).toHaveCount(0);
		await expect(page.getByText('Waiting on open records')).toHaveCount(2);
	});

	test('a member who was deleted: says it is still to be erased, with the retry alone (decisions §876)', async ({
		page
	}) => {
		await page.route('**/api/privacy/requests', (route) =>
			route.fulfill({
				json: {
					total: 1,
					requests: [
						row({
							id: 'r9',
							status: 'deferred',
							subject_removed: true,
							record_counts: { held_by: { open_invoices: 2 } }
						})
					]
				}
			})
		);
		await page.goto('/admin/privacy');
		const line = page.locator('tbody tr', { hasText: SUBJECT });
		await expect(line).toContainText('Still to be erased');
		await expect(line).not.toContainText('Waiting on open records');
		await expect(line.getByTestId('erasure-subject-removed')).toContainText(
			'Removing someone does not erase what the workspace keeps about them'
		);
		await expect(line).not.toContainText('2 unpaid invoices');
		await expect(line.getByRole('button', { name: `Override for ${SUBJECT}` })).toHaveCount(0);
		await line.getByRole('button', { name: `Try again for ${SUBJECT}` }).click();
		await expect(page.getByRole('dialog')).toBeVisible();
	});

	/** A waiting request that can be extended, as the history lists it. */
	const waiting = (over: Record<string, unknown> = {}) =>
		row({
			id: 'x1',
			status: 'deferred',
			requested_by: SUBJECT,
			record_counts: { held_by: { open_invoices: 1 } },
			created_at: '2026-12-12T12:00:00Z',
			answer_due: '2027-01-12',
			answer_overdue: false,
			extension_tell_by: '2027-01-12',
			extension_refusal: null,
			extendable_until: '2027-03-12',
			...over
		});
	const OWN = `${SUBJECT} (asked for by the person, received Dec 12, 2026)`;
	const REASON = 'The carrier disputes this invoice.';
	const refusal = (code: string, params: Record<string, unknown> = {}) => ({
		code,
		message: 'server English',
		params
	});
	const AT_LIMIT = refusal('erasure_extension_at_limit', { latest: '2027-03-12' });
	const TOO_LATE = refusal('erasure_extension_too_late', { tell_by: '2027-01-12' });

	/** Serve `rows()` as the history, read on every load. */
	async function history(page: Page, rows: () => unknown[]) {
		await page.route('**/api/privacy/requests', (route) => {
			const requests = rows();
			return route.fulfill({ json: { total: requests.length, requests } });
		});
		await page.reload();
	}

	/** Open the only Extend dialog and fill it in. */
	async function fillExtension(page: Page) {
		await page
			.getByTestId('erasure-answer')
			.getByRole('button', { name: `Extend for ${OWN}`, exact: true })
			.click();
		const dialog = page.getByRole('dialog', { name: 'Extend the time to answer' });
		await dialog.getByLabel('New date for the answer').fill('2027-02-01');
		await dialog.getByTestId('erasure-extension-reason').fill(REASON);
		return dialog;
	}

	test('extends the time to answer, and says the person was emailed (decisions §867, §874)', async ({
		page
	}) => {
		// The server's rules are pytest's (`test_erasure_extension.py`); this pins
		// what the page offers, sends and shows. One waiting request, stateful.
		let saved: Record<string, unknown> = {};
		const posted: unknown[] = [];
		await page.route('**/api/privacy/requests/x1/extension', (route) => {
			const body = route.request().postDataJSON() as { reason: string; due: string };
			posted.push(body);
			saved = {
				answer_due: body.due,
				extended_due: body.due,
				extended_at: '2026-12-20T12:00:00Z',
				extension_reason: body.reason,
				extension_emailed_at: '2026-12-20T12:00:01Z',
				extension_refusal: AT_LIMIT,
				extendable_until: null
			};
			return route.fulfill({ json: waiting(saved) });
		});
		await history(page, () => [waiting(saved)]);

		const answer = page.getByTestId('erasure-answer');
		await expect(answer).toContainText('The person asked for this themselves.');
		await expect(answer).toContainText('due by Jan 12, 2027, one month after it was received');
		await expect(answer.getByTestId('erasure-told')).toHaveCount(0);
		await answer.getByRole('button', { name: `Extend for ${OWN}`, exact: true }).click();
		const dialog = page.getByRole('dialog', { name: 'Extend the time to answer' });
		await expect(dialog).toContainText('must be told of the extension, and why, by Jan 12, 2027');
		await expect(dialog).toContainText('Extending emails them the new date and your reason');
		const due = dialog.getByLabel('New date for the answer');
		await expect(due).toHaveAttribute('min', '2027-01-13');
		await expect(due).toHaveAttribute('max', '2027-03-12');
		await expect(due).toHaveAccessibleDescription(
			'From Jan 13, 2027 to Mar 12, 2027. The extension can be recorded until the end of Jan 12, 2027, UTC time.'
		);
		const reason = dialog.getByLabel('Reason (emailed to the person; name no one)');
		await expect(reason).toHaveAccessibleDescription('At least 10 characters.');
		const confirm = dialog.getByRole('button', { name: `Extend for ${OWN}`, exact: true });
		await expect(confirm).toBeDisabled();
		await due.fill('2027-03-12');
		await expect(confirm).toBeDisabled();
		await reason.fill(REASON);
		await confirm.click();

		await expect(dialog).toHaveCount(0);
		expect(posted).toEqual([{ reason: REASON, due: '2027-03-12' }]);
		await expect(answer).toContainText('due by Mar 12, 2027');
		await expect(answer).toContainText(`Reason given: “${REASON}”`);
		await expect(answer.getByTestId('erasure-told')).toHaveText(
			'Emailed to the person, with the reason, on Dec 20, 2026.'
		);
		await expect(
			page.getByText('Extended to Mar 12, 2027. The person was emailed the new date and your reason.')
		).toBeVisible();
		// At the limit: refused, and why.
		const extend = answer.getByRole('button', { name: `Extend for ${OWN}`, exact: true });
		await expect(extend).toBeDisabled();
		await expect(extend).toHaveAccessibleDescription(
			/already extended to the latest date allowed, Mar 12, 2027/
		);
	});

	test('an extension whose email was not sent says so, and to tell the person (decisions §874)', async ({
		page
	}) => {
		let saved: Record<string, unknown> = {};
		await page.route('**/api/privacy/requests/x1/extension', (route) => {
			saved = {
				answer_due: '2027-02-01',
				extended_due: '2027-02-01',
				extended_at: '2026-12-20T12:00:00Z',
				extension_reason: REASON,
				extension_emailed_at: null
			};
			return route.fulfill({ json: waiting(saved) });
		});
		await history(page, () => [waiting(saved)]);
		const dialog = await fillExtension(page);
		await dialog.getByRole('button', { name: `Extend for ${OWN}`, exact: true }).click();

		await expect(dialog).toHaveCount(0);
		await expect(
			page.getByText('Extended to Feb 1, 2027, but the email to the person is not confirmed as sent.')
		).toBeVisible();
		// On the row, not only in the toast: it is still to be done.
		const told = page.getByTestId('erasure-answer').getByTestId('erasure-told');
		const TELL =
			'The email to the person is not confirmed as sent. Tell them yourself, with the reason, by Jan 12, 2027.';
		await expect(told).toHaveText(TELL);
		await page.reload();
		await expect(told).toHaveText(TELL);
	});

	test('tells two waiting requests for one person apart, and extends the one chosen', async ({
		page
	}) => {
		const posted: string[] = [];
		const theirs = waiting({ id: 'x2', requested_by: OTHER, created_at: '2026-12-14T12:00:00Z' });
		const extended = {
			answer_due: '2027-02-01',
			extended_at: '2026-12-20T12:00:00Z',
			extension_reason: REASON
		};
		await page.route('**/api/privacy/requests/*/extension', (route) => {
			posted.push(new URL(route.request().url()).pathname);
			return route.fulfill({ json: { ...theirs, ...extended } });
		});
		await history(page, () => [posted.length ? { ...theirs, ...extended } : theirs, waiting()]);

		const answers = page.getByTestId('erasure-answer');
		await expect(answers).toHaveCount(2);
		await expect(answers.nth(0)).toContainText('This workspace asked for this.');
		await expect(answers.nth(1)).toContainText('The person asked for this themselves.');
		const workspaceName = `Extend for ${SUBJECT} (asked for by this workspace, received Dec 14, 2026)`;
		await expect(page.getByRole('button', { name: `Extend for ${OWN}`, exact: true })).toHaveCount(1);
		await page.getByRole('button', { name: workspaceName, exact: true }).click();

		// The workspace's own request is not shown to the person, and says so.
		const dialog = page.getByRole('dialog', { name: 'Extend the time to answer' });
		await expect(dialog).toContainText('shown neither the new date nor your reason');
		await expect(dialog).not.toContainText('Their profile');
		await dialog.getByLabel('New date for the answer').fill('2027-02-01');
		await dialog.getByLabel('Reason (kept with this request; name no one)').fill(REASON);
		await dialog.getByRole('button', { name: workspaceName, exact: true }).click();

		await expect(dialog).toHaveCount(0);
		expect(posted).toEqual(['/api/privacy/requests/x2/extension']);
		await expect(answers.nth(0)).toContainText('due by Feb 1, 2027');
		await expect(answers.nth(0).getByTestId('erasure-told')).toHaveCount(0);
		await expect(answers.nth(1)).toContainText('due by Jan 12, 2027');
	});

	test('says an answer is overdue, and why it can no longer be extended', async ({ page }) => {
		await history(page, () => [
			waiting({ answer_overdue: true, extension_refusal: TOO_LATE, extendable_until: null })
		]);
		const answer = page.getByTestId('erasure-answer');
		await expect(answer.getByTestId('erasure-deferred-due')).toHaveText(
			'The answer to this request is overdue. It was due by Jan 12, 2027, one month after the request was received.'
		);
		const extend = answer.getByRole('button', { name: `Extend for ${OWN}`, exact: true });
		await expect(extend).toBeDisabled();
		await expect(extend).toHaveAccessibleDescription(/can no longer be extended.*Jan 12, 2027/);
	});

	for (const { name, status, detail, after, says } of [
		{
			name: 'no longer waiting',
			status: 409,
			detail: refusal('erasure_extension_not_deferred'),
			after: { status: 'superseded', answer_due: null, extendable_until: null },
			says: 'Only an erasure that is waiting on open records can have its answer date extended'
		},
		{
			name: 'too late',
			status: 409,
			detail: TOO_LATE,
			after: { extension_refusal: TOO_LATE, extendable_until: null },
			says: 'The time to answer this request can no longer be extended.'
		},
		{
			name: 'already at the limit',
			status: 409,
			detail: AT_LIMIT,
			after: { answer_due: '2027-03-12', extension_refusal: AT_LIMIT, extendable_until: null },
			says: 'The time to answer this request is already extended to the latest date allowed'
		}
	]) {
		test(`an extension refused as ${name} closes the dialog and shows the request as it is`, async ({
			page
		}) => {
			let refused = false;
			await page.route('**/api/privacy/requests/x1/extension', (route) => {
				refused = true;
				return route.fulfill({ status, json: { detail } });
			});
			await history(page, () => [waiting(refused ? after : {})]);
			const dialog = await fillExtension(page);
			await dialog.getByRole('button', { name: `Extend for ${OWN}`, exact: true }).click();
			await expect(dialog).toHaveCount(0);
			await expect(page.getByText(says).first()).toBeVisible();
			await expect(page.getByText('server English')).toHaveCount(0);
			await expect(
				page.getByRole('button', { name: `Extend for ${OWN}`, exact: true, disabled: false })
			).toHaveCount(0);
		});
	}

	test('a date another extension overtook keeps the dialog and the reason, with the new dates', async ({
		page
	}) => {
		let refused = false;
		await page.route('**/api/privacy/requests/x1/extension', (route) => {
			refused = true;
			return route.fulfill({
				status: 422,
				json: {
					detail: refusal('erasure_extension_date_out_of_range', {
						after: '2027-02-10',
						latest: '2027-03-12'
					})
				}
			});
		});
		await history(page, () => [
			waiting(refused ? { answer_due: '2027-02-10', extended_at: '2026-12-20T12:00:00Z' } : {})
		]);
		const dialog = await fillExtension(page);
		const confirm = dialog.getByRole('button', { name: `Extend for ${OWN}`, exact: true });
		await confirm.click();

		const due = dialog.getByLabel('New date for the answer');
		await expect(due).toHaveAttribute('min', '2027-02-11');
		await expect(dialog.getByTestId('erasure-extension-reason')).toHaveValue(REASON);
		await expect(page.getByText('Choose a date after Feb 10, 2027')).toBeVisible();
		await expect(confirm).toBeDisabled();
		await due.fill('2027-02-11');
		await expect(confirm).toBeEnabled();
	});

	test('a network failure keeps the extension dialog open with what was typed', async ({ page }) => {
		await page.route('**/api/privacy/requests/x1/extension', (route) => route.abort());
		await history(page, () => [waiting()]);
		const dialog = await fillExtension(page);
		const confirm = dialog.getByRole('button', { name: `Extend for ${OWN}`, exact: true });
		const failed = page.waitForEvent('requestfailed', (r) => r.url().endsWith('/x1/extension'));
		await confirm.click();
		await failed;
		await expect(confirm).toBeEnabled();
		await expect(dialog.getByLabel('New date for the answer')).toHaveValue('2027-02-01');
		await expect(dialog.getByTestId('erasure-extension-reason')).toHaveValue(REASON);
	});

	for (const { name, width, height } of [
		{ name: 'desktop', width: 1280, height: 800 },
		{ name: 'phone (390px)', width: 390, height: 844 }
	]) {
		test(`the waiting rows and the extension dialog have no axe violations at ${name}`, async ({
			page
		}) => {
			await page.setViewportSize({ width, height });
			await history(page, () => [
				waiting({ id: 'x2', requested_by: OTHER, answer_overdue: true, extension_refusal: TOO_LATE }),
				waiting()
			]);
			await expect(page.getByTestId('erasure-answer')).toHaveCount(2);
			await expectNoA11yViolations(page);
			const dialog = await fillExtension(page);
			await expect(dialog).toBeVisible();
			await expectNoA11yViolations(page);
		});
	}

	test('erasing a member says who takes over the approvals waiting on them (decisions §868)', async ({
		page
	}) => {
		await page.getByRole('button', { name: `Try again for ${SUBJECT}` }).click();
		const dialog = page.getByRole('dialog', { name: 'Erase subject data' });
		await expect(dialog.getByTestId('erase-handover')).toContainText("go to this workspace's owner");
	});

	test('links each listable hold to its list, filtered to the person (decisions §819)', async ({
		page
	}) => {
		const note = page.locator('tbody tr', { hasText: SUBJECT }).getByTestId('erasure-deferred');
		const invoices = note.getByTestId('erasure-deferred-show-open_invoices');
		const runs = note.getByTestId('erasure-deferred-show-open_payment_runs');
		await expect(invoices).toHaveText('Show these invoices');
		await expect(invoices).toHaveAttribute('href', `/invoices?held_by=${SUBJECT}`);
		await expect(runs).toHaveText('Show these payment runs');
		await expect(runs).toHaveAttribute('href', `/payments?tab=runs&held_by=${SUBJECT}`);
		// A deferral with no counts on record links nowhere.
		const bare = page.locator('tbody tr', { hasText: THIRD }).getByTestId('erasure-deferred');
		await expect(bare.locator('a[href*="held_by="]')).toHaveCount(0);

		// Followed, the runs list asks the server for that person's runs and says
		// so with its chip. The subject is not a person in this workspace, so the
		// real server answers an empty list rather than every run.
		const listed = page.waitForResponse(
			(r) =>
				new URL(r.url()).pathname === '/api/payments/runs/' &&
				new URL(r.url()).searchParams.get('held_by') === SUBJECT
		);
		await runs.click();
		await expect(page).toHaveURL(new RegExp(`/payments\\?(.*&)?held_by=${SUBJECT}`));
		const resp = await listed;
		expect(resp.status()).toBe(200);
		expect(((await resp.json()) as { items: unknown[] }).items).toEqual([]);
		const chip = page.getByTestId('held-by-filter');
		await expect(chip).toHaveText(/Holding a person's removal/);

		// The chip clears the filter: the next read and the URL drop it.
		const unfiltered = page.waitForResponse(
			(r) =>
				new URL(r.url()).pathname === '/api/payments/runs/' &&
				!new URL(r.url()).searchParams.has('held_by')
		);
		await chip.click();
		expect((await unfiltered).status()).toBe(200);
		await expect(page.getByTestId('held-by-filter')).toHaveCount(0);
		await expect(page).not.toHaveURL(/held_by=/);
		await expect(page).toHaveURL(/tab=runs/);
	});

	test('links requisitions, intake requests, workflows and vendor changes the same way (decisions §820, §827)', async ({
		page
	}) => {
		const note = page.locator('tbody tr', { hasText: SUBJECT }).getByTestId('erasure-deferred');
		const links = [
			['open_requisitions', 'Show these requisitions', `/requisitions?held_by=${SUBJECT}`],
			['open_intake_requests', 'Show these intake requests', `/intake?held_by=${SUBJECT}`],
			['workflow_approver', 'Show these workflows', `/workflows?held_by=${SUBJECT}`],
			[
				'open_vendor_changes',
				'Show these vendor changes',
				`/vendors/change-requests?held_by=${SUBJECT}`
			]
		] as const;
		for (const [kind, text, href] of links) {
			const link = note.getByTestId(`erasure-deferred-show-${kind}`);
			await expect(link).toHaveText(text);
			await expect(link).toHaveAttribute('href', href);
		}

		// Followed, each list asks the server for that person's records (none:
		// the subject is not a person in this workspace) and shows the chip;
		// the chip clears the filter from the next read and the URL.
		const routes = [
			['open_requisitions', '/api/requisitions', /\/requisitions/],
			['open_intake_requests', '/api/intake', /\/intake/],
			['workflow_approver', '/api/workflows', /\/workflows/],
			['open_vendor_changes', '/api/vendors/change-requests', /\/vendors\/change-requests/]
		] as const;
		for (const [kind, api, path] of routes) {
			await page.goto('/admin/privacy');
			const link = page
				.locator('tbody tr', { hasText: SUBJECT })
				.getByTestId(`erasure-deferred-show-${kind}`);
			const listed = page.waitForResponse(
				(r) =>
					new URL(r.url()).pathname === api &&
					new URL(r.url()).searchParams.get('held_by') === SUBJECT
			);
			await link.click();
			await expect(page).toHaveURL(path);
			await expect(page).toHaveURL(new RegExp(`held_by=${SUBJECT}`));
			const resp = await listed;
			expect(resp.status(), kind).toBe(200);
			expect(((await resp.json()) as { items: unknown[] }).items, kind).toEqual([]);
			const chip = page.getByTestId('held-by-filter');
			await expect(chip).toHaveText(/Holding a person's removal/);

			const unfiltered = page.waitForResponse(
				(r) =>
					new URL(r.url()).pathname === api && !new URL(r.url()).searchParams.has('held_by')
			);
			await expect(chip).not.toHaveAttribute('aria-pressed');
			await chip.click();
			expect((await unfiltered).status(), kind).toBe(200);
			await expect(page.getByTestId('held-by-filter')).toHaveCount(0);
			// The chip unmounted; focus went to the page heading, not <body>.
			await expect(page.locator('main h1, h1').first(), kind).toBeFocused();
			await expect(page).not.toHaveURL(/held_by=/);
		}
	});

	test('links expense reports and pre-approval requests to a tab each of /expenses (decisions §835)', async ({
		page
	}) => {
		const cases = [
			[
				'open_expenses',
				'Show these expense reports',
				'reports',
				'/api/expense-reports',
				'No submitted expense report rests on this person.'
			],
			[
				'open_expense_preapprovals',
				'Show these pre-approval requests',
				'preapprovals',
				'/api/expense-preapprovals',
				'No pending pre-approval request rests on this person.'
			]
		] as const;
		for (const [kind, text, tab, api, empty] of cases) {
			await page.goto('/admin/privacy');
			const link = page
				.locator('tbody tr', { hasText: SUBJECT })
				.getByTestId(`erasure-deferred-show-${kind}`);
			await expect(link).toHaveText(text);
			await expect(link).toHaveAttribute('href', `/expenses?tab=${tab}&held_by=${SUBJECT}`);

			// Followed, the tab asks the server for that person's records (none:
			// the subject is not a person in this workspace), says so, and shows
			// the chip; the chip clears the filter from the next read and the URL
			// and leaves the tab where it was.
			const listed = page.waitForResponse(
				(r) =>
					new URL(r.url()).pathname === api &&
					new URL(r.url()).searchParams.get('held_by') === SUBJECT
			);
			await link.click();
			await expect(page).toHaveURL(new RegExp(`tab=${tab}`));
			await expect(page).toHaveURL(new RegExp(`held_by=${SUBJECT}`));
			const resp = await listed;
			expect(resp.status(), kind).toBe(200);
			expect(((await resp.json()) as { items: unknown[] }).items, kind).toEqual([]);
			await expect(page.getByText(empty)).toBeVisible();
			const chip = page.getByTestId('held-by-filter');
			await expect(chip).toHaveText(/Holding a person's removal/);

			const unfiltered = page.waitForResponse(
				(r) =>
					new URL(r.url()).pathname === api && !new URL(r.url()).searchParams.has('held_by')
			);
			await chip.click();
			expect((await unfiltered).status(), kind).toBe(200);
			await expect(page.getByTestId('held-by-filter')).toHaveCount(0);
			await expect(page).not.toHaveURL(/held_by=/);
			await expect(page).toHaveURL(new RegExp(`tab=${tab}`));
		}
	});

	test('links the invoices waiting on the person under waiting_on (decisions §835)', async ({
		page
	}) => {
		const note = page.locator('tbody tr', { hasText: SUBJECT }).getByTestId('erasure-deferred');
		const link = note.getByTestId('erasure-deferred-show-open_approvals');
		await expect(link).toHaveText('Show the invoices waiting on them');
		// `/invoices?held_by=` is the open_invoices set; this kind has its own.
		await expect(link).toHaveAttribute('href', `/invoices?waiting_on=${SUBJECT}`);

		const listed = page.waitForResponse(
			(r) =>
				new URL(r.url()).pathname === '/api/invoices' &&
				new URL(r.url()).searchParams.get('waiting_on') === SUBJECT &&
				!new URL(r.url()).searchParams.has('held_by')
		);
		await link.click();
		await expect(page).toHaveURL(/\/invoices/);
		await expect(page).toHaveURL(new RegExp(`waiting_on=${SUBJECT}`));
		const resp = await listed;
		expect(resp.status()).toBe(200);
		expect(((await resp.json()) as { items: unknown[] }).items).toEqual([]);
		const chip = page.getByTestId('waiting-on-filter');
		await expect(chip).toHaveText(/Waiting on a person being removed/);
		await expect(page.getByTestId('held-by-filter')).toHaveCount(0);

		const unfiltered = page.waitForResponse(
			(r) =>
				new URL(r.url()).pathname === '/api/invoices' &&
				!new URL(r.url()).searchParams.has('waiting_on')
		);
		await chip.click();
		expect((await unfiltered).status()).toBe(200);
		await expect(page.getByTestId('waiting-on-filter')).toHaveCount(0);
		await expect(page).not.toHaveURL(/waiting_on=/);
	});

	test('links the invoices an approval step of the person sits on under steps_on (decisions §852)', async ({
		page
	}) => {
		const note = page.locator('tbody tr', { hasText: SUBJECT }).getByTestId('erasure-deferred');
		// Counted one per invoice the steps sit on, and listed like every kind.
		await expect(note).toContainText('1 invoice with an approval step of theirs');
		const link = note.getByTestId('erasure-deferred-show-open_approval_steps');
		await expect(link).toHaveText('Show the invoices with their approval steps');
		// `held_by` and `waiting_on` name other sets; this kind has its own.
		await expect(link).toHaveAttribute('href', `/invoices?steps_on=${SUBJECT}`);

		const listed = page.waitForResponse(
			(r) =>
				new URL(r.url()).pathname === '/api/invoices' &&
				new URL(r.url()).searchParams.get('steps_on') === SUBJECT &&
				!new URL(r.url()).searchParams.has('held_by') &&
				!new URL(r.url()).searchParams.has('waiting_on')
		);
		await link.click();
		await expect(page).toHaveURL(/\/invoices/);
		await expect(page).toHaveURL(new RegExp(`steps_on=${SUBJECT}`));
		const resp = await listed;
		expect(resp.status()).toBe(200);
		expect(((await resp.json()) as { items: unknown[] }).items).toEqual([]);
		const chip = page.getByTestId('steps-on-filter');
		await expect(chip).toHaveText(/Approval step of a person being removed/);

		const unfiltered = page.waitForResponse(
			(r) =>
				new URL(r.url()).pathname === '/api/invoices' &&
				!new URL(r.url()).searchParams.has('steps_on')
		);
		await chip.click();
		expect((await unfiltered).status()).toBe(200);
		await expect(page.getByTestId('steps-on-filter')).toHaveCount(0);
		await expect(page).not.toHaveURL(/steps_on=/);
	});

	test('links sanctions reviews to the screening queue (decisions §835)', async ({ page }) => {
		const note = page.locator('tbody tr', { hasText: SUBJECT }).getByTestId('erasure-deferred');
		const link = note.getByTestId('erasure-deferred-show-open_vendor_reviews');
		await expect(link).toHaveText('Show these sanctions reviews');
		await expect(link).toHaveAttribute('href', `/vendors/screening?held_by=${SUBJECT}`);

		// Followed, the queue AND the cards above it ask for that person's
		// vendors (none: the subject is not a person in this workspace); the
		// chip clears the filter from both and from the URL.
		const narrowed = (path: string) =>
			page.waitForResponse(
				(r) =>
					new URL(r.url()).pathname === path &&
					new URL(r.url()).searchParams.get('held_by') === SUBJECT
			);
		const queue = narrowed('/api/vendors/screening/review-queue');
		const counts = narrowed('/api/vendors/counts');
		await link.click();
		await expect(page).toHaveURL(/\/vendors\/screening/);
		await expect(page).toHaveURL(new RegExp(`held_by=${SUBJECT}`));
		const listed = await queue;
		expect(listed.status()).toBe(200);
		expect(((await listed.json()) as { items: unknown[] }).items).toEqual([]);
		const tallied = await counts;
		expect(tallied.status()).toBe(200);
		expect(((await tallied.json()) as { total: number }).total).toBe(0);
		await expect(page.getByText('No sanctions review rests on this person.')).toBeVisible();
		const chip = page.getByTestId('held-by-filter');
		await expect(chip).toHaveText(/Holding a person's removal/);

		const unfiltered = (path: string) =>
			page.waitForResponse(
				(r) => new URL(r.url()).pathname === path && !new URL(r.url()).searchParams.has('held_by')
			);
		const queueAgain = unfiltered('/api/vendors/screening/review-queue');
		const countsAgain = unfiltered('/api/vendors/counts');
		await chip.click();
		expect((await queueAgain).status()).toBe(200);
		expect((await countsAgain).status()).toBe(200);
		await expect(page.getByTestId('held-by-filter')).toHaveCount(0);
		await expect(page).not.toHaveURL(/held_by=/);
	});

	test('links goods receipts and quality inspections to a tab each of /goods-receipts (decisions §843)', async ({
		page
	}) => {
		const cases = [
			[
				'open_receiving',
				'Show these goods receipts',
				'/goods-receipts?',
				'/api/goods-receipts',
				'No open goods receipt rests on this person.'
			],
			[
				'open_quality_inspections',
				'Show these inspections',
				'/goods-receipts?tab=inspections&',
				'/api/inspections',
				'No open quality inspection rests on this person.'
			]
		] as const;
		for (const [kind, text, prefix, api, empty] of cases) {
			await page.goto('/admin/privacy');
			const link = page
				.locator('tbody tr', { hasText: SUBJECT })
				.getByTestId(`erasure-deferred-show-${kind}`);
			await expect(link).toHaveText(text);
			await expect(link).toHaveAttribute('href', `${prefix}held_by=${SUBJECT}`);

			// Followed, the tab asks the server for that person's records (none:
			// the subject is not a person in this workspace), says so, and shows
			// the chip; the chip clears the filter from the next read and the URL
			// and leaves the tab where it was.
			const listed = page.waitForResponse(
				(r) =>
					new URL(r.url()).pathname === api &&
					new URL(r.url()).searchParams.get('held_by') === SUBJECT
			);
			await link.click();
			await expect(page).toHaveURL(new RegExp(`held_by=${SUBJECT}`));
			const resp = await listed;
			expect(resp.status(), kind).toBe(200);
			expect(((await resp.json()) as { items: unknown[] }).items, kind).toEqual([]);
			await expect(page.getByText(empty)).toBeVisible();
			const chip = page.getByTestId('held-by-filter');
			await expect(chip).toHaveText(/Holding a person's removal/);

			const unfiltered = page.waitForResponse(
				(r) =>
					new URL(r.url()).pathname === api && !new URL(r.url()).searchParams.has('held_by')
			);
			await chip.click();
			expect((await unfiltered).status(), kind).toBe(200);
			await expect(page.getByTestId('held-by-filter')).toHaveCount(0);
			await expect(page).not.toHaveURL(/held_by=/);
			if (kind === 'open_quality_inspections') await expect(page).toHaveURL(/tab=inspections/);
		}
	});

	test('links portal logins to the workspace-wide login list (decisions §847)', async ({ page }) => {
		const note = page.locator('tbody tr', { hasText: SUBJECT }).getByTestId('erasure-deferred');
		await expect(note).toContainText('1 working supplier-portal login they set up');
		const link = note.getByTestId('erasure-deferred-show-open_portal_logins');
		await expect(link).toHaveText('Show these portal logins');
		await expect(link).toHaveAttribute('href', `/vendors/portal-logins?held_by=${SUBJECT}`);

		// Followed, the list asks the server for that person's logins (none: the
		// subject is not a person in this workspace), says so, and shows the
		// chip; the chip clears the filter from the next read and the URL.
		const api = '/api/vendors/portal-users';
		const listed = page.waitForResponse(
			(r) =>
				new URL(r.url()).pathname === api &&
				new URL(r.url()).searchParams.get('held_by') === SUBJECT
		);
		await link.click();
		await expect(page).toHaveURL(/\/vendors\/portal-logins/);
		await expect(page).toHaveURL(new RegExp(`held_by=${SUBJECT}`));
		const resp = await listed;
		expect(resp.status()).toBe(200);
		expect(((await resp.json()) as { items: unknown[] }).items).toEqual([]);
		await expect(page.getByText('No working portal login rests on this person.')).toBeVisible();
		const chip = page.getByTestId('held-by-filter');
		await expect(chip).toHaveText(/Holding a person's removal/);

		const unfiltered = page.waitForResponse(
			(r) => new URL(r.url()).pathname === api && !new URL(r.url()).searchParams.has('held_by')
		);
		await chip.click();
		expect((await unfiltered).status()).toBe(200);
		await expect(page.getByTestId('held-by-filter')).toHaveCount(0);
		await expect(page).not.toHaveURL(/held_by=/);
	});

	test('Try again opens the erasure for that account id; the id can be copied', async ({
		page,
		context
	}) => {
		await context.grantPermissions(['clipboard-read', 'clipboard-write']);
		const waiting = page.locator('tbody tr', { hasText: SUBJECT });
		await expect(waiting.getByTestId('privacy-subject-id')).toHaveText(SUBJECT);
		await waiting.getByRole('button', { name: `Copy id for ${SUBJECT}` }).click();
		await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe(SUBJECT);

		await waiting.getByRole('button', { name: `Try again for ${SUBJECT}` }).click();
		const dialog = page.getByRole('dialog', { name: 'Erase subject data' });
		await expect(dialog).toBeVisible();
		await expect(dialog.getByText(SUBJECT)).toBeVisible();
		await expect(dialog.getByText('AP-team user')).toBeVisible();
		// Cancelled, the form is as it was before the retry borrowed it.
		await dialog.getByRole('button', { name: 'Cancel' }).click();
		await expect(page.locator('#privacy-identifier')).toHaveValue('');
	});

	test('Override asks for a reason, then for a second factor (decisions §859)', async ({
		page
	}) => {
		const bodies: unknown[] = [];
		await page.route('**/api/privacy/requests/r3/override', async (route) => {
			bodies.push(route.request().postDataJSON());
			// No proof was sent: the server asks for one.
			await route.fulfill({
				status: 403,
				json: { detail: { code: 'sensitive_step_up_required', message: 'x', params: {} } }
			});
		});
		const waiting = page.locator('tbody tr', { hasText: SUBJECT });
		await waiting.getByRole('button', { name: `Override for ${SUBJECT}` }).click();
		const dialog = page.getByRole('dialog', { name: 'Erase despite open records' });
		await expect(dialog).toBeVisible();
		const go = dialog.getByRole('button', { name: `Erase now for ${SUBJECT}` });
		await expect(go).toBeDisabled();
		await dialog.getByTestId('erasure-override-reason').fill('Ticket DSR-118: the month is up');
		await go.click();
		// The server asked for a second factor: the prompt opens.
		await expect.poll(() => bodies.length).toBe(1);
		expect(bodies[0]).toEqual({ reason: 'Ticket DSR-118: the month is up' });
		await expect(
			page.getByRole('dialog').getByText('Overriding a deferred erasure needs your second factor.')
		).toBeVisible();
	});
});

test.describe('/admin/privacy (clerk — not authorized)', () => {
	test.use({ storageState: { cookies: [], origins: [] } });

	test('ap_clerk is redirected away and the API 403s them', async ({ page, tenantClerk }) => {
		await signInAndWait(page, tenantClerk);

		await page.goto('/admin/privacy');
		await page.waitForURL(TENANT_ROOT_URL, { timeout: 15_000 });
		await expect(page.getByRole('heading', { name: 'Privacy & DSAR' })).toHaveCount(0);

		const headers = await apiHeaders(page);
		const resp = await page.request.get(`${API_BASE}/api/privacy/requests`, { headers });
		expect(resp.status()).toBe(403);
	});
});
