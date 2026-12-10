import { expect, signInAndWait, test } from '../fixtures/helpers';

/**
 * Auditor console (/audit) — SOX audit-trail export surface.
 *
 * Admin (default storage-state) runs a date-range query, sees rows, and
 * downloads the CSV. A clerk who hand-types the URL is bounced (RBAC parity
 * with the backend, which 403s the export for non-admin/CFO).
 *
 * Waits are on real signals (the /api/audit/export response, the download
 * event) — never a fixed timeout.
 */

test.describe('audit console (admin)', () => {
	test('a removal row shows the departed account id whole, and the address beside old rows', async ({
		page
	}) => {
		// Mocked: the id is how /admin/privacy addresses a former member, and a
		// removed member's old rows carry the address the workspace recorded
		// (`backend/tests/test_member_names.py` pins what the server sends).
		const gone = '0b9f7c1e-5a52-4c8e-9f0a-3d1c2b4a5e6f';
		const entry = (over: Record<string, unknown>) => ({
			correlation_id: 'c0000000-0000-4000-8000-000000000001',
			actor_id: gone,
			actor_name: null,
			actor_email: 'former.member@example.test',
			entity_type: 'invoice',
			entity_id: 'aaaaaaaa-0000-4000-8000-000000000002',
			details: null,
			created_at: '2026-12-01T10:00:00+00:00',
			...over
		});
		await page.route('**/api/audit/export*', async (route) => {
			await route.fulfill({
				json: [
					entry({ id: 'e1', action: 'invoice.approved' }),
					entry({
						id: 'e2',
						action: 'user.deleted',
						entity_type: 'auth',
						entity_id: gone,
						actor_id: null,
						actor_email: null
					})
				]
			});
		});
		await page.goto('/audit');
		await page.getByRole('button', { name: 'Run query' }).click();
		await expect(page.getByTestId('audit-former-member-id')).toHaveText(gone);
		const approval = page.locator('.grid-container tbody tr', { hasText: 'invoice.approved' });
		await expect(approval).toContainText('former.member@example.test');
		await expect(approval.getByTestId('audit-former-member-id')).toHaveCount(0);
	});

	test('runs a date-range query and sees rows', async ({ page }) => {
		await page.goto('/audit');
		await expect(page.locator('h1', { hasText: 'Audit Trail' })).toBeVisible();

		const exported = page.waitForResponse(
			(r) => r.url().includes('/api/audit/export') && r.request().method() === 'GET'
		);
		await page.getByRole('button', { name: 'Run query' }).click();
		const resp = await exported;
		expect(resp.status()).toBe(200);

		// The seeded tenant has invoice/payment activity, so the trail is
		// non-empty. The table renders one row per audit entry.
		await expect(page.locator('.grid-container tbody tr').first()).toBeVisible();
	});

	test('downloads the CSV export', async ({ page }) => {
		await page.goto('/audit');

		const exported = page.waitForResponse((r) => r.url().includes('/api/audit/export'));
		await page.getByRole('button', { name: 'Run query' }).click();
		await exported;
		await expect(page.locator('.grid-container tbody tr').first()).toBeVisible();

		const download = page.waitForEvent('download');
		await page.getByRole('button', { name: 'Download CSV' }).click();
		const file = await download;
		expect(file.suggestedFilename()).toMatch(/^audit_export_.*\.csv$/);
	});

	test('by-invoice mode requires an id before querying', async ({ page }) => {
		await page.goto('/audit');
		await page.getByRole('tab', { name: 'By invoice' }).click();
		await page.getByRole('button', { name: 'Run query' }).click();
		await expect(page.getByRole('alert')).toContainText('invoice ID');
	});

	test('the query mode lives in the URL and survives reload and back/forward', async ({
		page
	}) => {
		const byInvoice = page.getByRole('tab', { name: 'By invoice' });
		const dateRange = page.getByRole('tab', { name: 'Date range' });

		await page.goto('/audit');
		await expect(dateRange).toHaveAttribute('aria-selected', 'true');
		await byInvoice.click();
		await expect(page).toHaveURL(/[?&]mode=invoice\b/);
		await expect(byInvoice).toHaveAttribute('aria-selected', 'true');

		// A reload (or a pasted link) opens the same view.
		await page.reload();
		await expect(byInvoice).toHaveAttribute('aria-selected', 'true');

		// Leaving the page and coming Back restores it.
		await page.goto('/vendors');
		await page.goBack();
		await expect(page).toHaveURL(/\/audit\?mode=invoice\b/);
		await expect(byInvoice).toHaveAttribute('aria-selected', 'true');

		// The default is omitted from the URL, not written as `mode=range`.
		await dateRange.click();
		await expect(dateRange).toHaveAttribute('aria-selected', 'true');
		await expect(page).not.toHaveURL(/[?&]mode=/);

		// An unrecognised value falls back to the default view.
		await page.goto('/audit?mode=bogus');
		await expect(dateRange).toHaveAttribute('aria-selected', 'true');
	});

	test('an action reads as a label and keeps its exact token', async ({ page }) => {
		// Stubbed so the row set is known: a labelled token, and one no build
		// knows, which must render raw rather than vanish.
		const row = (id: string, action: string) => ({
			id,
			actor_name: 'Ada',
			action,
			entity_type: 'invoice',
			entity_id: '00000000-0000-0000-0000-000000000001',
			details: null,
			created_at: '2026-11-01T10:00:00Z'
		});
		await page.route('**/api/audit/export*', (route) =>
			route.fulfill({
				json: [row('a1', 'invoice.approved'), row('a2', 'invoice.from_the_future')]
			})
		);
		await page.goto('/audit');
		await page.getByRole('button', { name: 'Run query' }).click();

		const rows = page.locator('.grid-container tbody tr');
		await expect(rows).toHaveCount(2);
		await expect(rows.nth(0)).toContainText('Invoice approved');
		await expect(rows.nth(0).getByTestId('audit-action-token')).toHaveText('invoice.approved');
		await expect(rows.nth(1).getByTestId('audit-action-token')).toHaveText('invoice.from_the_future');
	});

	test('the trail row says not-run, loading, empty or nothing — never a blank box', async ({
		page
	}) => {
		// Held, then released, so the in-flight state is observable without a
		// timer: the first run has no rows yet, and the reserved-height region
		// used to sit blank until the response landed.
		let release: () => void = () => {};
		const held = new Promise<void>((resolve) => (release = resolve));
		let outcome: 'empty' | 'fail' = 'empty';
		await page.route('**/api/audit/export*', async (route) => {
			if (outcome === 'fail') return route.fulfill({ status: 500, body: '{}' });
			await held;
			return route.fulfill({ json: [] });
		});
		await page.goto('/audit');
		const trail = page.locator('.grid-container tbody');
		await expect(trail).toContainText('Run a query to see the audit trail.');

		await page.getByRole('button', { name: 'Run query' }).click();
		await expect(trail.getByRole('status')).toHaveText('Loading…');
		const exported = page.waitForResponse((r) => r.url().includes('/api/audit/export'));
		release();
		await exported;
		await expect(trail).toContainText('No audit entries for this query.');

		outcome = 'fail';
		await page.getByRole('button', { name: 'Run query' }).click();
		await expect(page.getByTestId('audit-query-error')).toBeVisible();
		// A failed run is not a claim that the period had no activity.
		await expect(trail).not.toContainText('No audit entries for this query.');
		await expect(trail.locator('tr')).toHaveCount(0);
	});

	test('a failed query says so with a Retry, not an empty trail', async ({ page }) => {
		let fail = true;
		await page.route('**/api/audit/export*', (route) =>
			fail ? route.fulfill({ status: 500, body: '{}' }) : route.fallback()
		);
		await page.goto('/audit');

		await page.getByRole('button', { name: 'Run query' }).click();
		const failed = page.getByTestId('audit-query-error');
		await expect(failed).toBeVisible();
		// A failure is not "no entries": the empty-state line must not sit under it.
		await expect(page.locator('.grid-container tbody tr')).toHaveCount(0);

		fail = false;
		const exported = page.waitForResponse((r) => r.url().includes('/api/audit/export'));
		await failed.getByRole('button', { name: 'Retry' }).click();
		expect((await exported).status()).toBe(200);
		await expect(page.getByTestId('audit-query-error')).toHaveCount(0);
		await expect(page.locator('.grid-container tbody tr').first()).toBeVisible();
	});
});

