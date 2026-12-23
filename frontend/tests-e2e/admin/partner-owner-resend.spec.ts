import type { Page } from '@playwright/test';
import { expect, signInAndWait, stubPartnerCapability, test } from '../fixtures/helpers';

/**
 * Partner Admin → a client workspace whose named owner has not joined yet
 * (#614 Phase 3, decisions §703): the row says "Owner invited, not yet
 * joined", and "Send owner a new link" sends one whatever state the first
 * link is in. The partner API is answered here (the worker workspace is not
 * a partner); which links are re-sent or issued afresh, and to whom, is
 * pinned by `backend/tests/test_workspace_owner.py`.
 */

const PENDING = {
	id: '00000000-0000-4000-8000-0000000007a1',
	name: 'Pending Client',
	slug: 'pending-client',
	plan: 'free',
	product_name: '',
	partner_link_via: 'provision',
	owner_pending: true
};
const JOINED = {
	...PENDING,
	id: '00000000-0000-4000-8000-0000000007a2',
	name: 'Joined Client',
	slug: 'joined-client',
	owner_pending: false
};

async function stubPartnerWithChildren(page: Page) {
	await stubPartnerCapability(page);
	await page.route(
		(url) => url.pathname === '/api/partner',
		(route) =>
			route.fulfill({
				json: {
					organization_id: '00000000-0000-4000-8000-000000000450',
					name: 'Firm',
					is_partner: true,
					children: [PENDING, JOINED],
					child_limit: 5,
					children_provisioned: 2
				}
			})
	);
}

test.describe('/admin/partner — a client owner who has not joined', () => {
	test.use({ storageState: { cookies: [], origins: [] } });

	test('the row says so and the partner sends the owner a new link', async ({ page }) => {
		await stubPartnerWithChildren(page);
		const resent: string[] = [];
		await page.route(
			(url) => /^\/api\/partner\/children\/[^/]+\/owner-invitation\/resend$/.test(url.pathname),
			async (route) => {
				resent.push(new URL(route.request().url()).pathname.split('/')[4]);
				await route.fulfill({
					json: { child_id: PENDING.id, expires_at: '2030-01-03T12:00:00Z', sent: true }
				});
			}
		);
		await signInAndWait(page);
		await page.goto('/admin/partner');

		const pendingRow = page.getByRole('row').filter({ hasText: PENDING.name });
		const joinedRow = page.getByRole('row').filter({ hasText: JOINED.name });
		await expect(pendingRow.getByTestId('child-owner-pending')).toHaveText(
			'Owner invited, not yet joined'
		);
		await expect(joinedRow.getByTestId('child-owner-pending')).toHaveCount(0);
		await expect(
			joinedRow.getByRole('button', { name: `Send owner a new link for ${JOINED.name}` })
		).toHaveCount(0);

		await pendingRow
			.getByRole('button', { name: `Send owner a new link for ${PENDING.name}` })
			.click();
		await expect(page.getByText(`A new link went to ${PENDING.name}'s owner.`)).toBeVisible();
		expect(resent).toEqual([PENDING.id]);
	});

	test('a link sent within the hour is left alone, and the page says nothing new went', async ({
		page
	}) => {
		await stubPartnerWithChildren(page);
		await page.route(
			(url) => url.pathname === `/api/partner/children/${PENDING.id}/owner-invitation/resend`,
			(route) =>
				route.fulfill({
					json: { child_id: PENDING.id, expires_at: '2030-01-03T12:00:00Z', sent: false }
				})
		);
		await signInAndWait(page);
		await page.goto('/admin/partner');

		await page
			.getByRole('button', { name: `Send owner a new link for ${PENDING.name}` })
			.click();
		await expect(
			page.getByText(`${PENDING.name}'s owner was sent a link in the last hour.`)
		).toBeVisible();
		await expect(page.getByText(`A new link went to ${PENDING.name}'s owner.`)).toHaveCount(0);
	});
});
