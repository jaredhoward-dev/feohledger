import { API_BASE, authedTenantHeaders, expect, test } from '../fixtures/helpers';
import { openPortalUsers, withVendorPortalUser } from './portal-users';

/**
 * /vendors — removing a supplier's portal login, and bringing it back.
 *
 * Removing a login deactivates it (decisions §715): the person is signed out
 * and can no longer sign in, and the row stays so its history still names
 * someone. **Deactivate** sits behind a confirmation that says so; the row
 * then reads "Deactivated" and offers **Reactivate** in place of the other
 * actions. Against the real backend. The refusal path is stubbed: an erased
 * login needs a privacy erasure, which is another flow's to run.
 */

test.describe('/vendors portal users — deactivate and reactivate (acme admin)', () => {
	test('deactivates a portal login, then reactivates it', async ({ page }) => {
		await page.goto('/vendors');
		await withVendorPortalUser(page, 'Deactivate', async (login) => {
			const { vendorId, vendorUserId, vendorName, email, fullName } = login;
			const dialog = await openPortalUsers(page, vendorName);
			const row = dialog.getByTestId('portal-user-row');
			await expect(row).toHaveCount(1);
			await expect(row.getByTestId('portal-user-status')).toHaveText('Has not set a password yet');

			await row.getByRole('button', { name: `Deactivate ${fullName}` }).click();
			const confirm = dialog.getByTestId('portal-deactivate-confirm');
			await expect(confirm).toContainText('can no longer sign in to the portal');
			await expect(confirm).toContainText('Their history is kept');

			const deactivated = page.waitForResponse(
				(r) =>
					r.url().endsWith(`/portal-users/${vendorUserId}/deactivate`) &&
					r.request().method() === 'POST'
			);
			await dialog.getByTestId('portal-deactivate-submit').click();
			expect((await deactivated).status()).toBe(200);

			await expect(page.getByText(`${fullName} can no longer sign in to the portal.`)).toBeVisible();
			await expect(confirm).toHaveCount(0);
			await expect(row.getByTestId('portal-user-status')).toHaveText('Deactivated');
			// The login is still listed, with its address: nothing was deleted.
			await expect(row).toContainText(email);
			// A deactivated login is offered only its way back.
			await expect(row.getByRole('button', { name: `Reset password for ${fullName}` })).toHaveCount(0);
			await expect(row.getByRole('button', { name: `Deactivate ${fullName}` })).toHaveCount(0);

			// The server agrees, and inviting the address again points at Reactivate.
			const headers = await authedTenantHeaders(page);
			const listed = await page.request.get(`${API_BASE}/api/vendors/${vendorId}/portal-users`, {
				headers
			});
			expect((await listed.json())[0].is_active).toBe(false);
			const reinvite = await page.request.post(
				`${API_BASE}/api/vendors/${vendorId}/portal-users`,
				{ headers, data: { email, full_name: fullName } }
			);
			expect(reinvite.status()).toBe(409);
			expect((await reinvite.json()).detail.code).toBe('portal_user_address_deactivated');

			await row.getByRole('button', { name: `Reactivate ${fullName}` }).click();
			await expect(dialog.getByTestId('portal-reactivate-confirm')).toContainText(
				'with the password they had'
			);
			const reactivated = page.waitForResponse(
				(r) =>
					r.url().endsWith(`/portal-users/${vendorUserId}/reactivate`) &&
					r.request().method() === 'POST'
			);
			await dialog.getByTestId('portal-reactivate-submit').click();
			expect((await reactivated).status()).toBe(200);

			await expect(page.getByText(`${fullName} can sign in to the portal again.`)).toBeVisible();
			await expect(row.getByTestId('portal-user-status')).toHaveText('Has not set a password yet');
			await expect(row.getByRole('button', { name: `Deactivate ${fullName}` })).toBeVisible();
		});
	});

	test('a refused reactivation is stated in place; an erased login is offered nothing', async ({
		page
	}) => {
		await page.goto('/vendors');
		await withVendorPortalUser(page, 'Reactivate', async (login) => {
			const { vendorId, vendorUserId, vendorName, fullName } = login;
			const headers = await authedTenantHeaders(page);
			const off = await page.request.post(
				`${API_BASE}/api/vendors/${vendorId}/portal-users/${vendorUserId}/deactivate`,
				{ headers, data: {} }
			);
			expect(off.status()).toBe(200);

			await page.route(
				(url) => /\/api\/vendors\/[^/]+\/portal-users\/[^/]+\/reactivate$/.test(url.pathname),
				(route) =>
					route.fulfill({
						status: 409,
						contentType: 'application/json',
						body: JSON.stringify({
							detail: { code: 'portal_user_erased', message: 'server English', params: {} }
						})
					})
			);
			const dialog = await openPortalUsers(page, vendorName);
			await dialog.getByRole('button', { name: `Reactivate ${fullName}` }).click();
			await dialog.getByTestId('portal-reactivate-submit').click();
			const error = dialog.getByTestId('portal-reactivate-error');
			await expect(error).toHaveAttribute('role', 'alert');
			await expect(error).toContainText('erased under a privacy request');
			await expect(dialog.getByTestId('portal-reactivate-submit')).toBeEnabled();

			// The list's own answer for an erased login: a status and no action.
			await page.route(
				(url) => /\/api\/vendors\/[^/]+\/portal-users$/.test(url.pathname),
				async (route) => {
					const resp = await route.fetch();
					const rows = await resp.json();
					await route.fulfill({
						response: resp,
						json: rows.map((u: object) => ({ ...u, is_active: false, erased: true }))
					});
				}
			);
			const reopened = await openPortalUsers(page, vendorName);
			const row = reopened.getByTestId('portal-user-row');
			await expect(row.getByTestId('portal-user-status')).toHaveText(
				'Erased under a privacy request'
			);
			await expect(row.getByRole('button')).toHaveCount(0);
		});
	});
});
