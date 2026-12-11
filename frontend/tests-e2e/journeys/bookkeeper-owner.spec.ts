import { createHmac, randomUUID } from 'node:crypto';

import type { Browser, BrowserContext, Locator, Page } from '@playwright/test';

import {
	API_BASE,
	TENANT_ROOT_URL,
	controlPsql,
	deleteInvoicesWhere,
	expect,
	signIn,
	tenantBase,
	tenantPsql,
	test
} from '../fixtures/helpers';
import { SERVICES, skipUnlessReachable } from '../fixtures/services';
import { expectUsable } from '../fixtures/usable';
import { FAKE_ERP_BASE, connectOAuthThroughPanel } from '../erp/helpers';
import { awaitEmail, inboxIds } from '../day-one/fixtures';

/**
 * The customer's whole path, end to end, through the real UI (production
 * sandbox findings F01-F18, 2026-12-06).
 *
 * Every feature below has its own spec. None of them walks from one to the
 * next, so a dead end BETWEEN two steps shipped: a bill whose read failed and
 * was keyed by hand could never be submitted, a duplicate was shown nowhere
 * near where it happened, the dashboard counted failed and duplicate bills,
 * and the approver panel contradicted itself. This suite is that walk, as the
 * target customer makes it:
 *
 *   - the BOOKKEEPER (a small US bookkeeping firm, entering and coding bills
 *     for a client; the tenant admin here) and
 *   - the client's OWNER (approves, from the approval email, usually on a
 *     phone; the tenant CFO here — a different person with approval rights),
 *   - a second person at the firm (the AP manager) for the bank-change
 *     sign-off, and the SUPPLIER on the portal.
 *
 * One ordered story, one test per chapter, each person in their own browser
 * context the whole way. A step that is broken on `main` today is a
 * `test.fixme` naming the finding, the branch fixing it and its
 * `docs/followups.md` entry: when the fix lands, removing the `fixme` is the
 * proof. Nothing here waits on time — every wait is a DOM state, a response,
 * a delivered email or a status the server reports.
 *
 * Two widths: the `phone` (390×844) and `laptop` (1280×800) projects in
 * `playwright.config.ts` each run this whole story, and `expectUsable`
 * (`fixtures/usable.ts`) asserts, on the key control of each step, that it is
 * in the viewport and nothing is drawn over it — F10 was the PDF preview
 * covering Save and Approve on a phone, and a timed-out click does not say so.
 * The path is the same at both widths today; a step that differs by viewport
 * branches on `test.info().project.name` and asserts on both sides.
 *
 * Services: Mailpit (the approval and invitation emails), fake-erp (QuickBooks
 * Online), MinIO (uploads), and a backend started with
 * `FEOH_EMAIL_PROVIDER=smtp`, `FEOH_ERP_STATUS_SYNC_ENABLED=true` and an
 * intake domain (`FEOH_EMAIL_INTAKE_DOMAIN`). CI runs it in the `erp-e2e` job,
 * which starts all of them; `tests-e2e/README.md` § The journey suite has the
 * local commands. Without them it skips, saying which is missing.
 */

const MAILPIT = 'http://localhost:8025';
/** fake-erp's QuickBooks company, and the vendor this client's bills are
 *  posted against: it exists in QuickBooks, as the client's vendors do. */
const QBO_REALM = 'fake-realm-1';
const QBO_VENDOR = 'Fake ERP Vendor B';
/** backend/.env.development's FEOH_ERP_QBO_WEBHOOK_VERIFIER_TOKEN. */
const QBO_VERIFIER = process.env.E2E_QBO_WEBHOOK_VERIFIER_TOKEN ?? 'dev-qbo-webhook-verifier';

const RUN = `${Date.now().toString(36)}`.toUpperCase();
const SUPPLIER_EMAIL = `supplier-${RUN.toLowerCase()}@vendor-b.example.test`;
const SUPPLIER_PASSWORD = `Journey-Supplier-${RUN}-9`;

/** A scanned bill, as a photo or PDF arrives. The mock reader fills its fields;
 *  a name carrying `mock-unreadable` makes it fail, as an unreadable scan does
 *  under a real provider (backend `mock_adapter.UNREADABLE_FILE_MARKER`). */
function pdf(name: string) {
	return { name, mimeType: 'application/pdf', buffer: Buffer.from(`%PDF-1.4 journey ${name}`) };
}

let bookkeeper: Page;
let owner: Page;
let reviewer: Page;
let supplier: Page;
const contexts: BrowserContext[] = [];
let slug = '';
let ownerEmail = '';
let ownerName = '';

// Carried from chapter to chapter.
const created = new Set<string>();
let emailedId = '';
let emailedNumber = '';
let billId = '';
let billNumber = '';
let unreadableId = '';
let qboBillId = '';
let vendorId = '';
let duplicateId = '';
let totalBeforeDuplicate = '';

test.describe.configure({ mode: 'serial' });

