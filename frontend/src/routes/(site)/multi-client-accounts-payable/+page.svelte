<script lang="ts">
	// A landing page for a search buyers make (#858). The copy is
	// `lib/marketing/landingPages.ts` — DRAFT until the operator approves it.
	import LandingArticle from '#lib/components/marketing/LandingArticle.svelte';
	import { landingPage } from '#lib/marketing/landingPages.ts';

	const copy = landingPage('/multi-client-accounts-payable');
</script>

<LandingArticle {copy} />
