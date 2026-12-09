import type { Page, Route } from '@playwright/test';
import { expect, test } from '../fixtures/helpers';

/**
 * The payments Cards tab's **Cancel card** action (`POST /api/cards/{id}/cancel`).
 *
 * The endpoint had no caller: §96 left it unwired because every card then came
 * from a payment run, whose void closes the card and reverses the books
 * together. Since §346 the tab mints cards directly, with no payment behind
 * them, so a generated card had no way to be closed (decisions §712). This pins
 * the browser's half of that contract:
 *
 *  - Cancel is offered exactly where the row's `cancel_refusal` is `null` — the
 *    server's own rule (`card_issuance.card_cancel_refusal`), never a status
 *    list restated here — and only to a holder of `payment.void`;
 *  - it confirms first, saying the close is irreversible and what happens to
 *    the invoice, then posts and re-reads the list;
 *  - a refusal the list cannot pre-judge (an unconfirmed provider close) is
 *    stated in the dialog in the reader's language.
 *
 * Every read is stubbed: the gates themselves are pytest's
 * (`test_card_cancel_provider_guard.py`, `test_card_settlement_refused.py`).
 */

const BASE = {
	invoice_id: '0c000000-0000-4000-8000-0000000000b0',
	vendor_id: null,
	card_provider: 'mock',
	amount_charged: null,
	currency: 'USD',
	expires_at: null,
	sent_at: null,
	charged_at: null,
	merchant_name: null,
	decline_reason: null,
	created_at: '2026-12-01T00:00:00Z',
	vendor_name: 'Acme Paper'
};

const CARDS = [
	{
		...BASE,
		id: 'card-generated',
		last_four: '1111',
		amount_limit: 120,
		status: 'created',
		invoice_number: 'CXL-GEN-1',
		payment_id: null,
		cancel_refusal: null
	},
	{
		...BASE,
		id: 'card-run-leg',
		last_four: '2222',
		amount_limit: 80.5,
		status: 'active',
		invoice_number: 'CXL-RUN-1',
		payment_id: '0c000000-0000-4000-8000-0000000000c1',
		cancel_refusal: 'card_cancel_payment_live'
	},
	{
		...BASE,
		id: 'card-spent',
		last_four: '3333',
		amount_limit: 40,
		status: 'completed',
		invoice_number: 'CXL-SPENT-1',
		payment_id: null,
		cancel_refusal: 'card_cancel_spent'
	}
];

async function json(route: Route, body: unknown, status = 200) {
	await route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
}

/** Stubs the Cards tab's reads; returns how many times the card list was read. */
async function stubCardsTab(page: Page) {
	const listed = { count: 0 };
	await page.route(
		(url) => url.pathname === '/api/payments/execution-mode',
		(route) => json(route, { mode: 'processor', reason: 'configured' })
	);
	await page.route(
		(url) => url.pathname === '/api/cards/rebates',
		(route) =>
			json(route, { items: [], total: 0, page: 1, page_size: 20, total_amount: null, currency: 'USD' })
	);
	await page.route(
		(url) => url.pathname === '/api/cards',
		(route) => {
			listed.count += 1;
			return json(route, { items: CARDS, total: CARDS.length, page: 1, page_size: 20 });
		}
	);
	await page.route(
		(url) => url.pathname === '/api/cards/dashboard',
		(route) => json(route, { detail: 'not under test' }, 500)
	);
	return listed;
}

async function stubPermissions(page: Page, drop: string[]) {
	await page.route(
		(url) => url.pathname === '/api/auth/me',
		async (route) => {
			if (route.request().method() !== 'GET') return route.fallback();
			const real = await route.fetch();
			const body = await real.json();
			const permissions = (body.permissions ?? []).filter((p: string) => !drop.includes(p));
			await route.fulfill({ response: real, json: { ...body, permissions } });
		}
	);
}

async function openCards(page: Page) {
	await page.goto('/payments');
	await page.getByRole('tab', { name: 'Cards', exact: true }).click();
	await expect(page.getByTestId('cards-table')).toContainText('CXL-SPENT-1');
}