async function person(browser: Browser) {
	// A context built by hand gets NOTHING from the project's `use` block: the
	// `page` fixture applies it, `browser.newContext` does not. The journey
	// shares contexts across its serial steps, so the phone and laptop profiles
	// (viewport, touch, user agent, locale) are passed through here by hand.
	// Without this both projects ran the whole story at Playwright's default
	// 1280×720 desktop context and `expectUsable` never saw a phone.
	const { viewport, userAgent, deviceScaleFactor, isMobile, hasTouch, locale, timezoneId } =
		test.info().project.use;
	const context = await browser.newContext({
		baseURL: tenantBase(slug),
		viewport,
		userAgent,
		deviceScaleFactor,
		isMobile,
		hasTouch,
		locale,
		timezoneId
	});
	contexts.push(context);
	const page = await context.newPage();
	expect(page.viewportSize(), `the journey runs at the ${test.info().project.name} width`).toEqual(
		viewport
	);
	return page;
}

async function headers(page: Page): Promise<Record<string, string>> {
	const token = await page.evaluate(() => localStorage.getItem('auth_token'));
	expect(token, 'signed in').toBeTruthy();
	return { Authorization: `Bearer ${token}`, 'X-Tenant-Slug': slug };
}

async function invoice(page: Page, id: string) {
	const resp = await page.request.get(`${API_BASE}/api/invoices/${id}`, {
		headers: await headers(page)
	});
	expect(resp.status()).toBe(200);
	return (await resp.json()) as {
		id: string;
		invoice_number: string;
		status: string;
		amount: string;
		vendor_id: string | null;
		warnings: { type: string; code?: string; message?: string }[];
	};
}

/** The invoice dialog, opened the way a link opens it. */
async function openInvoice(page: Page, id: string): Promise<Locator> {
	const verdict = page.waitForResponse(
		(r) => r.url().endsWith(`/api/invoices/${id}/review-actions`) && r.status() === 200
	);
	await page.goto(`/invoices?id=${id}`);
	await verdict;
	const modal = page.locator('div.modal[role="dialog"]');
	await expect(modal).toBeVisible();
	return modal;
}

/** Upload one file from the invoice list, as the bookkeeper does; returns the
 *  new invoice's id. */
async function upload(page: Page, file: ReturnType<typeof pdf>): Promise<string> {
	await page.goto('/invoices');
	const chooser = page.waitForEvent('filechooser');
	const uploadButton = page.getByRole('button', { name: '+ Upload Invoices' });
	await expectUsable(uploadButton, 'Upload Invoices');
	await uploadButton.click();
	const uploaded = page.waitForResponse(
		(r) => r.url().endsWith('/api/invoices/upload') && r.request().method() === 'POST'
	);
	await (await chooser).setFiles(file);
	const resp = await uploaded;
	expect(resp.status()).toBe(202);
	const id = ((await resp.json()) as { id: string }).id;
	created.add(id);
	return id;
}

/** The dashboard's money KPI, as the reader sees it. */
function totalKpi(page: Page): Locator {
	return page
		.locator('.kpi[data-kpi-state="value"]', {
			has: page.locator('.kpi-label', { hasText: /^Total (Amount|billed)/ })
		})
		.locator('.kpi-value');
}

/** The reviewer's Exceptions queue, searched to the bill's open fraud flags.
 *  Waits on the queue's own read, so an empty result is a real answer. */
async function openFraudFlags(): Promise<Locator> {
	const listed = reviewer.waitForResponse(
		(r) => new URL(r.url()).pathname === '/api/exceptions' && r.status() === 200
	);
	await reviewer.goto(`/exceptions?search=${encodeURIComponent(billNumber)}`);
	await listed;
	return reviewer
		.locator('table tbody tr', { hasText: 'Fraud Flag' })
		.filter({ hasText: billNumber })
		.filter({ has: reviewer.getByRole('button', { name: 'Resolve' }) });
}

async function resolveFlag(row: Locator): Promise<void> {
	await row.getByRole('button', { name: 'Resolve' }).click();
	const dialog = reviewer
		.getByRole('dialog')
		.filter({ has: reviewer.getByTestId('exception-resolve-form') });
	await dialog.locator('input[type="text"]').fill('Round figure confirmed with the supplier');
	const resolved = reviewer.waitForResponse(
		(r) => /\/api\/exceptions\/[^/]+\/resolve$/.test(r.url()) && r.request().method() === 'POST'
	);
	await dialog.getByRole('button', { name: 'Resolve', exact: true }).click();
	expect((await resolved).status()).toBe(200);
	await expect(dialog).toBeHidden();
}

/** Save the bill with nothing changed, which re-runs its checks as every
 *  save does. */
async function refreshBill(): Promise<void> {
	const resp = await bookkeeper.request.patch(`${API_BASE}/api/invoices/${billId}`, {
		headers: { ...(await headers(bookkeeper)), 'Content-Type': 'application/json' },
		data: {}
	});
	expect(resp.status()).toBe(200);
}

