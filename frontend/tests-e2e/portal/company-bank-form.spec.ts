import type { Page } from '@playwright/test';

import { acceptConsent, expect, test } from '../fixtures/helpers';

/**
 * Supplier portal → Company → Bank details, and the Overview's setup panel.
 *
 * - The bank form asks for the fields the destination country needs, and an
 *   account number with no routing number is refused before any request.
 * - A server refusal (`bank_details_invalid`, `params.fields`) is shown beside
 *   each field it names, never as one banner of backend text.
 * - A reviewed request's outcome and the reviewer's note show on the page.
 * - A supplier missing bank details, tax ID or a tax form is guided to them.
 *
 * The server's verdicts are pytest's (`test_portal_self_service.py`,
 * `test_vendor_change_request_approval.py`, `test_portal_summary.py`); here the
 * responses are stubbed and what is under test is how the page renders them.
 * Auth mirrors `home.spec.ts`.
 */

const PORTAL_EMAIL = 'supplier@portal.test';
const PORTAL_PASSWORD = 'demo';

test.use({ storageState: { cookies: [], origins: [] } });

async function portalSignIn(page: Page) {
	await acceptConsent(page);
	await page.goto('/portal/login');
	await page.locator('input[type="email"]').fill(PORTAL_EMAIL);
	await page.locator('input[type="password"]').fill(PORTAL_PASSWORD);
	await page.locator('button[type="submit"]').click();
	await expect(page).toHaveURL(/\/portal\/?$/, { timeout: 15_000 });
}

async function stubChangeRequests(page: Page, rows: unknown[]) {
	await page.route(
		(url) => url.pathname === '/api/portal/company/change-requests',
		(route) => route.fulfill({ status: 200, json: rows })
	);
}

/** The seeded supplier may have a request pending from another spec, which
 *  disables the form: read the real record, with nothing pending. */
async function noPendingChange(page: Page) {
	await page.route(
		(url) => url.pathname === '/api/portal/company',
		async (route) => {
			if (route.request().method() !== 'GET') return route.fallback();
			const response = await route.fetch();
			const body = await response.json();
			await route.fulfill({ response, json: { ...body, pending_change: null } });
		}
	);
}

test.describe('/portal/company — bank form by country', () => {
	test.beforeEach(async ({ page }) => {
		await portalSignIn(page);
		await noPendingChange(page);
	});

	test('a US bank needs a routing number before anything is sent', async ({ page }) => {
		let posted = false;
		await page.route(
			(url) => url.pathname === '/api/portal/company/bank-change',
			(route) => {
				posted = true;
				return route.fallback();
			}
		);
		await stubChangeRequests(page, []);
		await page.goto('/portal/company');

		await page.getByTestId('portal-bank-country').selectOption('US');
		await page.getByTestId('portal-bank-account_number').fill('12345678');
		await page.getByRole('button', { name: /Request bank-detail change/ }).click();

		await expect(page.locator('#bank-err-routing_number')).toHaveText(
			'Required for a bank in this country.'
		);
		await expect(page.getByTestId('portal-bank-routing_number')).toHaveAttribute(
			'aria-invalid',
			'true'
		);
		expect(posted).toBe(false);
	});

	test('an IBAN country asks for IBAN and SWIFT, not a routing number', async ({ page }) => {
		await stubChangeRequests(page, []);
		await page.goto('/portal/company');
		await page.getByTestId('portal-bank-country').selectOption('DE');

		await expect(page.getByTestId('portal-bank-iban')).toBeVisible();
		await expect(page.getByTestId('portal-bank-swift_bic')).toBeVisible();
		await expect(page.getByTestId('portal-bank-routing_number')).toHaveCount(0);
	});

	test("the server's field errors show beside the fields they name", async ({ page }) => {
		await stubChangeRequests(page, []);
		await page.route(
			(url) => url.pathname === '/api/portal/company/bank-change',
			(route) =>
				route.fulfill({
					status: 400,
					json: {
						detail: {
							code: 'bank_details_invalid',
							message: 'Check these bank fields: iban',
							params: { fields: { iban: 'country_mismatch' } }
						}
					}
				})
		);
		await page.goto('/portal/company');
		await page.getByTestId('portal-bank-country').selectOption('FR');
		await page.getByTestId('portal-bank-iban').fill('DE89370400440532013000');
		await page.getByTestId('portal-bank-swift_bic').fill('DEUTDEFF');
		await page.getByRole('button', { name: /Request bank-detail change/ }).click();

		await expect(page.locator('#bank-err-iban')).toHaveText(
			'This IBAN belongs to a different country than the one chosen.'
		);
		await expect(page.getByRole('alert')).toHaveText('Check the fields marked below.');
		await expect(page.getByRole('alert')).not.toContainText('Check these bank fields');
	});

	test('a rejected request shows its outcome and the message to the supplier', async ({
		page
	}) => {
		await stubChangeRequests(page, [
			{
				id: '00000000-0000-0000-0000-000000000001',
				change_type: 'bank_details',
				status: 'rejected',
				created_at: '2026-11-30T10:00:00Z',
				reviewed_at: '2026-12-01T10:00:00Z',
				supplier_message: 'Please send a bank letter on letterhead.'
			}
		]);
		await page.goto('/portal/company');

		const outcome = page.getByTestId('portal-change-outcome-bank_details');
		await expect(outcome).toContainText('was not approved');
		await expect(outcome).toContainText('Please send a bank letter on letterhead.');
	});
});

