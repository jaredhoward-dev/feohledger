import {
	API_BASE,
	authedTenantHeaders,
	deletePaymentRunsWhere,
	expect,
	firstPayableQueueInvoice,
	signInAndWait,
	tenantPsql,
	test
} from '../fixtures/helpers';

/** Patch org settings (admin-scoped). */
async function patchOrg(page: import('@playwright/test').Page, partial: object): Promise<void> {
	await page.request.patch(`${API_BASE}/api/organization`, {
		headers: await authedTenantHeaders(page),
		data: { settings: partial }
	});
}

/**
 * /payments — the AP user's pay-run daily journey through the Runs tab,
 * end to end:
 *
 *   a draft run exists → open the Runs tab → click the run row to open
 *   the detail modal → Execute → confirm the run flips draft → completed
 *   in the modal, the funded invoice flips approved → payment_scheduled,
 *   and the invoice has left the payment queue.
 *
 * The genuine gap this fills: `execute.spec.ts` drives the
 * queue → Review & Create Run → Create Draft → (auto-opened) modal → Execute
 * path and asserts statuses via the API. It never exercises the **Runs
 * tab → click a run row → open RunDetailModal → Execute** path, which is
 * how an operator returns to a draft they created earlier (or one a
 * colleague created) and funds it. `queue.spec.ts` stops short of
 * creating any run. This file owns the Runs-tab open-and-execute leg.
 *
 * The mock payment adapter settles synchronously, so by the time the
 * execute response lands the run is `completed`, the payment
 * `completed`, and the invoice `payment_scheduled`. Cleanup reverts via
 * direct SQL — executed runs are append-only by design (no void-run
 * endpoint) and `payment_scheduled` is an immutable invoice status the
 * PATCH endpoint refuses, mirroring `execute.spec.ts`.
 */

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

async function getInvoiceStatus(
	page: import('@playwright/test').Page,
	id: string
): Promise<string> {
	const resp = await page.request.get(`${API_BASE}/api/invoices/${id}`, {
		headers: await authedTenantHeaders(page)
	});
	return ((await resp.json()) as { status: string }).status;
}

async function createDraftRun(
	page: import('@playwright/test').Page,
	invoiceId: string,
	method = 'ach'
): Promise<string> {
	const resp = await page.request.post(`${API_BASE}/api/payments/runs`, {
		headers: await authedTenantHeaders(page),
		data: { items: [{ invoice_id: invoiceId, method }] }
	});
	expect(resp.status(), `POST /api/payments/runs: ${await resp.text()}`).toBe(201);
	const runId = ((await resp.json()) as { id: string }).id;
	expect(runId).toMatch(UUID_RE);
	return runId;
}

/** Hard-purge a run + its payments (no void-run API by design). */
function deletePaymentRun(runId: string): void {
	// Refuse rather than run `WHERE payment_run_id='undefined'`, which matches
	// nothing, succeeds, and hides whatever left the id unset.
	if (!UUID_RE.test(runId)) {
		throw new Error(`deletePaymentRun: not a run id: ${String(runId)}`);
	}
	deletePaymentRunsWhere(`id='${runId}'`);
}

/** Revert an invoice's status (payment_scheduled is immutable to PATCH). */
function resetInvoiceStatus(id: string, status: string): void {
	tenantPsql(`UPDATE invoices SET status='${status}' WHERE id='${id}'`);
}

// Drives the login UI explicitly — opt out of the worker's pre-signed-in
// storage-state default (per fixtures/helpers.ts).
test.use({ storageState: { cookies: [], origins: [] } });

