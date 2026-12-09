// Written once, at build time, to `build/robots.txt` — the apex's. A workspace
// host gets a disallow-everything answer from the CloudFront router instead
// (infra/cloudfront/spa-router.js, docs/decisions.md §711).
import { PUBLIC_SITE_URL } from '$app/env/public';
import { robotsTxt } from '#lib/seo/sitemap.ts';

export const prerender = true;

export function GET(): Response {
	return new Response(robotsTxt(PUBLIC_SITE_URL), {
		headers: { 'content-type': 'text/plain; charset=utf-8' },
	});
}
