/**
 * `/sitemap.xml` and `/robots.txt`, generated at build time from the public
 * page list (`sitePages.ts`), never hand-maintained (docs/decisions.md §711).
 *
 * Both are about the platform apex only. A workspace host serves the same
 * bucket, and the CloudFront router answers its `/robots.txt` with a
 * disallow-everything file of its own (`infra/cloudfront/spa-router.js`): a
 * workspace is somebody's books, never a search result.
 *
 * Pure, so `sitemap.test.ts` checks them without a build.
 */
import { SITE_PAGES, siteUrl } from '#lib/seo/sitePages.ts';

function escapeXml(text: string): string {
	return text
		.replace(/&/g, '&amp;')
		.replace(/</g, '&lt;')
		.replace(/>/g, '&gt;')
		.replace(/"/g, '&quot;')
		.replace(/'/g, '&apos;');
}

/**
 * The sitemap for `origin` (`PUBLIC_SITE_URL`). A sitemap may only list
 * absolute URLs, so a build that declares no origin lists none rather than
 * guessing one.
 */
export function sitemapXml(origin: string | null | undefined, pages: readonly string[] = SITE_PAGES): string {
	const urls = pages
		.map((path) => siteUrl(origin, path))
		.filter((url): url is string => url !== null)
		.map((url) => `\t<url>\n\t\t<loc>${escapeXml(url)}</loc>\n\t</url>\n`)
		.join('');
	return (
		'<?xml version="1.0" encoding="UTF-8"?>\n' +
		'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' +
		urls +
		'</urlset>\n'
	);
}

/**
 * Paths no crawler should fetch on the apex: the signed-out app steps (each
 * one either a form a search result is no use for, or a link that carries a
 * token) and the build's own files. The public pages are everything else, and
 * the apex answers any other path with a 404.
 */
export const ROBOTS_DISALLOW = [
	'/_app/',
	'/login',
	'/verify',
	'/signup/continue',
	'/erp/',
] as const;

/** The apex's `robots.txt`: public pages allowed, app steps not, sitemap named. */
export function robotsTxt(origin: string | null | undefined): string {
	const lines = ['User-agent: *', 'Allow: /', ...ROBOTS_DISALLOW.map((p) => `Disallow: ${p}`)];
	const sitemap = siteUrl(origin, '/sitemap.xml');
	if (sitemap) lines.push('', `Sitemap: ${sitemap}`);
	return `${lines.join('\n')}\n`;
}
