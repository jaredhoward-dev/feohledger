import type {
	Catalog,
	CatalogListResponse,
	PunchoutSession,
	PunchoutStartResponse
} from '#lib/types/catalog.ts';

import type { Locator, Page } from '@playwright/test';
import { en } from '#lib/i18n/locales/en.ts';
import { enRefusal } from '#lib/i18n/locales/refusal/en.ts';

import { expect, test } from '../fixtures/helpers';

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

/** Start a mocked punch-out from `/catalogs`; `current` answers each session read. */
async function startPunchout(page: Page, current: () => PunchoutSession): Promise<Locator> {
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
				buyer_cookie: pending.buyer_cookie,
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

	await page.goto('/catalogs');
	await page.getByRole('button', { name: 'Punch out' }).click();
	const modal = page.getByRole('dialog', { name: /punch-out/i });
	await modal.getByRole('button', { name: 'Start punch-out' }).click();
	return modal;
}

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

test('a session that has waited with no cart says what to check', async ({ page }) => {
	// A return that is not verified writes nothing to the session (decisions
	// §915), so the panel speaks from the session's own age, at the buyer's check.
	let current: PunchoutSession = { ...pending, created_at: new Date().toISOString() };
	const modal = await startPunchout(page, () => current);
	const refresh = modal.getByRole('button', { name: 'Refresh — has the cart returned?' });
	const note = modal.getByTestId('punchout-cart-overdue');
	await expect(note).toHaveCount(0);

	// Just started: the usual "no cart yet", and no note.
	await refresh.click();
	await expect(page.getByText('No cart returned yet')).toBeVisible();
	await expect(note).toHaveCount(0);

	// Still pending well after it started: the note, in place of the toast.
	current = { ...pending, created_at: '2026-01-01T00:00:00Z' };
	await refresh.click();
	await expect(note).toHaveText(en['catalogs.punchout.cartNotArrived']);
	await expect(modal.getByRole('alert')).toHaveCount(0);

	// A cart that is accepted clears it.
	current = returned;
	await refresh.click();
	await expect(modal.getByText('Cart total')).toBeVisible();
	await expect(note).toHaveCount(0);
});
