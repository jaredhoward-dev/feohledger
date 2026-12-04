import type {
	Catalog,
	CatalogListResponse,
	PunchoutSession,
	PunchoutStartResponse
} from '#lib/types/catalog.ts';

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

test('a pending punch-out session shows no currency; a returned cart shows its own', async ({
	page
}) => {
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
	let current: PunchoutSession = pending;
	await page.route(`**/api/catalogs/punchout/sessions/${SESSION_ID}`, (route) =>
		route.fulfill({
			status: 200,
			contentType: 'application/json',
			body: JSON.stringify(current)
		})
	);

	await page.goto('/catalogs');
	await page.getByRole('button', { name: 'Punch out' }).click();
	const modal = page.getByRole('dialog', { name: /punch-out/i });
	await modal.getByRole('button', { name: 'Start punch-out' }).click();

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
