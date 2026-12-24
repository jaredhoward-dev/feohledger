import type { Page, Route } from '@playwright/test';
import { expect, test } from '../fixtures/helpers';

/**
 * Profile → Account → **Email address**, and `/profile/confirm-email`
 * (`/api/auth/account/email`, decisions §952).
 *
 * The endpoints are stubbed: a real change would move the worker's seeded
 * admin to another address. Their rules are pytest's
 * (`test_account_email_change.py`); this pins what the pages send, that opening
 * the link alone sends nothing, and that the token leaves the address bar.
 */

const PENDING = { new_email: 'ada@new.example', expires_at: '2099-01-01T00:00:00+00:00' };

type Answer = { status: number; body?: unknown };

async function stub(page: Page, answer: (route: Route) => Answer) {
	await page.route(
		(url) => url.pathname.startsWith('/api/auth/account/email'),
		async (route) => {
			const { status, body } = answer(route);
			await route.fulfill({
				status,
				contentType: 'application/json',
				body: body === undefined ? '' : JSON.stringify(body)
			});
		}
	);
}

test.describe('/profile — Email address', () => {
	test('asks with the step-up, shows what waits, and cancels it', async ({ page }) => {
		const posted: unknown[] = [];
		await stub(page, (route) => {
			const method = route.request().method();
			if (method === 'POST') {
				posted.push(route.request().postDataJSON());
				return { status: 202, body: PENDING };
			}
			if (method === 'DELETE') return { status: 204 };
			return { status: 200, body: { can_change: true, reason: null, pending: null } };
		});
		await page.goto('/profile?section=account');
		const card = page.getByTestId('email-address-card');
		await card.getByTestId('email-address-open').click();
		const dialog = page.getByRole('dialog', { name: 'Change your email address' });
		await dialog.getByTestId('email-address-new').fill('ada@new.example');
		await dialog.getByLabel('Your password').fill('demo');
		await dialog.getByTestId('account-step-up-confirm').click();
		await expect(dialog).toHaveCount(0);
		await expect(card.getByTestId('email-address-status')).toContainText('ada@new.example');
		expect(posted).toEqual([{ new_email: 'ada@new.example', step_up: { password: 'demo' } }]);

		await card.getByTestId('email-address-cancel').click();
		await expect(card.getByTestId('email-address-cancel')).toHaveCount(0);
		await expect(card.getByTestId('email-address-status')).toBeFocused();
	});

	test('a managed account is told why and offered nothing', async ({ page }) => {
		await stub(page, () => ({
			status: 200,
			body: { can_change: false, reason: 'email_change_managed', pending: null }
		}));
		await page.goto('/profile?section=account');
		const card = page.getByTestId('email-address-card');
		await expect(card).toContainText('Ask its administrator');
		await expect(card.getByRole('button')).toHaveCount(0);
	});
});

test.describe('/profile/confirm-email', () => {
	test('opening the link sends nothing; pressing Confirm does', async ({ page }) => {
		const posted: unknown[] = [];
		await stub(page, (route) => {
			if (route.request().method() === 'POST') {
				posted.push(route.request().postDataJSON());
				return { status: 200, body: { email: PENDING.new_email } };
			}
			return { status: 200, body: { can_change: true, reason: null, pending: PENDING } };
		});
		await page.goto('/profile/confirm-email?token=mailed-token');
		const panel = page.getByTestId('confirm-email');
		await expect(panel).toContainText('ada@new.example');
		await expect(page).not.toHaveURL(/token=/);
		expect(posted).toEqual([]);
		await panel.getByTestId('confirm-email-btn').click();
		await expect(panel).toContainText('Your address was changed');
		expect(posted).toEqual([{ token: 'mailed-token' }]);
	});

	test('a link for another account, or an expired one, is stated', async ({ page }) => {
		await stub(page, () => ({
			status: 200,
			body: { can_change: true, reason: null, pending: null }
		}));
		await page.goto('/profile/confirm-email?token=mailed-token');
		const panel = page.getByTestId('confirm-email');
		await expect(panel.getByRole('alert')).toContainText("This link can't be used");
		await expect(panel.getByTestId('confirm-email-btn')).toHaveCount(0);
	});
});
