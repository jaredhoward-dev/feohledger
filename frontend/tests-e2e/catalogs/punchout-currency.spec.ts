import type {
	Catalog,
	CatalogListResponse,
	PunchoutSession,
	PunchoutSessionSummary,
	PunchoutStartResponse,
	PunchoutTest
} from '#lib/types/catalog.ts';

import type { Locator, Page } from '@playwright/test';
import { en } from '#lib/i18n/locales/en.ts';
import { enRefusal } from '#lib/i18n/locales/refusal/en.ts';

import { expect, signInAndWait, test } from '../fixtures/helpers';

/**
 * A punch-out session states no currency until the supplier returns a cart.
 *
 * `PunchoutSession.currency` was `NOT NULL DEFAULT 'USD'`, so a session the
 * buyer had only started read as USD before the supplier said anything. Since
 * migration 0161 the API sends `null` until `apply_returned_cart` stores the
 * cart's own currency (decisions §650). The modal must show no currency (and
 * no total) for a pending session, then the cart's own currency once it
 * returns: here EUR, never a `$`.
 */

const CATALOG_ID = '00000000-0000-4000-8000-000000000611';
const SESSION_ID = '00000000-0000-4000-8000-000000000612';

const catalog: Catalog = {
	id: CATALOG_ID,
	name: 'Punch-out Currency Supplier',
	catalog_type: 'punchout',
	vendor_id: null,
	vendor_name: null,
	punchout_url: 'https://supplier.example/punchout',
	is_active: true,
	is_preferred: false,
	description: null,
	item_count: 0,
	items: [],
	created_at: '2026-01-01T00:00:00Z',
	updated_at: '2026-01-01T00:00:00Z'
};

const pending: PunchoutSession = {
	id: SESSION_ID,
	catalog_id: CATALOG_ID,
	buyer_cookie: 'poc_e2e_currency',
	status: 'pending',
	requested_by_user_id: '00000000-0000-4000-8000-000000000613',
	start_url: null,
	provider: 'mock',
	cart_items: [],
	cart_total: null,
	currency: null,
	cart_refusal: null,
	cart_overdue: false,
	cart_overdue_in_seconds: null,
	returned_at: null,
	converted_requisition_id: null,
	created_at: '2026-01-01T00:00:00Z',
	updated_at: '2026-01-01T00:00:00Z'
};

const returned: PunchoutSession = {
	...pending,
	status: 'returned',
	cart_items: [
		{
			description: 'Widget',
			sku: 'W-1',
			quantity: 2,
			unit_price: '5.00',
			uom: 'EA',
			currency: 'EUR'
		}
	],
	cart_total: '10.00',
	currency: 'EUR',
	returned_at: '2026-01-01T00:05:00Z'
};

/** Open the mocked punch-out panel from `/catalogs`. `current` answers each
 *  session read; `open` is the buyer's own open sessions the panel lists, and
 *  `latestTest` the catalog's last test of the supplier's returns. */
async function openPanel(
	page: Page,
	current: () => PunchoutSession,
	open: PunchoutSessionSummary[] = [],
	latestTest: () => PunchoutTest | null = () => null
): Promise<Locator> {
	await page.route('**/api/catalogs?**', (route) =>
		route.fulfill({
			status: 200,
			contentType: 'application/json',
			body: JSON.stringify({
				items: [catalog],
				total: 1,
				page: 1,
				page_size: 100
			} satisfies CatalogListResponse)
		})
	);
	await page.route(`**/api/catalogs/${CATALOG_ID}/punchout/start`, (route) =>
		route.fulfill({
			status: 200,
			contentType: 'application/json',
			// No start URL, so the test opens no supplier tab.
			body: JSON.stringify({
				session_id: SESSION_ID,
				buyer_cookie: 'poc_e2e_currency',
				start_url: '',
				status: 'pending',
				provider: 'mock'
			} satisfies PunchoutStartResponse)
		})
	);
	await page.route(`**/api/catalogs/punchout/sessions/${SESSION_ID}`, (route) =>
		route.fulfill({
			status: 200,
			contentType: 'application/json',
			body: JSON.stringify(current())
		})
	);
	await page.route(`**/api/catalogs/${CATALOG_ID}/punchout/sessions`, (route) =>
		route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(open) })
	);
	// The administrator's test panel, never used unless a case says otherwise.
	await page.route(`**/api/catalogs/${CATALOG_ID}/punchout/test`, (route) =>
		route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(latestTest()) })
	);

	await page.goto('/catalogs');
	const listed = page.waitForResponse(`**/api/catalogs/${CATALOG_ID}/punchout/sessions`);
	await page.getByRole('button', { name: 'Punch out' }).click();
	await listed;
	return page.getByRole('dialog', { name: /punch-out/i });
}

