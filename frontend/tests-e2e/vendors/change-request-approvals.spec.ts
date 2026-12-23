import {
	API_BASE,
	authedTenantHeaders,
	deleteVendorsWhere,
	expect,
	tenantHeaders,
	tenantPsql,
	test
} from '../fixtures/helpers';

/**
 * `/vendors/change-requests` — the UI half of the vendor bank/tax dual-control
 * (BEC / bank-redirect) gate.
 *
 * The backend gate has shipped for a while: `POST /api/vendors/{id}/bank-change`
 * STAGES a `VendorChangeRequest` instead of applying it, and a SECOND user
 * holding `vendor.bank_change.approve` applies it. But there was no UI for the
 * queue, so `/vendors` staged a change, toasted "submitted for approval", and
 * left the reviewer with nowhere to go — vendor banking could not be updated
 * through the app at all. This spec locks the whole loop through the UI:
 *
 *   1. Saving bank details on /vendors does NOT mutate the vendor.
 *   2. The staged request shows up in the approval queue, reachable from
 *      /vendors itself (the discoverability half of the fix).
 *   3. The PROPOSER cannot approve it — the row says so and the Approve button
 *      is disabled — and the API 403s the proposer even if the button were
 *      reached (segregation of duties; the UI is not the gate).
 *   4. A SECOND approver can approve from the queue, and only THEN do the
 *      vendor's live bank details change.
 *
 * Identity model: the per-worker fixtures give each tenant a distinct admin and
 * ap_manager (`demo+admin@e2eN.localhost` / `demo+manager@…`), both holding
 * `vendor.bank_change.approve` by the system-role default map — so a genuine
 * second approver exists without provisioning one. The manager's JWT is minted
 * once via the API and injected into localStorage rather than driving the login
 * form again (the login route is rate-limited per IP; the CFO-approval spec
 * established this pattern).
 */

interface VendorResp {
	id: string;
	name: string;
	bank_details: {
		counterparty_id?: string | null;
		account_last4?: string | null;
		bank_name?: string | null;
	} | null;
}

const ORIGINAL_BANK = 'Original Bank e2e';
const PROPOSED_BANK = 'Redirected Bank e2e';

// Resolved once per test. The slug is derived from the page's OWN origin
// (`<slug>.localhost`) and threaded explicitly into both the API headers and
// `tenantPsql`, so the JWT and the psql connection can never target different
// tenant DBs (the same care `bank-change-fraud-controls.spec.ts` takes — a
// staged row going missing is very hard to read as a tenant mismatch).
let H: Record<string, string>;
let SLUG: string;

function slugFromPage(page: import('@playwright/test').Page): string {
	return new URL(page.url()).hostname.split('.')[0];
}

async function roleToken(
	page: import('@playwright/test').Page,
	creds: { email: string; password: string }
): Promise<string> {
	const res = await page.request.post(`${API_BASE}/api/auth/login`, {
		headers: { 'X-Tenant-Slug': SLUG },
		data: { email: creds.email, password: creds.password }
	});
	expect(res.status(), 'second-approver login should succeed').toBe(200);
	const body = (await res.json()) as { access_token?: string; token?: string };
	const token = body.access_token ?? body.token;
	expect(token, 'login returned a token').toBeTruthy();
	return token as string;
}

/** An already-onboarded vendor carrying an "original" account on file.
 *  `POST /api/vendors` stages any submitted `bank_details` rather than applying
 *  them (the same dual-control gate), so the baseline is written straight to
 *  the row — that's setup, not the mutation under test. No `counterparty_id`,
 *  so the row action reads "Bank" rather than "Bank ✓". */
async function createVendorWithBank(
	page: import('@playwright/test').Page,
	name: string
): Promise<VendorResp> {
	const resp = await page.request.post(`${API_BASE}/api/vendors`, {
		headers: H,
		data: { name }
	});
	expect(resp.status(), `create vendor ${name}`).toBe(201);
	const vendor = (await resp.json()) as VendorResp;
	const json = JSON.stringify({ bank_name: ORIGINAL_BANK, account_last4: '2222' }).replace(
		/'/g,
		"''"
	);
	tenantPsql(`UPDATE vendors SET bank_details='${json}'::jsonb WHERE id='${vendor.id}'`, SLUG);
	return vendor;
}

async function getVendor(
	page: import('@playwright/test').Page,
	id: string,
	headers: Record<string, string> = H
): Promise<VendorResp> {
	const resp = await page.request.get(`${API_BASE}/api/vendors/${id}`, { headers });
	expect(resp.status()).toBe(200);
	return (await resp.json()) as VendorResp;
}

