import type { Page } from '@playwright/test';

import { expect, NO_TENANT_BASE, test } from '../fixtures/helpers';
import { expectNoA11yViolations, narrowTo320 } from '../a11y/axe-helper';

/**
 * The Android download page (decisions §707): public on the main domain and
 * on any workspace host, signed in or not. Its version, link and SHA-256 come
 * from the release manifest on GitHub, read in the browser; every test stubs
 * that one URL so nothing here depends on a release having been published.
 */

const MANIFEST_URL =
	'https://raw.githubusercontent.com/jaredhoward-dev/feohledger/mobile-releases/android/latest.json';
const SHA = '3f'.repeat(32);
const APK_URL =
	'https://github.com/jaredhoward-dev/feohledger/releases/download/mobile-v1.2.3/feohledger-1.2.3.apk';

async function stubManifest(page: Page, status: number, body?: unknown) {
	const requests: { headers: Record<string, string>; url: string }[] = [];
	await page.route(MANIFEST_URL, (route) => {
		requests.push({ headers: route.request().headers(), url: route.request().url() });
		return route.fulfill({
			status,
			headers: { 'access-control-allow-origin': '*' },
			contentType: 'application/json',
			body: body === undefined ? 'Not Found' : JSON.stringify(body)
		});
	});
	return requests;
}

const RELEASE = {
	schema: 1,
	version: '1.2.3',
	version_code: 7,
	tag: 'mobile-v1.2.3',
	published_at: '2026-12-07T12:00:00Z',
	apk_url: APK_URL,
	sha256: SHA,
	size_bytes: 31457280
};

test.describe('Android download page on the main domain', () => {
	test.use({ storageState: { cookies: [], origins: [] }, baseURL: NO_TENANT_BASE });

	test.beforeEach(async ({ page }) => {
		// The consent banner is fixed over the bottom of the page; nothing here
		// is about consent.
		await page.addInitScript(() => {
			try {
				localStorage.setItem('feoh_consent_choice', 'accepted');
			} catch {
				// about:blank
			}
		});
	});

	test('shows the latest version, its link and checksum, and how to install', async ({ page }) => {
		const requests = await stubManifest(page, 200, RELEASE);
		await page.goto('/download');

		await expect(
			page.getByRole('heading', { level: 1, name: 'FeohLedger for Android' })
		).toBeVisible();
		await expect(page.getByTestId('android-download-version')).toHaveText('Version 1.2.3');
		await expect(page.getByTestId('android-download-link')).toHaveAttribute('href', APK_URL);
		await expect(page.getByTestId('android-download-sha256')).toHaveText(SHA);
		await expect(page.getByTestId('android-download-iphone')).toHaveText(
			'FeohLedger for iPhone is coming to the App Store.'
		);
		await expect(page.getByTestId('android-download').getByRole('listitem')).toHaveCount(4);
		// Not the marketing page, and no sign-in form.
		await expect(page.locator('.landing')).toHaveCount(0);
		await expect(page.locator('form.login-form')).toHaveCount(0);

		// A plain GET: no query string, no cookie, no referrer.
		expect(requests).toHaveLength(1);
		expect(new URL(requests[0].url).search).toBe('');
		expect(requests[0].headers.cookie).toBeUndefined();
		expect(requests[0].headers.referer).toBeUndefined();

		await expectNoA11yViolations(page);
	});

	test('says when nothing is published yet', async ({ page }) => {
		await stubManifest(page, 404);
		await page.goto('/download');
		await expect(page.getByTestId('android-download-none')).toHaveText(
			'The Android app is not available to download yet. Check back soon.'
		);
		await expect(page.getByTestId('android-download-link')).toHaveCount(0);
	});

	test('a failed read says so and Retry reads again', async ({ page }) => {
		let fail = true;
		await page.route(MANIFEST_URL, (route) =>
			fail
				? route.abort('failed')
				: route.fulfill({
						status: 200,
						headers: { 'access-control-allow-origin': '*' },
						contentType: 'application/json',
						body: JSON.stringify(RELEASE)
					})
		);
		await page.goto('/download');
		await expect(page.getByTestId('android-download-error')).toContainText(
			'The latest version could not be checked.'
		);
		fail = false;
		await page.getByRole('button', { name: 'Retry' }).click();
		await expect(page.getByTestId('android-download-version')).toHaveText('Version 1.2.3');
	});

	test('the landing page footer links to it', async ({ page }) => {
		await page.goto('/');
		const link = page.locator('.footer-links').getByRole('link', { name: 'Android app' });
		await expect(link).toHaveAttribute('href', '/download');
	});

	test('reflows at 320px without sideways scrolling (WCAG 1.4.10)', async ({ page }) => {
		await stubManifest(page, 200, RELEASE);
		await narrowTo320(page);
		await page.goto('/download');
		await expect(page.getByTestId('android-download-sha256')).toBeVisible();
		const overflow = await page.evaluate(
			() => document.documentElement.scrollWidth - document.documentElement.clientWidth
		);
		expect(overflow).toBeLessThanOrEqual(1);
	});
});

test.describe('Android download page on a workspace host, signed out', () => {
	test.use({ storageState: { cookies: [], origins: [] } });

	test('renders for a visitor nobody signed in, never a sign-in form', async ({ page }) => {
		await stubManifest(page, 200, RELEASE);
		await page.goto('/download');
		await expect(
			page.getByRole('heading', { level: 1, name: 'FeohLedger for Android' })
		).toBeVisible();
		await expect(page).toHaveURL(/\/download$/);
		await expect(page.locator('form.login-form')).toHaveCount(0);
	});
});
