import { expect, signInAndWait, stubPartnerCapability, test } from '../fixtures/helpers';

/**
 * Partner Admin → "Add member" on a client workspace (#614 Phase 3, decisions
 * §703): pick one of the partner's own people and a role; the page sends the
 * invitation and says so. The partner API is answered here (the worker
 * workspace is not a partner and administers no child); the server-side rules
 * (scoping, role limits, step-up, acceptance) are pinned by
 * `backend/tests/test_membership_invitations.py`.
 */

const CHILD = {
	id: '00000000-0000-4000-8000-000000000614',
	name: 'Client Workspace',
	slug: 'client-ws',
	plan: 'free',
	product_name: ''
};
const MEMBERS = [
	{ id: '00000000-0000-4000-8000-0000000006a1', full_name: 'Bea Bookkeeper', email: 'bea@firm.test' },
	{ id: '00000000-0000-4000-8000-0000000006a2', full_name: 'Carl Clerk', email: 'carl@firm.test' }
];

test.describe('/admin/partner — add a team member to a client workspace', () => {
	test.use({ storageState: { cookies: [], origins: [] } });

	test('sends the invitation for the chosen person and role', async ({ page }) => {
		await stubPartnerCapability(page);
		await page.route(
			(url) => url.pathname === '/api/partner',
			(route) =>
				route.fulfill({
					json: {
						organization_id: '00000000-0000-4000-8000-000000000450',
						name: 'Firm',
						is_partner: true,
						children: [CHILD],
						child_limit: 5,
						children_provisioned: 1
					}
				})
		);
		await page.route(
			(url) => url.pathname === '/api/partner/members',
			(route) => route.fulfill({ json: MEMBERS })
		);
		const sent: unknown[] = [];
		await page.route(
			(url) => url.pathname === `/api/partner/children/${CHILD.id}/members`,
			async (route) => {
				sent.push(route.request().postDataJSON());
				await route.fulfill({
					status: 201,
					json: {
						invitation_id: '00000000-0000-4000-8000-0000000006b1',
						child_id: CHILD.id,
						user_id: MEMBERS[0].id,
						role_names: ['ap_clerk'],
						expires_at: '2030-01-01T00:00:00Z'
					}
				});
			}
		);
		await signInAndWait(page);
		await page.goto('/admin/partner');
		await page.getByRole('button', { name: `Add member for ${CHILD.name}` }).click();

		const dialog = page.getByRole('dialog');
		await expect(dialog).toContainText(`Add a team member to ${CHILD.name}`);
		const send = dialog.getByRole('button', { name: 'Send invitation' });
		await expect(send).toBeDisabled();
		// Held by link code (no `partner_link_via: provision`): clerk only, said.
		await expect(dialog.getByTestId('member-clerk-only')).toBeVisible();
		await expect(dialog.getByTestId('member-role-select').locator('option')).toHaveCount(1);
		await dialog.getByTestId('member-person-select').selectOption(MEMBERS[0].id);
		await dialog.getByTestId('member-role-select').selectOption('ap_clerk');
		await send.click();

		await expect(page.getByText(`Invitation sent to ${MEMBERS[0].email}`)).toBeVisible();
		expect(sent).toEqual([{ user_id: MEMBERS[0].id, role_names: ['ap_clerk'] }]);
		await expect(dialog).toHaveCount(0);
	});

	test('a refusal is stated and the dialog stays open', async ({ page }) => {
		await stubPartnerCapability(page);
		await page.route(
			(url) => url.pathname === '/api/partner',
			(route) =>
				route.fulfill({
					json: {
						organization_id: '00000000-0000-4000-8000-000000000450',
						name: 'Firm',
						is_partner: true,
						children: [{ ...CHILD, partner_link_via: 'provision' }],
						child_limit: 5,
						children_provisioned: 0
					}
				})
		);
		await page.route(
			(url) => url.pathname === '/api/partner/members',
			(route) => route.fulfill({ json: MEMBERS })
		);
		await page.route(
			(url) => url.pathname === `/api/partner/children/${CHILD.id}/members`,
			(route) =>
				route.fulfill({
					status: 403,
					json: {
						detail: {
							code: 'partner_role_needs_child_admin',
							message:
								'This workspace joined your partner account by link code, so its own admin decides who holds admin, AP manager or CFO there.',
							params: {}
						}
					}
				})
		);
		await signInAndWait(page);
		await page.goto('/admin/partner');
		await page.getByRole('button', { name: `Add member for ${CHILD.name}` }).click();
		const dialog = page.getByRole('dialog');
		await dialog.getByTestId('member-person-select').selectOption(MEMBERS[1].id);
		await dialog.getByTestId('member-role-select').selectOption('cfo');
		await dialog.getByRole('button', { name: 'Send invitation' }).click();
		await expect(page.getByText(/joined your partner account by link code/)).toBeVisible();
		await expect(dialog).toBeVisible();
	});
});

