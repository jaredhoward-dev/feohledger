// Written once, at build time, to `build/sitemap.xml` — a file, not an
// endpoint: adapter-static refuses any server route that is not prerendered
// (docs/decisions.md §10, §711). The list is `lib/seo/sitePages.ts`.
import { PUBLIC_SITE_URL } from '$app/env/public';
import { sitemapXml } from '#lib/seo/sitemap.ts';

export const prerender = true;

export function GET(): Response {
	return new Response(sitemapXml(PUBLIC_SITE_URL), {
		headers: { 'content-type': 'application/xml; charset=utf-8' },
	});
}