/** Start a mocked punch-out from `/catalogs`; `current` answers each session read. */
async function startPunchout(page: Page, current: () => PunchoutSession): Promise<Locator> {
	const modal = await openPanel(page, current);
	await expect(modal.getByTestId('punchout-resume')).toHaveCount(0);
	await modal.getByRole('button', { name: 'Start punch-out' }).click();
	return modal;
}

/** The row the open-session list gives for a session (decisions §939). */
function summary(session: PunchoutSession): PunchoutSessionSummary {
	return {
		id: session.id,
		catalog_id: session.catalog_id,
		status: session.status,
		cart_line_count: session.cart_items.length,
		cart_total: session.cart_total,
		currency: session.currency,
		created_at: session.created_at,
		returned_at: session.returned_at
	};
}

test('a buyer who closed the panel resumes a returned cart and can convert it', async ({
	page
}) => {
	const modal = await openPanel(page, () => returned, [summary(returned)]);

	const row = modal.getByTestId('punchout-resume-row');
	await expect(row).toHaveCount(1);
	await expect(row).toContainText(en['catalogs.punchout.status.returned']);
	await expect(row).toContainText('10.00');
	await expect(modal.getByRole('button', { name: 'Start punch-out' })).toBeVisible();

	await row.getByRole('button', { name: /^Resume the session started / }).click();

	// The session's own view: its cart, and the way to turn it into a requisition.
	await expect(modal.getByText('Cart total')).toBeVisible();
	await expect(modal).toContainText('€');
	await expect(modal.getByRole('button', { name: 'Convert to requisition' })).toBeVisible();
	await expect(modal.getByTestId('punchout-resume')).toHaveCount(0);
});

test('a buyer discards one of two sessions left open, and it stays gone', async ({ page }) => {
	const kept = { ...summary(pending), id: '00000000-0000-4000-8000-000000000615' };
	const open = [summary(returned), kept];
	let discards = 0;
	await page.route(`**/api/catalogs/punchout/sessions/${SESSION_ID}/discard`, (route) => {
		discards += 1;
		const [gone] = open.splice(0, 1);
		return route.fulfill({
			status: 200,
			contentType: 'application/json',
			body: JSON.stringify({ ...gone, status: 'cancelled' })
		});
	});
	const modal = await openPanel(page, () => pending, open);
	const rows = modal.getByTestId('punchout-resume-row');
	await expect(rows).toHaveCount(2);

	// Asked twice: Keep puts the row back as it was and sends nothing.
	const first = rows.first();
	await first.getByTestId('punchout-discard').click();
	await expect(first).toContainText(en['catalogs.punchout.resume.discardConfirmCart']);
	await first.getByRole('button', { name: en['catalogs.punchout.resume.discardKeep'] }).click();
	await expect(first.getByTestId('punchout-discard')).toBeVisible();
	expect(discards).toBe(0);

	await first.getByTestId('punchout-discard').click();
	await first
		.getByTestId('punchout-discard-confirm')
		.getByRole('button', { name: /^Discard the session started / })
		.click();
	await expect(rows).toHaveCount(1);
	await expect(rows).toHaveAttribute('data-status', 'pending');
	expect(discards).toBe(1);

	await page.reload();
	await page.getByRole('button', { name: 'Punch out' }).click();
	await expect(rows).toHaveCount(1);
	await expect(rows).toHaveAttribute('data-status', 'pending');
});

