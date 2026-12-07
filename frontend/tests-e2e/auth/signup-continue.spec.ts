import { expect, test } from '../fixtures/helpers';
import { tenantOrigin } from '../fixtures/env';

const NEW_CO = tenantOrigin('new-co');

/**
 * /signup/continue (#614 Phase 3, decisions §703): an address that already has
 * an account continues its signup signed in as that account, on a workspace it
 * belongs to. The default storage state is this worker workspace's admin. The
 * continuation API is answered here (a real one provisions a whole tenant
 * database); its rules are pinned by `backend/tests/test_signup.py`
 * (`test_continue_*`). What this proves is the page: the token leaves the
 * address bar, nothing happens until the person presses Create, and the new
 * workspace's own sign-in page is where they go next.
 */

const TOKEN = 'e2e-continue-token-0123456789abcdef';

test.describe('/signup/continue', () => {
	test('creates the workspace on Create and links its own sign-in page', async ({ page }) => {
		await page.route(
			(url) => url.pathname === '/api/signup/continue/check',
			(route) => route.fulfill({ json: { company_name: 'New Co', slug: 'new-co' } })
		);
		const posted: unknown[] = [];
		await page.route(
			(url) => url.pathname === '/api/signup/continue',
			async (route) => {
				posted.push(route.request().postDataJSON());
				await route.fulfill({
					json: {
						status: 'provisioned',
						slug: 'new-co',
						tenant_url: NEW_CO,
						admin_email: 'admin@example.test',
						set_password_url: null,
						sign_in_url: `${NEW_CO}/login?email=admin%40example.test`,
						already_verified: false,
						partner_access: false
					}
				});
			}
		);
		await page.goto(`/signup/continue?token=${TOKEN}`);
		const panel = page.getByTestId('signup-continue');
		await expect(panel).toBeVisible();
		// What will be created is shown before anything is.
		await expect(page.getByTestId('signup-continue-what')).toContainText('New Co (new-co)');
		await expect(page).not.toHaveURL(/token=/);
		expect(posted).toEqual([]);

		await page.getByTestId('signup-continue-btn').click();
		const link = page.getByTestId('signup-continue-sign-in');
		await expect(link).toHaveAttribute('href', `${NEW_CO}/login?email=admin%40example.test`);
		expect(posted).toEqual([{ token: TOKEN }]);
	});

	test('a link this account cannot use is stated, with nothing created', async ({ page }) => {
		await page.route(
			(url) => url.pathname.startsWith('/api/signup/continue'),
			(route) =>
				route.fulfill({
					status: 410,
					json: {
						detail: {
							code: 'signup_link_invalid',
							message: 'This link is invalid or has expired. Please sign up again.',
							params: {}
						}
					}
				})
		);
		await page.goto(`/signup/continue?token=${TOKEN}`);
		await expect(page.getByTestId('signup-continue')).toContainText(/invalid|expired/i);
		await expect(page.getByTestId('signup-continue-btn')).toHaveCount(0);
		await expect(page.getByTestId('signup-continue-sign-in')).toHaveCount(0);
	});
});
