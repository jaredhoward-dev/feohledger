// The published legal documents are public pages: prerendered, so their text
// is in the HTML a crawler (or a procurement reviewer's link checker) reads,
// and listed in the sitemap through `lib/seo/sitePages.ts`
// (docs/decisions.md §711). English-only, so no catalogue slice to load
// (frontend/CLAUDE.md § i18n, decisions §174).
export const prerender = true;