/** Intuit's signed CloudEvents webhook for one bill (decisions §295). */
async function deliverQboWebhook(page: Page, id: string): Promise<void> {
	const body = JSON.stringify([
		{
			specversion: '1.0',
			id: randomUUID(),
			source: 'intuit.journey',
			type: 'qbo.bill.updated.v1',
			time: new Date().toISOString(),
			intuitentityid: id,
			intuitaccountid: QBO_REALM,
			data: {}
		}
	]);
	const resp = await page.request.post(`${API_BASE}/api/erp/webhook/quickbooks`, {
		headers: {
			'Content-Type': 'application/json',
			'intuit-signature': createHmac('sha256', QBO_VERIFIER).update(body).digest('base64')
		},
		data: body
	});
	expect(resp.status()).toBe(204);
}

let creds: Record<'bookkeeper' | 'owner' | 'reviewer', { email: string; password: string }>;

test.beforeAll(async ({ browser, playwright, tenantSlug, tenantAdmin, tenantCfo, tenantManager }) => {
	await skipUnlessReachable(SERVICES.mailpit);
	await skipUnlessReachable(SERVICES.fakeErp);
	slug = tenantSlug;
	ownerEmail = tenantCfo.email;
	creds = { bookkeeper: tenantAdmin, owner: tenantCfo, reviewer: tenantManager };

	// The backend must run QuickBooks status sync (the paid-back webhook),
	// read off the admin sweep report with a plain API sign-in.
	const api = await playwright.request.newContext();
	const login = await api.post(`${API_BASE}/api/auth/login`, {
		headers: { 'X-Tenant-Slug': slug, 'Content-Type': 'application/json' },
		data: tenantAdmin
	});
	expect(login.ok(), `admin sign-in (${login.status()})`).toBe(true);
	const { access_token } = (await login.json()) as { access_token: string };
	const sweeps = await api.get(`${API_BASE}/api/health/sweeps`, {
		headers: { Authorization: `Bearer ${access_token}`, 'X-Tenant-Slug': slug }
	});
	// Read the status first: a refusal (a stale local seed's fixture account
	// that has not accepted the current Terms answers 403
	// `legal_acceptance_required`) has no `sweeps`, and reading it anyway fails
	// as a TypeError that names neither the status nor the reason.
	expect(sweeps.ok(), `admin sweep report (${sweeps.status()}): ${await sweeps.text()}`).toBe(true);
	const statusSync = ((await sweeps.json()) as { sweeps: { name: string; enabled: boolean }[] }).sweeps.some(
		(w) => w.name === 'erp-status-sync' && w.enabled
	);
	// The owner's name, as the approver pickers list them: the bookkeeper
	// assigns bills to the owner from step 3b, before the owner first signs in.
	const ownerLogin = await api.post(`${API_BASE}/api/auth/login`, {
		headers: { 'X-Tenant-Slug': slug, 'Content-Type': 'application/json' },
		data: tenantCfo
	});
	expect(ownerLogin.ok(), `owner sign-in (${ownerLogin.status()})`).toBe(true);
	const ownerToken = ((await ownerLogin.json()) as { access_token: string }).access_token;
	const me = await api.get(`${API_BASE}/api/auth/me`, {
		headers: { Authorization: `Bearer ${ownerToken}`, 'X-Tenant-Slug': slug }
	});
	ownerName = ((await me.json()) as { full_name: string }).full_name;
	expect(ownerName).toBeTruthy();
	await api.dispose();
	if (!statusSync) {
		const hint =
			'the journey needs a backend with FEOH_ERP_STATUS_SYNC_ENABLED=true, FEOH_EMAIL_PROVIDER=smtp and FEOH_EMAIL_INTAKE_DOMAIN set (tests-e2e/README.md § The journey suite)';
		if (process.env.FEOH_REQUIRE_INTEGRATION) throw new Error(hint);
		test.skip(true, hint);
	}

	// One browser context per person for the whole story; each signs in at
	// their first step.
	bookkeeper = await person(browser);
	owner = await person(browser);
	reviewer = await person(browser);
	supplier = await person(browser);
});

/** Sign `who` in, as they would at the start of their first step. */
async function signInAs(page: Page, who: keyof typeof creds): Promise<void> {
	await signIn(page, creds[who]);
	await page.waitForURL(TENANT_ROOT_URL);
}

test.afterAll(async () => {
	if (bookkeeper && slug) {
		const h = await headers(bookkeeper).catch(() => null);
		if (h) {
			// Other suites assume no ERP is configured on the tenant.
			await bookkeeper.request.post(`${API_BASE}/api/organization/erp/oauth/disconnect`, {
				headers: h
			});
			await bookkeeper.request.patch(`${API_BASE}/api/organization`, {
				headers: { ...h, 'Content-Type': 'application/json' },
				data: { settings: { erp: null } }
			});
		}
		if (created.size) {
			deleteInvoicesWhere(`id IN (${[...created].map((id) => `'${id}'`).join(',')})`, slug);
		}
		tenantPsql(`DELETE FROM vendor_users WHERE email = '${SUPPLIER_EMAIL}'`, slug);
		// Step 8c expects the supplier to be asked for a W-9, so a rerun on the
		// same tenant needs the vendor back without one on file.
		if (vendorId) {
			tenantPsql(
				`UPDATE vendors SET w9_file_key = NULL, w9_received_date = NULL WHERE id = '${vendorId}'`,
				slug
			);
		}
	}
	for (const context of contexts) await context.close();
});

