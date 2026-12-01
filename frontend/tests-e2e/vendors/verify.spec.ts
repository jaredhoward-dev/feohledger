import {
	API_BASE,
	authedTenantHeaders,
	deleteVendorsWhere,
	expect,
	test
} from '../fixtures/helpers';

async function findVendorByStatus(
	page: import('@playwright/test').Page,
	wanted: 'active' | 'unverified' | 'rejected'
) {
	const resp = await page.request.get(
		`${API_BASE}/api/vendors?status=${wanted}&page_size=100`,
		{ headers: await authedTenantHeaders(page) }
	);
	const body = (await resp.json()) as {
		items: Array<{ id: string; name: string; status: string }>;
	};
	return body.items.find((v) => v.status === wanted) ?? null;
}

/**
 * A fresh, uniquely named `unverified` vendor for a test that changes its
 * status, so the seed's vendors are only ever read. It is reached the way an
 * operator reaches it: `POST /api/vendors` creates an active vendor, an edit
 * deactivates it, and an edit reopens it for verification. An edit cannot
 * verify, reject or set a vendor straight back to `unverified` from `active`
 * or `rejected` (decisions §621), so there is no restoring a seed vendor
 * after Verify or Reject; the test deletes its own instead.
 */
async function makeUnverifiedVendor(page: import('@playwright/test').Page, label: string) {
	const headers = await authedTenantHeaders(page);
	// The name must not contain an action label: row actions are named
	// "<action> for <vendor>" (`common.rowActionAria`), so a name holding
	// "Verify" would make every button in the row match a `Verify` lookup.
	const name = `E2E Status ${label} ${Date.now()}`;
	const created = await page.request.post(`${API_BASE}/api/vendors`, {
		headers,
		data: { name }
	});
	expect(created.status(), `POST /api/vendors: ${await created.text()}`).toBe(201);
	const { id } = (await created.json()) as { id: string };
	for (const status of ['inactive', 'unverified'] as const) {
		const resp = await page.request.patch(`${API_BASE}/api/vendors/${id}`, {
			headers,
			data: { status }
		});
		expect(resp.status(), `PATCH status=${status}: ${await resp.text()}`).toBe(200);
	}
	return { id, name };
}

/**
 * The vendor's row, on a view that is certain to render it. The API lookup
 * above reads up to 100 vendors while the page shows its first 20, so a vendor
 * it returns can sit past the Load-more fold; the URL-backed `?search=` narrows
 * the list to it.
 */
async function vendorRow(page: import('@playwright/test').Page, name: string) {
	await page.goto(`/vendors?search=${encodeURIComponent(name)}`);
	return page.locator('table tbody tr', { hasText: name });
}

/**
 * Vendor verify/reject lifecycle. The seed has at least one
 * `unverified` vendor, which the offer test only reads; the row's actions
 * cell offers what the server's `status_actions` verdict allows. The tests
 * that change a status do it on a vendor of their own and delete it in
 * finally.
 */

test.describe('/vendors verify/reject', () => {
	test.beforeEach(async ({ page }) => {
		await page.goto('/vendors');
	});

	// The row offers what the server's `status_actions` verdict allows (issue
	// #575): Verify only from `unverified`; Reject from `unverified` OR `active`,
	// which `/reject` and bulk status have always accepted — the row used to
	// hide it on an active vendor.
	test('Verify is offered only for unverified; Reject for unverified and active', async ({
		page
	}) => {
		const unverified = await findVendorByStatus(page, 'unverified');
		expect(unverified).toBeTruthy();
		const active = await findVendorByStatus(page, 'active');
		expect(active).toBeTruthy();

		const unverifiedRow = await vendorRow(page, unverified!.name);
		await expect(unverifiedRow.getByRole('button', { name: 'Verify' })).toBeVisible();
		await expect(unverifiedRow.getByRole('button', { name: 'Reject' })).toBeVisible();

		const activeRow = await vendorRow(page, active!.name);
		// Positive anchor before the absence check, so it cannot pass against a
		// half-rendered row.
		await expect(activeRow.getByRole('button', { name: 'Reject' })).toBeVisible();
		await expect(activeRow.getByRole('button', { name: 'Verify' })).toHaveCount(0);
	});

	test('Verify flips an unverified vendor to active', async ({ page }) => {
		const target = await makeUnverifiedVendor(page, 'verify');

		try {
			const row = await vendorRow(page, target.name);
			const verified = page.waitForResponse(
				(r) =>
					r.url().includes(`/api/vendors/${target.id}/verify`) &&
					r.request().method() === 'POST'
			);
			await row
				.getByRole('button', { name: `Verify for ${target.name}`, exact: true })
				.click();
			const resp = await verified;
			expect(resp.status()).toBe(200);

			// After fetchVendors, the row's actions cell loses the buttons.
			await expect(
				row.getByRole('button', { name: `Verify for ${target.name}`, exact: true })
			).toHaveCount(0, { timeout: 5_000 });
		} finally {
			deleteVendorsWhere(`id='${target.id}'`);
		}
	});

	test('Reject flips an unverified vendor to rejected', async ({ page }) => {
		const target = await makeUnverifiedVendor(page, 'reject');

		try {
			const row = await vendorRow(page, target.name);
			const rejected = page.waitForResponse(
				(r) =>
					r.url().includes(`/api/vendors/${target.id}/reject`) &&
					r.request().method() === 'POST'
			);
			// Armed two-click: the first click only arms (it would stop an active
			// vendor's payments), the confirm sends it.
			// Each name says WHICH vendor (`common.rowActionAria`), and keeps the
			// visible label at its start (WCAG 2.5.3 label-in-name) when armed.
			await row
				.getByRole('button', { name: `Reject for ${target.name}`, exact: true })
				.click();
			await row
				.getByRole('button', { name: `Confirm reject for ${target.name}`, exact: true })
				.click();
			const resp = await rejected;
			expect(resp.status()).toBe(200);

			// Row gets the .rejected class once status flips.
			await expect(row).toHaveClass(/rejected/, { timeout: 5_000 });
		} finally {
			deleteVendorsWhere(`id='${target.id}'`);
		}
	});
});
