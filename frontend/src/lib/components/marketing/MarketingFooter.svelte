<script lang="ts">
	/**
	 * The public site's footer: every public page is reachable from here,
	 * which is also how a crawler finds them (docs/decisions.md §711). Shared
	 * by the home page and the rest of the `(site)` group through
	 * `MarketingFrame`.
	 */
	import BrandMark from '#lib/components/ui/BrandMark.svelte';
	import { LEGAL_PAGES } from '#lib/legal/pages.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import type { MessageKey } from '#lib/i18n/messages.ts';
	import { DEFAULT_PRODUCT_NAME } from '#lib/stores/brandTheme.ts';
	import type { LandingPagePath } from '#lib/seo/sitePages.ts';

	let { home = false }: { home?: boolean } = $props();

	const product = DEFAULT_PRODUCT_NAME;
	const sectionHref = (id: string) => (home ? `#${id}` : `/#${id}`);

	const LANDING_LINKS: { href: LandingPagePath; label: MessageKey }[] = [
		{ href: '/bookkeeping-firms', label: 'marketing.footer.bookkeepingFirms' },
		{ href: '/multi-client-accounts-payable', label: 'marketing.footer.multiClient' },
		{ href: '/approve-bills-by-email', label: 'marketing.footer.emailApproval' }
	];
</script>

	<footer class="footer">
		<div class="footer-inner">
			<div class="footer-brand">
				<BrandMark size={22} />
				<span class="brand-name">{product}</span>
			</div>
			<nav class="footer-links" aria-label={m('marketing.footer.label')}>
				<a href="/find-workspace">{m('marketing.nav.signIn')}</a>
				<a href="/find-workspace#email">{m('marketing.footer.findWorkspace')}</a>
				<a href="/signup">{m('marketing.cta.create')}</a>
				<a href={sectionHref("features")}>{m('marketing.nav.features')}</a>
				<a href={sectionHref("how")}>{m('marketing.nav.how')}</a>
				<a href="/pricing">{m('marketing.nav.pricing')}</a>
				<!-- The landing pages for what buyers search for (#858). -->
				{#each LANDING_LINKS as link (link.href)}
					<a href={link.href}>{m(link.label)}</a>
				{/each}
				<a href="/download">{m('marketing.footer.androidApp')}</a>
				<!--
					The legal set, reached from the marketing page because that is
					where an evaluating buyer, a supplier chasing their own data and a
					procurement reviewer all land first — and on the apex domain this
					footer is the only navigation that exists. Rendered from
					`LEGAL_PAGES` rather than hand-listed so a new document appears
					here without anyone remembering to add it. The titles stay
					English in every locale, as the documents do (decisions §174).
				-->
				{#each LEGAL_PAGES as page (page.path)}
					<a href={page.path}>{page.title}</a>
				{/each}
			</nav>
			<div class="footer-copy">
				{m('marketing.footer.copyright', { year: String(new Date().getFullYear()), product })}
			</div>
		</div>
	</footer>

<style>
	.footer {
		position: relative;
		z-index: 1;
	}
	/* ------------------------------ footer ------------------------------- */
	.footer {
		border-top: 1px solid var(--border);
		background: color-mix(in srgb, var(--bg) 60%, transparent);
	}
	.footer-inner {
		max-width: 1180px;
		margin: 0 auto;
		padding: 28px 32px;
		display: flex;
		align-items: center;
		justify-content: space-between;
		flex-wrap: wrap;
		gap: 16px;
	}
	.footer-brand {
		display: inline-flex;
		align-items: center;
		gap: 10px;
		font-weight: 700;
	}
	.footer-links {
		display: flex;
		gap: 20px;
		flex-wrap: wrap;
	}
	.footer-links a {
		color: var(--text-muted);
		text-decoration: none;
		font-size: 0.88rem;
	}
	.footer-links a:hover {
		color: var(--text);
	}
	.footer-copy {
		color: var(--text-muted);
		font-size: 0.82rem;
	}
</style>
