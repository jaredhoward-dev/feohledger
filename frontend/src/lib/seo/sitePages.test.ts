import { describe, expect, it } from 'vitest';
import {
	APEX_APP_ROUTES,
	LANDING_PAGE_PATHS,
	MARKETING_HOME_ROUTE,
	SITE_PAGES,
	isApexAppRoute,
	isSitePage,
	prerenderedFile,
	siteUrl,
} from '#lib/seo/sitePages.ts';
import { LEGAL_PAGES } from '#lib/legal/pages.ts';

// The public page list is what the sitemap, the CloudFront router and the
// prerendered routes must all agree on (docs/decisions.md §711). This holds it
// to the route tree: every page under the prerendered trees — the `(site)`
// group and `legal/` — is listed, and every listed page has a route.

/** Route ids of every `+page.svelte`, e.g. `/(site)/pricing`, `/legal/dpa`. */
const ROUTE_IDS = Object.keys(import.meta.glob('/src/routes/**/+page.svelte')).map((k) =>
	k.replace(/^\/src\/routes/, '').replace(/\/\+page\.svelte$/, '') || '/',
);

/** A route id's URL: route groups drop out, the home route is `/`. */
function urlOf(routeId: string): string {
	const path = routeId.replace(/\/\([^)]+\)/g, '') || '/';
	return path === MARKETING_HOME_ROUTE ? '/' : path;
}

const PRERENDERED_ROUTES = ROUTE_IDS.filter((id) => id.startsWith('/(site)/') || id === '/legal' || id.startsWith('/legal/'));

describe('the public page list', () => {
	it('finds the prerendered route trees', () => {
		expect(PRERENDERED_ROUTES).toContain('/(site)/home');
		expect(PRERENDERED_ROUTES).toContain('/legal/privacy');
	});

	it('lists every prerendered route, so none is missing from the sitemap', () => {
		const missing = PRERENDERED_ROUTES.map(urlOf).filter((url) => !SITE_PAGES.includes(url));
		expect(missing, 'add these to SITE_PAGES in lib/seo/sitePages.ts (and PAGES in infra/cloudfront/spa-router.js)').toEqual([]);
	});

	it('lists nothing that has no prerendered route', () => {
		const routes = new Set(PRERENDERED_ROUTES.map(urlOf));
		expect(SITE_PAGES.filter((p) => !routes.has(p))).toEqual([]);
	});

	it('has no duplicates, and includes every legal document and landing page', () => {
		expect(new Set(SITE_PAGES).size).toBe(SITE_PAGES.length);
		for (const p of LEGAL_PAGES) expect(SITE_PAGES).toContain(p.path);
		for (const p of LANDING_PAGE_PATHS) expect(SITE_PAGES).toContain(p);
	});

	it('names the file adapter-static writes for each page', () => {
		expect(prerenderedFile('/')).toBe('/home.html');
		expect(prerenderedFile('/pricing')).toBe('/pricing.html');
		expect(prerenderedFile('/pricing/')).toBe('/pricing.html');
		expect(prerenderedFile('/legal/dpa')).toBe('/legal/dpa.html');
	});

	it('accepts a trailing slash', () => {
		expect(isSitePage('/pricing/')).toBe(true);
		expect(isSitePage('/')).toBe(true);
		expect(isSitePage('/invoices')).toBe(false);
	});
});

describe('the apex app routes', () => {
	it('each names a real route', () => {
		const urls = ROUTE_IDS.map(urlOf);
		for (const entry of APEX_APP_ROUTES) {
			const found = entry.endsWith('/')
				? urls.some((u) => u.startsWith(entry))
				: urls.includes(entry);
			expect(found, `${entry} matches no route`).toBe(true);
		}
	});

	it('never overlaps a public page', () => {
		for (const page of SITE_PAGES) expect(isApexAppRoute(page), page).toBe(false);
	});

	it('matches subtrees by prefix and pages exactly', () => {
		expect(isApexAppRoute('/login/mfa')).toBe(true);
		expect(isApexAppRoute('/erp/quickbooks/connect')).toBe(true);
		expect(isApexAppRoute('/signup/')).toBe(true);
		expect(isApexAppRoute('/signupx')).toBe(false);
		expect(isApexAppRoute('/erp')).toBe(false);
		expect(isApexAppRoute('/invoices')).toBe(false);
	});
});

describe('siteUrl', () => {
	it('is absolute on the declared origin', () => {
		expect(siteUrl('https://example.com', '/')).toBe('https://example.com/');
		expect(siteUrl('https://example.com/', '/pricing/')).toBe('https://example.com/pricing');
		expect(siteUrl(' https://example.com ', '/legal/dpa')).toBe('https://example.com/legal/dpa');
	});

	it('is null with no usable origin, rather than a guessed one', () => {
		expect(siteUrl('', '/')).toBeNull();
		expect(siteUrl(undefined, '/')).toBeNull();
		expect(siteUrl('example.com', '/')).toBeNull();
		expect(siteUrl('https://example.com/sub', '/')).toBeNull();
		expect(siteUrl('javascript:alert(1)', '/')).toBeNull();
	});
});
