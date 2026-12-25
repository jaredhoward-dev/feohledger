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

const NOT_OWN = { can_change: false, reason: 'account_proof_required', pending: null };

const refusal = (code: string) => ({ detail: { code, message: 'server English', params: {} } });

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

	test('a refused address is stated on its own field', async ({ page }) => {
		await stub(page, (route) =>
			route.request().method() === 'POST'
				? { status: 422, body: refusal('email_change_same_address') }
				: { status: 200, body: { can_change: true, reason: null, pending: null } }
		);
		await page.goto('/profile?section=account');
		await page.getByTestId('email-address-open').click();
		const dialog = page.getByRole('dialog', { name: 'Change your email address' });
		const field = dialog.getByTestId('email-address-new');
		await field.fill('ada@new.example');
		await dialog.getByLabel('Your password').fill('demo');
		await dialog.getByTestId('account-step-up-confirm').click();
		await expect(field).toHaveAttribute('aria-invalid', 'true');
		await expect(field).toHaveAccessibleDescription(/already your account's address/);
		await expect(field).toBeFocused();
	});

	test("a session that is not the account's own is told what to do", async ({ page }) => {
		await stub(page, () => ({ status: 200, body: NOT_OWN }));
		await page.goto('/profile?section=account');
		const card = page.getByTestId('email-address-card');
		await expect(card).toContainText('sign in with your own password');
		await expect(card.getByRole('button')).toHaveCount(0);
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
		await expect(
			panel.getByRole('heading', { name: 'Your address was changed' })
		).toBeFocused();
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

	test("a session that is not the account's own is told so, not that the link expired", async ({
		page
	}) => {
		await stub(page, () => ({ status: 200, body: NOT_OWN }));
		await page.goto('/profile/confirm-email?token=mailed-token');
		await expect(page.getByTestId('confirm-email').getByRole('alert')).toContainText(
			'sign in with your own password'
		);
	});

	test('a failed read, then a busy server, can each be tried again', async ({ page }) => {
		let reads = 0;
		let presses = 0;
		await stub(page, (route) => {
			if (route.request().method() === 'POST') {
				presses += 1;
				return presses === 1
					? { status: 503, body: refusal('email_change_unavailable') }
					: { status: 200, body: { email: PENDING.new_email } };
			}
			reads += 1;
			return reads === 1
				? { status: 500, body: { detail: 'boom' } }
				: { status: 200, body: { can_change: true, reason: null, pending: PENDING } };
		});
		await page.goto('/profile/confirm-email?token=mailed-token');
		const panel = page.getByTestId('confirm-email');
		await panel.getByRole('button', { name: 'Retry' }).click();
		await panel.getByTestId('confirm-email-btn').click();
		await expect(panel.getByTestId('confirm-email-retry')).toContainText('nothing changed');
		await panel.getByTestId('confirm-email-btn').click();
		await expect(panel).toContainText('Your address was changed');
	});

	test('a refused confirmation is stated and offers no button', async ({ page }) => {
		await stub(page, (route) =>
			route.request().method() === 'POST'
				? { status: 410, body: refusal('email_change_invalid') }
				: { status: 200, body: { can_change: true, reason: null, pending: PENDING } }
		);
		await page.goto('/profile/confirm-email?token=mailed-token');
		const panel = page.getByTestId('confirm-email');
		await panel.getByTestId('confirm-email-btn').click();
		await expect(panel.getByRole('alert')).toContainText("This link can't be used");
		await expect(panel.getByTestId('confirm-email-btn')).toHaveCount(0);
	});

	test('a change that could not sign out elsewhere is shown as made', async ({ page }) => {
		await stub(page, (route) =>
			route.request().method() === 'POST'
				? { status: 503, body: refusal('email_changed_not_signed_out') }
				: { status: 200, body: { can_change: true, reason: null, pending: PENDING } }
		);
		await page.goto('/profile/confirm-email?token=mailed-token');
		const panel = page.getByTestId('confirm-email');
		await panel.getByTestId('confirm-email-btn').click();
		await expect(panel).toContainText('Your address was changed');
		await expect(panel.getByTestId('confirm-email-warning')).toContainText(
			'other sessions may still be signed in'
		);
	});
});
