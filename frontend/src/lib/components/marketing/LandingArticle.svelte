<script lang="ts">
	/**
	 * One landing page (`lib/marketing/landingPages.ts`): its head, its
	 * sections, its questions and the pages to read next, inside the public
	 * site's frame. The copy is English, rendered `lang="en"`; a reader in
	 * another locale is told so, in their language, and everything around it
	 * — header, footer, call to action — is in their language already
	 * (docs/decisions.md §711).
	 */
	import MarketingCta from '#lib/components/marketing/MarketingCta.svelte';
	import MarketingFrame from '#lib/components/marketing/MarketingFrame.svelte';
	import MarketingPageHead from '#lib/components/marketing/MarketingPageHead.svelte';
	import SeoHead from '#lib/components/marketing/SeoHead.svelte';
	import { currentLocale, m } from '#lib/i18n/store.svelte.ts';
	import type { LandingPageCopy } from '#lib/marketing/landingPages.ts';

	let { copy }: { copy: LandingPageCopy } = $props();

	// The prerendered page is English, and the reader's locale is applied
	// after hydration: the notice appears then, never in the HTML a crawler
	// reads.
	let mounted = $state(false);
	$effect(() => {
		mounted = true;
	});
	const showEnglishNotice = $derived(mounted && currentLocale() !== 'en');
</script>

<SeoHead title={copy.title} description={copy.description} path={copy.path} />

<MarketingFrame>
	<article class="landing-article" lang="en">
		<MarketingPageHead eyebrow={copy.eyebrow} heading={copy.heading} lede={copy.lede} />

		{#if showEnglishNotice}
			<p class="english-notice" lang={currentLocale()} data-testid="landing-english-notice">
				{m('marketing.landingPage.englishOnly')}
			</p>
		{/if}

		<div class="sections">
			{#each copy.sections as section (section.heading)}
				<section class="section">
					<h2>{section.heading}</h2>
					{#each section.body as paragraph (paragraph)}
						<p>{paragraph}</p>
					{/each}
					{#if section.points?.length}
						<ul>
							{#each section.points as point (point)}
								<li>{point}</li>
							{/each}
						</ul>
					{/if}
				</section>
			{/each}
		</div>

		{#if copy.questions.length}
			<section class="questions" aria-labelledby="questions-heading">
				<h2 id="questions-heading" lang={currentLocale()}>{m('marketing.landingPage.questions')}</h2>
				<dl>
					{#each copy.questions as qa (qa.question)}
						<dt>{qa.question}</dt>
						<dd>{qa.answer}</dd>
					{/each}
				</dl>
			</section>
		{/if}

		<nav class="related" aria-label={m('marketing.landingPage.related')}>
			<h2 lang={currentLocale()}>{m('marketing.landingPage.related')}</h2>
			<ul>
				{#each copy.related as link (link.href)}
					<li><a href={link.href}>{link.label}</a></li>
				{/each}
			</ul>
		</nav>
	</article>

	<MarketingCta />
</MarketingFrame>

<style>
	.landing-article {
		max-width: 760px;
		margin: 0 auto;
		padding: 0 32px 72px;
	}
	.english-notice {
		margin: 0 0 32px;
		padding: 10px 14px;
		border-radius: var(--radius-sm);
		background: var(--muted-tint);
		color: var(--muted-on-tint);
		font-size: 0.875rem;
	}
	/* The reading column sits on an opaque surface, so no text depends on
	   the atmosphere behind it for contrast. */
	.sections,
	.questions,
	.related {
		background: var(--surface);
		border: 1px solid var(--border);
		border-radius: 16px;
		padding: 8px 32px;
		margin-bottom: 24px;
	}
	.section + .section {
		border-top: 1px solid var(--hairline);
	}
	.section {
		padding: 24px 0;
	}
	h2 {
		margin: 0 0 12px;
		font-size: 1.35rem;
		font-weight: 700;
		letter-spacing: -0.015em;
	}
	.questions h2,
	.related h2 {
		margin-top: 24px;
	}
	p,
	li,
	dd {
		color: var(--text);
		line-height: 1.65;
	}
	p {
		margin: 0 0 12px;
	}
	ul {
		margin: 0 0 12px;
		padding-left: 1.25rem;
	}
	li + li {
		margin-top: 8px;
	}
	dl {
		margin: 0 0 16px;
	}
	dt {
		font-weight: 650;
		margin-top: 18px;
	}
	dd {
		margin: 6px 0 0;
	}
	.related ul {
		list-style: none;
		padding: 0;
		margin: 0 0 24px;
		display: flex;
		flex-wrap: wrap;
		gap: 12px 24px;
	}
	.related a {
		color: var(--accent);
		font-weight: 600;
		text-underline-offset: 3px;
	}
	@media (max-width: 640px) {
		.landing-article {
			padding: 0 16px 48px;
		}
		.sections,
		.questions,
		.related {
			padding: 4px 18px;
		}
	}
</style>