function cleanupVendor(vendorId: string): void {
	// audit_log is append-only (immutable trigger) and PII-free — deliberately
	// left in place. Everything FK'd to the vendor goes first.
	try {
		deleteVendorsWhere(`id='${vendorId}'`, SLUG);
	} catch {
		/* best-effort */
	}
}

test.describe('/vendors/change-requests — dual-control bank-change approvals', () => {
	test.beforeEach(async ({ page }) => {
		await page.goto('/vendors');
		SLUG = slugFromPage(page);
		H = await authedTenantHeaders(page, SLUG);
	});

	test('the queue is reachable from the vendors page', async ({ page }) => {
		// The discoverability half: /vendors stages the change, so it has to say
		// where the change went. Without this link the gate is unreachable.
		// Anchored at the start: the link carries the queue's pending count
		// ("… 2 pending") whenever other specs have left changes staged.
		await page.getByRole('link', { name: /^Vendor change approvals( \d+ pending)?$/ }).click();
		await expect(page).toHaveURL(/\/vendors\/change-requests\/?$/);
		await expect(
			page.getByRole('heading', { name: 'Vendor Change Approvals' })
		).toBeVisible();
	});

	test('the status filter round-trips through the URL', async ({ page }) => {
		// A reload or a link shared with a second approver must land on the
		// same filter, like every other list page's `?status=`.
		await page.goto('/vendors/change-requests?status=rejected');
		await expect(page.getByRole('button', { name: /^Rejected/ })).toHaveAttribute(
			'aria-pressed',
			'true'
		);

		await page.getByRole('button', { name: /^Approved/ }).click();
		await expect(page).toHaveURL(/[?&]status=approved\b/);
		await page.reload();
		await expect(page.getByRole('button', { name: /^Approved/ })).toHaveAttribute(
			'aria-pressed',
			'true'
		);

		// The default (Pending) is left out of the URL.
		await page.getByRole('button', { name: /^Pending/ }).click();
		await expect(page).not.toHaveURL(/[?&]status=/);
	});

	test('a staged bank change only applies after a SECOND approver signs it off', async ({
		page,
		tenantManager
	}) => {
		const vendorName = `Dual-Control Co ${Date.now()}`;
		const vendor = await createVendorWithBank(page, vendorName);
		try {
			// ---- 1. Stage the change through the real /vendors UI ------------
			await page.goto('/vendors');
			await page.getByRole('textbox', { name: 'Search vendors' }).fill(vendorName);
			const vendorRow = page.locator('tr', { hasText: vendorName });
			await expect(vendorRow).toBeVisible();
			await vendorRow
				.getByRole('button', { name: `Bank for ${vendorName}`, exact: true })
				.click();

			const bankModal = page.getByRole('dialog', { name: 'Vendor bank counterparty' });
			await expect(bankModal).toBeVisible();
			// The dialog states the dual-control rule up front.
			await expect(bankModal).toContainText('second approver');
			await bankModal.getByLabel('Bank name').fill(PROPOSED_BANK);
			// The full new account, as a bookkeeper has it (finding F11) — the
			// queue and the vendor afterwards show only its last 4.
			await bankModal.getByLabel('Destination bank country').selectOption('US');
			await bankModal.getByLabel('Routing number (ACH)').fill('021000021');
			await bankModal.getByLabel('Account number').fill('12348888');
			await bankModal.getByRole('button', { name: 'Save' }).click();

			// The toast names the queue the request landed in.
			await expect(
				page.locator('.toast', { hasText: 'Bank-detail change submitted' })
			).toBeVisible();
			await expect(page.locator('.toast.error')).toHaveCount(0);

			// ---- 2. The live vendor is UNTOUCHED -----------------------------
			const staged = await getVendor(page, vendor.id);
			expect(staged.bank_details?.bank_name).toBe(ORIGINAL_BANK);

			// ---- 3. The request is in the queue, and the PROPOSER can't approve
			await page.goto('/vendors/change-requests');
			const queueRow = page.locator('tr[data-testid="change-request-row"]', {
				hasText: vendorName
			});
			await expect(queueRow).toBeVisible();
			// The queue list masks the proposed value — last-4 only, never a full
			// account number.
			await expect(queueRow).toContainText('8888');
			await expect(queueRow).toContainText('Pending');
			// Segregation of duties, said on the row — in the server's own words, from
			// the row's `approve_refusal` verdict — rather than as a button that can
			// only fail.
			await expect(queueRow).toContainText('You cannot approve a vendor change you requested.');
			await expect(queueRow.getByRole('button', { name: 'Approve', exact: true })).toBeDisabled();

			// …and the server refuses the proposer regardless — the UI is not the
			// gate, it just declines to offer an action that cannot succeed.
			const requestId = tenantPsql(
				`SELECT id FROM vendor_change_requests WHERE vendor_id='${vendor.id}' ` +
					`AND status='pending' ORDER BY created_at DESC LIMIT 1`,
				SLUG
			)
				.split('\n')
				.map((l) => l.trim())
				.filter(Boolean)[0]!;
			expect(requestId).toMatch(/[0-9a-f-]{36}/);
			const selfApprove = await page.request.post(
				`${API_BASE}/api/vendors/change-requests/${requestId}/approve`,
				{ headers: H }
			);
			expect(selfApprove.status(), 'the proposer must not be able to approve').toBe(403);

			// Still pending, still unapplied.
			expect((await getVendor(page, vendor.id)).bank_details?.bank_name).toBe(ORIGINAL_BANK);

			// ---- 4. A SECOND approver signs it off from the queue -------------
			const managerToken = await roleToken(page, tenantManager);
			await page.evaluate((t) => localStorage.setItem('auth_token', t), managerToken);
			await page.goto('/vendors/change-requests');

			const mgrRow = page.locator('tr[data-testid="change-request-row"]', {
				hasText: vendorName
			});
			await expect(mgrRow).toBeVisible();
			await expect(mgrRow).not.toContainText('You requested this');

			const approve = mgrRow.getByRole('button', { name: 'Approve', exact: true });
			await expect(approve).toBeEnabled();
			// Only one commit is ever armed: arm Reject, then one click on
			// Approve must retract Reject as it arms itself, or a row would
			// hold two armed red buttons side by side.
			await mgrRow.getByRole('button', { name: /^Reject for / }).click();
			await expect(mgrRow.getByRole('button', { name: 'Confirm reject' })).toBeVisible();

			// Armed two-click confirm — this is the click that redirects where
			// money goes, so one stray click must not commit it.
			await approve.click();
			const confirm = mgrRow.getByRole('button', { name: 'Confirm approve' });
			await expect(confirm).toBeVisible();
			await expect(mgrRow.getByRole('button', { name: 'Confirm reject' })).toHaveCount(0);
			await expect(mgrRow.getByRole('button', { name: /^Reject for / })).toBeVisible();
			await expect(mgrRow.locator('button.armed')).toHaveCount(1);
			await confirm.click();

			await expect(page.locator('.toast', { hasText: 'Change approved' })).toBeVisible();
			// The row leaves the Pending view once decided.
			await expect(
				page.locator('tr[data-testid="change-request-row"]', { hasText: vendorName })
			).toHaveCount(0);

			// ---- 5. ONLY NOW do the vendor's live bank details change ---------
			const mgrHeaders = tenantHeaders(managerToken, SLUG);
			const applied = await getVendor(page, vendor.id, mgrHeaders);
			expect(applied.bank_details?.bank_name).toBe(PROPOSED_BANK);
			expect(applied.bank_details?.account_last4).toBe('8888');
		} finally {
			cleanupVendor(vendor.id);
		}
	});
});

