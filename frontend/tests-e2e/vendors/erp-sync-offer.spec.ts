import type { Page } from '@playwright/test';

import { expect, test } from '../fixtures/helpers';

/**
 * "Sync from accounting system" is offered only where it can work (#635 finding 21). It was
 * gated on role alone, so a workspace with no ERP got a button whose only
 * outcome was a 400 in an English toast — and the empty state recommended it.
 *
 * The page reads `settings.erp` from `GET /api/organization`, the field the
 * Organization → Accounting system panel reads, and the plan from `/api/auth/me`'s
 * `entitlements`. Both are stubbed as the real response with one field
 * overridden (the `billing/plan-gates.spec.ts` shape), so the worker's real
 * org and subscription are never touched. The server-side refusals are
 * pytest's; this pins what the browser offers.
 */

async function stubErp(page: Page, erp: Record<string, unknown> | null) {
	await page.route(
		(url) => url.pathname === '/api/organization',
		async (route) => {
			if (route.request().method() !== 'GET') return route.fallback();
			const real = await route.fetch();
			const body = await real.json();
			const settings = { ...(body.settings ?? {}) };
			if (erp) settings.erp = erp;
			else delete settings.erp;
			await route.fulfill({ response: real, json: { ...body, settings } });
		}
	);
}

async function stubEntitlements(page: Page, entitlements: string[]) {
	await page.route(
		(url) => url.pathname === '/api/auth/me',
		async (route) => {
			if (route.request().method() !== 'GET') return route.fallback();
			const real = await route.fetch();
			const body = await real.json();
			await route.fulfill({ response: real, json: { ...body, entitlements } });
		}
	);
}

async function stubEmptyTenant(page: Page) {
	await page.route(
		(url) => url.pathname === '/api/vendors',
		(route) => route.fulfill({ json: { items: [], total: 0 } })
	);
	await page.route(
		(url) => url.pathname === '/api/vendors/counts',
		(route) => route.fulfill({ json: { total: 0, by_status: {} } })
	);
}

const syncButton = (page: Page) => page.getByRole('button', { name: 'Sync from accounting system' });

test.describe('/vendors ERP sync offer', () => {
	test('no ERP configured: a link to set one up, and no sync button', async ({ page }) => {
		await stubErp(page, null);
		await page.goto('/vendors');

		const connect = page.getByRole('link', { name: 'Connect an accounting system' });
		await expect(connect).toHaveAttribute('href', '/organization?section=erp');
		await expect(syncButton(page)).toHaveCount(0);
	});

	test('no ERP configured: the fresh-tenant copy does not recommend syncing', async ({ page }) => {
		await stubErp(page, null);
		await stubEmptyTenant(page);
		await page.goto('/vendors');

		const empty = page.getByTestId('vendors-empty-state');
		await expect(empty).toContainText('or import a CSV');
		// Positive first (the ERP read has landed: the link is drawn), then absence.
		await expect(page.getByRole('link', { name: 'Connect an accounting system' })).toBeVisible();
		await expect(empty).not.toContainText('ERP');
	});

	test('a direct ERP is offered on Free', async ({ page }) => {
		await stubEntitlements(page, ['erp_integrations']);
		await stubErp(page, { type: 'netsuite', integration_method: 'direct' });
		await stubEmptyTenant(page);
		await page.goto('/vendors');

		await expect(syncButton(page)).toBeVisible();
		await expect(page.getByTestId('vendors-empty-state')).toContainText('sync from your accounting system');
		await expect(page.getByTestId('vendors-erp-upgrade')).toHaveCount(0);
	});

	test('a Merge.dev config without Scale shows the upgrade notice instead', async ({ page }) => {
		await stubEntitlements(page, ['erp_integrations']);
		await stubErp(page, { type: 'sage_intacct', integration_method: 'merge_dev' });
		await page.goto('/vendors');

		const notice = page.getByTestId('vendors-erp-upgrade');
		await expect(notice).toBeVisible();
		await expect(notice.getByText('Available on Scale')).toBeVisible();
		await expect(syncButton(page)).toHaveCount(0);
		await expect(page.getByRole('link', { name: 'Connect an accounting system' })).toHaveCount(0);
	});

	test('a Merge.dev config on Scale is offered', async ({ page }) => {
		await stubErp(page, { type: 'sage_intacct', integration_method: 'merge_dev' });
		await page.goto('/vendors');
		await expect(syncButton(page)).toBeVisible();
	});

	test('a sync that staged email changes points at the approval queue, with its count', async ({
		page
	}) => {
		// decisions §643: an existing vendor's ERP email is staged for a second
		// approver, never written. The toast says how many; the queue link says
		// where they went and how many wait there, so the next step is one click.
		let pending = 0;
		await page.route(
			(url) => url.pathname === '/api/vendors/change-requests/counts',
			(route) =>
				route.fulfill({
					json: { total: pending, pending, by_status: pending ? { pending } : {} }
				})
		);
		await page.route(
			(url) => url.pathname === '/api/vendors/sync-erp',
			(route) => {
				pending = 2;
				return route.fulfill({
					json: { created: 0, updated: 0, unchanged: 3, email_changes_staged: 2 }
				});
			}
		);
		await stubEntitlements(page, ['erp_integrations']);
		await stubErp(page, { type: 'netsuite', integration_method: 'direct' });
		await page.goto('/vendors');

		const queue = page.getByRole('link', { name: /^Vendor change approvals/ });
		await expect(queue).toHaveAttribute('href', '/vendors/change-requests');
		await expect(syncButton(page)).toBeVisible();
		// Nothing waits yet: no count drawn.
		await expect(page.getByTestId('change-approvals-pending')).toHaveCount(0);

		await syncButton(page).click();
		await expect(
			page.locator('.toast', { hasText: '2 email changes are waiting for a second approver' })
		).toBeVisible();
		await expect(queue.getByTestId('change-approvals-pending')).toHaveText('2 pending');
	});
});
