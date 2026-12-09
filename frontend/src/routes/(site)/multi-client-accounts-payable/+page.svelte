<script lang="ts">
	// A landing page for a search buyers make (#858). Its shape is
	// `lib/marketing/landingPages.ts`; its words are the `marketing.landing.*`
	// catalogue keys, in every locale (docs/decisions.md §716).
	import LandingArticle from '#lib/components/marketing/LandingArticle.svelte';
	import { landingPage } from '#lib/marketing/landingPages.ts';

	const copy = landingPage('/multi-client-accounts-payable');
</script>

<LandingArticle {copy} />
