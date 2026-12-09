<script lang="ts">
	// Pricing as a page of its own, so a search for the product's price lands
	// on it (docs/decisions.md §711). The grid is the home page's `Pricing`
	// section: every figure in it is generated from the plan catalogue.
	import MarketingCta from '#lib/components/marketing/MarketingCta.svelte';
	import MarketingFrame from '#lib/components/marketing/MarketingFrame.svelte';
	import MarketingPageHead from '#lib/components/marketing/MarketingPageHead.svelte';
	import Pricing from '#lib/components/marketing/Pricing.svelte';
	import SeoHead from '#lib/components/marketing/SeoHead.svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
</script>

<SeoHead
	title={m('marketing.seo.pricingTitle')}
	description={m('marketing.seo.pricingDescription')}
	path="/pricing"
/>

<MarketingFrame>
	<MarketingPageHead
		eyebrow={m('marketing.nav.pricing')}
		heading={m('marketing.pricingPage.heading')}
		lede={m('marketing.pricingPage.lede')}
	/>
	<Pricing />
	<MarketingCta />
</MarketingFrame>
