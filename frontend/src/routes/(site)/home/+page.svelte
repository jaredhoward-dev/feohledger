<script lang="ts">
	// The marketing home. Its URL is `/` on the platform apex: `hooks.ts`
	// reroutes the apex's `/` here, and the CloudFront router serves this
	// page's prerendered `home.html` for it (docs/decisions.md §711). On a
	// workspace host `/` is the dashboard, `routes/+page.svelte`.
	import Landing from '#lib/components/marketing/Landing.svelte';
	import SeoHead from '#lib/components/marketing/SeoHead.svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
</script>

<SeoHead title={m('marketing.seo.homeTitle')} description={m('marketing.seo.homeDescription')} path="/" />

<Landing />