test('1. the bookkeeper signs in to the client workspace and the dashboard loads', async () => {
	await signInAs(bookkeeper, 'bookkeeper');
	await expect(totalKpi(bookkeeper)).toBeVisible();
	await expect(bookkeeper.getByTestId('dashboard-error')).toHaveCount(0);
});

test('setup: the bookkeeper connects the client QuickBooks company', async () => {
	await connectOAuthThroughPanel(bookkeeper, {
		provider: 'quickbooks_online',
		label: 'QuickBooks Online',
		consentPath: '/qbo/oauth2/authorize',
		company: QBO_REALM
	});
	// The client's vendors and chart come from QuickBooks: a bill is posted
	// against the vendor and account QuickBooks already has.
	const h = await headers(bookkeeper);
	expect((await bookkeeper.request.post(`${API_BASE}/api/vendors/sync-erp`, { headers: h })).status()).toBe(200);
	expect((await bookkeeper.request.post(`${API_BASE}/api/gl-accounts/sync-erp`, { headers: h })).status()).toBe(200);
});

test('2a. a bill arrives by email at the client intake address and is read', async () => {
	await bookkeeper.goto('/organization?section=email-intake');
	const panel = bookkeeper.locator('section.card', {
		has: bookkeeper.getByRole('heading', { name: 'Email Intake' })
	});
	const address = panel.getByTestId('email-intake-address');
	const unprovisioned = panel.getByTestId('email-intake-unprovisioned');
	await expect(address.or(unprovisioned)).toBeVisible();
	if (await unprovisioned.isVisible()) {
		await panel.getByRole('button', { name: /Create intake address/ }).click();
	}
	await expect(address).toHaveText(/^invoices\+[A-Za-z0-9_-]+@/);
	const to = (await address.textContent())!.trim();

	// The supplier's mail reaches our inbound webhook through the mail
	// provider; locally that is the `generic` adapter (backend/docs/email-intake.md).
	const before = Number(
		tenantPsql(`SELECT count(*) FROM invoices WHERE uploaded_by_id IS NULL`, slug).trim()
	);
	const sent = await bookkeeper.request.post(`${API_BASE}/api/email-intake/inbound/generic`, {
		data: {
			to,
			from: 'billing@vendor-b.example.test',
			subject: `Invoice from ${QBO_VENDOR}`,
			message_id: `<journey-${RUN}@vendor-b.example.test>`,
			attachments: [
				{
					filename: `emailed-bill-${RUN}.pdf`,
					content_type: 'application/pdf',
					content_base64: pdf('emailed').buffer.toString('base64')
				}
			]
		}
	});
	expect(sent.status()).toBe(200);
	// The response is deliberately opaque; the bill appearing is the signal.
	await expect
		.poll(() =>
			Number(tenantPsql(`SELECT count(*) FROM invoices WHERE uploaded_by_id IS NULL`, slug).trim())
		)
		.toBeGreaterThan(before);
	emailedId = tenantPsql(
		`SELECT id FROM invoices WHERE file_key LIKE '%emailed-bill-${RUN}.pdf'`,
		slug
	).trim();
	expect(emailedId).toMatch(/^[0-9a-f-]{36}$/);
	created.add(emailedId);
	// Opened once read, as from the queue: a dialog opened mid-read keeps an
	// empty title after the read lands (docs/known-issues.md, "The invoice
	// dialog's title stays empty...").
	await expect.poll(async () => (await invoice(bookkeeper, emailedId)).status).toBe(
		'ready_for_review'
	);

	const modal = await openInvoice(bookkeeper, emailedId);
	await expect(modal.getByTestId('invoice-modal-status')).toHaveValue('Ready for Review');
	emailedNumber = (await invoice(bookkeeper, emailedId)).invoice_number;
	await expect(modal.locator('header h2')).toContainText(emailedNumber);
});

test('2b. a bill photographed or scanned is uploaded and read', async () => {
	billId = await upload(bookkeeper, pdf(`scanned-bill-${RUN}.pdf`));
	await expect
		.poll(async () => (await invoice(bookkeeper, billId)).status)
		.toBe('ready_for_review');
	const read = await invoice(bookkeeper, billId);
	billNumber = read.invoice_number;
	const row = bookkeeper.locator('table tbody tr', { hasText: billNumber });
	await expect(row.locator('.badge')).toHaveText('Ready for Review');
	await expect(row).toContainText('$1,500.00');
});

test('3a. a bill the AI cannot read lands in Failed and says so', async () => {
	unreadableId = await upload(bookkeeper, pdf(`mock-unreadable-${RUN}.pdf`));
	await expect.poll(async () => (await invoice(bookkeeper, unreadableId)).status).toBe('failed');
	const modal = await openInvoice(bookkeeper, unreadableId);
	await expect(modal.getByTestId('invoice-modal-status')).toHaveValue('Failed');

	await bookkeeper.goto('/exceptions');
	await expect(
		bookkeeper.locator('table tbody tr', { hasText: /Extraction failed/i }).first()
	).toBeVisible();
});

