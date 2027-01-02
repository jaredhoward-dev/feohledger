import { randomUUID } from 'node:crypto';
import type { Page } from '@playwright/test';
import {
	API_BASE,
	authedTenantHeaders,
	controlPsql,
	currentTenantSlug,
	expect,
	test
} from '../fixtures/helpers';

/**
 * /admin → Users: the roster's not-yet-joined states (#614 Phase 3, decisions
 * §703). Someone added but not signed in yet reads "Invited" with the link's
 * expiry, "Invitation expired" once it lapses, and "Send a new sign-in link"
 * brings it back; a row a partner's invitation brought in names the partner.
 * The server rules are pinned by `backend/tests/test_membership_invitations*.py`.
 */

function orgId(): string {
	return controlPsql(`SELECT id FROM organizations WHERE slug = '${currentTenantSlug()}'`).trim();
}

test.describe('/admin roster — invitation states', () => {
	test.beforeEach(async ({ page }) => {
		await page.goto('/admin');
	});

	test('invited with expiry, expired, and a new link revives it', async ({ page }) => {
		const headers = await authedTenantHeaders(page);
		const email = `e2e-roster-state-${Date.now()}@test.local`;
		const created = (await (
			await page.request.post(`${API_BASE}/api/admin/users`, {
				headers,
				data: { full_name: 'Roster State', email, role_names: ['ap_clerk'] }
			})
		).json()) as { id: string };
		try {
			await page.reload();
			const row = page.locator('table tbody tr', { hasText: email });
			await expect(row.getByTestId('user-pending')).toHaveText('Invited');
			await expect(row).toContainText('Link expires');

			// The link lapses.
			controlPsql(
				`UPDATE memberships SET invite_expires_at = now() - interval '1 hour' WHERE user_id = '${created.id}'`
			);
			await page.reload();
			await expect(row.getByTestId('user-pending')).toHaveText('Invitation expired');
			await expect(row).not.toContainText('Link expires');
			// Why, without saying more than the roster knows (admin re-review 6).
			await expect(row.getByTestId('user-pending')).toHaveAttribute(
				'title',
				'The person never accepted. Send a new link, or contact them.'
			);
			await expect(row.locator('td.date-cell')).toHaveAttribute('title', /^Invited on /);

			// Send a new sign-in link from the edit dialog (an armed confirm).
			await row.getByRole('button', { name: 'Edit' }).click();
			const modal = page.locator('div.modal[role="dialog"][aria-label="Edit user"]');
			await modal.getByRole('button', { name: 'Send a new sign-in link' }).click();
			const resent = page.waitForResponse(
				(r) =>
					r.url().endsWith(`/api/admin/users/${created.id}/reset-password`) &&
					r.request().method() === 'POST' &&
					r.status() === 200
			);
			await modal.locator('button.armed').click();
			await resent;

			await page.reload();
			await expect(row.getByTestId('user-pending')).toHaveText('Invited');
			await expect(row).toContainText('Link expires');
		} finally {
			await page.request.delete(`${API_BASE}/api/admin/users/${created.id}`, { headers });
		}
	});

	/** Press "Send a new sign-in link" on a pending row, the server's answer
	 *  replaced by `answer` (its rules are pinned by the backend tests). */
	async function resendAnswered(
		page: Page,
		answer: (email: string, id: string) => { status: number; json: unknown }
	) {
		const headers = await authedTenantHeaders(page);
		const email = `e2e-roster-resend-${Date.now()}@test.local`;
		const created = (await (
			await page.request.post(`${API_BASE}/api/admin/users`, {
				headers,
				data: { full_name: 'Roster Resend', email, role_names: ['ap_clerk'] }
			})
		).json()) as { id: string };
		await page.route(
			(url) => url.pathname === `/api/admin/users/${created.id}/reset-password`,
			(route) => route.fulfill(answer(email, created.id))
		);
		await page.reload();
		const row = page.locator('table tbody tr', { hasText: email });
		await row.getByRole('button', { name: 'Edit' }).click();
		const modal = page.locator('div.modal[role="dialog"][aria-label="Edit user"]');
		await modal.getByRole('button', { name: 'Send a new sign-in link' }).click();
		await modal.locator('button.armed').click();
		return {
			email,
			remove: () => page.request.delete(`${API_BASE}/api/admin/users/${created.id}`, { headers })
		};
	}

	test('a link sent within the hour is left alone, and the page says nothing new went', async ({
		page
	}) => {
		const { email, remove } = await resendAnswered(page, (address, id) => ({
			status: 200,
			json: {
				id,
				email: address,
				full_name: 'Roster Resend',
				is_active: true,
				roles: [],
				created_at: '2030-01-01T12:00:00Z',
				pending: true,
				invite_expires_at: '2030-01-03T12:00:00Z',
				set_password_link_expires_at: '2030-01-03T12:00:00Z',
				sessions_revoked: null,
				sent: false
			}
		}));
		try {
			await expect(page.getByText(`${email} was sent a link in the last hour.`)).toBeVisible();
		} finally {
			await remove();
		}
	});

	test('an invitation nobody can accept any more says a new one is needed', async ({ page }) => {
		const { remove } = await resendAnswered(page, () => ({
			status: 409,
			json: { detail: { code: 'invitation_needs_replacing', message: 'server text', params: {} } }
		}));
		try {
			await expect(
				page.getByText('This invitation can no longer be accepted, so nothing was sent.')
			).toBeVisible();
		} finally {
			await remove();
		}
	});

	test('a row a partner invitation brought in names the partner', async ({ page }) => {
		const id = randomUUID();
		const email = `e2e-roster-partner-${Date.now()}@test.local`;
		const here = orgId();
		const [partnerId, partnerName] = controlPsql(
			`SELECT id || '|' || name FROM organizations WHERE id <> '${here}' ORDER BY created_at LIMIT 1`
		)
			.trim()
			.split('|');
		const clerkRole = controlPsql(
			`SELECT id FROM roles WHERE name = 'ap_clerk' AND organization_id IS NULL`
		).trim();
		controlPsql(
			`INSERT INTO membership_invitations (id, organization_id, email, full_name, role_ids, token_hash, via, partner_org_id, is_active, created_at, expires_at)
			 VALUES ('${id}', '${here}', '${email}', 'Partner Staff', '["${clerkRole}"]'::jsonb, '${randomUUID()}', 'partner', '${partnerId}', true, now(), now() + interval '2 days')`
		);
		try {
			await page.reload();
			const row = page.locator('table tbody tr', { hasText: email });
			await expect(row.getByTestId('user-pending')).toHaveText('Invited');
			await expect(row.getByTestId('user-via-partner')).toHaveText(`Via partner ${partnerName}`);
		} finally {
			controlPsql(`DELETE FROM membership_invitations WHERE id = '${id}'`);
		}
	});

	test('the Remove confirm step states what removing does', async ({ page }) => {
		const headers = await authedTenantHeaders(page);
		const email = `e2e-roster-remove-${Date.now()}@test.local`;
		const created = (await (
			await page.request.post(`${API_BASE}/api/admin/users`, {
				headers,
				data: { full_name: 'Remove Me', email, role_names: ['ap_clerk'] }
			})
		).json()) as { id: string };
		try {
			await page.reload();
			const row = page.locator('table tbody tr', { hasText: email });
			await expect(row.getByTestId('remove-consequence')).toHaveCount(0);
			await row.getByRole('button', { name: 'Remove from workspace' }).click();
			await expect(row.getByTestId('remove-consequence')).toHaveText(
				'Removes them from this workspace and ends their sessions here. If this is the only workspace their account belongs to, the account is deleted too; otherwise they keep signing in to their other workspaces.'
			);
		} finally {
			await page.request.delete(`${API_BASE}/api/admin/users/${created.id}`, { headers });
		}
	});

	async function stubNoAdmin(page: Page, notice: Record<string, unknown>) {
		await page.route(
			(url) => url.pathname === '/api/auth/me',
			async (route) => {
				const real = await route.fetch();
				const body = await real.json();
				await route.fulfill({
					response: real,
					json: { ...body, workspace_without_admin: true, ...notice }
				});
			}
		);
	}

	test('a workspace with no admin names its owner and its partner', async ({ page }) => {
		// `/api/auth/me` reports it (pinned server-side by
		// `test_admin_independence.py`); the page shows the notice.
		await stubNoAdmin(page, {
			no_admin_owner: 'Dana Client',
			no_admin_contact: 'Northwind Bookkeeping'
		});
		await page.reload();
		await expect(page.getByTestId('no-admin-notice')).toHaveText(
			'This workspace has no admin right now, so nobody can manage its users or settings. ' +
				'Its owner, Dana Client, can restore their admin access. ' +
				'You can also contact Northwind Bookkeeping, who manages it with you.'
		);
	});

	test('admins only a partner added are no admin of its own; no owner yet means support', async ({
		page
	}) => {
		await stubNoAdmin(page, {
			no_admin_dependent_only: true,
			no_admin_owner: null,
			// A named client owner is still to join.
			no_admin_owner_state: 'pending',
			no_admin_contact: 'Northwind Bookkeeping'
		});
		await page.reload();
		await expect(page.getByTestId('no-admin-notice')).toHaveText(
			"This workspace has no admin of its own right now: its admins were all added by a partner's team. " +
				'Its owner has not joined yet. Northwind Bookkeeping, who manages it with you, can send them a new invitation from Partner Admin. FeohLedger support: support@feohledger.com.'
		);
	});
});

