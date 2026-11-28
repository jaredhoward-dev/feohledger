import type { Page } from '@playwright/test';
import { expect, test } from '../fixtures/helpers';

/**
 * Organization → Commerce shows the OAuth consent's outcome (decisions §596,
 * §605): the shared callback returns to `?section=commerce&commerce_connected=`
 * or `…&commerce_error=`, which the panel reads once, says in its status line,
 * and strips from the URL; a consent whose refresh was refused offers
 * Reconnect.
 *
 * No commerce platform connects by OAuth in this build, so the catalogue and
 * the settings read are stubbed, by exact pathname (tests-e2e/README.md §
 * Stubbing an API route), to describe one. Nothing is written.
 */

const OAUTH_PLATFORM = {
	key: 'oauthshop',
	label: 'OAuth Shop',
	auth: 'oauth',
	regions: ['US'],
	fields: [],
	docs_url: 'https://example.test/docs',
	supports_fractional_quantities: false,
	available: true
};

async function stubCommerce(page: Page, settings: Record<string, unknown> | null) {
	await page.route(
		(url) => url.pathname === '/api/commerce/providers',
		(route) =>
			route.fulfill({
				contentType: 'application/json',
				body: JSON.stringify({ providers: [OAUTH_PLATFORM] })
			})
	);
	await page.route(
		(url) => url.pathname === '/api/commerce/settings',
		(route) =>
			route.request().method() === 'GET'
				? route.fulfill({
						contentType: 'application/json',
						body: JSON.stringify({ configured: !!settings, settings, secrets_set: [] })
					})
				: route.fallback()
	);
	for (const path of ['/api/commerce/locations', '/api/commerce/sku-mappings']) {
		await page.route(
			(url) => url.pathname === path,
			(route) =>
				route.fulfill({
					contentType: 'application/json',
					body: JSON.stringify(
						path.endsWith('locations')
							? { available: true, code: null, locations: [], location_id: null, entity_locations: {} }
							: { provider: OAUTH_PLATFORM.key, items: [] }
					)
				})
		);
	}
}

test.describe('/organization commerce, OAuth consent return', () => {
	test('a successful consent is announced once and leaves the URL', async ({ page }) => {
		await stubCommerce(page, {
			provider: OAUTH_PLATFORM.key,
			oauth: { connected: true, needs_reconnect: false }
		});
		await page.goto(`/organization?section=commerce&commerce_connected=${OAUTH_PLATFORM.key}`);
		const panel = page.getByTestId('commerce-panel');
		await expect(panel.getByTestId('commerce-status')).toHaveText('Connected to OAuth Shop.');
		await expect(page).toHaveURL(/section=commerce/);
		await expect(page).not.toHaveURL(/commerce_connected/);
		await expect(panel.getByTestId('commerce-needs-reconnect')).toHaveCount(0);
	});

	test('a store linked to another account says so', async ({ page }) => {
		await stubCommerce(page, null);
		await page.goto('/organization?section=commerce&commerce_error=already_linked');
		await expect(page.getByTestId('commerce-status')).toHaveText(
			'That store is already connected to another FeohLedger account.'
		);
		await expect(page).not.toHaveURL(/commerce_error/);
	});

	test('an expired link lands here, not on the ERP section', async ({ page }) => {
		await stubCommerce(page, null);
		await page.goto('/organization?section=commerce&commerce_error=state_expired');
		await expect(page.getByTestId('commerce-status')).toHaveText(
			'The connection link expired. Start again with Connect.'
		);
	});

	test('a refused refresh offers Reconnect', async ({ page }) => {
		await stubCommerce(page, {
			provider: OAUTH_PLATFORM.key,
			oauth: { connected: true, needs_reconnect: true }
		});
		await page.goto('/organization?section=commerce');
		const panel = page.getByTestId('commerce-panel');
		await expect(panel.getByTestId('commerce-needs-reconnect')).toHaveText(
			'The connection to OAuth Shop has expired. Reconnect to keep sending received stock.'
		);
		await expect(panel.getByTestId('commerce-reconnect')).toHaveText('Reconnect to OAuth Shop');
		await expect(panel.getByTestId('commerce-connect')).toHaveCount(0);
	});
});