test.describe('/payments pay-run daily journey (Runs tab)', () => {
	// The execute_payment_run maker-checker gate (SoD) blocks the same user
	// who created a run from also executing it. This daily-journey spec uses
	// a single admin session for both steps, so disable SoD for the test and
	// restore it afterwards. The explicit SoD tests live in run-cfo-signoff.spec.ts.
	test.beforeEach(async ({ page, tenantAdmin }) => {
		await signInAndWait(page, tenantAdmin);
		await patchOrg(page, { payments: { require_run_segregation: false } });
	});

	test.afterEach(async ({ page, tenantAdmin }) => {
		await signInAndWait(page, tenantAdmin);
		await patchOrg(page, { payments: { require_run_segregation: true } });
	});

	test('open a draft run from the Runs tab → Execute → run completed + invoice scheduled + leaves queue', async ({
		page,
		tenantAdmin
	}) => {
		// Sign in explicitly (deterministic — the auth store snapshots
		// loggedIn at module-eval time, so a worker's first navigation can
		// race the storage-state default and bounce to /login), then land on
		// the payments page and wait on the real authed signal (the tab bar).
		await signInAndWait(page, tenantAdmin);
		await page.goto('/payments');
		await expect(page.locator('.tab', { hasText: 'Queue' })).toBeVisible();

		// A row a run will accept — the queue lists blocked rows too, and
		// `items[0]` may be one (see `firstPayableQueueInvoice`).
		const target = await firstPayableQueueInvoice(page);
		const sourceStatus = target.status;

		let runId: string | null = null;
		try {
			// A draft run is waiting (created earlier / by a colleague).
			runId = await createDraftRun(page, target.id, 'ach');
			const shortId = runId.slice(0, 8);

			// 1. Open the Runs tab — wait on the real list fetch.
			const runsLoaded = page.waitForResponse(
				(r) =>
					r.url().includes('/api/payments/runs/') &&
					r.request().method() === 'GET' &&
					r.status() === 200
			);
			await page.locator('.tab', { hasText: 'Runs' }).click();
			await runsLoaded;

			// 2. The draft run is listed; its row badge reads "Draft" — the
			//    LABEL behind `RUN_STATUS_LABEL_KEYS.draft`, not the raw enum.
			//    Both run badges are keyed now; the English catalogue value is
			//    what renders in the default locale.
			const runRow = page
				.locator('table tbody tr', { hasText: shortId })
				.first();
			await expect(runRow).toBeVisible();
			await expect(runRow.locator('.badge')).toHaveText('Draft');

			// 3. Open the run detail from the row (RowLink → modal). The
			//    modal loads the run via GET /runs/{id}; wait on it.
			const runDetail = page.waitForResponse(
				(r) =>
					r.url().includes(`/api/payments/runs/${runId}`) &&
					r.request().method() === 'GET' &&
					r.status() === 200
			);
			await runRow
				.getByRole('button', { name: `View payment run ${shortId}` })
				.click();
			await runDetail;

			const modal = page.locator('div.modal[role="dialog"][aria-label="Payment run"]');
			await expect(modal).toBeVisible();
			await expect(modal.locator('.status-badge')).toHaveText('Draft');

			// 4. Execute. Two clicks: the first ARMS (the label changes to
			//    "Confirm execute · <amount>" — a real DOM signal, never a
			//    timer), the second moves the money. See `docs/followups.md`
			//    item 7 and `execute.spec.ts` for the dedicated arming guards.
			const executed = page.waitForResponse(
				(r) =>
					r.url().includes(`/api/payments/runs/${runId}/execute`) &&
					r.request().method() === 'POST' &&
					r.status() === 200
			);
			await modal.getByRole('button', { name: /^Execute/ }).click();
			const confirmExecute = modal.getByRole('button', { name: /^Confirm execute/ });
			await expect(confirmExecute).toBeVisible();
			await confirmExecute.click();
			const execResp = await executed;
			const execBody = (await execResp.json()) as {
				status: string;
				payments_completed: number;
			};
			expect(execBody.status).toBe('completed');
			expect(execBody.payments_completed).toBeGreaterThan(0);

			// 5. The modal reloads and the status badge now reads "Completed".
			await expect(modal.locator('.status-badge')).toHaveText('Completed', {
				timeout: 5_000
			});

			// 6. The invoice flipped approved → payment_scheduled.
			expect(await getInvoiceStatus(page, target.id)).toBe('payment_scheduled');

			// 7. UI truth: close the modal, return to the Queue tab, and
			//    confirm the funded invoice has left the payment queue.
			// The modal has both an ✕ icon (.close-btn) and a "Close"
			// footer button — target the icon unambiguously.
			await modal.locator('.close-btn').click();
			await expect(modal).toBeHidden();

			const queueReload = page.waitForResponse(
				(r) =>
					r.url().includes('/api/payments/queue') &&
					r.request().method() === 'GET' &&
					r.status() === 200
			);
			await page.locator('.tab', { hasText: 'Queue' }).click();
			await queueReload;

			await expect(
				page.locator('table tbody tr', { hasText: target.invoice_number })
			).toHaveCount(0);
		} finally {
			if (runId) deletePaymentRun(runId);
			resetInvoiceStatus(target.id, sourceStatus);
		}
	});
});

/**
 * The review step states what the run will do before it exists (decisions
 * §669, §675): its approval path (draft first, the CFO gate, who executes),
 * the net total for a named pay date, each row's rail from the vendor's own
 * details with the server's payee pre-check, and — once executed — how much
 * the ERP already knows and one download for every advice.
 */
