import type { Page, Route } from '@playwright/test';
import { expect, signInAndWait, test } from '../fixtures/helpers';

type TenantCreds = Parameters<typeof signInAndWait>[1];

/**
 * /payments — what a run says about its settled payments reaching the books,
 * and what the History tab's one date column means (#797, decisions §777).
 *
 * Runs tab: `payments_recorded` (settled payments the accounting system
 * confirmed, decisions §909) beside `payments_recordable` renders "Recorded in
 * accounting system" when they match, "n of m payments recorded" otherwise,
 * naming any whose outcome is not known, and nothing on a run with no settled
 * payment or no known outcome. The retry row action follows the SERVER's
 * `actions.sync_erp` verdict alone, so a fully recorded run keeps it (§583).
 *
 * History tab: the Date column is the PAID day for a settled payment
 * (`completed_at`), the created day — marked as such — for one still in
 * flight, and the header sorts on that same `date` key.
 */

const RUNS_LIST_PATH = '/api/payments/runs/';
// The row prints the id's first 8 characters, so the four must differ THERE.
const RUN_A = 'a1f777ed-0000-4000-8000-000000000001';
const RUN_B = 'b2f777ed-0000-4000-8000-000000000002';
const RUN_C = 'c3f777ed-0000-4000-8000-000000000003';
const RUN_D = 'd4f777ed-0000-4000-8000-000000000004';
const RUN_E = 'e5f777ed-0000-4000-8000-000000000005';
const RUN_F = 'f6f777ed-0000-4000-8000-000000000006';

/** `recorded` is `null` for a tenant with no accounting system configured;
 *  `recordable` is the settled payments FeohLedger itself made. */
function run(
	id: string,
	completed: number,
	recorded: number | null,
	recordable = completed,
	unknown = 0
) {
	return {
		id,
		status: completed > 0 ? 'completed' : 'draft',
		total_amount: '300.00',
		currency: 'USD',
		executed_at: completed > 0 ? '2026-09-01T10:05:00Z' : null,
		created_at: '2026-09-01T10:00:00Z',
		payment_count: Math.max(completed, 1),
		payments_completed: completed,
		payments_recordable: recordable,
		payments_recorded: recorded,
		payments_record_unknown: unknown,
		actions: {
			sync_erp:
				completed > 0
					? null
					: { code: 'payment_run_nothing_settled', message: 'Nothing settled' }
		}
	};
}

async function json(route: Route, body: unknown, status = 200) {
	await route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
}

async function openRuns(page: Page, who: TenantCreds) {
	await signInAndWait(page, who);
	await page.route(
		(url) => url.pathname === '/api/payments/execution-mode',
		(route) => json(route, { mode: 'processor', reason: 'configured' })
	);
	await page.route(
		(url) => url.pathname === RUNS_LIST_PATH,
		(route) =>
			json(route, {
				items: [
					run(RUN_A, 2, 2),
					run(RUN_B, 3, 1),
					run(RUN_C, 0, 0),
					run(RUN_D, 2, null, 2),
					run(RUN_E, 4, 2, 4, 1),
					run(RUN_F, 2, 0, 2, 2)
				],
				total: 6,
				page: 1,
				page_size: 100
			})
	);
	await page.goto('/payments');
	await page.getByRole('tab', { name: 'Runs', exact: true }).click();
}

const rowFor = (page: Page, id: string) =>
	page.locator('table tbody tr', { hasText: id.slice(0, 8) }).first();