test('an administrator tests whether the supplier signs its returns', async ({ page }) => {
	const waiting: PunchoutTest = {
		id: '00000000-0000-4000-8000-000000000614',
		catalog_id: CATALOG_ID,
		status: 'pending',
		// No start URL, so the test opens no supplier tab.
		start_url: null,
		started_at: '2026-01-01T00:00:00Z',
		outcome: null,
		outcome_at: null,
		problem: null,
		overdue: false
	};
	let current: PunchoutTest | null = null;
	const modal = await openPanel(page, () => pending, [], () => current);
	const result = modal.getByTestId('punchout-test-result');
	const start = modal.getByRole('button', { name: en['catalogs.punchout.test.start'], exact: true });
	await expect(start).toBeVisible();
	await expect(result).toHaveCount(0);

	current = waiting;
	await start.click();
	await expect(result).toContainText(en['catalogs.punchout.test.waiting']);

	// The supplier sent a cart it did not sign; then one it did.
	const check = modal.getByRole('button', { name: en['catalogs.punchout.test.check'] });
	current = {
		...waiting,
		outcome: 'not_verified',
		outcome_at: '2026-01-01T00:05:00Z',
		problem: { code: 'punchout_test_not_signed', message: 'The server sentence.', params: {} }
	};
	await check.click();
	await expect(result).toContainText(en['catalogs.punchout.test.notVerified']);
	await expect(result).toContainText(enRefusal['refusal.punchoutTestNotSigned']);

	current = {
		...waiting,
		status: 'returned',
		outcome: 'verified',
		outcome_at: '2026-01-01T00:06:00Z'
	};
	await check.click();
	await expect(result).toContainText(en['catalogs.punchout.test.verified']);
	await expect(check).toHaveCount(0);
});

test('a resumed session that has waited says so on opening', async ({ page }) => {
	const overdue: PunchoutSession = { ...pending, cart_overdue: true };
	const modal = await openPanel(page, () => overdue, [summary(pending)]);

	await modal.getByRole('button', { name: /^Resume the session started / }).click();

	await expect(modal.getByTestId('punchout-cart-overdue')).toHaveText(
		en['catalogs.punchout.cartNotArrived']
	);
});

test('a session that expired in the panel says so and offers a new start', async ({ page }) => {
	let current: PunchoutSession = pending;
	const modal = await startPunchout(page, () => current);
	const refresh = modal.getByRole('button', { name: en['catalogs.punchout.refresh'] });
	await expect(refresh).toBeVisible();

	current = { ...pending, status: 'expired' };
	await refresh.click();
	await expect(modal.getByTestId('punchout-session-closed')).toHaveText(
		en['catalogs.punchout.sessionClosed']
	);
	await expect(refresh).toHaveCount(0);

	current = pending;
	await modal.getByRole('button', { name: en['catalogs.punchout.start'] }).click();
	await expect(refresh).toBeVisible();
	await expect(modal.getByTestId('punchout-session-closed')).toHaveCount(0);
});

test('a pending punch-out session shows no currency; a returned cart shows its own', async ({
	page
}) => {
	let current: PunchoutSession = pending;
	const modal = await startPunchout(page, () => current);

	// Pending: the status shows, and no total or currency is stated.
	await expect(
		modal.getByRole('button', { name: 'Refresh — has the cart returned?' })
	).toBeVisible();
	await expect(modal.getByText('Cart total')).toHaveCount(0);
	await expect(modal).not.toContainText('$');
	await expect(modal).not.toContainText('USD');
	await expect(modal).not.toContainText('€');

	// The supplier returns a EUR cart: the modal states EUR, the cart's own.
	current = returned;
	await modal.getByRole('button', { name: 'Refresh — has the cart returned?' }).click();
	await expect(modal.getByText('Cart total')).toBeVisible();
	await expect(modal).toContainText('€');
	await expect(modal).toContainText('10.00');
	await expect(modal).not.toContainText('$');
});

test('a refused cart says why, until the supplier sends one that is accepted', async ({ page }) => {
	let current: PunchoutSession = pending;
	const modal = await startPunchout(page, () => current);
	const refresh = modal.getByRole('button', { name: 'Refresh — has the cart returned?' });
	await expect(refresh).toBeVisible();
	await expect(modal.getByTestId('punchout-cart-refusal')).toHaveCount(0);

	// The supplier's site is told nothing, so the panel is where the buyer learns it.
	current = {
		...pending,
		cart_refusal: { code: 'mixed_cart_currency', message: 'The server sentence.', params: {} }
	};
	await refresh.click();
	await expect(modal.getByRole('alert')).toHaveText(enRefusal['refusal.punchoutCartMixed']);
	await expect(page.getByText('No cart returned yet')).toHaveCount(0);

	current = returned;
	await refresh.click();
	await expect(modal.getByText('Cart total')).toBeVisible();
	await expect(modal.getByTestId('punchout-cart-refusal')).toHaveCount(0);
});

/** Still waiting, and past the wait the server allows. */
const overdue: PunchoutSession = { ...pending, cart_overdue: true };

