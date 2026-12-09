/**
 * The public website: which paths are prerendered pages, which are app routes
 * the platform apex still serves, and what file each prerendered page is
 * (docs/decisions.md §711).
 *
 * One list, read by everything that has to agree about it:
 *
 *   - the sitemap (`routes/sitemap.xml/+server.ts`) lists {@link SITE_PAGES};
 *   - the CloudFront router (`infra/cloudfront/spa-router.js`) serves each
 *     page's prerendered file on the apex, the SPA for {@link APEX_APP_ROUTES},
 *     and a real 404 for everything else there. It cannot import this module
 *     (a CloudFront Function is one self-contained file), so
 *     `lib/deploy/spaRouter.test.ts` holds its copies equal to these;
 *   - `lib/seo/sitePages.test.ts` fails when a prerendered route exists that is
 *     not listed here, or a listed page has no route.
 *
 * Pure: no `$app/*`, so the node vitest config and the router test reach it.
 */
import { LEGAL_PAGES } from '#lib/legal/pages.ts';
import { MARKETING_HOME_ROUTE } from '#lib/seo/homeRoute.ts';

export { MARKETING_HOME_ROUTE };

/** The landing pages for the searches buyers make (DRAFT copy, #858). */
export const LANDING_PAGE_PATHS = [
	'/bookkeeping-firms',
	'/multi-client-accounts-payable',
	'/approve-bills-by-email',
] as const;

export type LandingPagePath = (typeof LANDING_PAGE_PATHS)[number];

/** The prerendered public pages, by their public URL, in sitemap order. */
export const SITE_PAGES: readonly string[] = [
	'/',
	'/pricing',
	...LANDING_PAGE_PATHS,
	'/legal',
	...LEGAL_PAGES.map((p) => p.path),
];

/**
 * App routes the platform apex serves as the client-rendered SPA. Anything on
 * the apex that is neither one of these nor a {@link SITE_PAGES} entry is a
 * 404 there. An entry ending in `/` is a subtree; any other entry matches that
 * path exactly.
 *
 * Each one is a page someone reaches on the apex itself: signing up and its
 * emailed links (`/verify`, `/signup/continue`), "find your workspace", the
 * apex `/login` that forwards there, QuickBooks' registered connect and
 * disconnect URLs, and the Android download page. Every workspace page —
 * invoices, the supplier portal, invitations, owner recovery — lives on a
 * workspace host, whose every path is still the SPA.
 */
export const APEX_APP_ROUTES: readonly string[] = [
	'/signup',
	'/signup/',
	'/verify',
	'/find-workspace',
	'/login',
	'/login/',
	'/erp/quickbooks/',
	'/download',
];

/** `path` without trailing slashes (`/` stays `/`). */
export function withoutTrailingSlash(path: string): string {
	const trimmed = path.replace(/\/+$/, '');
	return trimmed === '' ? '/' : trimmed;
}

/** Whether `path` is a prerendered public page. A trailing slash still counts. */
export function isSitePage(path: string): boolean {
	return SITE_PAGES.includes(withoutTrailingSlash(path));
}

/**
 * The file adapter-static writes for a page (`trailingSlash: 'never'`, the
 * default): `/pricing` → `/pricing.html`, `/legal/dpa` → `/legal/dpa.html`,
 * and `/` → the home route's file.
 */
export function prerenderedFile(path: string): string {
	const p = withoutTrailingSlash(path);
	return p === '/' ? `${MARKETING_HOME_ROUTE}.html` : `${p}.html`;
}

/** Whether the apex serves `path` as an SPA route. */
export function isApexAppRoute(path: string): boolean {
	return APEX_APP_ROUTES.some((r) =>
		r.endsWith('/') ? path.startsWith(r) : withoutTrailingSlash(path) === r,
	);
}

/**
 * `path` as an absolute URL on the platform's own origin (`PUBLIC_SITE_URL`),
 * or `null` when the build declares none: a canonical or sitemap URL that
 * guessed the host could name one that is not ours.
 */
export function siteUrl(origin: string | null | undefined, path: string): string | null {
	const base = (origin ?? '').trim().replace(/\/+$/, '');
	if (!/^https?:\/\/[^/]+$/i.test(base)) return null;
	const p = withoutTrailingSlash(path);
	return p === '/' ? `${base}/` : `${base}${p}`;
}