test.describe('/payments Runs — the recorded state of a run', () => {
	test('a fully recorded run says so and keeps the idempotent retry', async ({ page, tenantAdmin }) => {
		await openRuns(page, tenantAdmin);
		const row = rowFor(page, RUN_A);
		const recorded = row.getByTestId('run-recorded');
		await expect(recorded).toHaveText('Recorded in accounting system');
		await expect(recorded).toHaveAttribute('data-recorded', '2');
		await expect(recorded).toHaveAttribute('data-settled', '2');
		await expect(
			row.getByRole('button', {
				name: `Retry recording in accounting system — payment run ${RUN_A.slice(0, 8)}`
			})
		).toBeVisible();
	});

	test('a partly recorded run counts what reached the books', async ({ page, tenantAdmin }) => {
		await openRuns(page, tenantAdmin);
		const row = rowFor(page, RUN_B);
		await expect(row.getByTestId('run-recorded')).toHaveText('1 of 3 payments recorded');
		await expect(
			row.getByRole('button', {
				name: `Retry recording in accounting system — payment run ${RUN_B.slice(0, 8)}`
			})
		).toBeVisible();
	});

	test('a run with nothing settled claims nothing and offers no retry', async ({ page, tenantAdmin }) => {
		await openRuns(page, tenantAdmin);
		const row = rowFor(page, RUN_C);
		await expect(row).toBeVisible();
		await expect(row.getByTestId('run-recorded')).toHaveCount(0);
		await expect(row.getByRole('button', { name: /Retry recording/ })).toHaveCount(0);
	});

	test('a tenant with no accounting system is told nothing about one', async ({
		page,
		tenantAdmin
	}) => {
		// `payments_recorded: null` — the sync-back marked the invoices paid with
		// no adapter, so "Recorded in accounting system" would be a false claim.
		await openRuns(page, tenantAdmin);
		const row = rowFor(page, RUN_D);
		await expect(row).toBeVisible();
		await expect(row.getByTestId('run-recorded')).toHaveCount(0);
	});

	test('a payment whose outcome is not known is named, never counted as recorded', async ({
		page,
		tenantAdmin
	}) => {
		await openRuns(page, tenantAdmin);
		await expect(rowFor(page, RUN_E).getByTestId('run-recorded')).toHaveText(
			'2 of 4 payments recorded, 1 not known'
		);
		// Every payment settled before outcomes were stored: no claim either way,
		// and the retry, which would find out, is still offered.
		const old = rowFor(page, RUN_F);
		await expect(old).toBeVisible();
		await expect(old.getByTestId('run-recorded')).toHaveCount(0);
		await expect(old.getByRole('button', { name: /Retry recording/ })).toBeVisible();
	});

	test('the run dialog says what its row says', async ({ page, tenantAdmin }) => {
		await openRuns(page, tenantAdmin);
		await page.route(
			(url) => url.pathname === `/api/payments/runs/${RUN_B}`,
			(route) =>
				json(route, {
					...run(RUN_B, 3, 1),
					initiated_by: null,
					requires_cfo_approval: false,
					cfo_approved_by: null,
					cfo_approved_at: null,
					actions: {},
					payments: []
				})
		);
		await rowFor(page, RUN_B).getByRole('button', { name: /^View payment run/ }).click();
		await expect(page.getByTestId('run-detail-recorded')).toHaveText('1 of 3 payments recorded');
	});

	// A draft that needs a CFO holds two badges, wider together than the column
	// in es and fr. At 200% text one word alone is wider than it (decisions
	// §1028): the column is px and the text rem, so the word breaks in its pill.
	for (const locale of ['en', 'de', 'es', 'fr', 'pt-BR', 'ja']) {
		test(`two badges stay inside the Status column at any width and text size (${locale})`, async ({
			page,
			tenantAdmin
		}) => {
			await signInAndWait(page, tenantAdmin);
			await page.addInitScript((lc) => localStorage.setItem('feoh_locale', lc), locale);
			await page.route(
				(url) => url.pathname === RUNS_LIST_PATH,
				(route) =>
					json(route, {
						items: [{ ...run(RUN_C, 0, 0), requires_cfo_approval: true, cfo_approved_at: null }],
						total: 1,
						page: 1,
						page_size: 100
					})
			);
			await page.goto('/payments?tab=runs');
			await expect(page.locator('html')).toHaveAttribute('lang', locale);
			const cell = rowFor(page, RUN_C).locator('td', { has: page.locator('.needs-cfo') });
			await expect(cell.locator('.badge')).toHaveCount(2);

			for (const width of [1280, 390]) {
				await page.setViewportSize({ width, height: 800 });
				for (const textSize of [100, 200]) {
					const where = `${width}px, ${textSize}% text`;
					const { overflow, badges } = await cell.evaluate((td, pct) => {
						document.documentElement.style.fontSize = `${pct}%`;
						return {
							overflow: td.scrollWidth - td.clientWidth,
							badges: [...td.querySelectorAll('.badge')].map((el) => {
								const { left, right, top, bottom } = el.getBoundingClientRect();
								return { left, right, top, bottom, clipped: el.scrollWidth > el.clientWidth };
							})
						};
					}, textSize);
					expect(overflow, `the badges leave the column (${where})`).toBeLessThanOrEqual(0);
					expect(badges.map((b) => b.clipped), `a badge is cut off (${where})`).toEqual([
						false,
						false
					]);
					const [first, second] = badges;
					expect(
						second.left >= first.right || second.top >= first.bottom,
						`the badges overlap (${where})`
					).toBe(true);
				}
			}
		});
	}
});

