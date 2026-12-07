import type { Page } from '@playwright/test';

import { expect, test } from '../fixtures/helpers';
import { dashboardResponse, type DashboardPatch } from './fixture';

/**
 * Dashboard — "To do today" (production sandbox finding F07).
 *
 * The page used to say nothing about what to do: a big red Exceptions number
 * with no explanation, and no line saying a bill waited for approval. The list
 * names each thing waiting on someone, as a link to the list holding it. The
 * reader's own approval queue comes from `/api/invoices/counts?
 * awaiting_my_decision=true` (the "My Approvals" set), so a bill the reader
 * created and may not approve is "waiting for another approver", never "waiting
 * for your approval" (finding F08's contradiction, on the dashboard).
 *
 * Both reads are stubbed: these states are not producible on demand against a
 * seeded tenant, and the list's rule is what is under test.
 */

async function stub(page: Page, patch: DashboardPatch, awaitingMine: number) {
	await page.route(
		(url) => url.pathname === '/api/dashboard',
		(route) => route.fulfill({ json: dashboardResponse(patch) })
	);
	await page.route(
		(url) =>
			url.pathname === '/api/invoices/counts' &&
			url.searchParams.get('awaiting_my_decision') === 'true',
		(route) => route.fulfill({ json: { counts: {}, total: awaitingMine } })
	);
}

test.describe('dashboard — to do today', () => {
	test('names what waits on the reader, on others, and what is broken', async ({ page }) => {
		await stub(
			page,
			{ pipeline: { ready_for_review: 3, failed: 1, paid: 2 }, openExceptions: 2 },
			1
		);
		await page.goto('/');

		const todo = page.getByTestId('dashboard-todo');
		await expect(todo.getByRole('heading', { name: 'To do today' })).toBeVisible({
			timeout: 15_000
		});
		await expect(todo.getByRole('link')).toHaveText([
			'1 bill is waiting for your approval',
			'2 bills are waiting for another approver',
			'1 bill could not be read or sent and needs fixing',
			'2 exceptions need a decision'
		]);
		await expect(todo.getByRole('link', { name: /waiting for your approval/ })).toHaveAttribute(
			'href',
			'/invoices?awaiting_my_decision=1'
		);
		await expect(todo.getByRole('link', { name: /needs fixing/ })).toHaveAttribute(
			'href',
			'/invoices?status=failed'
		);
		await expect(todo.getByRole('link', { name: /exceptions need/ })).toHaveAttribute(
			'href',
			'/exceptions'
		);
	});

	test('a bill only someone else may approve is never called yours (F08)', async ({ page }) => {
		await stub(page, { pipeline: { ready_for_review: 1 } }, 0);
		await page.goto('/');

		const todo = page.getByTestId('dashboard-todo');
		await expect(todo.getByRole('link')).toHaveText(['1 bill is waiting for another approver'], {
			timeout: 15_000
		});
		await expect(todo).not.toContainText('your approval');
	});

	test('says so when nothing waits', async ({ page }) => {
		await stub(page, { pipeline: { paid: 6 } }, 0);
		await page.goto('/');

		await expect(page.getByTestId('dashboard-todo-clear')).toHaveText(
			'Nothing needs you right now.',
			{ timeout: 15_000 }
		);
		await expect(page.getByTestId('dashboard-todo').getByRole('link')).toHaveCount(0);
	});
});
