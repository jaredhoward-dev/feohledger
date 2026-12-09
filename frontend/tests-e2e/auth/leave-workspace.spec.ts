import type { Page, Route } from '@playwright/test';
import { expect, test } from '../fixtures/helpers';

/**
 * Profile → Account → **Leave this workspace** (`POST /api/auth/memberships/leave`,
 * #614 Phase 3, decisions §703, §714).
 *
 * The endpoint had no screen. This pins the browser's half:
 *
 *  - the panel says what leaving means before anything is asked;
 *  - the owner is told to transfer ownership first, and gets no button (the
 *    page knows `is_owner`);
 *  - leaving asks for the account step-up in `ui/AccountStepUpDialog` and
 *    posts it as `step_up`;
 *  - every refusal the page cannot know in advance (the only workspace, the
 *    last admin, an unrecorded trail) is stated in the dialog in the reader's
 *    language, and the dialog stays open;
 *  - a leave ends the session and lands on this host's sign-in page, which
 *    says what happened and offers the workspace-address lookup.
 *
 * The leave itself is stubbed — a real one would remove the shared e2e user
 * from its tenant. The rules are pytest's (`test_workspace_owner.py`,
 * `test_membership_invitations_reviews.py`).
 */

/** `/api/auth/me` as the server answers, with the owner flag and the account
 *  factors pinned so the step-up asks for the password only. */
async function stubMe(page: Page, isOwner: boolean) {
	await page.route(
		(url) => url.pathname === '/api/auth/me',
		async (route) => {
			if (route.request().method() !== 'GET') return route.fallback();
			const real = await route.fetch();
			const body = await real.json();
			await route.fulfill({
				response: real,
				json: {
					...body,
					is_owner: isOwner,
					has_password: true,
					password_sign_in_closed: false,
					mfa_enabled: false
				}
			});
		}
	);
}

async function json(route: Route, body: unknown, status: number) {
	await route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
}

async function openLeave(page: Page) {
	await page.goto('/profile?section=account');
	const panel = page.getByTestId('leave-workspace');
	await expect(panel).toContainText('Leaving ends your access to this workspace only.');
	return panel;
}

test.describe('/profile — Leave this workspace', () => {
	test('the owner is told to transfer ownership and offered no button', async ({ page }) => {
		await stubMe(page, true);
		const panel = await openLeave(page);
		await expect(panel.getByTestId('leave-workspace-owner')).toHaveText(
			'You own this workspace, so you can’t leave it. Transfer ownership to another admin first.'
		);
		await expect(panel.getByTestId('leave-workspace-open')).toHaveCount(0);
	});

	for (const [code, sentence] of [
		[
			'membership_leave_only_workspace',
			"This is the only workspace your account belongs to, so it can't be left."
		],
		[
			'membership_leave_last_admin',
			'You are this workspace’s last active admin, so you can’t leave it.'
		],
		[
			'membership_leave_unrecorded',
			'Leaving could not be recorded in this workspace’s audit trail, so it did not happen.'
		]
	] as const) {
		test(`a ${code} refusal is stated in the dialog`, async ({ page }) => {
			await stubMe(page, false);
			await page.route(
				(url) => url.pathname === '/api/auth/memberships/leave',
				(route) =>
					json(
						route,
						{ detail: { code, message: 'server English', params: {} } },
						code === 'membership_leave_unrecorded' ? 503 : 409
					)
			);
			const panel = await openLeave(page);
			await panel.getByTestId('leave-workspace-open').click();
			const dialog = page.getByRole('dialog', { name: 'Leave this workspace?' });
			await expect(dialog).toContainText('You lose access to this workspace at once');
			await dialog.getByLabel('Your password').fill('demo');
			await dialog.getByTestId('account-step-up-confirm').click();
			const error = dialog.getByTestId('account-step-up-error');
			await expect(error).toContainText(sentence);
			await expect(error).not.toContainText('server English');
			await expect(dialog).toBeVisible();
			await expect(page).toHaveURL(/\/profile/);
		});
	}

	test('a leave posts the step-up and lands on sign-in, which says what happened', async ({
		page
	}) => {
		await stubMe(page, false);
		const posted: unknown[] = [];
		await page.route(
			(url) => url.pathname === '/api/auth/memberships/leave',
			(route) => {
				posted.push(route.request().postDataJSON());
				return route.fulfill({ status: 204 });
			}
		);
		const panel = await openLeave(page);
		await panel.getByTestId('leave-workspace-open').click();
		const dialog = page.getByRole('dialog', { name: 'Leave this workspace?' });
		await dialog.getByLabel('Your password').fill('demo');
		await dialog.getByTestId('account-step-up-confirm').click();

		await expect(page).toHaveURL(/\/login\?reason=left_workspace$/);
		await expect(page.getByText('You left this workspace.')).toBeVisible();
		expect(posted).toEqual([{ step_up: { password: 'demo' } }]);
	});
});
