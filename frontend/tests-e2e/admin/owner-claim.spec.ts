import type { Page } from '@playwright/test';
import { controlPsql, currentTenantSlug, expect, test } from '../fixtures/helpers';

/**
 * Ownership claims (decisions §703, Ownership claim).
 *
 *   - an admin `/api/auth/me` says may claim (`can_claim_owner`, decisions
 *     §898) finds "Claim ownership" in
 *     the owner's edit dialog (which also says in text what Owner means),
 *     confirms with the account step-up, and the open claim shows above the
 *     roster without a Cancel (only the owner cancels);
 *   - the owner sees the claim on every page and cancels it with their account
 *     step-up, and on
 *     the roster; their own row says where Transfer lives;
 *   - the claimant withdraws their own claim with one click;
 *   - with no owner there is no row to claim from, so the notice at the top
 *     of each page offers the same claim.
 *
 * The roster (and its `is_owner` flags) is the real backend's;
 * the worker workspace's owner is its seeded admin, the signed-in account.
 * Who that account is to the page (`/api/auth/me`) and the claim routes are
 * answered here so the shared workspace keeps its owner; the server rules
 * (who may claim, one at a time, the step-up, the wait, the lapse, the
 * lock) are pinned by backend/tests/test_owner_claims.py.
 */

const CLAIM_URL = '/api/organization/owner/claim';

function ownerEmail(): string {
	return controlPsql(
		`SELECT u.email FROM organizations o JOIN memberships m ON m.id = o.owner_membership_id ` +
			`JOIN users u ON u.id = m.user_id WHERE o.slug = '${currentTenantSlug()}'`
	).trim();
}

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

const CLAIM = {
	claimant_user_id: '00000000-0000-4000-8000-000000000001',
	claimant_name: 'Pat Claimant',
	started_at: '2030-01-01T09:00:00Z',
	completes_at: '2030-01-15T09:00:00Z',
	expedited: false
};