/** A pending portal-staged bank change, served by route stubs so the shard's
 *  tenant needs no real request. */
const STUB_REQUEST = {
	id: '00000000-0000-4000-8000-000000000671',
	vendor_id: '00000000-0000-4000-8000-000000000672',
	vendor_name: 'Message Fixture Supplies',
	change_type: 'bank_details',
	status: 'pending',
	proposed_value: { bank_details: { bank_name: 'Fixture Bank', account_last4: '8888' } },
	requested_by_vendor_user_id: '00000000-0000-4000-8000-000000000673',
	requested_by_user_id: null,
	reviewed_by_user_id: null,
	reviewed_at: null,
	review_note: null,
	supplier_message: null,
	created_at: '2026-11-01T09:00:00Z',
	approve_refusal: null
};

test.describe('/vendors/change-requests — internal note vs message to the supplier', () => {
	test('the reviewer writes them in separate, labelled fields and both are sent', async ({
		page
	}) => {
		// The internal note is never shown to the supplier; the message is
		// emailed and shown in their portal. The modal must say which is which.
		await page.route(
			(url) => url.pathname === '/api/vendors/change-requests',
			(route) =>
				route.fulfill({ json: { items: [STUB_REQUEST], total: 1, page: 1, page_size: 25 } })
		);
		await page.route(
			(url) => url.pathname === `/api/vendors/${STUB_REQUEST.vendor_id}/change-requests`,
			(route) => route.fulfill({ json: [STUB_REQUEST] })
		);
		let posted: Record<string, unknown> | null = null;
		await page.route(
			(url) => url.pathname === `/api/vendors/change-requests/${STUB_REQUEST.id}/reject`,
			async (route) => {
				posted = route.request().postDataJSON() as Record<string, unknown>;
				await route.fulfill({
					json: { ...STUB_REQUEST, status: 'rejected', ...posted }
				});
			}
		);

		await page.goto('/vendors/change-requests');
		await page
			.getByRole('button', {
				name: /^Review the bank details change for Message Fixture Supplies$/i
			})
			.click();
		const dialog = page.getByRole('dialog');
		await expect(dialog).toBeVisible();

		const internal = dialog.getByLabel('Internal note (optional, never shown to the supplier)');
		const message = dialog.getByLabel('Message to the supplier (they will see this)');
		await expect(internal).toBeVisible();
		await expect(message).toBeVisible();
		await expect(message).toHaveAccessibleDescription(/Emailed to the supplier/);

		await internal.fill('Caller ID did not match the number on file.');
		await message.fill('Please send a bank letter on letterhead.');
		await dialog.getByRole('button', { name: 'Reject', exact: true }).click();
		await dialog.getByRole('button', { name: 'Confirm reject' }).click();

		await expect(page.locator('.toast', { hasText: 'Change rejected' })).toBeVisible();
		expect(posted).toEqual({
			review_note: 'Caller ID did not match the number on file.',
			supplier_message: 'Please send a bank letter on letterhead.'
		});
	});
});

