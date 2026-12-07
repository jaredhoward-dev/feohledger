import type { Page } from '@playwright/test';

import {
	ACME_ADMIN,
	ACME_BASE,
	acceptConsent,
	API_BASE,
	controlPsql,
	createUserWithKnownPassword,
	currentTenantSlug,
	escapeRegExp,
	expect,
	tenantBase,
	test
} from '../fixtures/helpers';

/**
 * A person joins a second workspace by accepting an invitation (#614 Phase 3,
 * decisions §703), end to end through the UI:
 *
 *   1. a fresh account in this worker's workspace is invited into `acme` by
 *      acme's admin (`POST /api/admin/users` with its address);
 *   2. it cannot sign in on acme's page yet — nothing is granted;
 *   3. signed in on its OWN workspace, it opens the invitation link, sees which
 *      workspace invites it, and accepts;
 *   4. it signs in on acme's own page and lands there, as the invited role.
 *
 * The invitation email's token is not readable here (no inbox in this suite),
 * so the spec replaces the stored hash with the hash of a token it knows — the
 * same row, the same SHA-256 the server compares.
 */

const KNOWN_TOKEN = `e2e-invitation-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;

async function submitSignIn(page: Page, creds: { email: string; password: string }) {
	await page.locator('input[type="email"]').fill(creds.email);
	await page.locator('input[type="password"]').fill(creds.password);
	await page.locator('form button[type="submit"]').click();
}

test.describe('an invitation to a second workspace', () => {
	test('invite, accept while signed in, then sign in on the second workspace', async ({
		page,
		browser,
		request
	}) => {
		test.skip(currentTenantSlug() === 'acme', 'needs a worker workspace other than acme');

		// 1. A fresh account in this worker's workspace (the default storage
		//    state is that workspace's admin).
		await page.goto('/');
		const person = await createUserWithKnownPassword(page, {
			mustChange: false,
			emailPrefix: 'e2e-invitee'
		});

		const acmeLogin = await request.post(`${API_BASE}/api/auth/login`, {
			headers: { 'X-Tenant-Slug': 'acme' },
			data: ACME_ADMIN
		});
		expect(acmeLogin.status()).toBe(200);
		const acmeToken = (await acmeLogin.json()).access_token as string;
		const invited = await request.post(`${API_BASE}/api/admin/users`, {
			headers: { Authorization: `Bearer ${acmeToken}`, 'X-Tenant-Slug': 'acme' },
			data: { email: person.email, full_name: 'Invited Bookkeeper', role_names: ['ap_clerk'] }
		});
		expect(invited.status()).toBe(201);
		const invitationId = (await invited.json()).id as string;
		controlPsql(
			`UPDATE membership_invitations SET token_hash = encode(sha256(convert_to('${KNOWN_TOKEN}', 'UTF8')), 'hex') ` +
				`WHERE id = '${invitationId}'`
		);

		try {
			const ctx = await browser.newContext({ storageState: { cookies: [], origins: [] } });
			const tab = await ctx.newPage();
			await acceptConsent(tab);

			// 2. Nothing granted yet: acme's page refuses the account.
			await tab.goto(`${ACME_BASE}/login`);
			await submitSignIn(tab, person);
			await expect(tab.getByText(/belongs to (another|a different) workspace/i)).toBeVisible();

			// 3. The link, opened on the account's own workspace: the auth wall
			//    carries it through sign-in.
			const home = tenantBase(currentTenantSlug());
			await tab.goto(`${home}/invitations/accept?token=${encodeURIComponent(KNOWN_TOKEN)}`);
			await expect(tab).toHaveURL(/\/login\?next=/);
			await submitSignIn(tab, person);
			const panel = tab.getByTestId('invitation-accept');
			await expect(panel).toContainText(/invited you/i);
			// The token left the address bar once it was read...
			await expect(tab).not.toHaveURL(/token=/);
			// ...and a reload still has it (this tab's history entry keeps it).
			await tab.reload();
			await expect(tab.getByTestId('invitation-accept')).toContainText(/invited you/i);
			await tab.getByTestId('invitation-accept-btn').click();
			const signInLink = tab.getByTestId('invitation-sign-in');
			await expect(signInLink).toBeVisible();
			await expect(signInLink).toHaveAttribute(
				'href',
				new RegExp(`^${escapeRegExp(ACME_BASE)}/login`)
			);

			// A used link is refused, stated, on a fresh open.
			const used = await ctx.newPage();
			await used.goto(`${home}/invitations/accept?token=${encodeURIComponent(KNOWN_TOKEN)}`);
			await expect(used.getByTestId('invitation-accept')).toContainText(
				/can't be used|cannot be used/i
			);
			await used.close();

			// 4. Sign in on acme's own page: the session lands in acme, as a clerk.
			await signInLink.click();
			await submitSignIn(tab, person);
			await tab.waitForURL(new RegExp(`^${escapeRegExp(ACME_BASE)}/?$`), { timeout: 15_000 });
			const token = await tab.evaluate(() => localStorage.getItem('auth_token'));
			const me = await request.get(`${API_BASE}/api/auth/me`, {
				headers: { Authorization: `Bearer ${token}`, 'X-Tenant-Slug': 'acme' }
			});
			expect(me.status()).toBe(200);
			expect((await me.json()).roles).toEqual(['ap_clerk']);
			await ctx.close();
		} finally {
			controlPsql(`DELETE FROM membership_invitations WHERE id = '${invitationId}'`);
			controlPsql(
				`DELETE FROM memberships WHERE user_id = '${person.id}' AND organization_id = ` +
					`(SELECT id FROM organizations WHERE slug = 'acme')`
			);
		}
	});
});

test.describe('an invitation opened by the wrong account', () => {
	test('another signed-in account is told the invitation cannot be used, and nothing changes', async ({
		page,
		request
	}) => {
		test.skip(currentTenantSlug() === 'acme', 'needs a worker workspace other than acme');
		// The default storage state is this worker workspace's admin; the
		// invitation is for a different, fresh account.
		await page.goto('/');
		const person = await createUserWithKnownPassword(page, {
			mustChange: false,
			emailPrefix: 'e2e-invitee-other'
		});
		const acmeLogin = await request.post(`${API_BASE}/api/auth/login`, {
			headers: { 'X-Tenant-Slug': 'acme' },
			data: ACME_ADMIN
		});
		const acmeToken = (await acmeLogin.json()).access_token as string;
		const invited = await request.post(`${API_BASE}/api/admin/users`, {
			headers: { Authorization: `Bearer ${acmeToken}`, 'X-Tenant-Slug': 'acme' },
			data: { email: person.email, full_name: 'Invited', role_names: ['ap_clerk'] }
		});
		expect(invited.status()).toBe(201);
		const invitationId = (await invited.json()).id as string;
		const token = `${KNOWN_TOKEN}-other`;
		controlPsql(
			`UPDATE membership_invitations SET token_hash = encode(sha256(convert_to('${token}', 'UTF8')), 'hex') ` +
				`WHERE id = '${invitationId}'`
		);
		try {
			await page.goto(`/invitations/accept?token=${encodeURIComponent(token)}`);
			const panel = page.getByTestId('invitation-accept');
			await expect(panel).toContainText(/can't be used|cannot be used/i);
			await expect(page.getByTestId('invitation-accept-btn')).toHaveCount(0);
		} finally {
			controlPsql(`DELETE FROM membership_invitations WHERE id = '${invitationId}'`);
		}
	});
});