// F02: the save used to go through and leave the bill `failed` for good (the
// status is read-only and Submit for review starts from a draft only). The save
// that keys it now takes it to draft and the dialog offers Submit (decisions
// §697).
test('3b. the bookkeeper keys the unreadable bill by hand and submits it for approval (F02)', async () => {
	const modal = await openInvoice(bookkeeper, unreadableId);
	const number = `HAND-${RUN}`;
	await modal.locator('label', { hasText: /^Vendor/ }).locator('input').first().fill(QBO_VENDOR);
	await modal.locator('label', { hasText: 'Invoice #' }).locator('input').fill(number);
	await modal.locator('label', { hasText: /^Amount/ }).locator('input').fill('896.17');
	await modal.locator('label', { hasText: 'Due Date' }).locator('input').fill('2027-01-04');
	const saved = bookkeeper.waitForResponse(
		(r) => r.request().method() === 'PATCH' && r.url().endsWith(`/api/invoices/${unreadableId}`)
	);
	// F10: on a phone the PDF preview once sat over the form, so Save could not
	// be reached; the assertion names the covering element if it comes back.
	const save = modal.getByRole('button', { name: 'Save', exact: true });
	await expectUsable(save, 'Save');
	await save.click();
	expect((await saved).status()).toBe(200);

	const submit = modal.getByRole('button', { name: 'Submit for Review' });
	await expectUsable(submit, 'Submit for Review');
	const picker = modal.getByLabel('Assign approver');
	if (await picker.isVisible()) await picker.selectOption({ label: ownerName });
	await submit.click();
	await expect.poll(async () => (await invoice(bookkeeper, unreadableId)).status).toBe(
		'ready_for_review'
	);
});

test('4a. the bookkeeper corrects the vendor, cannot approve their own bill, and sees why', async () => {
	const modal = await openInvoice(bookkeeper, billId);
	// The reader got the vendor wrong; the bookkeeper sets the one the client
	// has in QuickBooks.
	const vendorInput = modal.locator('label', { hasText: /^Vendor/ }).locator('input').first();
	await vendorInput.fill(QBO_VENDOR);
	// The tax ID the reader took from the wrong letterhead goes too: a stale
	// tax ID wins the vendor match over the corrected name, and the bill would
	// stay linked to the vendor it was read as (docs/known-issues.md, "Correcting
	// an invoice's vendor name...").
	await modal.locator('label', { hasText: 'Vendor Tax ID' }).locator('input').fill('');
	const saved = bookkeeper.waitForResponse(
		(r) => r.request().method() === 'PATCH' && r.url().endsWith(`/api/invoices/${billId}`)
	);
	const save = modal.getByRole('button', { name: 'Save', exact: true });
	await expectUsable(save, 'Save');
	await save.click();
	expect((await saved).status()).toBe(200);

	const reopened = await openInvoice(bookkeeper, billId);
	const approve = reopened.getByRole('button', { name: 'Approve', exact: true });
	// Disabled, and the reason is beside it: both must be on screen to be read.
	await expectUsable(approve, 'Approve');
	await expect(approve).toBeDisabled();
	await expectUsable(reopened.getByTestId('approve-refusal'), 'the approval refusal');
	await expect(reopened.getByTestId('approve-refusal')).toHaveText(
		'You created or changed this invoice, so someone else must approve it.'
	);
	// Linked to the QuickBooks vendor record, not just renamed.
	const vendors = await bookkeeper.request.get(
		`${API_BASE}/api/vendors?search=${encodeURIComponent(QBO_VENDOR)}`,
		{ headers: await headers(bookkeeper) }
	);
	const qboVendor = ((await vendors.json()) as { items: { id: string; name: string }[] }).items.find(
		(v) => v.name === QBO_VENDOR
	);
	vendorId = (await invoice(bookkeeper, billId)).vendor_id ?? '';
	expect(vendorId).toBe(qboVendor?.id);
});

test('4b. the bookkeeper assigns the bill to the owner, who is emailed', async () => {
	// The owner is signed in on their phone; the picker lists them by name.
	await signInAs(owner, 'owner');

	const modal = await openInvoice(bookkeeper, billId);
	const before = await inboxIds(bookkeeper, MAILPIT);
	const assignPicker = modal.getByLabel('Assign for review');
	await expectUsable(assignPicker, 'Assign for review');
	await assignPicker.selectOption({ label: ownerName });
	const assigned = bookkeeper.waitForResponse(
		(r) => r.url().endsWith(`/api/invoices/${billId}/assign`) && r.request().method() === 'POST'
	);
	const assignSubmit = modal.getByTestId('review-assign-submit');
	await expectUsable(assignSubmit, 'Assign');
	await assignSubmit.click();
	expect((await assigned).status()).toBe(200);

	const mail = await awaitEmail(bookkeeper, MAILPIT, ownerEmail, new RegExp(billNumber), before);
	expect(mail.text).toContain('assigned to you for review');
	expect(mail.text).toMatch(/Approve: https?:\/\/\S+\/api\/invoices\/email-action\/\S+/);
	expect(mail.text).toMatch(/https?:\/\/\S+\/invoices\?id=/);
});

