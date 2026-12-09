import type { Route } from '@playwright/test';
import { expect, signInAndWait, stubPartnerWorkspace, test } from '../fixtures/helpers';

/**
 * Partner Admin → Create a child tenant: a partner's FIRST client workspace
 * asks for a second factor (decisions §679), so an open signup that ticked
 * "I manage the books for other businesses" cannot mint databases on its own.
 *
 * No e2e tenant is a partner and MFA is off in the e2e stack, so the
 * workspace is stubbed (`stubPartnerWorkspace`) and the provision answers
 * `sensitive_step_up_required` the way a deployed server does. The server
 * half — the first provision only, refused without a factor, the proof on
 * the audit row — is `backend/tests/test_partner_provision.py`.
 */

const PROVISION_PATH = '/api/partner/children/provision';

test.describe('/admin/partner — the first client workspace', () => {
	test.use({ storageState: { cookies: [], origins: [] } });

	test('asks for a second factor and resends with the proof', async ({ page }) => {
		const posted: Record<string, unknown>[] = [];
		await stubPartnerWorkspace(page);
		await page.route(
			(url) => url.pathname === PROVISION_PATH,
			async (route: Route) => {
				const body = (route.request().postDataJSON() ?? {}) as Record<string, unknown>;
				posted.push(body);
				if (!body.step_up) {
					return route.fulfill({
						status: 403,
						json: {
							detail: {
								code: 'sensitive_step_up_required',
								message: 'Confirm a current authenticator code or a registered passkey to continue.',
								params: {}
							}
						}
					});
				}
				return route.fulfill({
					status: 201,
					json: {
						id: '00000000-0000-4000-8000-000000000679',
						name: 'First Client',
						slug: 'firstclient',
						plan: 'free',
						product_name: '',
						admin_email: 'owner@firstclient.test',
						owner_email: 'owner@firstclient.test',
						set_password_email_sent: true,
						set_password_link_expires_at: '2026-12-08T12:00:00Z'
					}
				});
			}
		);
		await signInAndWait(page);
		await page.goto('/admin/partner');
		await page.getByTestId('provision-child-btn').click();
		await page.getByTestId('provision-name-input').fill('First Client');
		await page.getByTestId('provision-slug-input').fill('firstclient');
		// The field names the client's OWNER, and says what that makes them
		// (decisions §703).
		const ownerField = page.getByLabel('Client owner email');
		await expect(ownerField).toHaveAccessibleDescription(
			"The client's owner gets an admin invitation and becomes the workspace's owner when they accept."
		);
		await ownerField.fill('owner@firstclient.test');
		await page.getByTestId('provision-owner-name-input').fill('Olive Owner');
		await page.getByRole('button', { name: 'Create tenant' }).click();

		const prompt = page.getByRole('dialog', { name: 'Confirm it’s you' });
		await expect(prompt).toBeVisible();
		await expect(prompt).toContainText('Your first client workspace needs a second factor');
		await prompt.getByTestId('step-up-code').fill('123456');
		await prompt.getByRole('button', { name: 'Confirm' }).click();

		const result = page.getByTestId('provisioned-result');
		await expect(result).toBeVisible();
		await expect(result).toContainText('Client owner');
		await expect(result).toContainText('owner@firstclient.test');
		expect(posted).toHaveLength(2);
		expect(posted[0].step_up).toBeUndefined();
		expect(posted[1]).toMatchObject({
			name: 'First Client',
			slug: 'firstclient',
			owner_email: 'owner@firstclient.test',
			owner_name: 'Olive Owner',
			step_up: { code: '123456' }
		});
	});
});
