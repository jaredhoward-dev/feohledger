import type { Page } from '@playwright/test';
import { expect, test } from '../fixtures/helpers';

/**
 * The owner of a workspace with no admin restores their own admin access
 * (decisions §703), through the UI:
 *
 *   1. the no-admin notice offers the OWNER "Restore admin access" (everyone
 *      else is told who to contact);
 *   2. the request confirms with the account's password and says where the
 *      confirmation link went and until when;
 *   3. the emailed link (`/owner-recovery?token=…`) restores the admin role,
 *      leaves the address bar, and the notice goes;
 *   4. the same link again, or one an admin made unnecessary, says so.
 *
 * The worker workspace has admins, so `/api/auth/me` is answered here as a
 * workspace with none, and the three owner endpoints are answered here too:
 * the link's token never reaches this suite (it is mailed, and lives only as
 * a hash in Redis). The server half (owner only, no admin only, the step-up,
 * the single-use token, the admin grant and its audit row) is pinned by the
 * backend's workspace-owner tests.
 */

const TOKEN = 'e2e-owner-recovery-token';
const EXPIRES = '2030-01-01T12:30:00Z';

/** `/api/auth/me` as the real one, as the owner of a workspace with no admin
 *  until `state.recovered`, then as an admin again. */
async function stubNoAdminOwner(page: Page, state: { recovered: boolean }) {
	await page.route(
		(url) => url.pathname === '/api/auth/me',
		async (route) => {
			const real = await route.fetch();
			const body = await real.json();
			await route.fulfill({
				response: real,
				json: {
					...body,
					has_password: true,
					password_sign_in_closed: false,
					mfa_enabled: false,
					is_owner: true,
					workspace_without_admin: !state.recovered,
					can_recover_admin: !state.recovered,
					no_admin_contact: null
				}
			});
		}
	);
}

test.describe('restoring the owner’s admin access', () => {
	test('request with the password, then the emailed link restores it once', async ({ page }) => {
		const state = { recovered: false };
		await stubNoAdminOwner(page, state);
		const requested: unknown[] = [];
		await page.route(
			(url) => url.pathname === '/api/organization/owner/recover',
			async (route) => {
				requested.push(route.request().postDataJSON());
				await route.fulfill({ status: 202, json: { email_sent: true, expires_at: EXPIRES } });
			}
		);
		let confirms = 0;
		await page.route(
			(url) => url.pathname === '/api/organization/owner/recover/confirm',
			async (route) => {
				confirms += 1;
				const { token } = route.request().postDataJSON() as { token: string };
				if (token === TOKEN && !state.recovered) {
					state.recovered = true;
					return route.fulfill({ json: { recovered: true } });
				}
				return route.fulfill({
					status: 410,
					json: {
						detail: {
							code: 'owner_recovery_invalid',
							message: "This confirmation link can't be used.",
							params: {}
						}
					}
				});
			}
		);

		// 1. The owner is offered recovery, not told to contact someone.
		await page.goto('/');
		const notice = page.getByTestId('no-admin-notice');
		await expect(notice).toContainText(
			'This workspace has no admin right now. You own it, so you can restore your own admin access.'
		);
		await expect(notice).not.toContainText('Contact');

		// 2. Request the link: the account's password confirms it.
		await notice.getByRole('button', { name: 'Restore admin access' }).click();
		const dialog = page.getByRole('dialog', { name: 'Restore your admin access' });
		await expect(dialog.getByTestId('account-step-up-confirm')).toBeDisabled();
		await dialog.getByLabel('Your password').fill('the-password');
		await dialog.getByRole('button', { name: 'Email me the link' }).click();
		await expect(dialog).toHaveCount(0);
		await expect(page.getByTestId('owner-recovery-sent')).toContainText(
			'We sent a confirmation link to'
		);
		expect(requested).toEqual([{ step_up: { password: 'the-password' } }]);

		// 3. The link restores the admin role; the token leaves the address bar
		//    and the notice goes once `/me` is reread.
		await page.goto(`/owner-recovery?token=${TOKEN}`);
		const panel = page.getByTestId('owner-recovery');
		await expect(panel).toHaveAttribute('data-phase', 'done');
		await expect(panel).toContainText('Your admin access is restored');
		await expect(page).not.toHaveURL(/token=/);
		await expect(page.getByTestId('no-admin-notice')).toHaveCount(0);
		expect(confirms).toBe(1);

		// 4. The same link again: spent.
		await page.goto(`/owner-recovery?token=${TOKEN}`);
		await expect(panel).toHaveAttribute('data-phase', 'invalid');
		await expect(panel).toContainText("This link can't be used");
		expect(confirms).toBe(2);
	});

	test('a link an admin made unnecessary says so', async ({ page }) => {
		await stubNoAdminOwner(page, { recovered: false });
		await page.route(
			(url) => url.pathname === '/api/organization/owner/recover/confirm',
			(route) =>
				route.fulfill({
					status: 409,
					json: {
						detail: {
							code: 'workspace_has_admin',
							message: 'This workspace already has an admin.',
							params: {}
						}
					}
				})
		);
		await page.goto(`/owner-recovery?token=${TOKEN}`);
		const panel = page.getByTestId('owner-recovery');
		await expect(panel).toHaveAttribute('data-phase', 'has_admin');
		await expect(panel).toContainText('This workspace already has an admin');
	});

	test('a member who is not the owner is told the owner can restore admin, with no recovery offered', async ({
		page
	}) => {
		await page.route(
			(url) => url.pathname === '/api/auth/me',
			async (route) => {
				const real = await route.fetch();
				const body = await real.json();
				await route.fulfill({
					response: real,
					json: {
						...body,
						is_owner: false,
						workspace_without_admin: true,
						can_recover_admin: false,
						no_admin_contact: null,
						no_admin_owner: 'Dana Client'
					}
				});
			}
		);
		await page.goto('/');
		const notice = page.getByTestId('no-admin-notice');
		await expect(notice).toContainText('Its owner, Dana Client, can restore their admin access.');
		await expect(notice).not.toContainText('support');
		await expect(notice.getByRole('button', { name: 'Restore admin access' })).toHaveCount(0);
	});
});

test.describe('the recovery link while signed out', () => {
	test.use({ storageState: { cookies: [], origins: [] } });

	test('the auth wall carries the link through sign-in', async ({ page }) => {
		await page.goto(`/owner-recovery?token=${TOKEN}`);
		await expect(page).toHaveURL(/\/login\?next=/);
		expect(new URL(page.url()).searchParams.get('next')).toBe(`/owner-recovery?token=${TOKEN}`);
	});
});