const OVERVIEW = {
	organization_id: '00000000-0000-4000-8000-000000000450',
	name: 'Firm',
	is_partner: true,
	children: [CHILD],
	child_limit: 5,
	children_provisioned: 1
};

test.describe('/admin/partner — detach confirmation and sent invitations', () => {
	test.use({ storageState: { cookies: [], origins: [] } });

	test('the detach confirmation states what ends before the click', async ({ page }) => {
		await stubPartnerCapability(page);
		await page.route(
			(url) => url.pathname === '/api/partner',
			(route) => route.fulfill({ json: OVERVIEW })
		);
		await page.route(
			(url) => url.pathname === '/api/partner/invitations',
			(route) => route.fulfill({ json: [] })
		);
		await page.route(
			(url) => url.pathname === `/api/partner/children/${CHILD.id}/detach-preview`,
			(route) =>
				route.fulfill({
					json: {
						members_ending: 2,
						members: [
							{ full_name: MEMBERS[0].full_name, email: MEMBERS[0].email },
							{ full_name: MEMBERS[1].full_name, email: MEMBERS[1].email }
						],
						child_name: CHILD.name,
						invitations_pending: 1,
						leaves_no_admin: false
					}
				})
		);
		let detached = 0;
		await page.route(
			(url) => url.pathname === `/api/partner/children/${CHILD.id}`,
			(route) => {
				detached += 1;
				return route.fulfill({ json: { members_ended: 2, invitations_withdrawn: 1 } });
			}
		);
		await signInAndWait(page);
		await page.goto('/admin/partner');
		await page.getByRole('button', { name: `Detach for ${CHILD.name}` }).click();

		const dialog = page.getByRole('dialog');
		await expect(dialog).toContainText(`Detach ${CHILD.name}?`);
		const consequences = dialog.getByTestId('detach-consequences');
		await expect(consequences).toContainText('2 people on your team lose access there.');
		await expect(consequences).toContainText('1 pending invitation is withdrawn.');
		// Named, not only counted (admin re-review 4).
		const people = dialog.getByTestId('detach-people').getByRole('listitem');
		await expect(people).toHaveText([
			`${MEMBERS[0].full_name} (${MEMBERS[0].email})`,
			`${MEMBERS[1].full_name} (${MEMBERS[1].email})`
		]);
		expect(detached).toBe(0);

		await dialog.getByRole('button', { name: 'Confirm detach' }).click();
		await expect(page.getByText(`Detached ${CHILD.name}.`)).toBeVisible();
		expect(detached).toBe(1);
		await expect(dialog).toHaveCount(0);
	});

	test('a detach that would leave no admin says so, and the owner can restore admin access', async ({
		page
	}) => {
		await stubPartnerCapability(page);
		await page.route(
			(url) => url.pathname === '/api/partner',
			(route) => route.fulfill({ json: OVERVIEW })
		);
		await page.route(
			(url) => url.pathname === '/api/partner/invitations',
			(route) => route.fulfill({ json: [] })
		);
		await page.route(
			(url) => url.pathname === `/api/partner/children/${CHILD.id}/detach-preview`,
			(route) =>
				route.fulfill({
					json: {
						members_ending: 1,
						members: [{ full_name: MEMBERS[0].full_name, email: MEMBERS[0].email }],
						child_name: CHILD.name,
						invitations_pending: 0,
						leaves_no_admin: true
					}
				})
		);
		let detached = 0;
		await page.route(
			(url) => url.pathname === `/api/partner/children/${CHILD.id}`,
			(route) => {
				detached += 1;
				return route.fulfill({ json: { members_ended: 1, invitations_withdrawn: 0 } });
			}
		);
		await signInAndWait(page);
		await page.goto('/admin/partner');
		await page.getByRole('button', { name: `Detach for ${CHILD.name}` }).click();
		const dialog = page.getByRole('dialog');
		// Information, not a block: the workspace's owner restores their own
		// admin access afterwards (decisions §703).
		await expect(dialog.getByTestId('detach-no-admin')).toHaveText(
			`${CHILD.name} will have no admin of its own after this. Its owner can restore their own admin access from the notice shown in the workspace.`
		);
		await expect(dialog.getByTestId('detach-consequences')).toContainText(
			'1 person on your team loses access there.'
		);
		await dialog.getByRole('button', { name: 'Confirm detach' }).click();
		await expect(page.getByText(`Detached ${CHILD.name}.`)).toBeVisible();
		expect(detached).toBe(1);
	});

	test('a detach that would leave no owner either says who can restore admin access', async ({
		page
	}) => {
		// The client's owner has not joined yet and the staffer losing access
		// is the interim owner, who yields (decisions §703).
		await stubPartnerCapability(page);
		await page.route(
			(url) => url.pathname === '/api/partner',
			(route) => route.fulfill({ json: OVERVIEW })
		);
		await page.route(
			(url) => url.pathname === '/api/partner/invitations',
			(route) => route.fulfill({ json: [] })
		);
		await page.route(
			(url) => url.pathname === `/api/partner/children/${CHILD.id}/detach-preview`,
			(route) =>
				route.fulfill({
					json: {
						members_ending: 1,
						members: [{ full_name: MEMBERS[0].full_name, email: MEMBERS[0].email }],
						child_name: CHILD.name,
						invitations_pending: 0,
						leaves_no_admin: true,
						leaves_no_owner: true,
						// The client owner was named and is still to join.
						owner_pending: true
					}
				})
		);
		await signInAndWait(page);
		await page.goto('/admin/partner');
		await page.getByRole('button', { name: `Detach for ${CHILD.name}` }).click();
		await expect(page.getByRole('dialog').getByTestId('detach-no-admin')).toHaveText(
			`${CHILD.name} will have no admin of its own and no owner after this. When the client owner you named accepts their invitation, they own it and can restore admin access. If their link expires, send a new one from this page before you detach; after that, FeohLedger support is at support@feohledger.com.`
		);
	});

	test('sent invitations: expiry or Expired, a new link, and withdraw', async ({ page }) => {
		const live = {
			id: '00000000-0000-4000-8000-0000000006c1',
			child_id: CHILD.id,
			child_name: CHILD.name,
			user_id: MEMBERS[0].id,
			full_name: MEMBERS[0].full_name,
			email: MEMBERS[0].email,
			role_names: ['ap_clerk'],
			created_at: '2029-12-30T00:00:00Z',
			expires_at: '2030-01-01T00:00:00Z',
			expired: false,
			is_active: true
		};
		const lapsed = {
			...live,
			id: '00000000-0000-4000-8000-0000000006c2',
			user_id: MEMBERS[1].id,
			full_name: MEMBERS[1].full_name,
			email: MEMBERS[1].email,
			expires_at: '2020-01-01T00:00:00Z',
			expired: true
		};
		await stubPartnerCapability(page);
		await page.route(
			(url) => url.pathname === '/api/partner',
			(route) => route.fulfill({ json: OVERVIEW })
		);
		await page.route(
			(url) => url.pathname === '/api/partner/invitations',
			(route) => route.fulfill({ json: [live, lapsed] })
		);
		await page.route(
			(url) => url.pathname === `/api/partner/invitations/${lapsed.id}/resend`,
			(route) => route.fulfill({ json: { ...lapsed, expired: false, expires_at: '2030-02-01T00:00:00Z' } })
		);
		let withdrawn = 0;
		await page.route(
			(url) => url.pathname === `/api/partner/invitations/${live.id}`,
			(route) => {
				withdrawn += 1;
				return route.fulfill({ status: 204, body: '' });
			}
		);
		await signInAndWait(page);
		await page.goto('/admin/partner');

		const rows = page.getByTestId('partner-invitation-row');
		await expect(rows).toHaveCount(2);
		const lapsedRow = rows.filter({ hasText: lapsed.email });
		await expect(lapsedRow.getByTestId('partner-invitation-expired')).toHaveText(/expired/i);
		await expect(rows.filter({ hasText: live.email })).toContainText('Expires');

		await lapsedRow.getByRole('button', { name: `Send a new link for ${lapsed.email}` }).click();
		await expect(page.getByText(`New link sent to ${lapsed.email}`)).toBeVisible();
		await expect(lapsedRow.getByTestId('partner-invitation-expired')).toHaveCount(0);

		await rows
			.filter({ hasText: live.email })
			.getByRole('button', { name: `Withdraw for ${live.email}` })
			.click();
		await expect(page.getByText(`Invitation to ${live.email} withdrawn`)).toBeVisible();
		expect(withdrawn).toBe(1);
		await expect(rows).toHaveCount(1);
	});
});
