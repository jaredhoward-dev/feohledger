import type { Page } from '@playwright/test';
import {
	API_BASE,
	authedTenantHeaders,
	controlPsql,
	createUserWithKnownPassword,
	currentTenantSlug,
	expect,
	test
} from '../fixtures/helpers';

/**
 * /admin → Users: the workspace owner (decisions §703).
 *
 *   - the owner's row carries an "Owner" badge and offers nobody a way to
 *     remove or deactivate it, saying why;
 *   - only the owner sees "Transfer ownership", in another member's edit
 *     dialog (not as a row action), and its confirmation collects the
 *     account step-up the server asks for.
 *
 * The roster's `is_owner` flags come from the real backend (the worker
 * workspace's owner is its seeded admin: `scripts/seed.py` sets it, as
 * `provision_tenant` does for the account that signs up). Who the SIGNED-IN
 * account is to the page (`/api/auth/me`'s `is_owner`) is set per test, and
 * the transfer itself is answered here so the shared workspace keeps its
 * owner; the server rules (owner only, step-up, the lock, the audit row) are
 * pinned by the backend's workspace-owner tests.
 */

function ownerEmail(): string {
	return controlPsql(
		`SELECT u.email FROM organizations o JOIN memberships m ON m.id = o.owner_membership_id ` +
			`JOIN users u ON u.id = m.user_id WHERE o.slug = '${currentTenantSlug()}'`
	).trim();
}

/** Answer `/api/auth/me` as the real one, with the signed-in account's
 *  ownership set as the test needs. */
async function meAs(page: Page, patch: Record<string, unknown>) {
	await page.route(
		(url) => url.pathname === '/api/auth/me',
		async (route) => {
			const real = await route.fetch();
			const body = await real.json();
			await route.fulfill({ response: real, json: { ...body, ...patch } });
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

test.describe('/admin roster — the workspace owner', () => {
	test("the owner's row is badged and cannot be removed or deactivated", async ({ page }) => {
		const email = ownerEmail();
		expect(email, 'the worker workspace has an owner (scripts/seed.py)').toContain('@');
		await meAs(page, { is_owner: false });
		await page.goto('/admin');
		await searchRoster(page, email);

		const row = page.locator('table tbody tr', { hasText: email });
		await expect(row.getByTestId('owner-badge')).toHaveText('Owner');
		await expect(row.getByTestId('owner-protected')).toHaveText(
			"The owner can't be removed or deactivated. Transfer ownership first. If the owner has left, an admin can claim ownership."
		);
		await expect(row.getByRole('button', { name: 'Remove from workspace' })).toHaveCount(0);
		await expect(row.getByRole('button', { name: 'Deactivate' })).toHaveCount(0);
		// Not selectable for the bulk delete, which would refuse the whole batch.
		await expect(row.getByRole('checkbox')).toHaveCount(0);
		// Nobody but the owner sees the transfer action, in a member's dialog.
		await row.getByRole('button', { name: /^Edit user / }).click();
		const edit = page.getByRole('dialog', { name: 'Edit user' });
		await expect(edit).toBeVisible();
		await expect(edit.getByTestId('transfer-ownership')).toHaveCount(0);
		await expect(page.getByRole('button', { name: 'Transfer ownership' })).toHaveCount(0);
	});

	test('only the owner sees Transfer ownership; it confirms with the step-up the server asks for', async ({
		page
	}) => {
		await page.goto('/');
		const member = await createUserWithKnownPassword(page, {
			mustChange: false,
			emailPrefix: 'e2e-owner-target'
		});
		const headers = await authedTenantHeaders(page);
		const posted: Record<string, unknown>[] = [];
		try {
			// No authenticator on the signed-in account: the first guess is the
			// password alone, and the server then asks for a second factor too.
			await meAs(page, {
				is_owner: true,
				has_password: true,
				password_sign_in_closed: false,
				mfa_enabled: false
			});
			await page.route(
				(url) => url.pathname === '/api/organization/owner/transfer',
				async (route) => {
					const body = route.request().postDataJSON() as Record<string, unknown>;
					posted.push(body);
					const proof = (body.step_up ?? {}) as Record<string, unknown>;
					if (!proof.code) {
						return route.fulfill({
							status: 403,
							json: {
								detail: {
									code: 'account_step_up_required',
									message: "Confirm it's you to continue: your password and a current authenticator code or passkey.",
									params: {},
									needs: ['password', 'second_factor']
								}
							}
						});
					}
					return route.fulfill({ json: { owner_user_id: member.id } });
				}
			);
			await page.goto('/admin');
			await searchRoster(page, member.email);
			const row = page.locator('table tbody tr', { hasText: member.email });
			// Not a row action: the roster's actions column stays the width the
			// 1666px layout guard measures (a11y/wide-layout.spec.ts).
			await expect(row.getByRole('button', { name: 'Transfer ownership' })).toHaveCount(0);
			await row.getByRole('button', { name: 'Edit user Password Test' }).click();
			const edit = page.getByRole('dialog', { name: 'Edit user' });
			await edit.getByRole('button', { name: 'Transfer ownership' }).click();
			await expect(edit).toHaveCount(0);

			const dialog = page.getByRole('dialog', { name: 'Transfer ownership to Password Test' });
			await expect(dialog).toContainText(`Password Test (${member.email}) will own this workspace.`);
			await expect(dialog.getByTestId('account-step-up-code')).toHaveCount(0);
			await dialog.getByLabel('Your password').fill('the-password');
			await dialog.getByTestId('account-step-up-confirm').click();

			// The server's `needs` adds the second factor; the dialog stays open.
			await expect(dialog.getByTestId('account-step-up-hint')).toHaveText(
				"To confirm it's you, enter your password and a current code from your authenticator app, or use a passkey."
			);
			await dialog.getByTestId('account-step-up-code').fill('123456');
			await dialog.getByTestId('account-step-up-confirm').click();

			await expect(page.getByText('Password Test now owns this workspace.')).toBeVisible();
			await expect(dialog).toHaveCount(0);
			expect(posted).toHaveLength(2);
			expect(posted[0]).toEqual({ user_id: member.id, step_up: { password: 'the-password' } });
			expect(posted[1]).toEqual({
				user_id: member.id,
				step_up: { password: 'the-password', code: '123456' }
			});
		} finally {
			await page.request.delete(`${API_BASE}/api/admin/users/${member.id}`, { headers });
		}
	});
});
