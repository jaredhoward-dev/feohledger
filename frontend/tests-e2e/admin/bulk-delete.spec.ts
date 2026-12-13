import {
	API_BASE,
	authedTenantHeaders,
	deleteInvoicesWhere,
	expect,
	markMembershipJoined,
	tenantPsql,
	test
} from '../fixtures/helpers';

async function createUser(
	page: import('@playwright/test').Page,
	emailSuffix: string
): Promise<string> {
	const resp = await page.request.post(`${API_BASE}/api/admin/users`, {
		headers: await authedTenantHeaders(page),
		data: {
			full_name: 'Bulk Delete Test',
			email: `e2e-bulk-${emailSuffix}@test.local`,
			role_names: ['ap_clerk']
		}
	});
	return ((await resp.json()) as { id: string }).id;
}

/**
 * /admin bulk delete. The bulk endpoint is best-effort: each user id
 * is processed independently, the response splits successes from
 * failures, and a single blocked user does NOT short-circuit the
 * others. The UI exposes per-row checkboxes (current user excluded)
 * and a floating bulk-bar with Clear + Delete N.
 */

test.describe('/admin bulk delete', () => {
	test.beforeEach(async ({ page }) => {
		await page.goto('/admin');
		await expect(page.locator('table tbody tr').first()).toBeVisible();
	});

	test('current user has no selection checkbox', async ({ page, tenantAdmin }) => {
		const youRow = page.locator('table tbody tr', { hasText: tenantAdmin.email });
		await expect(youRow.locator('.you-badge')).toBeVisible();
		await expect(youRow.locator('td.checkbox-col input[type="checkbox"]')).toHaveCount(0);
	});

	test('selecting rows reveals the bulk-bar with the right count', async ({ page }) => {
		const created: string[] = [];
		try {
			created.push(await createUser(page, `bar-${Date.now()}-1`));
			created.push(await createUser(page, `bar-${Date.now()}-2`));
			await page.reload();

			// Pick the two newest rows (top of the table) — they're the
			// just-created users.
			await page
				.locator('table tbody tr td.checkbox-col input[type="checkbox"]')
				.first()
				.check();
			await page
				.locator('table tbody tr td.checkbox-col input[type="checkbox"]')
				.nth(1)
				.check();

			const bar = page.locator('.bulk-bar');
			await expect(bar).toBeVisible();
			await expect(bar.locator('.bulk-count')).toHaveText('2 selected');

			await bar.getByRole('button', { name: 'Clear' }).click();
			await expect(bar).toBeHidden();
		} finally {
			for (const id of created) {
				await page.request.delete(`${API_BASE}/api/admin/users/${id}`, {
					headers: await authedTenantHeaders(page)
				});
			}
		}
	});

	test('bulk-bar Delete drops every selected user from the list', async ({ page }) => {
		const ts = Date.now();
		const a = await createUser(page, `del-${ts}-a`);
		const b = await createUser(page, `del-${ts}-b`);

		await page.reload();
		// `count()` is a point-in-time read, so wait for the two rows this test
		// created to be on the page before taking the baseline the final
		// `toHaveCount(beforeRows - 2)` is measured against. Matching on the
		// email also rules out `DataTable`'s loading placeholder row, which
		// `table tbody tr` alone would count.
		await expect(
			page.locator('table tbody tr', { hasText: `e2e-bulk-del-${ts}-a` })
		).toBeVisible();
		await expect(
			page.locator('table tbody tr', { hasText: `e2e-bulk-del-${ts}-b` })
		).toBeVisible();
		const beforeRows = await page.locator('table tbody tr').count();

		// Select via API id — find the row by email substring.
		await page
			.locator('table tbody tr', { hasText: `e2e-bulk-del-${ts}-a` })
			.locator('td.checkbox-col input[type="checkbox"]')
			.check();
		await page
			.locator('table tbody tr', { hasText: `e2e-bulk-del-${ts}-b` })
			.locator('td.checkbox-col input[type="checkbox"]')
			.check();

		const bar = page.locator('.bulk-bar');
		await expect(bar).toBeVisible();

		// BulkDeleteButton uses an armed-confirm pattern (matches /invoices):
		// first click flips icon to a checkmark, second click commits.
		await bar.getByRole('button', { name: /^Delete 2$/ }).click();
		const posted = page.waitForResponse(
			(r) =>
				r.url().endsWith('/api/admin/users/bulk-delete') &&
				r.request().method() === 'POST' &&
				r.status() === 200
		);
		await bar.getByRole('button', { name: /^Confirm Delete 2$/ }).click();
		const resp = await posted;
		const body = (await resp.json()) as { deleted: string[]; failed: unknown[] };
		expect(body.deleted.sort()).toEqual([a, b].sort());
		expect(body.failed).toEqual([]);

		// Table shrinks by 2; rows for the deleted users are gone.
		await expect(page.locator('table tbody tr')).toHaveCount(beforeRows - 2);
		await expect(
			page.locator('table tbody tr', { hasText: `e2e-bulk-del-${ts}-a` })
		).toHaveCount(0);
	});

	test('the toast says who was removed and which invitations were withdrawn', async ({
		page
	}) => {
		// A joined member and someone not yet joined (#614 Phase 3, admin
		// review U2): the first is removed from this workspace, the second is a
		// pending invitation withdrawn, and the toast says each.
		const ts = Date.now();
		const joined = await createUser(page, `toast-${ts}-joined`);
		const pending = await createUser(page, `toast-${ts}-pending`);
		markMembershipJoined(joined);
		await page.reload();
		for (const suffix of ['joined', 'pending']) {
			await page
				.locator('table tbody tr', { hasText: `e2e-bulk-toast-${ts}-${suffix}` })
				.locator('td.checkbox-col input[type="checkbox"]')
				.check();
		}
		const bar = page.locator('.bulk-bar');
		await bar.getByRole('button', { name: /^Delete 2$/ }).click();
		const posted = page.waitForResponse(
			(r) =>
				r.url().endsWith('/api/admin/users/bulk-delete') &&
				r.request().method() === 'POST' &&
				r.status() === 200
		);
		await bar.getByRole('button', { name: /^Confirm Delete 2$/ }).click();
		const body = (await (await posted).json()) as { deleted: string[] };
		expect(body.deleted.sort()).toEqual([joined, pending].sort());
		await expect(
			page.getByText('Removed 1 person from this workspace; Withdrew 1 pending invitation')
		).toBeVisible();
	});

	test('withdrawing only pending rows says so', async ({ page }) => {
		const ts = Date.now();
		const ids = [
			await createUser(page, `wd-${ts}-a`),
			await createUser(page, `wd-${ts}-b`)
		];
		await page.reload();
		for (const suffix of ['a', 'b']) {
			await page
				.locator('table tbody tr', { hasText: `e2e-bulk-wd-${ts}-${suffix}` })
				.locator('td.checkbox-col input[type="checkbox"]')
				.check();
		}
		const bar = page.locator('.bulk-bar');
		await bar.getByRole('button', { name: /^Delete 2$/ }).click();
		const posted = page.waitForResponse(
			(r) => r.url().endsWith('/api/admin/users/bulk-delete') && r.status() === 200
		);
		await bar.getByRole('button', { name: /^Confirm Delete 2$/ }).click();
		expect(((await (await posted).json()) as { deleted: string[] }).deleted.sort()).toEqual(
			ids.sort()
		);
		await expect(page.getByText('Withdrew 2 pending invitations')).toBeVisible();
		await expect(page.getByText(/Removed \d+ (person|people) from this workspace/)).toHaveCount(0);
	});

	test('a row left behind lists every cause, and offers to deactivate instead', async ({
		page
	}) => {
		// The server's answer is mocked (what it answers is pinned in
		// `backend/tests/test_user_delete_open_records.py`): one person held by
		// an assignment AND by open records. Both are stated, so clearing one
		// does not reveal the other, and the way out is one click away.
		const ts = Date.now();
		const id = await createUser(page, `held-${ts}`);
		markMembershipJoined(id);
		try {
			await page.reload();
			const tableRow = page.locator('table tbody tr', { hasText: `e2e-bulk-held-${ts}` });
			await page.route('**/api/admin/users/bulk-delete', async (route) => {
				await route.fulfill({
					json: {
						deleted: [],
						failed: [
							{
								user_id: id,
								reason: 'blocked',
								references: {
									open_invoice_assignments: 1,
									pending_approval_steps: 0,
									active_workflow_approver_in: 0,
									open_records: { open_invoices: 3 }
								}
							}
						]
					}
				});
			});
			await tableRow.locator('td.checkbox-col input[type="checkbox"]').check();
			const bar = page.locator('.bulk-bar');
			await bar.getByRole('button', { name: /^Delete 1$/ }).click();
			await bar.getByRole('button', { name: /^Confirm Delete 1$/ }).click();

			const dialog = page.getByRole('dialog', { name: 'Not removed' });
			await expect(dialog).toBeVisible();
			await expect(dialog).toContainText('Bulk Delete Test');
			await expect(dialog).toContainText(
				'still named by 1 open invoice; 3 unpaid invoices they entered, changed or approved. Deactivate them instead'
			);
			const patched = page.waitForResponse(
				(r) => r.url().endsWith(`/api/admin/users/${id}`) && r.request().method() === 'PATCH'
			);
			await dialog.getByRole('button', { name: /^Deactivate instead for / }).click();
			expect((await patched).status()).toBe(200);
			await expect(dialog).toBeHidden();
			await expect(tableRow.locator('.status-dot.deactivated')).toBeVisible();
		} finally {
			await page.unroute('**/api/admin/users/bulk-delete');
			await page.request.delete(`${API_BASE}/api/admin/users/${id}`, {
				headers: await authedTenantHeaders(page)
			});
		}
	});

	test('a single delete refused for open records offers the same way out', async ({ page }) => {
		const ts = Date.now();
		const id = await createUser(page, `one-${ts}`);
		markMembershipJoined(id);
		try {
			await page.reload();
			const tableRow = page.locator('table tbody tr', { hasText: `e2e-bulk-one-${ts}` });
			await page.route(`**/api/admin/users/${id}`, async (route) => {
				if (route.request().method() !== 'DELETE') {
					await route.continue();
					return;
				}
				await route.fulfill({
					status: 409,
					json: {
						detail: {
							code: 'user_delete_open_records',
							message: 'Open records still name this person.',
							params: { holds: { open_payment_runs: 1 } }
						}
					}
				});
			});
			await tableRow.getByRole('button', { name: 'Remove from workspace' }).click();
			await tableRow.getByRole('button', { name: 'Confirm' }).click();

			const dialog = page.getByRole('dialog', { name: 'Not removed' });
			await expect(dialog).toContainText(
				"This person can't be deleted yet. Open records still name them: 1 unfinished payment run they created."
			);
			await dialog.getByRole('button', { name: /^Deactivate instead for / }).click();
			await expect(dialog).toBeHidden();
			await expect(tableRow.locator('.status-dot.deactivated')).toBeVisible();
		} finally {
			await page.unroute(`**/api/admin/users/${id}`);
			await page.request.delete(`${API_BASE}/api/admin/users/${id}`, {
				headers: await authedTenantHeaders(page)
			});
		}
	});

	test('a partner workspace is told a removal also ends client access', async ({ page }) => {
		const ts = Date.now();
		const id = await createUser(page, `firm-${ts}`);
		markMembershipJoined(id);
		try {
			await page.route('**/api/auth/me', async (route) => {
				if (route.request().method() !== 'GET') {
					await route.continue();
					return;
				}
				const response = await route.fetch();
				await route.fulfill({ response, json: { ...(await response.json()), is_partner: true } });
			});
			await page.reload();
			const tableRow = page.locator('table tbody tr', { hasText: `e2e-bulk-firm-${ts}` });
			await tableRow.getByRole('button', { name: 'Remove from workspace' }).click();
			await expect(tableRow.getByTestId('remove-consequence')).toContainText(
				'It also ends their access to the client workspaces they joined through yours.'
			);
		} finally {
			await page.unroute('**/api/auth/me');
			await page.request.delete(`${API_BASE}/api/admin/users/${id}`, {
				headers: await authedTenantHeaders(page)
			});
		}
	});

	test('someone already deactivated is not advised to deactivate', async ({ page }) => {
		const ts = Date.now();
		const id = await createUser(page, `off-${ts}`);
		markMembershipJoined(id);
		try {
			const off = await page.request.patch(`${API_BASE}/api/admin/users/${id}`, {
				headers: await authedTenantHeaders(page),
				data: { is_active: false }
			});
			expect(off.ok()).toBeTruthy();
			await page.reload();
			const tableRow = page.locator('table tbody tr', { hasText: `e2e-bulk-off-${ts}` });
			await expect(tableRow.locator('.status-dot.deactivated')).toBeVisible();
			await page.route(`**/api/admin/users/${id}`, async (route) => {
				if (route.request().method() !== 'DELETE') {
					await route.continue();
					return;
				}
				await route.fulfill({
					status: 409,
					json: {
						detail: {
							code: 'user_delete_open_records',
							message: 'Open records still name this person.',
							params: { holds: { open_payment_runs: 1 } },
							references: {
								open_invoice_assignments: 0,
								pending_approval_steps: 0,
								active_workflow_approver_in: 0,
								open_records: { open_payment_runs: 1 }
							}
						}
					}
				});
			});
			await tableRow.getByRole('button', { name: 'Remove from workspace' }).click();
			await tableRow.getByRole('button', { name: 'Confirm' }).click();

			// The causes, without advice that has no button; Close has the focus.
			const dialog = page.getByRole('dialog', { name: 'Not removed' });
			await expect(dialog).toContainText(
				'still referenced by 1 unfinished payment run they created'
			);
			await expect(dialog).not.toContainText('instead');
			await expect(dialog.getByRole('button', { name: /Deactivate instead/ })).toHaveCount(0);
			await expect(dialog.getByRole('button', { name: 'Close' })).toBeFocused();
		} finally {
			await page.unroute(`**/api/admin/users/${id}`);
			await page.request.delete(`${API_BASE}/api/admin/users/${id}`, {
				headers: await authedTenantHeaders(page)
			});
		}
	});

	test('partial: blocked users stay; deletable users go through', async ({ page }) => {
		const ts = Date.now();
		const blocked = await createUser(page, `mix-${ts}-blocked`);
		const deletable = await createUser(page, `mix-${ts}-deletable`);

		// Stash + clobber an open invoice's assigned_to_id so `blocked`
		// is referenced.
		const invRow = JSON.parse(
			tenantPsql(
				"SELECT json_build_object('id', id::text, 'orig', assigned_to_id::text) "
					+ "FROM invoices WHERE status='new' LIMIT 1"
			)
		) as { id: string; orig: string | null };
		tenantPsql(`UPDATE invoices SET assigned_to_id='${blocked}' WHERE id='${invRow.id}'`);

		try {
			const headers = await authedTenantHeaders(page);
			const resp = await page.request.post(`${API_BASE}/api/admin/users/bulk-delete`, {
				headers,
				data: { user_ids: [blocked, deletable] }
			});
			expect(resp.status()).toBe(200);
			const body = (await resp.json()) as {
				deleted: string[];
				failed: Array<{
					user_id: string;
					reason: string;
					references: {
						open_invoice_assignments: number;
						pending_approval_steps: number;
						active_workflow_approver_in: number;
					} | null;
				}>;
			};
			expect(body.deleted).toEqual([deletable]);
			expect(body.failed.length).toBe(1);
			expect(body.failed[0].user_id).toBe(blocked);
			expect(body.failed[0].reason).toBe('blocked');
			expect(body.failed[0].references?.open_invoice_assignments).toBeGreaterThanOrEqual(1);
		} finally {
			const restore = invRow.orig
				? `UPDATE invoices SET assigned_to_id='${invRow.orig}' WHERE id='${invRow.id}'`
				: `UPDATE invoices SET assigned_to_id=NULL WHERE id='${invRow.id}'`;
			tenantPsql(restore);
			// Clean up the blocked user (now deletable since the reference is gone).
			await page.request.delete(`${API_BASE}/api/admin/users/${blocked}`, {
				headers: await authedTenantHeaders(page)
			});
		}
	});

	test('refusing to delete self: passing own id returns "self" failure', async ({ page }) => {
		const headers = await authedTenantHeaders(page);
		const me = (
			(await (
				await page.request.get(`${API_BASE}/api/auth/me`, {
					headers
				})
			).json()) as { id: string }
		).id;

		const resp = await page.request.post(`${API_BASE}/api/admin/users/bulk-delete`, {
			headers,
			data: { user_ids: [me] }
		});
		expect(resp.status()).toBe(200);
		const body = (await resp.json()) as {
			deleted: string[];
			failed: Array<{ user_id: string; reason: string }>;
		};
		expect(body.deleted).toEqual([]);
		expect(body.failed[0]?.reason).toBe('self');
	});
});

