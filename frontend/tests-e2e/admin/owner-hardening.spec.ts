import type { Page } from '@playwright/test';
import { controlPsql, currentTenantSlug, expect, test } from '../fixtures/helpers';

/**
 * Round-3 hardening of the owner model (decisions §703), through the UI:
 *
 *   1. another admin sees the owner's sign-in address read-only, and no
 *      password reset or session end on the owner's row (only the owner
 *      changes those);
 *   2. money roles held because a partner's team member who added someone
 *      left are named on the roster, and the workspace's own admin confirms
 *      them with the same action;
 *   3. an owner a partner named confirms the workspace is theirs from the
 *      notice, with the account step-up;
 *   4. someone whose roles are held is told so on every page;
 *   5. the owner makes a partner's former team member the workspace's own,
 *      with the account step-up, where the server offers it (decisions §949).
 *
 * The server half (the refusals, the holds, the confirmation and their audit
 * rows) is pinned by the backend's workspace-owner and admin-independence
 * tests; `/api/auth/me` and the roster are answered here where a state the
 * worker workspace does not have is needed.
 */

function ownerEmail(): string {
	return controlPsql(
		`SELECT u.email FROM organizations o JOIN memberships m ON m.id = o.owner_membership_id ` +
			`JOIN users u ON u.id = m.user_id WHERE o.slug = '${currentTenantSlug()}'`
	).trim();
}

async function meAs(page: Page, patch: () => Record<string, unknown>) {
	await page.route(
		(url) => url.pathname === '/api/auth/me',
		async (route) => {
			const real = await route.fetch();
			const body = await real.json();
			await route.fulfill({ response: real, json: { ...body, ...patch() } });
		}
	);
}

async function searchRoster(page: Page, text: string) {
	const listed = page.waitForResponse(
		(r) => r.url().includes('/api/admin/users?') && r.url().includes('search=') && r.ok()
	);
	await page.getByRole('textbox', { name: 'Search users' }).fill(text);
	await listed;
}

