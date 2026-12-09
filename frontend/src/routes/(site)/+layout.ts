import { ensureSlices } from '#lib/i18n/store.svelte.ts';

// The public website (docs/decisions.md §711): every page in this group is
// prerendered, so its text is in the HTML a crawler reads, and the app stays a
// client-rendered SPA beside it. Each page's file and its place in the sitemap
// come from `lib/seo/sitePages.ts`, which `sitePages.test.ts` holds equal to
// the routes here.
export const prerender = true;

// The copy is the `marketing` catalogue slice (decisions §261, §300). Awaited
// here, so the page draws on its first render — the render the prerenderer
// writes to disk.
export const load = () => ensureSlices('marketing');