// F08: after assigning, the panel used to say "you can still act as an
// approver" directly above "someone else must approve it" (fixed by #828,
// decisions §702).
test('4c. the panel the bookkeeper sees after assigning does not contradict itself (F08)', async () => {
	const modal = await openInvoice(bookkeeper, billId);
	await expect(modal.getByTestId('approve-refusal')).toBeVisible();
	await expect(modal).not.toContainText('you can still act');
});

test('4d. the owner opens the emailed link, reads the bill and approves it', async () => {
	const mail = await awaitEmail(owner, MAILPIT, ownerEmail, new RegExp(billNumber));
	const openLink = /https?:\/\/\S+\/invoices\?id=\S+/.exec(mail.text)![0];
	const approveLink = /Approve: (https?:\/\/\S+)/.exec(mail.text)![1];

	// "Open invoice" lands on the bill itself, in the owner's signed-in app.
	await owner.goto(openLink);
	const modal = owner.locator('div.modal[role="dialog"]');
	await expect(modal.locator('header h2')).toContainText(billNumber);
	const approve = modal.getByRole('button', { name: 'Approve', exact: true });
	await expect(approve).toBeEnabled();
	// The owner usually approves from a phone: this is the control F10 hid.
	await expectUsable(approve, 'Approve');

	// "Approve" asks once, then approves — no sign-in, the link is the credential.
	await owner.goto(approveLink);
	await expect(owner.getByRole('heading', { name: 'Approve invoice?' })).toBeVisible();
	await expect(owner.locator('body')).toContainText(billNumber);
	const confirm = owner.getByRole('button', { name: 'Confirm approve' });
	await expectUsable(confirm, 'Confirm approve');
	await confirm.click();
	await expect(owner.getByRole('heading')).toContainText(/approved/i);
	expect((await invoice(bookkeeper, billId)).status).toBe('approved');
});

// F07: the dashboard did not say what needs doing today (fixed by #828, the
// "To do today" list, decisions §702).
test('4e. the owner\'s dashboard says what is waiting for them (F07)', async () => {
	await owner.goto('/');
	const todo = owner.getByTestId('dashboard-todo');
	await expectUsable(todo, 'the dashboard "To do today" list');
	// Each item is a link the owner taps; the first must be reachable too.
	await expectUsable(todo.getByRole('link').first(), 'the first "To do today" item');
});

test('4f. the round-amount flag holds the push until someone else clears it', async () => {
	// $1,500.00 is a round figure, which the fraud rules flag: the bill may be
	// approved, but it does not go to QuickBooks while the flag is open. The
	// bookkeeper is told why, and cannot clear a flag on their own bill.
	const modal = await openInvoice(bookkeeper, billId);
	const sendToErp = modal.getByRole('button', { name: 'Send to accounting system' });
	await expectUsable(sendToErp, 'Send to accounting system');
	await expect(sendToErp).toBeDisabled();
	await expect(modal).toContainText(
		'This invoice has an open Fraud Flag exception. Resolve or dismiss it in Exceptions, then send it to the accounting system.'
	);

	// The second person at the firm checks the figure with the supplier and
	// resolves it.
	await signInAs(reviewer, 'reviewer');
	const rows = await openFraudFlags();
	await expect(rows).toHaveCount(1);
	await resolveFlag(rows.first());
});

// J01: the reviewer's resolve used to come straight back. The flag was raised
// on the bill as read; the vendor correction (4a) moved the facts it was
// stamped with, so the resolve in 4f bound nothing and the next save raised it
// again. The correction's own save now raises the flag afresh on the corrected
// bill and retires the stale row, so 4f's one resolve is a verdict on the bill
// as it stands (decisions §705).
test('4g. a resolved flag stays resolved through the next save (J01)', async () => {
	await refreshBill();
	await expect(await openFraudFlags()).toHaveCount(0);
	const modal = await openInvoice(bookkeeper, billId);
	await expect(modal.getByRole('button', { name: 'Send to accounting system' })).toBeEnabled();
});

test('5a. Send to ERP posts the bill to QuickBooks', async () => {
	const modal = await openInvoice(bookkeeper, billId);
	const sent = bookkeeper.waitForResponse(
		(r) => r.url().endsWith(`/api/invoices/${billId}/complete`) && r.request().method() === 'POST'
	);
	await modal.getByRole('button', { name: 'Send to accounting system' }).click();
	expect((await sent).status()).toBe(200);
	// Status sync is on, so a confirmed push leaves the bill payable in QuickBooks.
	await expect
		.poll(async () => (await invoice(bookkeeper, billId)).status)
		.toMatch(/^(posted_in_erp|failed)$/);
	const audit = await bookkeeper.request.get(`${API_BASE}/api/invoices/${billId}/audit-log`, {
		headers: await headers(bookkeeper)
	});
	const rows = (await audit.json()) as {
		action: string;
		details: { erp_reference?: string; [k: string]: unknown } | null;
	}[];
	const failure = rows.find((r) => r.action === 'invoice.erp_failed');
	expect(
		(await invoice(bookkeeper, billId)).status,
		`the push failed: ${JSON.stringify(failure?.details ?? null)}`
	).toBe('posted_in_erp');

	qboBillId = rows.find((r) => r.action === 'invoice.erp_confirmed')?.details?.erp_reference ?? '';
	expect(qboBillId).not.toBe('');
});

