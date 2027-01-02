import type { Page } from '@playwright/test';
import { expect, test } from '../fixtures/helpers';

/**
 * /admin → Users: two rows whose address this page does not change.
 *
 *   1. The caller's own: read-only in the edit dialog, with where it is
 *      changed and a link to the profile's address card (decisions §973).
 *   2. The waiting invitation of the owner a partner named: it can only be
 *      sent again, so the row and the dialog offer nothing the server refuses
 *      (decisions §1003).
 *
 * The refusals are pinned by `test_account_email_change.py` and
 * `test_workspace_owner.py`.
 */

const INVITATION_ID = '00000000-0000-4000-8000-0000000010f3';
const INVITED = 'e2e-client-owner@example.test';
const HELD =
	"This invitation makes the person the workspace's owner. You can only send it again.";

/** The roster with the owner's invitation added: the worker workspace has
 *  no partner to have sent one. */
async function rosterWithOwnerInvitation(page: Page, patch: Record<string, unknown> = {}) {
	await page.route(
		(url) => url.pathname === '/api/admin/users',
		async (route) => {
			const real = await route.fetch();
			const body = await real.json();
			const items = body.items as Record<string, unknown>[];
			items.unshift({
				...items[0],
				id: INVITATION_ID,
				email: INVITED,
				full_name: 'E2E Client Owner',
				is_owner: false,
				owner_named_by: null,
				independent: false,
				is_active: true,
				pending: true,
				invite_expires_at: '2099-01-03T12:00:00Z',
				roles: [{ id: 'r', name: 'admin' }],
				held_roles: [],
				owner_invitation_held: true,
				...patch
			});
			body.total += 1;
			await route.fulfill({ response: real, json: body });
		}
	);
}

test.describe('/admin → Users — addresses this page does not change', () => {
	test('your own address is read-only and the link opens the profile’s address card', async ({
		page,
		tenantAdmin
	}) => {
		await page.goto('/admin');
		const row = page.locator('table tbody tr', { hasText: tenantAdmin.email });
		await expect(row.locator('.you-badge')).toBeVisible();
		await row.getByRole('button', { name: /^Edit user / }).click();
		const dialog = page.getByRole('dialog', { name: 'Edit user' });
		const email = dialog.getByLabel('Email');
		await expect(email).toHaveValue(tenantAdmin.email);
		await expect(email).toHaveAttribute('readonly', '');
		// Tied to the field, so a screen reader hears why.
		await expect(email).toHaveAccessibleDescription(/You change your own email address/);
		const hint = dialog.getByTestId('own-email-elsewhere');
		await expect(hint).toContainText(
			'You change your own email address from your profile, and confirm it from the new address.'
		);
		await hint.getByRole('link', { name: 'Open your profile' }).click();
		await expect(page).toHaveURL(/\/profile(\?|$)/);
		await expect(page.getByTestId('email-address-card')).toBeVisible();
	});

	test('the owner’s waiting invitation can only be sent again', async ({ page }) => {
		await rosterWithOwnerInvitation(page);
		await page.goto('/admin');
		const row = page.locator('table tbody tr', { hasText: INVITED });
		await expect(row.getByTestId('user-pending')).toHaveText('Invited');
		await expect(row.getByTestId('owner-invitation-held')).toHaveText(HELD);
		await expect(row.getByRole('checkbox')).toHaveCount(0);
		await expect(row.getByRole('button', { name: 'Deactivate' })).toHaveCount(0);
		await expect(row.getByRole('button', { name: /Remove from workspace/ })).toHaveCount(0);

		await row.getByRole('button', { name: /^Edit user / }).click();
		const dialog = page.getByRole('dialog', { name: 'Edit user' });
		await expect(dialog.getByLabel('Email')).toHaveAttribute('readonly', '');
		await expect(dialog.getByTestId('owner-invitation-locked')).toHaveText(HELD);
		const roles = dialog.getByRole('group', { name: 'Roles' }).getByRole('checkbox');
		await expect(roles.first()).toBeVisible();
		for (const role of await roles.all()) await expect(role).toBeDisabled();
		await expect(dialog.getByRole('button', { name: 'Send a new sign-in link' })).toBeEnabled();
	});

	test('one deactivated before can be activated, and nothing else', async ({ page }) => {
		await rosterWithOwnerInvitation(page, { is_active: false });
		await page.goto('/admin');
		const row = page.locator('table tbody tr', { hasText: INVITED });
		await expect(row.getByRole('button', { name: 'Activate' })).toBeVisible();
		await expect(row.getByTestId('owner-invitation-held')).toBeVisible();
		await expect(row.getByRole('button', { name: /Remove from workspace/ })).toHaveCount(0);
	});
});
