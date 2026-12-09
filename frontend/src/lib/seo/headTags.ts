/**
 * The generic link-preview block in `app.html` versus a page's own tags.
 *
 * `app.html` carries one description, og:title and og:description between
 * `<!-- seo:generic -->` markers: the SPA shell's card, which unfurl crawlers
 * read for every app route because they run no JavaScript. A prerendered
 * public page emits its own (`SeoHead.svelte`, marked with
 * {@link PAGE_SEO_ATTRIBUTE}), and two descriptions on one page leave each
 * crawler to pick one. `hooks.server.ts` runs {@link withPageSeo} over every
 * page the build renders — prerendered pages and the SPA fallback — and it
 * removes the generic block only where the page brought its own
 * (docs/decisions.md §711).
 *
 * Pure, so `headTags.test.ts` runs it against the real template.
 */

/** Set on the description tag `SeoHead.svelte` emits. */
export const PAGE_SEO_ATTRIBUTE = 'data-page-seo';

const GENERIC_BLOCK = /[ \t]*<!-- seo:generic -->[\s\S]*?<!-- \/seo:generic -->[ \t]*\n?/;

/** `html` with the generic block removed when the page carries its own tags. */
export function withPageSeo(html: string): string {
	if (!html.includes(PAGE_SEO_ATTRIBUTE)) return html;
	return html.replace(GENERIC_BLOCK, '');
}
