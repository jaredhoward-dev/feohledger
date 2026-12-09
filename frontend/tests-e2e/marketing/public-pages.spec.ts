import { expect, NO_TENANT_BASE, test } from '../fixtures/helpers';
import { tenantOrigin } from '../fixtures/env';
// A VALUE import from `#lib`, under the narrow exception in frontend/CLAUDE.md:
// `sitePages.ts` is pure by design and says so (no `$app/*`). The spec walks
// the same page list the sitemap and the CloudFront router are built from.
import { LANDING_PAGE_PATHS, SITE_PAGES } from '#lib/seo/sitePages.ts';

/**
 * The public website is readable without JavaScript (#858, docs/decisions.md
 * §711): each public page's title, description, canonical URL and main
 * heading are in the HTML the server hands over, because Bing, Brave and most
 * link unfurlers never run the bundle. Under CI's `vite preview` that HTML is
 * the prerendered file; under `vite dev` it is the same render, on request.
 *
 * And the app beside it is unchanged: a workspace host's `/` is still the
 * signed-out app (the sign-in wall), not the marketing page.
 */

test.use({ storageState: { cookies: [], origins: [] }, baseURL: NO_TENANT_BASE });

test.beforeEach(async ({ page }) => {
	await page.addInitScript(() => {
		try {
			localStorage.setItem('feoh_consent_choice', 'accepted');
		} catch {
			// about:blank — ignore
		}
	});
});

/** The `<h1>` text each page opens with. The legal documents use their titles. */
const HEADINGS: Record<string, RegExp> = {
	'/': /AP automation your finance team/,
	'/pricing': /^Accounts payable software pricing$/,
	'/bookkeeping-firms': /^Accounts payable software for bookkeeping firms$/,
	'/multi-client-accounts-payable': /^Multi-client accounts payable, one client at a time$/,
	'/approve-bills-by-email': /^Approve bills from email, then post them to QuickBooks or Xero$/,
	'/legal': /^Legal$/,
	'/legal/privacy': /^Privacy Policy$/,
	'/legal/terms': /^Terms of Service$/,
	'/legal/dpa': /^Data Processing Addendum$/,
	'/legal/sub-processors': /^Sub-processors$/,
	'/legal/accessibility': /^Accessibility Statement$/,
	'/legal/cookies': /^Cookie Notice$/,
};

test.describe('without JavaScript', () => {
	test.use({ javaScriptEnabled: false });

	test('every public page has a heading for this spec to check', () => {
		expect(Object.keys(HEADINGS).sort()).toEqual([...SITE_PAGES].sort());
	});

	for (const path of SITE_PAGES) {
		test(`${path} carries its own title, description, canonical and heading`, async ({ page }) => {
			await page.goto(path);

			await expect(page).toHaveTitle(/FeohLedger/);
			await expect(page.locator('h1')).toHaveCount(1);
			await expect(page.locator('h1')).toHaveText(HEADINGS[path]);

			const description = page.locator('meta[name="description"]');
			await expect(description).toHaveCount(1);
			expect((await description.getAttribute('content'))?.length ?? 0).toBeGreaterThan(40);
			await expect(page.locator('meta[property="og:title"]')).toHaveCount(1);
			await expect(page.locator('meta[property="og:image"]')).toHaveCount(1);

			const canonical = page.locator('link[rel="canonical"]');
			await expect(canonical).toHaveCount(1);
			const href = await canonical.getAttribute('href');
			expect(new URL(href!).pathname).toBe(path);
		});
	}

	test('the home page is the whole page, not a shell', async ({ page }) => {
		await page.goto('/');
		await expect(page.getByRole('heading', { name: 'Simple plans. No sales call required.' })).toBeVisible();
		await expect(page.getByRole('contentinfo').getByRole('link', { name: 'For bookkeeping firms' })).toHaveAttribute(
			'href',
			'/bookkeeping-firms',
		);
	});

	test('a landing page has its article text', async ({ page }) => {
		await page.goto('/bookkeeping-firms');
		await expect(page.locator('article[lang="en"]')).toContainText('Partner access is a setting');
	});
});

test('robots.txt allows the site and names the sitemap', async ({ request }) => {
	const res = await request.get('/robots.txt');
	expect(res.status()).toBe(200);
	expect(res.headers()['content-type']).toMatch(/^text\/plain/);
	const body = await res.text();
	expect(body).toMatch(/^User-agent: \*$/m);
	expect(body).toMatch(/^Disallow: \/login$/m);
	expect(body).toMatch(/^Sitemap: https?:\/\/[^/]+\/sitemap\.xml$/m);
});

test('sitemap.xml lists every public page', async ({ request }) => {
	const res = await request.get('/sitemap.xml');
	expect(res.status()).toBe(200);
	expect(res.headers()['content-type']).toMatch(/xml/);
	const paths = [...(await res.text()).matchAll(/<loc>([^<]+)<\/loc>/g)].map((m) => new URL(m[1]).pathname);
	expect(paths).toEqual([...SITE_PAGES]);
});

test.describe('with JavaScript', () => {
	test('the landing pages are reachable from the home page and hydrate', async ({ page }) => {
		await page.goto('/');
		await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
		for (const path of LANDING_PAGE_PATHS) {
			await expect(page.getByRole('contentinfo').locator(`a[href="${path}"]`)).toHaveCount(1);
		}

		await page.getByRole('contentinfo').locator('a[href="/bookkeeping-firms"]').click();
		await expect(page).toHaveURL(/\/bookkeeping-firms$/);
		await expect(page.locator('h1')).toHaveText(HEADINGS['/bookkeeping-firms']);
		await expect(page).toHaveTitle('Accounts payable software for bookkeeping firms | FeohLedger');

		// The header's Pricing link leads to the pricing page off the home page.
		await page.locator('header.nav nav.nav-wide').getByRole('link', { name: 'Pricing' }).click();
		await expect(page).toHaveURL(/\/pricing$/);
		await expect(page.locator('h1')).toHaveText(HEADINGS['/pricing']);
	});

	test('a reader in another language is told the landing copy is English', async ({ page }) => {
		await page.addInitScript(() => localStorage.setItem('feoh_locale', 'de'));
		await page.goto('/approve-bills-by-email');
		await expect(page.getByTestId('landing-english-notice')).toHaveText('Diese Seite ist auf Englisch.');
		await expect(page.locator('article[lang="en"] h1')).toHaveText(HEADINGS['/approve-bills-by-email']);
	});
});

test.describe('a workspace host', () => {
	test.use({ baseURL: tenantOrigin('acme') });

	test("its / is still the app's sign-in wall, not the marketing page", async ({ page }) => {
		await page.goto('/');
		await expect(page).toHaveURL(/\/login/);
		await expect(page.locator('.landing')).toHaveCount(0);
		await expect(page.locator('input[type="email"], input[name="email"]').first()).toBeVisible();
	});

	test('a deep link with its query string still reaches the app', async ({ page }) => {
		await page.goto('/invoices?status=ready_for_review');
		await expect(page).toHaveURL(/\/login\?next=/);
		expect(decodeURIComponent(new URL(page.url()).searchParams.get('next') ?? '')).toBe(
			'/invoices?status=ready_for_review',
		);
	});
});