const cancelFor = (page: Page, number: string) =>
	page.getByRole('button', { name: `Cancel the card for invoice ${number}` });

test.describe('/payments Cards tab — Cancel card', () => {
	test('is offered only where the server says the cancel would act', async ({ page }) => {
		await stubCardsTab(page);
		await openCards(page);
		await expect(cancelFor(page, 'CXL-GEN-1')).toBeVisible();
		// A card behind a live payment is closed by voiding that payment.
		await expect(cancelFor(page, 'CXL-RUN-1')).toHaveCount(0);
		// A spent card cannot be un-spent.
		await expect(cancelFor(page, 'CXL-SPENT-1')).toHaveCount(0);
	});

	test('confirms, cancels and re-reads the list', async ({ page }) => {
		const listed = await stubCardsTab(page);
		const posted: string[] = [];
		await page.route(
			(url) => /^\/api\/cards\/[^/]+\/cancel$/.test(url.pathname),
			(route) => {
				posted.push(new URL(route.request().url()).pathname);
				return json(route, { success: true, message: 'Card cancelled' });
			}
		);

		await openCards(page);
		await cancelFor(page, 'CXL-GEN-1').click();
		const dialog = page.getByRole('dialog', { name: 'Cancel this virtual card?' });
		await expect(dialog).toBeVisible();
		await expect(dialog.getByTestId('card-cancel-body')).toHaveText(
			'The card is closed at the card provider and can no longer be charged. This cannot be undone.'
		);
		await expect(dialog).toContainText(
			'Invoice CXL-GEN-1 is not paid by this card. It stays ready for payment'
		);
		await expect(dialog).toContainText('•••• 1111');
		expect(posted).toEqual([]);

		const before = listed.count;
		const reread = page.waitForRequest((r) => new URL(r.url()).pathname === '/api/cards');
		await dialog.getByTestId('card-cancel-confirm').click();
		await expect(dialog).toHaveCount(0);
		expect(posted).toEqual(['/api/cards/card-generated/cancel']);
		await expect(page.getByText('Card cancelled.')).toBeVisible();
		await reread;
		expect(listed.count).toBeGreaterThan(before);
	});

	test('keeping the card posts nothing', async ({ page }) => {
		await stubCardsTab(page);
		const posted: string[] = [];
		await page.route(
			(url) => /^\/api\/cards\/[^/]+\/cancel$/.test(url.pathname),
			(route) => {
				posted.push(route.request().url());
				return json(route, { success: true, message: 'Card cancelled' });
			}
		);
		await openCards(page);
		await cancelFor(page, 'CXL-GEN-1').click();
		const dialog = page.getByRole('dialog', { name: 'Cancel this virtual card?' });
		await dialog.getByRole('button', { name: 'Keep card' }).click();
		await expect(dialog).toHaveCount(0);
		expect(posted).toEqual([]);
	});

	test('an unconfirmed provider close is stated in place, in the reader’s language', async ({
		page
	}) => {
		await stubCardsTab(page);
		await page.route(
			(url) => /^\/api\/cards\/[^/]+\/cancel$/.test(url.pathname),
			(route) =>
				json(
					route,
					{
						detail: {
							code: 'card_cancel_unconfirmed',
							message: 'server English',
							params: {}
						}
					},
					502
				)
		);
		await openCards(page);
		await cancelFor(page, 'CXL-GEN-1').click();
		const dialog = page.getByRole('dialog', { name: 'Cancel this virtual card?' });
		await dialog.getByTestId('card-cancel-confirm').click();
		const error = dialog.getByTestId('card-cancel-error');
		await expect(error).toHaveAttribute('role', 'alert');
		await expect(error).toHaveText(
			'The card provider did not confirm the cancellation, so the card may still be usable. Try again.'
		);
		// Still open, so the reader can retry.
		await expect(dialog.getByTestId('card-cancel-confirm')).toBeEnabled();
	});

	test('is not offered to a reader without payment.void', async ({ page }) => {
		await stubCardsTab(page);
		await stubPermissions(page, ['payment.void']);
		await openCards(page);
		await expect(cancelFor(page, 'CXL-GEN-1')).toHaveCount(0);
	});
});