test.describe('/vendors/change-requests — a request moved by a vendor merge', () => {
	const MOVED = {
		...STUB_REQUEST,
		vendor_name: 'Merged Fixture Ltd',
		raised_for_vendor_id: '00000000-0000-4000-8000-000000000889',
		raised_for_vendor_name: 'Merged Fixture Corp'
	};

	test('the row and the detail name the vendor it was raised for', async ({ page }) => {
		await page.route(
			(url) => url.pathname === '/api/vendors/change-requests',
			(route) => route.fulfill({ json: { items: [MOVED], total: 1, page: 1, page_size: 25 } })
		);
		await page.route(
			(url) => url.pathname === `/api/vendors/${MOVED.vendor_id}/change-requests`,
			(route) => route.fulfill({ json: [MOVED] })
		);
		let posted: Record<string, unknown> | null = null;
		await page.route(
			(url) => url.pathname === `/api/vendors/change-requests/${MOVED.id}/approve`,
			async (route) => {
				posted = route.request().postDataJSON() as Record<string, unknown>;
				// What the server answers when a merge moved it after the page loaded.
				await route.fulfill({
					status: 409,
					json: { detail: { code: 'vendor_change_vendor_merged', message: 'moved', params: {} } }
				});
			}
		);

		await page.goto('/vendors/change-requests');
		await expect(page.getByTestId('raised-for')).toHaveText(
			'Raised for Merged Fixture Corp, since merged'
		);
		await page
			.getByRole('button', { name: /^Review the bank details change for Merged Fixture Ltd$/i })
			.click();
		const dialog = page.getByRole('dialog');
		await expect(dialog.getByTestId('raised-for-detail')).toHaveText(
			/raised for Merged Fixture Corp.*merged into Merged Fixture Ltd\.\s+Approving it replaces the details held for Merged Fixture Ltd\./
		);

		// Approve sends the vendor on screen; a refusal closes the stale detail.
		await dialog.getByRole('button', { name: 'Approve', exact: true }).click();
		await dialog.getByRole('button', { name: 'Confirm approve' }).click();
		await expect(
			page.locator('.toast', { hasText: 'This request has moved to another vendor' })
		).toBeVisible();
		expect(posted).toEqual({ vendor_id: MOVED.vendor_id });
		await expect(dialog).toHaveCount(0);
	});

	test('a request still on its own vendor says nothing', async ({ page }) => {
		const own = { ...MOVED, raised_for_vendor_id: MOVED.vendor_id };
		await page.route(
			(url) => url.pathname === '/api/vendors/change-requests',
			(route) => route.fulfill({ json: { items: [own], total: 1, page: 1, page_size: 25 } })
		);
		await page.goto('/vendors/change-requests');
		await expect(page.getByTestId('change-request-row')).toHaveCount(1);
		await expect(page.getByTestId('raised-for')).toHaveCount(0);
	});
});
