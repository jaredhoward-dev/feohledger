import type { Page } from '@playwright/test';

import { expect, NO_TENANT_BASE, test } from '../fixtures/helpers';
import { expectNoA11yViolations, narrowTo320 } from '../a11y/axe-helper';

/**
 * The Android download page (decisions §707, §708): public on the main domain
 * and on any workspace host, signed in or not. Its version, link and SHA-256
 * come from OUR API (`GET /api/public/mobile/android-latest`), which reads the
 * release manifest from GitHub on the server; the browser never contacts
 * GitHub until the visitor clicks the download link. Most tests stub that API
 * route so nothing depends on a release having been published; one drives the
 * real local API, which is off in local dev and CI and so answers "not
 * published".
 */

const API_ROUTE = '**/api/public/mobile/android-latest';
const SHA = '3f'.repeat(32);
const APK_URL =
	'https://github.com/jaredhoward-dev/feohledger/releases/download/mobile-v1.2.3/feohledger-1.2.3.apk';

async function stubManifest(page: Page, status: number, body?: unknown) {
	const requests: { headers: Record<string, string>; url: string }[] = [];
	await page.route(API_ROUTE, (route) => {
		requests.push({ headers: route.request().headers(), url: route.request().url() });
		return route.fulfill({
			status,
			headers: { 'access-control-allow-origin': '*' },
			contentType: 'application/json',
			body: JSON.stringify(
				body === undefined
					? {
							detail: {
								code: 'android_release_not_published',
								message: 'No Android release has been published yet.',
								params: {}
							}
						}
					: body
			)
		});
	});
	return requests;
}

/** Every request the page makes to a GitHub host, collected as it goes. */
function watchGitHub(page: Page): string[] {
	const seen: string[] = [];
	page.on('request', (request) => {
		const host = new URL(request.url()).hostname;
		const isGitHub = ['github.com', 'githubusercontent.com'].some(
			(domain) => host === domain || host.endsWith(`.${domain}`)
		);
		if (isGitHub) seen.push(request.url());
	});
	return seen;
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
		const github = watchGitHub(page);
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

		// A plain GET of our API: no query string, no cookie, no referrer.
		expect(requests).toHaveLength(1);
		expect(new URL(requests[0].url).pathname).toBe('/api/public/mobile/android-latest');
		expect(new URL(requests[0].url).search).toBe('');
		expect(requests[0].headers.cookie).toBeUndefined();
		expect(requests[0].headers.referer).toBeUndefined();
		// Loading the page sent nothing to GitHub; the note beside the link
		// says plainly that clicking it downloads from GitHub.
		expect(github).toEqual([]);
		await expect(page.getByTestId('android-download-github-note')).toHaveText(
			'Clicking the download button downloads the app from GitHub, which hosts the file, so GitHub sees your IP address. Until you click it, this page does not contact GitHub.'
		);
		await expect(page.getByTestId('android-download-link')).toHaveAttribute(
			'aria-describedby',
			'download-github-note'
		);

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

	test('reads the real local API, which says nothing is published, never GitHub', async ({
		page
	}) => {
		// No stub: the dev API has FEOH_ANDROID_RELEASE_MANIFEST_URL empty
		// (backend/.env.development), so it answers 404 not-published itself.
		const github = watchGitHub(page);
		const api = page.waitForResponse((r) => r.url().endsWith('/api/public/mobile/android-latest'));
		await page.goto('/download');
		expect((await api).status()).toBe(404);
		await expect(page.getByTestId('android-download-none')).toBeVisible();
		expect(github).toEqual([]);
	});

	test('a failed read says so and Retry reads again', async ({ page }) => {
		let fail = true;
		await page.route(API_ROUTE, (route) =>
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