/** Count the reads of the session. Call before `startPunchout`. */
function countSessionReads(page: Page): () => number {
	let reads = 0;
	page.on('request', (r) => {
		if (r.url().endsWith(`/api/catalogs/punchout/sessions/${SESSION_ID}`)) reads += 1;
	});
	return () => reads;
}

test('a waiting session already overdue when it is read says what to check', async ({ page }) => {
	const modal = await startPunchout(page, () => overdue);
	await expect(modal.getByTestId('punchout-cart-overdue')).toHaveText(
		en['catalogs.punchout.cartNotArrived']
	);
	await expect(modal.getByRole('alert')).toHaveCount(0);
});

test.describe('as time passes', () => {
	// Signed in here: the worker's stored session may be most of its half hour
	// old already, and moving the page's clock on would end it.
	test.use({ storageState: { cookies: [], origins: [] } });

	test.beforeEach(async ({ page, tenantAdmin }) => {
		await page.clock.install();
		await signInAndWait(page, tenantAdmin);
	});

	test('the note appears by itself when the wait runs out, from one more read', async ({ page }) => {
		// A return that is not verified writes nothing to the session (decisions
		// §913); the server says when it has waited too long (§916).
		const reads = countSessionReads(page);
		let current: PunchoutSession = { ...pending, cart_overdue_in_seconds: 180 };
		const modal = await startPunchout(page, () => current);
		const refresh = modal.getByRole('button', { name: 'Refresh — has the cart returned?' });
		const note = modal.getByTestId('punchout-cart-overdue');
		await expect(refresh).toBeVisible();
		expect(reads()).toBe(1);

		// A Refresh before then: the usual "no cart yet", no note, and the wait is
		// taken from the newer answer.
		current = { ...pending, cart_overdue_in_seconds: 60 };
		await refresh.click();
		await expect(page.getByText('No cart returned yet')).toBeVisible();
		await expect(note).toHaveCount(0);
		expect(reads()).toBe(2);

		// The live region is on the page before the note is, so it is announced.
		const region = modal.getByRole('status').filter({ hasText: 'Status' });
		await expect(region).toBeVisible();
		current = overdue;
		await page.clock.fastForward(60_000);
		await expect(region.getByTestId('punchout-cart-overdue')).toHaveText(
			en['catalogs.punchout.cartNotArrived']
		);
		expect(reads()).toBe(3);

		// Said once: another Refresh changes nothing in the live region.
		await region.evaluate((el) => {
			const seen = window as unknown as { regionChanges: number };
			seen.regionChanges = 0;
			new MutationObserver((list) => (seen.regionChanges += list.length)).observe(el, {
				childList: true,
				characterData: true,
				subtree: true
			});
		});
		const answered = page.waitForResponse(`**/api/catalogs/punchout/sessions/${SESSION_ID}`);
		await refresh.click();
		await answered;
		await expect(refresh).toBeEnabled();
		expect(
			await page.evaluate(() => (window as unknown as { regionChanges: number }).regionChanges)
		).toBe(0);

		// And no poll follows it: ten minutes is several waits, and short of the
		// half hour that signs an idle person out.
		await page.clock.fastForward(600_000);
		expect(reads()).toBe(4);

		// A cart that is accepted clears it.
		current = returned;
		await refresh.click();
		await expect(modal.getByText('Cart total')).toBeVisible();
		await expect(note).toHaveCount(0);
	});

	test('the one read is not repeated, whatever it answers', async ({ page }) => {
		const reads = countSessionReads(page);
		const modal = await startPunchout(page, () => ({ ...pending, cart_overdue_in_seconds: 30 }));
		await expect(modal.getByText('Awaiting cart')).toBeVisible();
		const second = page.waitForResponse(`**/api/catalogs/punchout/sessions/${SESSION_ID}`);
		await page.clock.fastForward(30_000);
		await second;
		await page.clock.fastForward(600_000);
		expect(reads()).toBe(2);
		await expect(modal.getByTestId('punchout-cart-overdue')).toHaveCount(0);
	});

	test('closing the panel drops the read it was waiting to make', async ({ page }) => {
		const reads = countSessionReads(page);
		const modal = await startPunchout(page, () => ({ ...pending, cart_overdue_in_seconds: 180 }));
		await expect(modal.getByText('Awaiting cart')).toBeVisible();
		await modal.getByRole('button', { name: 'Close' }).click();
		await expect(modal).toHaveCount(0);
		await page.clock.fastForward(600_000);
		expect(reads()).toBe(1);
	});
});