test.describe('ownership claim', () => {
	/**
	 * Each action here ends with the page re-reading `/api/auth/me`, which
	 * `meAs` answers through `route.fetch()`. That re-read can still be in
	 * flight when the last assertion resolves, and the teardown then disposes
	 * the response under the handler. Retire the handlers first, as
	 * `a11y/target-size.spec.ts` explains.
	 */
	test.afterEach(async ({ page }) => {
		await page.unrouteAll({ behavior: 'ignoreErrors' });
	});

	test('an independent admin claims ownership from the owner’s edit dialog', async ({ page }) => {
		const email = ownerEmail();
		expect(email, 'the worker workspace has an owner (scripts/seed.py)').toContain('@');
		// The page sees the signed-in admin as NOT the owner, and as one who
		// may claim (`can_claim_owner`, the server's verdict), so the claim is
		// offered on the owner's row. The owner's row is theirs in reality, so
		// it is shown as another person's by answering `/me` with a different id.
		await meAs(page, {
			id: '00000000-0000-4000-8000-0000000000aa',
			is_owner: false,
			can_claim_owner: true,
			has_password: true,
			password_sign_in_closed: false,
			mfa_enabled: false
		});
		const posted: Record<string, unknown>[] = [];
		let open = false;
		await page.route(
			(url) => url.pathname === CLAIM_URL,
			async (route) => {
				if (route.request().method() === 'POST') {
					posted.push(route.request().postDataJSON() as Record<string, unknown>);
					open = true;
					return route.fulfill({ status: 201, json: { claim: CLAIM } });
				}
				return route.fulfill({ json: { claim: open ? CLAIM : null } });
			}
		);
		await page.goto('/admin');
		await searchRoster(page, email);
		const row = page.locator('table tbody tr', { hasText: email });
		await row.getByRole('button', { name: /^Edit user / }).click();
		const edit = page.getByRole('dialog', { name: 'Edit user' });
		await expect(edit.getByTestId('owner-help')).toHaveText(
			'The owner is who this workspace belongs to. Nobody else can remove them or take away their admin role, and they can always get admin access back.'
		);
		await expect(edit.getByTestId('claim-ownership')).toContainText(
			'ownership moves to you after 14 days, or 24 hours when the owner is not one of the workspace\'s own admins.'
		);
		await edit.getByRole('button', { name: 'Claim ownership' }).click();
		await expect(edit).toHaveCount(0);

		const dialog = page.getByRole('dialog', { name: 'Claim ownership of this workspace' });
		await expect(dialog).toContainText('is emailed now and every day until they cancel the claim or it completes.');
		await dialog.getByLabel('Your password').fill('the-password');
		await dialog.getByTestId('account-step-up-confirm').click();

		await expect(page.getByText('Ownership claimed. The owner has been emailed.')).toBeVisible();
		expect(posted).toEqual([{ step_up: { password: 'the-password' } }]);
		const pending = page.getByTestId('owner-claim-pending');
		await expect(pending).toContainText('Pat Claimant has claimed ownership. Unless the owner cancels, it moves to them on');
		// Only the owner cancels.
		await expect(pending.getByRole('button', { name: 'Cancel claim' })).toHaveCount(0);
	});

	test('the owner sees the claim on every page and cancels it with their step-up', async ({
		page
	}) => {
		const email = ownerEmail();
		let cancelled = false;
		const cancelBodies: unknown[] = [];
		await page.route(
			(url) => url.pathname === '/api/auth/me',
			async (route) => {
				const real = await route.fetch();
				const body = await real.json();
				await route.fulfill({
					response: real,
					json: {
						...body,
						is_owner: true,
						owner_claim_by: cancelled ? null : 'Pat Claimant',
						owner_claim_completes_at: cancelled ? null : CLAIM.completes_at
					}
				});
			}
		);
		await page.route(
			(url) => url.pathname === CLAIM_URL || url.pathname === `${CLAIM_URL}/cancel`,
			async (route) => {
				if (route.request().url().endsWith('/cancel')) {
					cancelBodies.push(route.request().postDataJSON());
					cancelled = true;
					return route.fulfill({ status: 204, body: '' });
				}
				return route.fulfill({ json: { claim: cancelled ? null : CLAIM } });
			}
		);
		await page.goto('/admin');
		const notice = page.getByTestId('owner-claim-notice');
		await expect(notice).toContainText(
			'Pat Claimant has claimed ownership of this workspace. Unless you cancel, it moves to them on'
		);
		await expect(page.getByTestId('owner-claim-pending')).toBeVisible();
		// The owner's own row says where Transfer lives.
		await searchRoster(page, email);
		const row = page.locator('table tbody tr', { hasText: email });
		await expect(row.getByTestId('owner-transfer-where')).toHaveText(
			'To hand ownership to someone, open their row and choose Transfer ownership.'
		);

		// One action, confirmed with the owner's account step-up.
		await notice.getByTestId('owner-claim-cancel').click();
		const dialog = page.getByTestId('owner-claim-cancel-dialog');
		await expect(page.getByRole('dialog', { name: 'Cancel the ownership claim?' })).toBeVisible();
		await expect(dialog).toContainText(
			"You keep ownership of this workspace and Pat Claimant's claim ends."
		);
		expect(cancelBodies).toEqual([]);
		await dialog.getByLabel('Your password').fill('the-password');
		await dialog.getByTestId('account-step-up-confirm').click();
		await expect(page.getByText('Claim cancelled. You still own this workspace.')).toBeVisible();
		expect(cancelBodies).toEqual([{ step_up: { password: 'the-password' } }]);
		await expect(notice).toHaveCount(0);
	});

	test('the claimant withdraws their own claim with one click', async ({ page }) => {
		const claimantId = '00000000-0000-4000-8000-0000000000aa';
		await meAs(page, { id: claimantId, is_owner: false });
		let withdrawn = false;
		await page.route(
			(url) => url.pathname === CLAIM_URL || url.pathname === `${CLAIM_URL}/withdraw`,
			async (route) => {
				if (route.request().url().endsWith('/withdraw')) {
					withdrawn = true;
					return route.fulfill({ status: 204, body: '' });
				}
				return route.fulfill({
					json: { claim: withdrawn ? null : { ...CLAIM, claimant_user_id: claimantId } }
				});
			}
		);
		await page.goto('/admin');
		const pending = page.getByTestId('owner-claim-pending');
		await expect(pending).toContainText('Pat Claimant has claimed ownership.');
		// The claimant withdraws; they do not cancel (that is the owner's).
		await expect(pending.getByRole('button', { name: 'Cancel claim' })).toHaveCount(0);
		await pending.getByRole('button', { name: 'Withdraw claim' }).click();
		await expect(page.getByText('Ownership claim withdrawn.')).toBeVisible();
		await expect(pending).toHaveCount(0);
		expect(withdrawn).toBe(true);
	});

	test('with no owner, the notice on every page offers the claim', async ({ page }) => {
		// What `/me` tells an admin of a workspace nobody owns (decisions
		// §898): no roster row offers the claim, so the notice does.
		await meAs(page, {
			is_owner: false,
			can_claim_owner: true,
			workspace_without_owner: true,
			has_password: true,
			password_sign_in_closed: false,
			mfa_enabled: false
		});
		const posted: Record<string, unknown>[] = [];
		await page.route(
			(url) => url.pathname === CLAIM_URL,
			async (route) => {
				if (route.request().method() === 'POST') {
					posted.push(route.request().postDataJSON() as Record<string, unknown>);
					return route.fulfill({ status: 201, json: { claim: CLAIM } });
				}
				return route.fulfill({ json: { claim: null } });
			}
		);
		await page.goto('/');
		const notice = page.getByTestId('no-admin-notice');
		await expect(notice.getByTestId('owner-claim-offer')).toContainText(
			'This workspace has no owner of its own. You can claim ownership'
		);
		await notice.getByRole('button', { name: 'Claim ownership' }).click();
		const dialog = page.getByRole('dialog', { name: 'Claim ownership of this workspace' });
		await dialog.getByLabel('Your password').fill('the-password');
		await dialog.getByTestId('account-step-up-confirm').click();
		await expect(page.getByText('Ownership claimed.', { exact: true })).toBeVisible();
		expect(posted).toEqual([{ step_up: { password: 'the-password' } }]);
	});
});