test('5b. the client pays it in QuickBooks and it reads paid', async () => {
	// The client pays it in QuickBooks; Intuit tells us.
	const paid = await bookkeeper.request.post(`${FAKE_ERP_BASE}/__qbo/pay-bill`, {
		data: { id: qboBillId, pay_type: 'Check' }
	});
	expect(paid.ok()).toBe(true);
	await deliverQboWebhook(bookkeeper, qboBillId);
	await expect.poll(async () => (await invoice(bookkeeper, billId)).status).toBe('paid');

	await bookkeeper.goto(`/invoices?search=${encodeURIComponent(billNumber)}`);
	await expect(
		bookkeeper.locator('table tbody tr', { hasText: billNumber }).locator('.badge')
	).toHaveText('Paid');
});

test('6a. the same bill keyed again is flagged where the bookkeeper sees it', async () => {
	await bookkeeper.goto('/');
	totalBeforeDuplicate = (await totalKpi(bookkeeper).textContent())!.trim();

	await bookkeeper.goto('/invoices');
	const createButton = bookkeeper.getByRole('button', { name: '+ Create Invoice' });
	await expectUsable(createButton, 'Create Invoice');
	await createButton.click();
	const form = bookkeeper.locator('div.modal[role="dialog"][aria-label="Create Invoice"]');
	await form.locator('label', { hasText: 'Vendor' }).locator('input').first().fill(QBO_VENDOR);
	await form.locator('label', { hasText: 'Invoice #' }).locator('input').fill(billNumber);
	await form.locator('label', { hasText: 'Amount' }).locator('input').fill('1500.00');
	const made = bookkeeper.waitForResponse(
		(r) => r.url().endsWith('/api/invoices') && r.request().method() === 'POST'
	);
	const create = form.getByRole('button', { name: 'Create', exact: true });
	await expectUsable(create, 'Create');
	await create.click();
	const resp = await made;
	expect(resp.status()).toBe(201);
	duplicateId = ((await resp.json()) as { id: string }).id;
	created.add(duplicateId);

	const modal = await openInvoice(bookkeeper, duplicateId);
	await expect(modal).toContainText('Duplicate invoice number for this vendor');
});

// F05: the duplicate warning used to say only that a duplicate exists. It now
// links the bill it repeats (`related_invoices`, decisions §697).
test('6b. the duplicate warning names the original bill (F05)', async () => {
	const modal = await openInvoice(bookkeeper, duplicateId);
	await expect(modal.getByRole('link', { name: new RegExp(billNumber) })).toBeVisible();
});

// F06: the dashboard total counted a duplicate bill as money owed (fixed by
// #828: "Total billed" leaves out a bill with an open duplicate flag,
// decisions §702).
test('6c. the duplicate does not inflate the dashboard total (F06)', async () => {
	await bookkeeper.goto('/');
	await expect(totalKpi(bookkeeper)).toHaveText(totalBeforeDuplicate);
});

test('7. a vendor bank-detail change waits for a second approver', async () => {
	await bookkeeper.goto('/vendors');
	await bookkeeper.getByRole('textbox', { name: 'Search vendors' }).fill(QBO_VENDOR);
	const row = bookkeeper.locator('tr', { hasText: QBO_VENDOR });
	await row.getByRole('button', { name: `Bank for ${QBO_VENDOR}`, exact: true }).click();
	const bank = bookkeeper.getByRole('dialog', { name: 'Vendor bank counterparty' });
	await expect(bank).toContainText('second approver');
	// The bookkeeper enters the vendor's full account, in the fields the
	// bank's country uses (finding F11, PR #829): a record-only client's bank
	// file needs the full numbers, which the form once asked for as last 4s.
	await bank.getByLabel('Destination bank country').selectOption('US');
	await bank.getByLabel('Bank name').fill(`Journey Bank ${RUN}`);
	await bank.getByLabel('Routing number (ACH)').fill('021000021');
	await bank.getByLabel('Account number').fill('987654321');
	const bankSave = bank.getByRole('button', { name: 'Save' });
	await expectUsable(bankSave, 'Save (bank details)');
	await bankSave.click();
	await expect(bookkeeper.locator('.toast', { hasText: 'Bank-detail change submitted' })).toBeVisible();

	// The requester cannot sign their own change off, and is told so.
	await bookkeeper.goto('/vendors/change-requests');
	const mine = bookkeeper.locator('tr[data-testid="change-request-row"]', { hasText: QBO_VENDOR });
	await expect(mine).toContainText('You cannot approve a vendor change you requested.');
	await expect(mine.getByRole('button', { name: 'Approve', exact: true })).toBeDisabled();

	// The second person at the firm approves it.
	await reviewer.goto('/vendors/change-requests');
	const theirs = reviewer.locator('tr[data-testid="change-request-row"]', { hasText: QBO_VENDOR });
	const bankApprove = theirs.getByRole('button', { name: 'Approve', exact: true });
	await expectUsable(bankApprove, 'Approve (bank change)');
	await bankApprove.click();
	const bankConfirm = theirs.getByRole('button', { name: 'Confirm approve' });
	await expectUsable(bankConfirm, 'Confirm approve (bank change)');
	await bankConfirm.click();
	await expect(reviewer.locator('.toast', { hasText: 'Change approved' })).toBeVisible();

	// What is on file now is the account just entered, shown by its last 4.
	const vendor = await bookkeeper.request.get(`${API_BASE}/api/vendors/${vendorId}`, {
		headers: await headers(bookkeeper)
	});
	expect(vendor.status()).toBe(200);
	const details = ((await vendor.json()) as { bank_details?: Record<string, unknown> }).bank_details;
	expect(details?.account_last4).toBe('4321');
	expect(details?.routing_last4).toBe('0021');
});

