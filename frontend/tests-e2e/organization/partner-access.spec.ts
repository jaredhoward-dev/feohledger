import type { Route } from '@playwright/test';
import {
	expect,
	sectionTabHrefs,
	signInAndWait,
	stubPartnerCapability,
	test
} from '../fixtures/helpers';

/**
 * /organization → Partner access (decisions §679).
 *
 * An admin turns partner access on for their own workspace: a confirm that
 * says what it allows, then `POST /api/organization/partner-access`, which
 * asks for a second factor. On success the panel re-reads `/me`, so the
 * Partner Admin row appears without a reload.
 *
 * The grant is STUBBED: a real one would stay on the worker tenant (only the
 * operator revokes) and change what every other spec sees, and MFA is off in
 * the e2e stack, so the step-up is answered the way a deployed server answers
 * it. `/me` follows the stub's state. The server half — admin-only, the
 * step-up, the audit row, the 503 when it cannot be written — is
 * `backend/tests/test_partner_capability.py`.
 */

const GRANT_PATH = '/api/organization/partner-access';

test.describe('/organization — Partner access', () => {
	test.use({ storageState: { cookies: [], origins: [] } });

	test('an admin turns it on after the confirm and a second factor, and Partner Admin appears', async ({
		page
	}) => {
		let granted = false;
		const posted: Record<string, unknown>[] = [];
		await page.route(
			(url) => url.pathname === '/api/auth/me',
			async (route: Route) => {
				if (route.request().method() !== 'GET') return route.fallback();
				const real = await route.fetch();
				const body = await real.json();
				await route.fulfill({ response: real, json: { ...body, is_partner: granted } });
			}
		);
		await page.route(
			(url) => url.pathname === GRANT_PATH,
			async (route: Route) => {
				if (route.request().method() !== 'POST') return route.fallback();
				const body = (route.request().postDataJSON() ?? {}) as Record<string, unknown>;
				posted.push(body);
				if (!body.step_up) {
					return route.fulfill({
						status: 403,
						contentType: 'application/json',
						body: JSON.stringify({
							detail: {
								code: 'sensitive_step_up_required',
								message: 'Confirm a current authenticator code or a registered passkey to continue.',
								params: {}
							}
						})
					});
				}
				granted = true;
				return route.fulfill({ status: 200, json: { is_partner: true, changed: true } });
			}
		);
		await signInAndWait(page);

		await page.goto('/organization?section=partner-access');
		const panel = page.getByTestId('partner-access-panel');
		await expect(panel.getByRole('heading', { name: 'Partner access' })).toBeVisible();
		expect(await sectionTabHrefs(page)).not.toContain('/admin/partner');

		await panel.getByTestId('partner-access-turn-on').click();
		const confirm = page.getByRole('dialog', { name: 'Turn on partner access?' });
		await expect(confirm).toContainText('Create new client workspaces');
		await expect(confirm).toContainText('once its admin gives you a link code');
		await expect(confirm).toContainText('Only support (support@feohledger.com) can turn it off.');
		// Nothing is sent until the confirm.
		expect(posted).toEqual([]);
		await confirm.getByTestId('partner-access-confirm').click();

		const prompt = page.getByRole('dialog', { name: 'Confirm it’s you' });
		await expect(prompt).toBeVisible();
		await expect(prompt).toContainText('create and manage client workspaces');
		await prompt.getByTestId('step-up-code').fill('123456');
		await prompt.getByRole('button', { name: 'Confirm' }).click();

		await expect(panel.getByTestId('partner-access-on')).toBeVisible();
		await expect(panel.getByTestId('partner-access-open')).toHaveAttribute('href', '/admin/partner');
		await expect(confirm).toHaveCount(0);
		expect(posted).toEqual([{}, { step_up: { code: '123456' } }]);
		// `/me` was re-read: the Partner Admin row is there without a reload.
		expect(await sectionTabHrefs(page)).toContain('/admin/partner');
	});

	test('a cancelled second factor leaves it off and says so in the confirm', async ({ page }) => {
		const posted: unknown[] = [];
		await page.route(
			(url) => url.pathname === GRANT_PATH,
			async (route: Route) => {
				if (route.request().method() !== 'POST') return route.fallback();
				posted.push(route.request().postDataJSON());
				return route.fulfill({
					status: 403,
					contentType: 'application/json',
					body: JSON.stringify({
						detail: {
							code: 'sensitive_step_up_required',
							message: 'Confirm a current authenticator code or a registered passkey to continue.',
							params: {}
						}
					})
				});
			}
		);
		await signInAndWait(page);
		await page.goto('/organization?section=partner-access');
		const panel = page.getByTestId('partner-access-panel');
		await panel.getByTestId('partner-access-turn-on').click();
		const confirm = page.getByRole('dialog', { name: 'Turn on partner access?' });
		await confirm.getByTestId('partner-access-confirm').click();

		const prompt = page.getByRole('dialog', { name: 'Confirm it’s you' });
		await prompt.getByRole('button', { name: 'Cancel' }).click();

		await expect(confirm.getByTestId('partner-access-failure')).toBeVisible();
		await expect(panel.getByTestId('partner-access-on')).toHaveCount(0);
		expect(posted).toHaveLength(1);
	});

	test('a client workspace is told it cannot become a partner, in place', async ({ page }) => {
		await page.route(
			(url) => url.pathname === GRANT_PATH,
			(route: Route) =>
				route.request().method() !== 'POST'
					? route.fallback()
					: route.fulfill({
							status: 409,
							json: {
								detail: {
									code: 'partner_access_child_workspace',
									message: 'This workspace is managed by a partner, so it cannot become one.',
									params: {}
								}
							}
						})
		);
		await signInAndWait(page);
		await page.goto('/organization?section=partner-access');
		await page.getByTestId('partner-access-turn-on').click();
		const confirm = page.getByRole('dialog', { name: 'Turn on partner access?' });
		await confirm.getByTestId('partner-access-confirm').click();
		await expect(confirm.getByTestId('partner-access-failure')).toHaveText(
			"This workspace is managed by a partner, so it can't become one itself. Contact support (support@feohledger.com) if your firm needs its own partner workspace."
		);
		await expect(page.getByTestId('partner-access-on')).toHaveCount(0);
	});

	test('once on, the panel says so, links to Partner Admin and offers no switch-off', async ({
		page
	}) => {
		await stubPartnerCapability(page);
		await signInAndWait(page);
		await page.goto('/organization?section=partner-access');
		const panel = page.getByTestId('partner-access-panel');
		await expect(panel.getByTestId('partner-access-on')).toBeVisible();
		await expect(panel.getByTestId('partner-access-open')).toBeVisible();
		await expect(panel.getByTestId('partner-access-turn-on')).toHaveCount(0);
		await expect(panel).toContainText('To turn it off, contact support (support@feohledger.com).');
	});
});
