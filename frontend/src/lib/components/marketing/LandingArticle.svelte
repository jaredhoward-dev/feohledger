<script lang="ts">
	/**
	 * One landing page (`lib/marketing/landingPages.ts`): its head, its
	 * sections, its questions and the pages to read next, inside the public
	 * site's frame. The copy is in the `marketing` catalogue slice in every
	 * locale (docs/decisions.md §716). The prerendered page is English, as
	 * every public page's is, and the reader's language replaces it once the
	 * page hydrates (§711).
	 */
	import MarketingCta from '#lib/components/marketing/MarketingCta.svelte';
	import MarketingFrame from '#lib/components/marketing/MarketingFrame.svelte';
	import MarketingPageHead from '#lib/components/marketing/MarketingPageHead.svelte';
	import SeoHead from '#lib/components/marketing/SeoHead.svelte';
	import type { MessageKey } from '#lib/i18n/messages.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { LANDING_ERP_NAMES_MESSAGE, type LandingPageCopy } from '#lib/marketing/landingPages.ts';

	let { copy }: { copy: LandingPageCopy } = $props();

	// Sentences that name the accounting systems carry `{erps}`; the list is
	// its own key so each language joins it its own way.
	const t = (key: MessageKey) => m(key, { erps: m(LANDING_ERP_NAMES_MESSAGE) });
</script>

<SeoHead title={t(copy.title)} description={t(copy.description)} path={copy.path} />

<MarketingFrame>
	<article class="landing-article">
		<MarketingPageHead eyebrow={t(copy.eyebrow)} heading={t(copy.heading)} lede={t(copy.lede)} />

		<div class="sections">
			{#each copy.sections as section (section.heading)}
				<section class="section">
					<h2>{t(section.heading)}</h2>
					{#each section.body as paragraph (paragraph)}
						<p>{t(paragraph)}</p>
					{/each}
					{#if section.points?.length}
						<ul>
							{#each section.points as point (point)}
								<li>{t(point)}</li>
							{/each}
						</ul>
					{/if}
				</section>
			{/each}
		</div>

		{#if copy.questions.length}
			<section class="questions" aria-labelledby="questions-heading">
				<h2 id="questions-heading">{m('marketing.landingPage.questions')}</h2>
				<dl>
					{#each copy.questions as qa (qa.question)}
						<dt>{t(qa.question)}</dt>
						<dd>{t(qa.answer)}</dd>
					{/each}
				</dl>
			</section>
		{/if}

		<nav class="related" aria-label={m('marketing.landingPage.related')}>
			<h2>{m('marketing.landingPage.related')}</h2>
			<ul>
				{#each copy.related as link (link.href)}
					<li><a href={link.href}>{t(link.label)}</a></li>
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