test.describe('audit console (clerk RBAC)', () => {
	// Start unauthenticated, sign in as the clerk explicitly.
	test.use({ storageState: { cookies: [], origins: [] } });

	test('clerk sees access-denied, not the console', async ({ page, tenantClerk }) => {
		await signInAndWait(page, tenantClerk);
		await page.goto('/audit');
		// RBAC parity with the backend (403 for non-admin/CFO): the page renders
		// an access-denied panel and never the query controls. Asserting on the
		// denial (not a redirect) avoids racing the async role load.
		await expect(page.locator('.audit-denied')).toBeVisible();
		await expect(page.getByRole('button', { name: 'Run query' })).toHaveCount(0);
		// The clerk also can't see the Audit Trail nav item.
		await expect(page.locator('aside.sidebar a[href="/audit"]')).toHaveCount(0);
	});
});

test.describe('audit console — rows that came through a partner', () => {
	test('a via-partner row names the partner', async ({ page }) => {
		// The export answered here with one row of each kind; that the backend
		// writes `partner_name` on via-partner rows is pinned by
		// `backend/tests/test_membership_invitations_reviews.py` (#614 Phase 3,
		// admin review U3).
		const row = (id: string, action: string, details: Record<string, unknown>) => ({
			id,
			correlation_id: '',
			actor_id: null,
			actor_name: 'Ada Admin',
			actor_email: null,
			action,
			entity_type: 'auth',
			entity_id: id,
			details,
			created_at: '2026-12-01T10:00:00+00:00'
		});
		await page.route(
			(url) => url.pathname === '/api/audit/export',
			(route) =>
				route.fulfill({
					json: [
						row('00000000-0000-4000-8000-0000000007a1', 'user.invited', {
							email: 'staff@firm.test',
							role_names: ['ap_clerk'],
							delivery: 'invitation',
							via: 'partner',
							partner_name: 'Northwind Bookkeeping'
						}),
						row('00000000-0000-4000-8000-0000000007a2', 'user.invited', {
							email: 'new@acme.test',
							role_names: ['ap_clerk'],
							delivery: 'invitation',
							via: 'admin'
						})
					]
				})
		);
		await page.goto('/audit');
		await page.getByRole('button', { name: 'Run query' }).click();

		const rows = page.locator('.grid-container tbody tr');
		await expect(rows).toHaveCount(2);
		await expect(rows.nth(0).getByTestId('audit-via-partner')).toHaveText(
			'Through partner Northwind Bookkeeping'
		);
		await expect(rows.nth(1).getByTestId('audit-via-partner')).toHaveCount(0);
	});
});
