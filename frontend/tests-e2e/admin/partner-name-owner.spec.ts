import type { Page } from '@playwright/test';
import { expect, signInAndWait, stubPartnerCapability, test } from '../fixtures/helpers';

/**
 * A client workspace a partner created before owners existed has no owner
 * (the 0171 backfill leaves it for review), so nobody there can confirm its
 * admins or claim ownership (#614 Phase 3, decisions §703). Through the UI:
 *
 *   1. Partner Admin marks such a child "No owner" and offers "Name the
 *      client's owner"; naming one mails the link and the row then reads
 *      "Owner invited, not yet joined";
 *   2. its detach confirmation says nobody has been named, never that a named
 *      owner will accept;
 *   3. the workspace's no-admin notice says the partner can name an owner,
 *      never that the owner "has not joined yet";
 *   4. an admin grant with no record of who made it reads "Not yet confirmed
 *      as one of your own admins" on the roster, never "added by a partner".
 *
 * The partner API, `/api/auth/me` and the roster rows are answered here (the
 * worker workspace is neither a partner nor stranded); who may name an owner,
 * the guards, the two paths and the handover are pinned by
 * `backend/tests/test_workspace_owner.py`.
 */

const STRANDED = {
	id: '00000000-0000-4000-8000-0000000007b1',
	name: 'Stranded Client',
	slug: 'stranded-client',
	plan: 'free',
	product_name: '',
	partner_link_via: 'provision',
	owner_pending: false,
	can_name_owner: true
};

function overview(children: Record<string, unknown>[]) {
	return {
		organization_id: '00000000-0000-4000-8000-000000000451',
		name: 'Firm',
		is_partner: true,
		children,
		child_limit: 5,
		children_provisioned: 1
	};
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

test.describe('/admin/partner — a client workspace with no owner', () => {
	test.use({ storageState: { cookies: [], origins: [] } });

	test('the partner names the client’s owner and the row says it is pending', async ({
		page
	}) => {
		await stubPartnerCapability(page);
		let named = false;
		await page.route(
			(url) => url.pathname === '/api/partner',
			(route) =>
				route.fulfill({
					json: overview([
						named ? { ...STRANDED, owner_pending: true, can_name_owner: false } : STRANDED
					])
				})
		);
		const posted: Record<string, unknown>[] = [];
		await page.route(
			(url) => url.pathname === `/api/partner/children/${STRANDED.id}/owner`,
			async (route) => {
				posted.push(route.request().postDataJSON() as Record<string, unknown>);
				named = true;
				await route.fulfill({
					json: {
						child_id: STRANDED.id,
						owner_email: 'owner@stranded.example',
						expires_at: '2030-01-03T12:00:00Z'
					}
				});
			}
		);
		await signInAndWait(page);
		await page.goto('/admin/partner');

		const row = page.getByRole('row').filter({ hasText: STRANDED.name });
		await expect(row.getByTestId('child-owner-missing')).toHaveText('No owner');
		await row
			.getByRole('button', { name: `Name the client's owner for ${STRANDED.name}` })
			.click();
		const dialog = page.getByRole('dialog', { name: `Name ${STRANDED.name}'s owner` });
		await expect(dialog).toContainText(
			`${STRANDED.name} has no owner, so nobody there can confirm its admins or take ownership.`
		);
		await dialog.getByTestId('name-owner-email').fill('owner@stranded.example');
		await dialog.getByTestId('name-owner-name').fill('Client Owner');
		await dialog.getByRole('button', { name: 'Send the link' }).click();

		await expect(page.getByText('A link went to owner@stranded.example.')).toBeVisible();
		await expect(dialog).toHaveCount(0);
		expect(posted).toEqual([
			{ owner_email: 'owner@stranded.example', owner_name: 'Client Owner' }
		]);
		await expect(row.getByTestId('child-owner-pending')).toHaveText(
			'Owner invited, not yet joined'
		);
		await expect(row.getByTestId('child-owner-missing')).toHaveCount(0);
		await expect(
			row.getByRole('button', { name: `Name the client's owner for ${STRANDED.name}` })
		).toHaveCount(0);
	});

	test('the detach confirmation says nobody has been named', async ({ page }) => {
		await stubPartnerCapability(page);
		await page.route(
			(url) => url.pathname === '/api/partner',
			(route) => route.fulfill({ json: overview([STRANDED]) })
		);
		await page.route(
			(url) => url.pathname === `/api/partner/children/${STRANDED.id}/detach-preview`,
			(route) =>
				route.fulfill({
					json: {
						members_ending: 0,
						members: [],
						child_name: STRANDED.name,
						invitations_pending: 0,
						leaves_no_admin: true,
						leaves_no_owner: true,
						owner_pending: false
					}
				})
		);
		await signInAndWait(page);
		await page.goto('/admin/partner');
		await page
			.getByRole('row')
			.filter({ hasText: STRANDED.name })
			.getByRole('button', { name: `Detach for ${STRANDED.name}` })
			.click();
		const note = page.getByTestId('detach-no-admin');
		await expect(note).toContainText('nobody has been named as its owner');
		await expect(note).toContainText("Name the client's owner from this page before you detach");
		await expect(note).not.toContainText('accepts their invitation');
	});
});

test.describe('a workspace a partner created, with no owner', () => {
	test('the no-admin notice says the partner can name an owner', async ({ page }) => {
		await meAs(page, {
			workspace_without_admin: true,
			no_admin_dependent_only: true,
			no_admin_contact: 'Firm LLP',
			no_admin_owner: null,
			no_admin_owner_state: 'partner_can_name',
			is_owner: false,
			can_recover_admin: false,
			owner_confirmation_needed: false
		});
		await page.goto('/');
		const notice = page.getByTestId('no-admin-notice');
		await expect(notice).toContainText(
			'It has no owner yet. Firm LLP, who manages it with you, can name its owner from Partner Admin.'
		);
		await expect(notice).not.toContainText('has not joined yet');
	});

	test('an admin grant with no record of its source reads unconfirmed', async ({ page }) => {
		const id = '00000000-0000-4000-8000-0000000000cc';
		await page.route(
			(url) => url.pathname === '/api/admin/users',
			async (route) => {
				const real = await route.fetch();
				const body = await real.json();
				const items = body.items as Record<string, unknown>[];
				items.unshift({
					...items[0],
					id,
					email: 'e2e-unrecorded@example.test',
					full_name: 'E2E Unrecorded',
					is_active: true,
					pending: false,
					is_owner: false,
					via_partner: null,
					independent: false,
					independence_unrecorded: true,
					roles: [{ id: 'r', name: 'admin' }]
				});
				await route.fulfill({ response: real, json: body });
			}
		);
		await page.goto('/admin');
		const row = page.locator('table tbody tr', { hasText: 'e2e-unrecorded@example.test' });
		await expect(row.getByTestId('user-unconfirmed-admin')).toHaveText(
			'Not yet confirmed as one of your own admins'
		);
		await expect(row.getByTestId('user-unconfirmed-admin-hint')).toHaveText(
			"Confirm them if they are one of your own people: they then count as this workspace's own admin."
		);
		await expect(row.getByTestId('user-dependent-admin')).toHaveCount(0);
		await expect(row).not.toContainText('added by a partner');
	});
});