function payment(
	suffix: string,
	status: string,
	completedAt: string | null,
	extra: Record<string, unknown> = {}
) {
	return {
		id: `00000000-0000-0000-0000-0000000007${suffix}`,
		invoice_id: null,
		amount: '10.00',
		currency: 'USD',
		method: 'ach',
		status,
		reference: `DATE-${suffix}`,
		created_at: '2026-06-01T00:00:00Z',
		completed_at: completedAt,
		...extra
	};
}

/** A run's card leg: `completed` from the moment its card is minted (§543). */
function cardLeg(suffix: string, settled: boolean) {
	return payment(suffix, 'completed', '2026-06-10T00:00:00Z', {
		method: 'virtual_card',
		card_last_four: '4242',
		card_provider: 'mock',
		card_id: `00000000-0000-0000-0000-0000000008${suffix}`,
		card_charge_settled: settled
	});
}

test.describe('/payments History — the Date column is the paid day', () => {
	test('a settled payment shows when it was paid; an in-flight one its created day, marked', async ({
		page
	}) => {
		let sortSeen: string | null = null;
		const sortsSent: Array<string | null> = [];
		await page.route(
			(url) => url.pathname === '/api/payments' || url.pathname === '/api/payments/',
			(route) => {
				const q = new URL(route.request().url()).searchParams;
				sortSeen = q.get('sort');
				sortsSent.push(`${q.get('sort')}:${q.get('order')}`);
				return json(route, {
					items: [
						payment('a1', 'completed', '2026-06-15T00:00:00Z'),
						payment('b2', 'processing', null),
						// A failed leg carries a `completed_at` too (the day it failed).
						payment('c3', 'failed', '2026-06-20T00:00:00Z'),
						payment('d4', 'cancelled', null),
						cardLeg('e5', false),
						cardLeg('f6', true)
					],
					total: 6,
					page: 1,
					page_size: 20
				});
			}
		);
		await page.route(
			(url) => url.pathname === '/api/payments/counts',
			(route) =>
				json(route, {
					total: 6,
					by_status: { completed: 3, processing: 1, failed: 1, cancelled: 1 }
				})
		);
		await page.goto('/payments');
		await page.getByRole('tab', { name: 'History', exact: true }).click();

		// The tab's default order IS the Date column, newest first: the very
		// first history request already carries it, so the page is never
		// ordered by a fact it does not show.
		await expect.poll(() => sortsSent.length).toBeGreaterThan(0);
		expect(sortsSent[0]).toBe('date:desc');
		await expect(page).toHaveURL(/sort=date/);

		const paidRow = page.locator('table tbody tr', { hasText: 'DATE-a1' });
		const paidCell = paidRow.getByTestId('payment-date');
		await expect(paidCell).toContainText('15');
		await expect(paidCell.getByTestId('payment-created-on')).toHaveCount(0);

		const inFlightRow = page.locator('table tbody tr', { hasText: 'DATE-b2' });
		await expect(inFlightRow.getByTestId('payment-created-on')).toHaveText(
			'Created, not yet paid'
		);

		// Terminal, unpaid: the created day with a neutral qualifier — never
		// the failure day as a paid day, never "not yet paid".
		const failedRow = page.locator('table tbody tr', { hasText: 'DATE-c3' });
		// Its created day, not the day it failed (the year contains "20" too).
		await expect(failedRow.getByTestId('payment-date')).toContainText('Jun 1, 2026');
		await expect(failedRow.getByTestId('payment-date')).not.toContainText('Jun 20');
		await expect(failedRow.getByTestId('payment-created-on')).toHaveText('Created');
		const cancelledRow = page.locator('table tbody tr', { hasText: 'DATE-d4' });
		await expect(cancelledRow.getByTestId('payment-created-on')).toHaveText('Created');

		// A card leg's `completed_at` is the day its card was ISSUED; the
		// vendor's charge clears later, if at all (decisions §543, §790). The
		// cell keeps the date the sort reads and says what that day is.
		const openCard = page.locator('table tbody tr', { hasText: 'DATE-e5' });
		await expect(openCard.getByTestId('payment-date')).toContainText('Jun 10, 2026');
		await expect(openCard.getByTestId('payment-created-on')).toHaveText(
			'Card issued, not yet charged'
		);
		const chargedCard = page.locator('table tbody tr', { hasText: 'DATE-f6' });
		await expect(chargedCard.getByTestId('payment-created-on')).toHaveText('Card issued');

		// The header names the fact it sorts on, and the sort key it sends is
		// the backend's `date` (a CASE on the status: a completed payment's
		// `completed_at`, else `created_at` — decisions §777).
		const header = page.getByRole('columnheader', { name: /^Date/ });
		await expect(header).toBeVisible();
		// Clicking the already-descending header flips it ascending — still `date`.
		const sorted = page.waitForResponse(
			(r) => r.url().includes('/api/payments') && r.url().includes('order=asc')
		);
		// The header holds the sort button and, with the default sort active, the clear button.
		await header.getByRole('button', { name: 'Date', exact: true }).click();
		await sorted;
		expect(sortSeen).toBe('date');
		await expect(page).toHaveURL(/sort=date&order=asc/);
	});

	test('the × on the Date header returns to newest paid first, never to an unsorted list', async ({
		page
	}) => {
		const sortsSent: string[] = [];
		await page.route(
			(url) => url.pathname === '/api/payments' || url.pathname === '/api/payments/',
			(route) => {
				const q = new URL(route.request().url()).searchParams;
				sortsSent.push(`${q.get('sort')}:${q.get('order')}`);
				return json(route, {
					items: [payment('a1', 'completed', '2026-06-15T00:00:00Z')],
					total: 1,
					page: 1,
					page_size: 20
				});
			}
		);
		await page.route(
			(url) => url.pathname === '/api/payments/counts',
			(route) => json(route, { total: 1, by_status: { completed: 1 } })
		);
		// A shared link holding the flipped order: the header reads it back,
		// and with the Date column active its × is offered.
		await page.goto('/payments?tab=history&sort=date&order=asc');
		await expect.poll(() => sortsSent.length).toBeGreaterThan(0);
		expect(sortsSent[0]).toBe('date:asc');
		const header = page.getByRole('columnheader', { name: /^Date/ });
		await expect(header).toHaveAttribute('aria-sort', 'ascending');

		// × is the tab's DEFAULT, not "no sort": the request carries
		// `sort=date&order=desc` again and the URL says so, so a reload or the
		// back button lands on the same order.
		await header.getByRole('button', { name: 'Clear sort by Date', exact: true }).click();
		await expect.poll(() => sortsSent.at(-1)).toBe('date:desc');
		await expect(page).toHaveURL(/sort=date&order=desc/);
		await expect(header).toHaveAttribute('aria-sort', 'descending');
		// The default order is still an active sort on the Date column, so its ×
		// stays offered (the page never asks for an unsorted list).
		await expect(header.getByRole('button', { name: 'Clear sort by Date', exact: true })).toBeVisible();
	});

	test('an old ?sort=created_at bookmark still loads by created day, and no header claims it', async ({
		page
	}) => {
		const sortsSent: string[] = [];
		await page.route(
			(url) => url.pathname === '/api/payments' || url.pathname === '/api/payments/',
			(route) => {
				const q = new URL(route.request().url()).searchParams;
				sortsSent.push(`${q.get('sort')}:${q.get('order')}`);
				return json(route, {
					items: [payment('a1', 'completed', '2026-06-15T00:00:00Z')],
					total: 1,
					page: 1,
					page_size: 20
				});
			}
		);
		await page.route(
			(url) => url.pathname === '/api/payments/counts',
			(route) => json(route, { total: 1, by_status: { completed: 1 } })
		);
		// `created_at` is accepted for a bookmark saved before the Date column
		// (decisions §777): the very first request sends it unchanged, rather
		// than silently re-sorting the reader's link.
		await page.goto('/payments?tab=history&sort=created_at&order=desc');
		await expect.poll(() => sortsSent.length).toBeGreaterThan(0);
		expect(sortsSent[0]).toBe('created_at:desc');
		await expect(page).toHaveURL(/sort=created_at&order=desc/);
		// No column renders `created_at`, so no header may claim the order: the
		// Date header is inactive and offers no ×.
		const header = page.getByRole('columnheader', { name: /^Date/ });
		await expect(header).toHaveAttribute('aria-sort', 'none');
		await expect(header.getByRole('button', { name: /^Clear sort/ })).toHaveCount(0);
		for (const field of ['Method', 'Amount', 'Status']) {
			await expect(page.getByRole('columnheader', { name: new RegExp(`^${field}`) })).toHaveAttribute(
				'aria-sort',
				'none'
			);
		}
	});
});