test('8a. the bookkeeper invites the supplier to the portal', async () => {
	await bookkeeper.goto(`/vendors?search=${encodeURIComponent(QBO_VENDOR)}`);
	const row = bookkeeper.locator('table tbody tr', { hasText: QBO_VENDOR });
	const before = await inboxIds(bookkeeper, MAILPIT);
	await row.getByRole('button', { name: 'Invite' }).click();
	const invite = bookkeeper.getByRole('dialog', { name: 'Invite vendor to the supplier portal' });
	await invite.getByLabel('Contact name').fill('Bea Supplier');
	await invite.getByLabel('Email').fill(SUPPLIER_EMAIL);
	const sent = bookkeeper.waitForResponse(
		(r) => r.url().includes('/portal-users') && r.request().method() === 'POST'
	);
	await invite.getByRole('button', { name: 'Send invite' }).click();
	expect((await sent).status()).toBe(201);
	await expect(bookkeeper.getByTestId('vendor-invite-sent')).toContainText(SUPPLIER_EMAIL);
	await awaitEmail(bookkeeper, MAILPIT, SUPPLIER_EMAIL, /supplier portal/, before);
});

// F12: the invitation once never said the supplier would be asked for a W-9
// (fixed by PR #829, decisions §701).
test('8b. the invitation tells the supplier a W-9 is needed (F12)', async () => {
	const mail = await awaitEmail(supplier, MAILPIT, SUPPLIER_EMAIL, /supplier portal/);
	expect(mail.text).toMatch(/W-9/);
});

test('8c. the supplier sets a password, signs in and uploads their W-9', async () => {
	const mail = await awaitEmail(supplier, MAILPIT, SUPPLIER_EMAIL, /supplier portal/);
	const link = /https?:\/\/\S+\/portal\/reset-password\?\S+/.exec(mail.text)![0];
	await supplier.goto(link);
	await supplier.getByLabel('New password', { exact: true }).fill(SUPPLIER_PASSWORD);
	await supplier.getByLabel('Confirm new password', { exact: true }).fill(SUPPLIER_PASSWORD);
	const consent = supplier.getByRole('checkbox', { name: /I have read the Privacy Policy/ });
	if (await consent.isVisible()) await consent.check();
	await supplier.getByRole('button', { name: 'Set password' }).click();
	await expect(supplier.getByText(/your password is set/i)).toBeVisible();

	await supplier.goto('/portal/login');
	await supplier.locator('input[type="email"]').fill(SUPPLIER_EMAIL);
	await supplier.locator('input[type="password"]').fill(SUPPLIER_PASSWORD);
	await supplier.locator('button[type="submit"]').click();
	await expect(supplier).toHaveURL(/\/portal\/?$/);

	// The home page asks for the missing W-9 once its summary loads; follow
	// that prompt, as the supplier would. (A bare "Company" link name also
	// matches this prompt's "Go to company details", so it is ambiguous
	// whenever the summary has rendered first.)
	const setup = supplier.getByTestId('portal-home-setup');
	await expect(setup.getByTestId('portal-home-setup-taxForm')).toHaveAttribute('data-done', 'false');
	await setup.getByRole('link', { name: 'Go to company details' }).click();
	await expect(supplier).toHaveURL(/\/portal\/company\/?$/);
	const card = supplier.locator('section.card', { has: supplier.getByRole('heading', { name: /W-9/ }) });
	await card.locator('input[type="file"]').setInputFiles(pdf(`w9-${RUN}.pdf`));
	const uploaded = supplier.waitForResponse(
		(r) => r.url().includes('/tax-form') && r.request().method() === 'POST'
	);
	const uploadW9 = card.getByRole('button', { name: /Upload/ });
	await expectUsable(uploadW9, 'Upload (W-9)');
	await uploadW9.click();
	expect((await uploaded).ok()).toBe(true);
	await expect(card.getByRole('status')).toContainText(/uploaded/i);
});

test('9. the 1099 view shows the paid total and the W-9 on file', async () => {
	await bookkeeper.goto('/tax');
	const row = bookkeeper.locator('.grid-container tbody tr', { hasText: QBO_VENDOR });
	await expect(row).toBeVisible();
	await expect(row).toContainText('$1,500.00');
	await expect(row).not.toContainText(/W-9 missing/i);
});
