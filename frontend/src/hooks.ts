/**
 * Universal hooks (SvelteKit runs these on the server, during prerender, and in
 * the browser).
 *
 * `reroute`: one URL, two pages. `/` on the platform apex is the marketing
 * home, prerendered as `home.html` from the `(site)/home` route; `/` on a
 * workspace host (and a customer's vanity host) is that workspace's dashboard,
 * `routes/+page.svelte`. The URL stays `/` in both — only the route that
 * renders it differs (docs/decisions.md §711).
 *
 * Skipped while building: the prerenderer's own origin is a single-label host
 * that reads as an apex, and rerouting there would render the home page into
 * `index.html`, the SPA shell every app route is served.
 */
import type { Reroute } from '@sveltejs/kit/hooks';
import { building } from '$app/env';
import { PUBLIC_PLATFORM_DOMAINS } from '$app/env/public';
import { parsePlatformDomains, reroutedPath } from '#lib/hostRouting.ts';
import { MARKETING_HOME_ROUTE } from '#lib/seo/homeRoute.ts';

const PLATFORM_DOMAINS = parsePlatformDomains(PUBLIC_PLATFORM_DOMAINS);

export const reroute: Reroute = ({ url }) => {
	if (building) return;
	return reroutedPath(url.hostname, url.pathname, PLATFORM_DOMAINS, MARKETING_HOME_ROUTE);
};
