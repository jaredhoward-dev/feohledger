import { describe, expect, it } from 'vitest';
import { ROBOTS_DISALLOW, robotsTxt, sitemapXml } from '#lib/seo/sitemap.ts';
import { APEX_APP_ROUTES, SITE_PAGES, isSitePage } from '#lib/seo/sitePages.ts';

const ORIGIN = 'https://example.com';

function locs(xml: string): string[] {
	return [...xml.matchAll(/<loc>([^<]*)<\/loc>/g)].map((m) => m[1]);
}

describe('sitemap.xml', () => {
	it('lists every public page as an absolute URL, in order', () => {
		const xml = sitemapXml(ORIGIN);
		expect(xml.startsWith('<?xml version="1.0" encoding="UTF-8"?>\n')).toBe(true);
		expect(xml).toContain('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">');
		expect(locs(xml)).toEqual(
			SITE_PAGES.map((p) => (p === '/' ? `${ORIGIN}/` : `${ORIGIN}${p}`)),
		);
	});

	it('includes the home page, pricing, the landing pages and the legal set', () => {
		const urls = locs(sitemapXml(ORIGIN));
		for (const p of ['/', '/pricing', '/bookkeeping-firms', '/legal/privacy']) {
			expect(urls).toContain(p === '/' ? `${ORIGIN}/` : `${ORIGIN}${p}`);
		}
	});

	it('escapes what XML needs escaped', () => {
		expect(locs(sitemapXml(ORIGIN, ['/a&b']))).toEqual([`${ORIGIN}/a&amp;b`]);
	});

	it('lists nothing when the build declares no origin', () => {
		expect(locs(sitemapXml(''))).toEqual([]);
		expect(sitemapXml('')).toContain('</urlset>');
	});
});

describe('robots.txt', () => {
	it('allows the site, keeps crawlers out of the app steps, and names the sitemap', () => {
		const txt = robotsTxt(ORIGIN);
		const lines = txt.trim().split('\n');
		expect(lines[0]).toBe('User-agent: *');
		expect(lines).toContain('Allow: /');
		for (const p of ROBOTS_DISALLOW) expect(lines).toContain(`Disallow: ${p}`);
		expect(lines.at(-1)).toBe(`Sitemap: ${ORIGIN}/sitemap.xml`);
	});

	it('never disallows a public page', () => {
		for (const page of SITE_PAGES) {
			for (const rule of ROBOTS_DISALLOW) {
				expect(page.startsWith(rule), `${rule} blocks ${page}`).toBe(false);
			}
		}
	});

	it('disallows only paths the apex serves or the build ships', () => {
		for (const rule of ROBOTS_DISALLOW) {
			const served = rule === '/_app/' || APEX_APP_ROUTES.some((r) => r.startsWith(rule) || rule.startsWith(r));
			expect(served && !isSitePage(rule), rule).toBe(true);
		}
	});

	it('names no sitemap when the build declares no origin', () => {
		expect(robotsTxt('')).not.toContain('Sitemap:');
	});
});
