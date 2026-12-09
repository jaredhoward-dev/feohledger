<script lang="ts">
	/**
	 * The public site's page frame: the atmosphere behind, the header, the
	 * page's own `<main>`, the footer. The home page (`Landing.svelte`) and the
	 * other `(site)` pages — pricing, the landing pages — render inside it, so
	 * every public page has the same way in and out (guard rail 9).
	 *
	 * Follows the visitor's theme like every other surface (docs/decisions.md
	 * §312): every colour here is a palette token.
	 */
	import Atmosphere from '#lib/components/marketing/Atmosphere.svelte';
	import MarketingFooter from '#lib/components/marketing/MarketingFooter.svelte';
	import MarketingHeader from '#lib/components/marketing/MarketingHeader.svelte';
	import type { Snippet } from 'svelte';

	let { home = false, children }: { home?: boolean; children: Snippet } = $props();
</script>

<!-- `landing` on the home page only: the e2e and theme specs find the home
     page by it. -->
<div class="marketing-site" class:landing={home}>
	<Atmosphere fixed />
	<MarketingHeader {home} />
	<main class="content">
		{@render children()}
	</main>
	<MarketingFooter {home} />
</div>

<style>
	/* Smooth anchor scrolling for the header's in-page links — scoped to while
	   a public page is mounted, so it never leaks into the app shell, where a
	   smooth scroll on every route change would feel sluggish. The global
	   reduced-motion rule in app.css sets `scroll-behavior: auto !important` on
	   every element, which overrides this for anyone who asked for less motion. */
	:global(html:has(.marketing-site)) {
		scroll-behavior: smooth;
		/* The sticky header's height plus breathing room, declared on the SCROLL
		   CONTAINER rather than as a margin on chosen sections. It governs every
		   scroll the browser makes to reveal something — anchor jumps from the nav
		   AND keyboard focus moving onto a control. Without it, Shift+Tab onto a
		   pricing button parked it at y=20, entirely under a 74px header: WCAG
		   2.4.11 Focus Not Obscured. */
		scroll-padding-top: 88px;
	}

	.marketing-site {
		position: relative;
		min-height: 100vh;
		background: var(--bg);
		color: var(--text);
		overflow-x: clip;
	}
	/* Above the Atmosphere. */
	.content {
		position: relative;
		z-index: 1;
	}
</style>
