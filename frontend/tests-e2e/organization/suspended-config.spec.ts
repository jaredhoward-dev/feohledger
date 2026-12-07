import type { Page } from '@playwright/test';
import { expect, test } from '../fixtures/helpers';

/**
 * Settings suspended because a partner's team member who last wrote them
 * left (decisions §703).
 *
 *   - an admin with `suspended_config_count > 0` sees the banner, which opens
 *     the list;
 *   - the owner or an independent admin confirms an item again, and the list
 *     and the banner follow;
 *   - anyone else sees the list without the action.
 *
 * The suspension itself (which writes are tracked, what each reader refuses,
 * who may confirm) is pinned by the backend's `test_config_suspension.py`;
 * here `/api/auth/me` and the two suspended-config routes are answered so
 * the shared worker workspace is left untouched.
 */

const ITEM = {
	id: '00000000-0000-4000-8000-000000000001',
	kind: 'sso',
	item_key: 'sso',
	label: 'oidc',
	written_by_id: '00000000-0000-4000-8000-000000000002',
	suspended_at: '2026-12-01T10:00:00Z',
	reason: 'partner_staff_removed'
};

async function answer(page: Page, { canConfirm }: { canConfirm: boolean }) {
	let remaining = 1;
	await page.route(
		(url) => url.pathname === '/api/auth/me',
		async (route) => {
			const real = await route.fetch();
			const body = await real.json();
			await route.fulfill({ response: real, json: { ...body, suspended_config_count: remaining } });
		}
	);
	await page.route(
		(url) => url.pathname === '/api/organization/suspended-config',
		(route) =>
			route.fulfill({
				json: { items: remaining ? [ITEM] : [], can_confirm: canConfirm }
			})
	);
	await page.route(
		(url) => url.pathname === `/api/organization/suspended-config/${ITEM.id}/confirm`,
		async (route) => {
			remaining = 0;
			await route.fulfill({ json: { items: [], can_confirm: true } });
		}
	);
}

test.describe('suspended settings', () => {
	test('the banner opens the list and the owner confirms an item again', async ({ page }) => {
		await answer(page, { canConfirm: true });
		await page.goto('/');
		const banner = page.getByTestId('suspended-config-notice');
		await expect(banner).toContainText('1 setting is switched off');
		await banner.getByTestId('suspended-config-review').click();
		await expect(page).toHaveURL(/\/organization\/suspended-config$/);

		const item = page.getByTestId('suspended-config-item');
		await expect(item).toHaveCount(1);
		await expect(item).toContainText('Single sign-on');
		await item.getByRole('button', { name: 'Confirm again' }).click();
		await expect(page.getByTestId('suspended-config-empty')).toBeVisible();
		await expect(page.getByTestId('suspended-config-notice')).toHaveCount(0);
	});

	test('an admin who may not confirm sees the list without the action', async ({ page }) => {
		await answer(page, { canConfirm: false });
		await page.goto('/organization/suspended-config');
		await expect(page.getByTestId('suspended-config-item')).toHaveCount(1);
		await expect(page.getByTestId('suspended-config-cannot-confirm')).toBeVisible();
		await expect(page.getByRole('button', { name: 'Confirm again' })).toHaveCount(0);
	});
});
