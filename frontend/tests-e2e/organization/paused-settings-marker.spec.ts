import { expect, test } from '../fixtures/helpers';

/**
 * A setting suspended because the partner team member who last changed it
 * left (decisions §703) is marked on its own settings page: "Paused: needs
 * confirmation" with the way to the review page. A save by an admin who
 * cannot lift the pause says it stays paused.
 *
 * Which items are paused, and that another admin's save keeps them so, is
 * the backend's (`test_config_suspension_review.py`); here the SSO and
 * webhook reads answer `paused` so the shared worker workspace is untouched.
 */

test.describe('paused settings markers', () => {
	test('the SSO panel marks a paused configuration and links to the review', async ({ page }) => {
		await page.route(
			(url) => url.pathname === '/api/organization/sso',
			async (route) => {
				if (route.request().method() !== 'GET') return route.fallback();
				const real = await route.fetch();
				await route.fulfill({ response: real, json: { ...(await real.json()), paused: true } });
			}
		);
		await page.goto('/organization?section=sso');
		const marker = page.getByTestId('paused-marker-sso');
		await expect(marker).toContainText('Paused: needs confirmation');
		await expect(marker).toContainText("The workspace's owner or one of its own admins can confirm it.");
		await marker.getByRole('link', { name: 'Review suspended settings' }).click();
		await expect(page).toHaveURL(/\/organization\/suspended-config$/);
	});

	test('a webhook row is marked, and a save that cannot lift it says so', async ({ page }) => {
		const sub = {
			id: '00000000-0000-4000-8000-0000000000a1',
			name: 'Leaver hook',
			target_url: 'https://hooks.example.com/in',
			event_types: ['invoice.approved'],
			secret_prefix: 'whsec_ab',
			active: true,
			created_at: '2026-12-01T10:00:00Z',
			updated_at: '2026-12-01T10:00:00Z',
			previous_secret_expires_at: null,
			paused: true
		};
		await page.route(
			(url) => url.pathname === '/api/webhooks',
			(route) =>
				route.request().method() === 'GET' ? route.fulfill({ json: [sub] }) : route.fallback()
		);
		await page.route(
			(url) => url.pathname === `/api/webhooks/${sub.id}`,
			(route) => route.fulfill({ json: { ...sub, name: 'Renamed hook' } })
		);
		await page.goto('/admin/webhooks');
		await expect(page.getByTestId('paused-marker-webhook')).toContainText(
			'Paused: needs confirmation'
		);
		await page.getByRole('button', { name: 'Edit Leaver hook' }).click();
		const dialog = page.getByRole('dialog');
		await dialog.getByLabel(/^Name/).fill('Renamed hook');
		await dialog.getByRole('button', { name: 'Save' }).click();
		await expect(page.getByText("Saved, but it stays paused")).toBeVisible();
	});
});