test.describe('/portal — finish setting up', () => {
	test('a supplier with nothing on file is guided to bank, tax ID and tax form', async ({
		page
	}) => {
		await page.route(
			(url) => url.pathname === '/api/portal/summary',
			async (route) => {
				const response = await route.fetch();
				const body = await response.json();
				await route.fulfill({
					response,
					json: {
						...body,
						setup: {
							has_bank_details: false,
							has_tax_id: true,
							has_tax_form: false,
							bank_change_pending: true,
							tax_id_change_pending: false
						}
					}
				});
			}
		);
		await portalSignIn(page);

		const panel = page.getByTestId('portal-home-setup');
		await expect(panel).toBeVisible();
		await expect(page.getByTestId('portal-home-setup-bank')).toContainText(
			'Waiting for approval'
		);
		await expect(page.getByTestId('portal-home-setup-taxId')).toHaveAttribute(
			'data-done',
			'true'
		);
		await panel.getByRole('link', { name: 'Go to company details' }).click();
		await expect(page).toHaveURL(/\/portal\/company/);
	});

	test('each missing item links to the section that does it', async ({ page }) => {
		await stubSetup(page, {
			has_bank_details: false,
			has_tax_id: true,
			has_tax_form: false,
			bank_change_pending: true,
			tax_id_change_pending: false
		});
		await portalSignIn(page);

		// Done or waiting for approval: nothing to do, so no link.
		await expect(page.getByTestId('portal-home-setup-bank').getByRole('link')).toHaveCount(0);
		await expect(page.getByTestId('portal-home-setup-taxId').getByRole('link')).toHaveCount(0);

		await page
			.getByTestId('portal-home-setup-taxForm')
			.getByRole('link', { name: 'Upload your W-9 or W-8' })
			.click();
		await expect(page).toHaveURL(/\/portal\/company#tax-form$/);
		const heading = page.locator('#tax-form-title');
		await expect(heading).toBeFocused();
		await expect(heading).toBeInViewport();
	});

	test('the panel is gone once bank details, tax ID and tax form are on file', async ({
		page
	}) => {
		await stubSetup(page, {
			has_bank_details: true,
			has_tax_id: true,
			has_tax_form: true,
			bank_change_pending: false,
			tax_id_change_pending: false
		});
		await portalSignIn(page);
		// The KPIs (or, with no invoices, the empty state) render from the same
		// summary the panel reads, so once one shows, the panel's absence is the
		// page's answer rather than a load still in flight.
		await expect(
			page.getByTestId('portal-home-kpis').or(page.getByTestId('portal-home-empty'))
		).toBeVisible();
		await expect(page.getByTestId('portal-home-setup')).toHaveCount(0);
	});
});

async function stubSetup(page: Page, setup: Record<string, boolean>) {
	await page.route(
		(url) => url.pathname === '/api/portal/summary',
		async (route) => {
			const response = await route.fetch();
			const body = await response.json();
			await route.fulfill({ response, json: { ...body, setup } });
		}
	);
}