/**
 * The refusal's "show these" link (decisions §819), against the real server:
 * a person who entered two open invoices cannot be removed, the dialog links
 * to the invoice list filtered to exactly the records it counted, and the
 * list's chip says the filter is on and clears it.
 */
test.describe('/admin a refused removal links to the records that hold it', () => {
	test('Show these invoices lands on /invoices with the held_by chip and the counted rows', async ({
		page
	}) => {
		const ts = Date.now();
		const vendor = `E2E Held By ${ts}`;
		const id = await createUser(page, `heldby-${ts}`);
		markMembershipJoined(id);
		const numbers = [`HB-${ts}-1`, `HB-${ts}-2`];
		try {
			const headers = await authedTenantHeaders(page);
			for (const invoice_number of numbers) {
				const resp = await page.request.post(`${API_BASE}/api/invoices`, {
					headers,
					data: { vendor, invoice_number, amount: 100, currency: 'USD', status: 'new' }
				});
				expect(resp.ok()).toBe(true);
			}
			// The throwaway person "entered" both: an open invoice's uploader is
			// one of the actors whose removal it holds (`segregation_holds`).
			tenantPsql(`UPDATE invoices SET uploaded_by_id='${id}' WHERE vendor_name='${vendor}'`);

			await page.goto('/admin');
			const tableRow = page.locator('table tbody tr', { hasText: `e2e-bulk-heldby-${ts}` });
			const refused = page.waitForResponse(
				(r) => r.url().endsWith(`/api/admin/users/${id}`) && r.request().method() === 'DELETE'
			);
			await tableRow.getByRole('button', { name: 'Remove from workspace' }).click();
			await tableRow.getByRole('button', { name: 'Confirm' }).click();
			expect((await refused).status()).toBe(409);

			const dialog = page.getByRole('dialog', { name: 'Not removed' });
			await expect(dialog).toContainText('2 unpaid invoices they entered, changed or approved');
			const link = dialog.getByTestId('not-removed-show-open_invoices');
			await expect(link).toHaveText('Show these invoices');
			await expect(link).toHaveAttribute('href', `/invoices?held_by=${id}`);

			const listed = page.waitForResponse(
				(r) =>
					new URL(r.url()).pathname === '/api/invoices' &&
					new URL(r.url()).searchParams.get('held_by') === id
			);
			await link.click();
			await expect(page).toHaveURL(new RegExp(`/invoices\\?(.*&)?held_by=${id}`));
			expect((await listed).status()).toBe(200);

			const chip = page.getByTestId('held-by-filter');
			await expect(chip).toHaveText(/Holding a person's removal/);
			// It only ever clears, so it is no toggle (no aria-pressed) and its
			// name says so while keeping the visible words (WCAG 2.5.3).
			await expect(chip).not.toHaveAttribute('aria-pressed');
			await expect(chip).toHaveAccessibleName(/^Clear filter: Holding a person's removal/);
			// Exactly the records the refusal counted, and nothing else.
			const rows = page.locator('table tbody tr');
			await expect(rows).toHaveCount(2);
			for (const n of numbers) {
				await expect(page.locator('table tbody tr', { hasText: n })).toHaveCount(1);
			}

			// The chip clears the filter: gone from the URL and the next read.
			const unfiltered = page.waitForResponse(
				(r) =>
					new URL(r.url()).pathname === '/api/invoices' &&
					r.request().method() === 'GET' &&
					!new URL(r.url()).searchParams.has('held_by')
			);
			await chip.click();
			await unfiltered;
			await expect(page.getByTestId('held-by-filter')).toHaveCount(0);
			// Focus moves to the page heading, not to <body> (WCAG 2.4.3).
			await expect(page.locator('main h1, h1').first()).toBeFocused();
			await expect(page).not.toHaveURL(/held_by=/);
		} finally {
			deleteInvoicesWhere(`vendor_name='${vendor}'`);
			await page.request.delete(`${API_BASE}/api/admin/users/${id}`, {
				headers: await authedTenantHeaders(page)
			});
		}
	});
});
