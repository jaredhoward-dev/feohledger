import { expect, test } from '../fixtures/helpers';
import { openPortalUsers, withVendorPortalUser } from './portal-users';

/**
 * /vendors — a vendor's supplier-portal users, and the AP-side password reset.
 *
 * `POST /api/vendors/{id}/portal-users/{userId}/reset-password` existed with no
 * button, while the invite confirmation told AP to "use Reset password" when a
 * set-password link never arrived. Now a **Portal users** row action lists the
 * vendor's logins and offers **Reset password** behind a confirmation that
 * says what a reset does; success names the address the new link went to and
 * nothing credential-bearing.
 *
 * Against the real backend (the console email adapter takes the mail). The
 * vendor is created fresh and removed by `withVendorPortalUser`
 * (`./portal-users.ts`). The refusal path is stubbed:
 * a mail outage cannot be produced on demand.
 */

test.describe('/vendors portal users — reset password (acme admin)', () => {
	test('lists the vendor’s portal user and resets their password', async ({ page }) => {
		await page.goto('/vendors');
		await withVendorPortalUser(page, 'Reset', async ({ vendorId, vendorName, email }) => {
			const dialog = await openPortalUsers(page, vendorName);
			const row = dialog.getByTestId('portal-user-row');
			await expect(row).toHaveCount(1);
			await expect(row).toContainText('E2E Reset Contact');
			await expect(row).toContainText(email);
			// Invited, link not redeemed yet.
			await expect(row.getByTestId('portal-user-status')).toHaveText('Has not set a password yet');

			await row.getByRole('button', { name: 'Reset password for E2E Reset Contact' }).click();
			const confirm = dialog.getByTestId('portal-reset-confirm');
			await expect(confirm).toContainText('Their current password stops working now');
			await expect(confirm).toContainText(email);

			const resetResp = page.waitForResponse(
				(r) =>
					r.url().includes(`/api/vendors/${vendorId}/portal-users/`) &&
					r.url().endsWith('/reset-password') &&
					r.request().method() === 'POST'
			);
			await dialog.getByTestId('portal-reset-submit').click();
			const resp = await resetResp;
			expect(resp.status()).toBe(200);
			// Nothing credential-bearing comes back (decisions §283).
			const body = await resp.json();
			expect(body).not.toHaveProperty('temp_password');
			expect(JSON.stringify(body)).not.toContain('token=');

			await expect(
				page.getByText(`Password reset. We emailed ${email} a link to choose a new one.`)
			).toBeVisible();
			await expect(confirm).toHaveCount(0);
			await expect(row.getByTestId('portal-user-status')).toHaveText('Has not set a password yet');
		});
	});

	test('a refused reset is stated in place and keeps the confirmation open', async ({ page }) => {
		await page.goto('/vendors');
		await withVendorPortalUser(page, 'Reset', async ({ vendorName }) => {
			await page.route(
				(url) => /\/api\/vendors\/[^/]+\/portal-users\/[^/]+\/reset-password$/.test(url.pathname),
				(route) =>
					route.fulfill({
						status: 503,
						contentType: 'application/json',
						body: JSON.stringify({
							detail: {
								code: 'set_password_link_unavailable',
								message: 'server English',
								params: {}
							}
						})
					})
			);
			const dialog = await openPortalUsers(page, vendorName);
			await dialog
				.getByRole('button', { name: 'Reset password for E2E Reset Contact' })
				.click();
			await dialog.getByTestId('portal-reset-submit').click();
			const error = dialog.getByTestId('portal-reset-error');
			await expect(error).toHaveAttribute('role', 'alert');
			await expect(error).not.toHaveText('server English');
			await expect(error).not.toBeEmpty();
			await expect(dialog.getByTestId('portal-reset-submit')).toBeEnabled();
		});
	});
});
