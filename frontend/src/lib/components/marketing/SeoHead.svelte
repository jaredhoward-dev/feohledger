<script lang="ts">
	/**
	 * A public page's own head: title, description, canonical URL and the Open
	 * Graph / Twitter title and description (docs/decisions.md §711).
	 *
	 * Rendered into the prerendered HTML, which is what a crawler or a link
	 * unfurler reads: neither waits for JavaScript. The image, site name and
	 * card type stay in `app.html`, shared by every page; the generic
	 * description and title there are dropped from any page that renders this
	 * (`data-page-seo`, `lib/seo/headTags.ts`), so a crawler reads one of each.
	 *
	 * The canonical URL is on `PUBLIC_SITE_URL`, the platform apex: the same
	 * public page is reachable on every workspace host too, and those copies
	 * point here. A build that declares no site URL writes no canonical rather
	 * than one naming a guessed host.
	 */
	import { PUBLIC_SITE_URL } from '$app/env/public';
	import { siteUrl } from '#lib/seo/sitePages.ts';
	import { PAGE_SEO_ATTRIBUTE } from '#lib/seo/headTags.ts';

	let {
		title,
		description,
		path
	}: {
		/** The whole `<title>`, product name included. */
		title: string;
		/** One or two sentences: what a search result shows under the title. */
		description: string;
		/** The page's public path (`/`, `/pricing`, …). */
		path: string;
	} = $props();

	const canonical = $derived(siteUrl(PUBLIC_SITE_URL, path));
	const marker = { [PAGE_SEO_ATTRIBUTE]: '' };
</script>

<svelte:head>
	<title>{title}</title>
	<meta name="description" content={description} {...marker} />
	{#if canonical}
		<link rel="canonical" href={canonical} />
		<meta property="og:url" content={canonical} />
	{/if}
	<meta property="og:title" content={title} />
	<meta property="og:description" content={description} />
	<meta name="twitter:title" content={title} />
	<meta name="twitter:description" content={description} />
</svelte:head>