test.describe('owner model hardening', () => {
	test('another admin cannot touch the owner’s address, password or sessions', async ({
		page
	}) => {
		const email = ownerEmail();
		expect(email, 'the worker workspace has an owner (scripts/seed.py)').toContain('@');
		// The signed-in admin is the owner in reality; answered as someone
		// else, the owner's row is another person's.
		await meAs(page, () => ({ id: '00000000-0000-4000-8000-0000000000bb', is_owner: false }));
		await page.goto('/admin');
		await searchRoster(page, email);
		const row = page.locator('table tbody tr', { hasText: email });
		await expect(row.getByTestId('owner-badge')).toBeVisible();
		await expect(row.getByRole('button', { name: 'Sign out of this workspace' })).toHaveCount(0);
		await row.getByRole('button', { name: /^Edit user / }).click();
		const edit = page.getByRole('dialog', { name: 'Edit user' });
		await expect(edit.getByLabel('Email')).toHaveAttribute('readonly', '');
		await expect(edit.getByTestId('owner-account-locked')).toHaveText(
			'Only the owner can change their own email address, reset their password or end their sessions.'
		);
		await expect(edit.getByRole('button', { name: 'Reset password' })).toHaveCount(0);
	});

	test('held roles are named on the roster and released by confirming', async ({ page }) => {
		const email = ownerEmail();
		const heldId = '00000000-0000-4000-8000-0000000000cc';
		const confirmed: string[] = [];
		await page.route(
			(url) => url.pathname === '/api/admin/users',
			async (route) => {
				const real = await route.fetch();
				const body = await real.json();
				const items = body.items as Record<string, unknown>[];
				if (Array.isArray(items) && items.length > 0) {
					items.push({
						...items[0],
						id: heldId,
						email: 'e2e-held@example.test',
						full_name: 'E2E Held',
						is_owner: false,
						independent: false,
						pending: false,
						is_active: true,
						roles: [{ id: 'r', name: 'ap_manager' }],
						held_roles: confirmed.length ? [] : ['ap_manager']
					});
				}
				await route.fulfill({ response: real, json: body });
			}
		);
		await page.route(
			(url) => url.pathname === `/api/admin/users/${heldId}/confirm-independent`,
			async (route) => {
				confirmed.push(heldId);
				await route.fulfill({
					json: {
						id: heldId,
						email: 'e2e-held@example.test',
						full_name: 'E2E Held',
						is_active: true,
						roles: [{ id: 'r', name: 'ap_manager' }],
						created_at: '2030-01-01T00:00:00Z',
						pending: false,
						is_owner: false,
						independent: false,
						held_roles: []
					}
				});
			}
		);
		await page.goto('/admin');
		await searchRoster(page, email);
		const row = page.locator('table tbody tr', { hasText: 'e2e-held@example.test' });
		await expect(row.getByTestId('user-held-roles')).toHaveText('Roles on hold: AP Manager');
		await row.getByRole('button', { name: 'Confirm and release roles' }).click();
		await expect(row.getByTestId('user-held-roles')).toHaveCount(0);
		expect(confirmed).toEqual([heldId]);
	});

	test('the owner makes a partner’s former team member the workspace’s own', async ({ page }) => {
		const email = ownerEmail();
		const formerId = '00000000-0000-4000-8000-0000000000dd';
		const rehomed: unknown[] = [];
		await meAs(page, () => ({
			has_password: true,
			password_sign_in_closed: false,
			mfa_enabled: false
		}));
		await page.route(
			(url) => url.pathname === '/api/admin/users',
			async (route) => {
				const real = await route.fetch();
				const body = await real.json();
				const items = body.items as Record<string, unknown>[];
				if (Array.isArray(items) && items.length > 0) {
					items.push({
						...items[0],
						id: formerId,
						email: 'e2e-former@example.test',
						full_name: 'E2E Former',
						is_owner: false,
						independent: false,
						pending: false,
						is_active: true,
						roles: [{ id: 'r', name: 'admin' }],
						can_rehome: rehomed.length === 0
					});
				}
				await route.fulfill({ response: real, json: body });
			}
		);
		await page.route(
			(url) => url.pathname === '/api/organization/owner/rehome',
			async (route) => {
				rehomed.push(route.request().postDataJSON());
				await route.fulfill({ json: { user_id: formerId } });
			}
		);
		await page.goto('/admin');
		await searchRoster(page, email);
		const row = page.locator('table tbody tr', { hasText: 'e2e-former@example.test' });
		await expect(row.getByTestId('user-can-rehome')).toBeVisible();
		await row.getByRole('button', { name: /^Make them our own/ }).click();
		const dialog = page.getByTestId('rehome-member-dialog');
		await dialog.getByLabel('Your password').fill('the-password');
		await dialog.getByTestId('account-step-up-confirm').click();
		await expect(dialog).toHaveCount(0);
		// The row is reread: an admin is confirmed next, as anyone's would be.
		await expect(row.getByTestId('user-can-rehome')).toHaveCount(0);
		await expect(row.getByRole('button', { name: /^Make them our own/ })).toHaveCount(0);
		expect(rehomed).toEqual([{ user_id: formerId, step_up: { password: 'the-password' } }]);
		// The button that opened the dialog is gone with the reread; focus stays
		// on the row, not at the top of the page.
		await expect(row.getByRole('button', { name: 'Edit user E2E Former' })).toBeFocused();
	});

	test('a refused re-homing says why and leaves the row as it was', async ({ page }) => {
		const email = ownerEmail();
		const formerId = '00000000-0000-4000-8000-0000000000de';
		await meAs(page, () => ({
			has_password: true,
			password_sign_in_closed: false,
			mfa_enabled: false
		}));
		await page.route(
			(url) => url.pathname === '/api/admin/users',
			async (route) => {
				const real = await route.fetch();
				const body = await real.json();
				const items = body.items as Record<string, unknown>[];
				if (Array.isArray(items) && items.length > 0) {
					items.push({
						...items[0],
						id: formerId,
						email: 'e2e-returned@example.test',
						full_name: 'E2E Returned',
						is_owner: false,
						independent: false,
						pending: false,
						is_active: true,
						roles: [{ id: 'r', name: 'admin' }],
						can_rehome: true
					});
				}
				await route.fulfill({ response: real, json: body });
			}
		);
		// They rejoined the partner after the page was read.
		await page.route(
			(url) => url.pathname === '/api/organization/owner/rehome',
			(route) =>
				route.fulfill({
					status: 409,
					json: { detail: { code: 'rehome_partner_not_ended', message: 'server words' } }
				})
		);
		await page.goto('/admin');
		await searchRoster(page, email);
		const row = page.locator('table tbody tr', { hasText: 'e2e-returned@example.test' });
		const action = row.getByRole('button', { name: /^Make them our own/ });
		await action.click();
		const dialog = page.getByTestId('rehome-member-dialog');
		await dialog.getByLabel('Your password').fill('the-password');
		await dialog.getByTestId('account-step-up-confirm').click();
		await expect(dialog.getByRole('alert')).toContainText(
			'This person still works for the partner that manages this workspace.'
		);
		await page.keyboard.press('Escape');
		await expect(dialog).toHaveCount(0);
		await expect(action).toBeFocused();
	});

	test('the roster says which partner named the owner until they confirm', async ({ page }) => {
		const email = ownerEmail();
		await page.goto('/admin');
		await searchRoster(page, email);
		const row = page.locator('table tbody tr', { hasText: email });
		// The worker workspace's owner signed up themselves: no note.
		await expect(row.getByTestId('owner-badge')).toBeVisible();
		await expect(row.getByTestId('owner-named-by')).toHaveCount(0);

		await page.route(
			(url) => url.pathname === '/api/admin/users',
			async (route) => {
				const real = await route.fetch();
				const body = await real.json();
				for (const item of (body.items ?? []) as Record<string, unknown>[]) {
					if (item.is_owner) item.owner_named_by = 'Ledger & Co';
				}
				await route.fulfill({ response: real, json: body });
			}
		);
		await page.reload();
		await searchRoster(page, email);
		await expect(row.getByTestId('owner-named-by')).toHaveText(
			'Owner named by Ledger & Co, not yet confirmed'
		);
	});

	test('an owner a partner named confirms the workspace is theirs', async ({ page }) => {
		const state = { confirmed: false };
		await meAs(page, () => ({
			has_password: true,
			password_sign_in_closed: false,
			mfa_enabled: false,
			is_owner: true,
			owner_confirmation_needed: !state.confirmed,
			workspace_without_admin: !state.confirmed,
			no_admin_dependent_only: true,
			can_recover_admin: false,
			no_admin_contact: null
		}));
		const posted: unknown[] = [];
		await page.route(
			(url) => url.pathname === '/api/organization/owner/confirm',
			async (route) => {
				posted.push(route.request().postDataJSON());
				state.confirmed = true;
				await route.fulfill({ json: { confirmed: true } });
			}
		);
		await page.goto('/');
		const notice = page.getByTestId('no-admin-notice');
		await expect(notice.getByTestId('owner-confirm-notice')).toContainText(
			'A partner set up this workspace and named you its owner.'
		);
		await notice.getByRole('button', { name: 'Confirm ownership' }).click();
		const dialog = page.getByRole('dialog', { name: 'Confirm this workspace is yours' });
		await dialog.getByLabel('Your password').fill('the-password');
		await dialog.getByTestId('account-step-up-confirm').click();
		await expect(page.getByText('Ownership confirmed.')).toBeVisible();
		await expect(page.getByTestId('no-admin-notice')).toHaveCount(0);
		expect(posted).toEqual([{ step_up: { password: 'the-password' } }]);
	});

	test('someone whose roles are held is told so on every page', async ({ page }) => {
		await meAs(page, () => ({ held_roles: ['ap_manager'] }));
		await page.goto('/');
		await expect(page.getByTestId('held-roles-notice')).toContainText(
			'Some of your roles are on hold: AP Manager.'
		);
	});
});
