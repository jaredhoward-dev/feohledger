<script lang="ts">
	/**
	 * The top of a public page that is not the home page: an eyebrow, the
	 * page's one `<h1>`, and a lede. Pricing and the landing pages share it.
	 */
	let {
		eyebrow,
		heading,
		lede,
		lang
	}: { eyebrow: string; heading: string; lede: string; lang?: string } = $props();
</script>

<header class="page-head" {lang}>
	<span class="eyebrow">{eyebrow}</span>
	<h1>{heading}</h1>
	<p class="lede">{lede}</p>
</header>

<style>
	.page-head {
		max-width: 820px;
		margin: 0 auto;
		padding: 72px 32px 40px;
		text-align: center;
	}
	.eyebrow {
		display: inline-flex;
		align-items: center;
		gap: 8px;
		padding: 5px 13px 5px 11px;
		margin-bottom: 20px;
		border-radius: 999px;
		border: 1px solid color-mix(in srgb, var(--accent) 28%, transparent);
		background: var(--accent-tint);
		font-size: 0.75rem;
		font-weight: 600;
		letter-spacing: 0.08em;
		text-transform: uppercase;
		color: var(--accent-on-tint);
	}
	.eyebrow::before {
		content: '';
		width: 6px;
		height: 6px;
		border-radius: 50%;
		background: var(--accent);
	}
	h1 {
		margin: 0 0 20px;
		font-size: clamp(2rem, 4.6vw, 3.2rem);
		line-height: 1.08;
		letter-spacing: -0.03em;
		font-weight: 800;
		text-wrap: balance;
		hyphens: auto;
	}
	.lede {
		margin: 0 auto;
		max-width: 640px;
		font-size: 1.08rem;
		line-height: 1.62;
		color: var(--text-muted);
	}
	@media (max-width: 640px) {
		.page-head {
			padding: 48px 20px 28px;
		}
	}
</style>