test.describe('/payments review panel and executed-run follow-through', () => {
	test.beforeEach(async ({ page, tenantAdmin }) => {
		await signInAndWait(page, tenantAdmin);
	});

	test.afterEach(async ({ page, tenantAdmin }) => {
		await signInAndWait(page, tenantAdmin);
		await patchOrg(page, { payments: { require_run_segregation: true } });
	});

	test('the review panel states the path, the net total for its date, and the payee pre-check', async ({
		page
	}) => {
		await patchOrg(page, { payments: { require_run_segregation: true } });
		await page.goto('/payments');
		const target = await firstPayableQueueInvoice(page);
		const row = page.locator('table tbody tr', { hasText: target.invoice_number }).first();
		await expect(row).toBeVisible();
		await row.getByRole('checkbox').check();

		// P6: the bar's total is the net figure, for a named day.
		await expect(page.getByTestId('pay-bar-count')).toContainText('if paid on');

		const precheck = page.waitForResponse(
			(r) => r.url().includes('/api/payments/runs/precheck') && r.request().method() === 'POST'
		);
		await page.getByTestId('queue-review-create-run').click();
		expect((await precheck).status()).toBe(200);

		// P5: the path before the run exists — a draft first, then the
		// maker-checker line (segregation is on), and the CFO line or the
		// statement that none is needed.
		const policy = page.getByTestId('review-run-policy');
		await expect(policy.getByTestId('review-policy-draft')).toHaveText(
			'Creating the run stages a draft. No money moves yet.'
		);
		await expect(policy.getByTestId('review-policy-maker-checker')).toContainText(
			'Someone other than you must execute it'
		);
		await expect(
			policy.getByTestId('review-policy-cfo').or(policy.getByTestId('review-policy-cfo-none'))
		).toBeVisible();
		await expect(page.getByTestId('review-total')).toContainText('Total if paid on');

		// The row's rail is chosen for it (never blank), and a rail the payee
		// has no details for is named against the row.
		const method = page.getByTestId('review-method').first();
		await expect(method).not.toHaveValue('');
		await method.selectOption('check');
		// The page states exactly the server's verdict for that row and rail.
		const verdict = await page.request.post(`${API_BASE}/api/payments/runs/precheck`, {
			headers: await authedTenantHeaders(page),
			data: { items: [{ invoice_id: target.id, method: 'check' }] }
		});
		const [{ gap }] = ((await verdict.json()) as { items: { gap: string | null }[] }).items;
		if (gap) {
			await expect(page.getByTestId('review-rail-gap').first()).toBeVisible();
			await expect(page.getByTestId('review-precheck')).toBeVisible();
		} else {
			await expect(page.getByTestId('review-rail-gap')).toHaveCount(0);
		}
	});

	test('an executed run keeps its ERP-sync retry and offers one remittance download', async ({
		page
	}) => {
		await patchOrg(page, { payments: { require_run_segregation: false } });
		await page.goto('/payments');
		const target = await firstPayableQueueInvoice(page);
		let runId: string | null = null;
		try {
			runId = await createDraftRun(page, target.id, 'ach');
			const exec = await page.request.post(`${API_BASE}/api/payments/runs/${runId}/execute`, {
				headers: await authedTenantHeaders(page)
			});
			expect(exec.status(), await exec.text()).toBe(200);

			const shortId = runId.slice(0, 8);
			const runsLoaded = page.waitForResponse(
				(r) =>
					r.url().includes('/api/payments/runs/') &&
					r.request().method() === 'GET' &&
					r.status() === 200
			);
			await page.locator('.tab', { hasText: 'Runs' }).click();
			await runsLoaded;
			const runRow = page.locator('table tbody tr', { hasText: shortId }).first();
			// A settled run keeps the retry: an invoice's `paid` lands before the
			// ERP write-back, so it never proves the write-back did.
			await expect(
				runRow.getByRole('button', { name: `Retry recording in accounting system — payment run ${shortId}` })
			).toBeVisible();
			await runRow.getByRole('button', { name: `View payment run ${shortId}` }).click();
			const dialog = page.getByRole('dialog');
			const download = page.waitForEvent('download');
			await dialog.getByTestId('run-remittance-download').click();
			expect((await download).suggestedFilename()).toBe(`remittance-run-${shortId}.zip`);
		} finally {
			if (runId) deletePaymentRun(runId);
			resetInvoiceStatus(target.id, target.status);
		}
	});
});
