import type { Page } from '@playwright/test';
import { expect, test } from '../fixtures/helpers';

/**
 * `/payments?run=<id>` opens that run's dialog — where a payment-run notice
 * sends its reader.
 *
 * The CFO notices (`payment_run_awaiting_cfo` / `payment_run_cfo_approved`)
 * used to link to `/payments?tab=runs` and leave the reader to find the run in
 * the list. The bell (`notificationHref.ts`) and the email
 * (`tenant_urls.payment_run_url`) now carry `&run=<id>`, and the page opens
 * the dialog from it; the param is owned by `syncUrl()`, so closing the
 * dialog scrubs it and a reload of an open run reopens it.
 *
 * Both responses are stubbed (as in `run-detail-currency.spec.ts`): the
 * subject is the URL contract, not a seeded run.
 */

const RUNS_PATH = '/api/payments/runs/';
const RUN_ID = 'd1ee0000-0000-4000-8000-0000000000d1';

function runPayload() {
	return {
		id: RUN_ID,
		status: 'draft',
		total_amount: '1200.00',
		currency: 'USD',
		initiated_by: null,
		executed_at: null,
		created_at: '2026-09-01T10:00:00Z',
		requires_cfo_approval: false,
		cfo_approved_by: null,
		cfo_approved_at: null,
		payment_count: 1,
		actions: { approve: null, execute: null, cancel: null },
		payments: [
			{
				id: `${RUN_ID}-leg-1`,
				invoice_id: `${RUN_ID}-inv-1`,
				invoice_number: 'RUNLINK-1',
				vendor_name: 'Deep Link Fixture Ltd',
				amount: '1200.00',
				currency: 'USD',
				method: 'ach',
				status: 'pending',
				reference: null
			}
		]
	};
}

async function stubRun(page: Page) {
	await page.route(
		(url) => url.pathname === RUNS_PATH,
		(route) =>
			route.fulfill({
				status: 200,
				contentType: 'application/json',
				body: JSON.stringify({
					items: [
						{
							id: RUN_ID,
							status: 'draft',
							total_amount: '1200.00',
							currency: 'USD',
							executed_at: null,
							created_at: '2026-09-01T10:00:00Z',
							payment_count: 1
						}
					],
					total: 1,
					page: 1,
					page_size: 100
				})
			})
	);
	await page.route(
		(url) => url.pathname === `${RUNS_PATH}${RUN_ID}`,
		(route) =>
			route.fulfill({
				status: 200,
				contentType: 'application/json',
				body: JSON.stringify(runPayload())
			})
	);
}

test.describe('/payments ?run= deep link', () => {
	test('opens the run over the Runs tab; close scrubs it, reload reopens it', async ({
		page
	}) => {
		await stubRun(page);
		await page.goto(`/payments?tab=runs&run=${RUN_ID}`);

		const dialog = page.getByRole('dialog', { name: 'Payment run' });
		await expect(dialog).toBeVisible();
		await expect(dialog).toContainText('RUNLINK-1');
		await expect(page.getByRole('tab', { name: /Runs/ })).toHaveAttribute('aria-selected', 'true');

		await page.reload();
		await expect(dialog).toBeVisible();

		// The dialog has an ✕ icon (.close-btn) and a footer "Close" button that
		// do the same thing under the same name (WCAG 3.2.4) — target the icon.
		await dialog.locator('.close-btn').click();
		await expect(dialog).toBeHidden();
		await expect(page).not.toHaveURL(/[?&]run=/);
		await expect(page).toHaveURL(/[?&]tab=runs/);
	});

	test('a link with no tab still lands on the Runs tab', async ({ page }) => {
		await stubRun(page);
		await page.goto(`/payments?run=${RUN_ID}`);
		await expect(page.getByRole('dialog', { name: 'Payment run' })).toBeVisible();
		await expect(page.getByRole('tab', { name: /Runs/ })).toHaveAttribute('aria-selected', 'true');
	});

	test('opening a run from its row records ?run=', async ({ page }) => {
		await stubRun(page);
		await page.goto('/payments?tab=runs');
		await page.getByRole('button', { name: `View payment run ${RUN_ID.slice(0, 8)}` }).click();
		await expect(page.getByRole('dialog', { name: 'Payment run' })).toBeVisible();
		await expect(page).toHaveURL(new RegExp(`[?&]run=${RUN_ID}`));
	});

	test('a value that is not a run id opens nothing', async ({ page }) => {
		await stubRun(page);
		// `runIdFromUrl` drops anything but a UUID before it can reach the
		// dialog's request path (unit-tested in `paymentsUrl.test.ts`).
		await page.goto('/payments?tab=runs&run=../../admin');
		await expect(
			page.getByRole('button', { name: `View payment run ${RUN_ID.slice(0, 8)}` })
		).toBeVisible();
		await expect(page.getByRole('dialog', { name: 'Payment run' })).toHaveCount(0);
		await expect(page).not.toHaveURL(/[?&]run=/);
	});
});
