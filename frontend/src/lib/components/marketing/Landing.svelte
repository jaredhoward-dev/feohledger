<script lang="ts">
	import { asset } from '$app/paths';
	import IconExtract from '~icons/material-symbols/document-scanner-outline';
	import IconApprove from '~icons/material-symbols/fact-check-outline';
	import IconMatch from '~icons/material-symbols/join-inner';
	import IconErp from '~icons/material-symbols/sync-alt';
	import IconCard from '~icons/material-symbols/credit-card-outline';
	import IconAlert from '~icons/material-symbols/error-outline';
	import IconUpload from '~icons/material-symbols/upload-file-outline';
	import IconBolt from '~icons/material-symbols/bolt';
	import IconCheck from '~icons/material-symbols/check-circle-outline';
	import IconArrow from '~icons/material-symbols/arrow-forward';
	import Pricing from '#lib/components/marketing/Pricing.svelte';
	import AdapterRail from '#lib/components/marketing/AdapterRail.svelte';
	import HeroPipeline from '#lib/components/marketing/HeroPipeline.svelte';
	import MarketingFrame from '#lib/components/marketing/MarketingFrame.svelte';
	import MarketingCta from '#lib/components/marketing/MarketingCta.svelte';
	import { countUp, reveal } from '#lib/actions/reveal.ts';
	import { ensureSlices, hasMessage, m } from '#lib/i18n/store.svelte.ts';
	import type { MessageKey } from '#lib/i18n/messages.ts';
	import { TALLY_ORNAMENT, TALLY_ORNAMENT_SIZE } from '#lib/marketing/ornament.ts';
	import { theme } from '#lib/stores/theme.svelte.ts';
	import { formatMoney } from '#lib/utils/money.ts';

	// The page's copy is the `marketing` catalogue slice, in the visitor's
	// language (decisions §261, §300). The root layout renders this component
	// in place of a route on the apex, so no `+layout.ts` load can fetch the
	// slice first; the page waits for it instead of drawing its keys raw or in
	// English under a `<html lang>` that says otherwise (#635 finding 10).
	// The layout already renders nothing until the host is classified, so the
	// wait is one small chunk added to a blank frame the visitor was already
	// looking at.
	//
	// As the prerendered home page (`routes/(site)/home`) the slice is already
	// there — the group's `+layout.ts` loaded it — so the page draws on its
	// first render, which is what puts its text into `home.html` for a crawler
	// to read (docs/decisions.md §711). Only the root layout's lazy fallback
	// still waits here.
	const sliceLoaded = hasMessage('marketing.nav.label');
	let copyReady = $state(sliceLoaded);
	if (!sliceLoaded) void ensureSlices('marketing').then(() => (copyReady = true));

	type Card = { icon: typeof IconExtract; title: MessageKey; body: MessageKey };

	const features: Card[] = [
		{ icon: IconExtract, title: 'marketing.features.extract.title', body: 'marketing.features.extract.body' },
		{ icon: IconApprove, title: 'marketing.features.approve.title', body: 'marketing.features.approve.body' },
		{ icon: IconMatch, title: 'marketing.features.match.title', body: 'marketing.features.match.body' },
		{ icon: IconErp, title: 'marketing.features.erp.title', body: 'marketing.features.erp.body' },
		{ icon: IconCard, title: 'marketing.features.card.title', body: 'marketing.features.card.body' },
		{ icon: IconAlert, title: 'marketing.features.exceptions.title', body: 'marketing.features.exceptions.body' }
	];

	const steps: Card[] = [
		{ icon: IconUpload, title: 'marketing.how.capture.title', body: 'marketing.how.capture.body' },
		{ icon: IconBolt, title: 'marketing.how.route.title', body: 'marketing.how.route.body' },
		{ icon: IconCheck, title: 'marketing.how.pay.title', body: 'marketing.how.pay.body' }
	];

	// Every figure on this page must be checkable against the product by anyone
	// who bothers: a specific number is an objectively verifiable factual claim,
	// not puffery. How each one is derived — and what has been withdrawn for
	// want of a derivation (the "3.2s" / "97%" statistics, "12 workflow step
	// types", "Provision in 30 seconds") — is recorded per figure in
	// docs/marketing-substantiation.md. Change a number here or in the
	// `marketing` catalogue slice and that file in the same commit; if the
	// source count moves, change the number. Prices and allowances are not
	// typed here or in Pricing.svelte at all: they are generated from the plan
	// catalogue (`pnpm gen:pricing`).
	//
	// `countUp` animates the leading integer and leaves anything else alone, so
	// `1–2%` is rendered, not counted to. The final value is what is written in
	// the markup — the animation replaces it and puts it back — so a visitor with
	// reduced motion, a crawler and a failed bundle all read the real figure.
	const stats = $derived([
		{ value: '12', label: m('marketing.stats.rails') },
		{ value: '9', label: m('marketing.stats.stepTypes') },
		{ value: '6', label: m('marketing.stats.languages') },
		{ value: m('marketing.stats.rebateValue'), label: m('marketing.stats.rebate') }
	]);

	// The rebate worked example (substantiation: $500,000 × 12 × 1–2%), in the
	// visitor's number format. Whole dollars: cents on an illustration would
	// claim a precision it does not have.
	const usd = (amount: string) => formatMoney(amount, { currency: 'USD', whole: true });
	const cardsBody = $derived(
		m('marketing.diff.cards.body', { monthly: usd('500000'), low: usd('60000'), high: usd('120000') })
	);

	// The tally render is lit for the visitor's theme, which the prerendered
	// HTML cannot know (docs/decisions.md §711). An <img> in that HTML would
	// start with one theme's file whatever the visitor chose, and hydration
	// keeps a server-rendered `src` rather than correcting it — a visitor with
	// a stored Light choice would be shown, and fetch, the dark render. So the
	// image is not in the prerendered page at all: it is created once mounted,
	// when `theme.resolved` is the visitor's own, with that theme's file from
	// its first `src` (a11y/light-theme.spec.ts pins the first src). The box
	// keeps the image's aspect ratio meanwhile, so nothing moves when it lands.
	// A `<picture>` cannot do this: its media queries follow the OS, not the
	// visitor's stored choice (`lib/marketing/ornament.ts`).
	let mounted = $state(false);
	$effect(() => {
		mounted = true;
	});
</script>

<!-- Follows the visitor's theme like every other surface (docs/decisions.md
     §312): every colour below is a palette token, and the one raster — the
     tally ornament — has a render lit for each ground. -->
{#if copyReady}
<MarketingFrame home>
		<section class="hero">
			<div class="hero-text">
				<span class="eyebrow">{m('marketing.hero.eyebrow')}</span>
				<!-- No forced line breaks: where a headline may break is a property
				     of the language, so each locale wraps its own (`text-wrap:
				     pretty`, and hyphenation for long compounds). -->
				<h1>
					<span class="title-main">{m('marketing.hero.title')}</span>
					<span class="accent">{m('marketing.hero.titleAccent')}</span>
				</h1>
				<p class="lede">{m('marketing.hero.lede')}</p>
				<div class="cta-row">
					<a href="/signup" class="primary">{m('marketing.cta.create')}<IconArrow aria-hidden="true" /></a>
					<a href="#how" class="secondary">{m('marketing.hero.secondary')}</a>
				</div>
				<p class="sub-note">{m('marketing.hero.subNote')}</p>
			</div>

			<div class="hero-visual">
				<HeroPipeline />
			</div>
		</section>

		<section class="rail-section" use:reveal>
			<AdapterRail />
		</section>

		<section class="stats" use:reveal>
			{#each stats as stat, i}
				<div class="stat" use:reveal={{ delay: i * 70 }}>
					<div class="stat-value" use:countUp={{ value: stat.value }}>{stat.value}</div>
					<div class="stat-label">{stat.label}</div>
				</div>
			{/each}
		</section>

		<section id="features" class="features">
			<div class="section-head" use:reveal>
				<span class="eyebrow">{m('marketing.features.eyebrow')}</span>
				<h2>{m('marketing.features.heading')}</h2>
				<p>{m('marketing.features.lede')}</p>
			</div>

			<div class="feature-grid">
				{#each features as feature, i}
					<div class="feature" use:reveal={{ delay: (i % 3) * 80, amount: 0.15 }}>
						<div class="feature-icon">
							<feature.icon />
						</div>
						<h3>{m(feature.title)}</h3>
						<p>{m(feature.body)}</p>
					</div>
				{/each}
			</div>
		</section>

		<section id="how" class="how">
			<div class="section-head" use:reveal>
				<span class="eyebrow">{m('marketing.how.eyebrow')}</span>
				<h2>{m('marketing.how.heading')}</h2>
			</div>

			<div class="steps">
				{#each steps as step, i}
					<div class="step" use:reveal={{ delay: i * 90, amount: 0.15 }}>
						<!-- A watermark ordinal behind the card. `aria-hidden` because
						     that is only defensible if this really is decoration: the
						     ordinal is already carried by the cards' reading order, so
						     nothing is lost by hiding it. The fade is in the COLOUR
						     (a `color-mix`), not an `opacity` on the element — group opacity
						     would composite the card's real text down with it, which
						     is the idiom src/lib/a11y/opacityAudit.test.ts exists to
						     keep out of this tree. -->
						<div class="step-num" aria-hidden="true">{i + 1}</div>
						<div class="step-icon"><step.icon /></div>
						<h3>{m(step.title)}</h3>
						<p>{m(step.body)}</p>
					</div>
				{/each}
			</div>
		</section>

		<!--
			The brand's own argument, made once and with the object in the room.
			The mark is feoh written as a split Exchequer tally (docs/decisions.md
			§173); this is a render of the thing it abstracts, generated by
			assets/marketing/gen-marketing.sh. It earns its place because the
			section's claim IS the tally's mechanism — two records that have to
			agree — rather than being a picture next to unrelated copy.
		-->
		<section class="tally">
			<div class="tally-intro">
				<div class="tally-copy" use:reveal>
					<span class="eyebrow">{m('marketing.tally.eyebrow')}</span>
					<h2>{m('marketing.tally.heading')}</h2>
					<p class="tally-lede">{m('marketing.tally.lede')}</p>
				</div>

				<div class="tally-art" use:reveal={{ delay: 120 }}>
					{#if mounted}
						<img
							src={asset(TALLY_ORNAMENT[theme.resolved])}
							width={TALLY_ORNAMENT_SIZE.width}
							height={TALLY_ORNAMENT_SIZE.height}
							loading="lazy"
							decoding="async"
							draggable="false"
							alt={m('marketing.tally.alt')}
						/>
					{/if}
				</div>
			</div>

			<div class="diff-grid">
				<div class="diff" use:reveal={{ delay: 60 }}>
					<h3>{m('marketing.diff.ai.title')}</h3>
					<p>{m('marketing.diff.ai.body')}</p>
				</div>
				<div class="diff" use:reveal={{ delay: 120 }}>
					<h3>{m('marketing.diff.connect.title')}</h3>
					<p>{m('marketing.diff.connect.body')}</p>
				</div>
				<div class="diff" use:reveal={{ delay: 180 }}>
					<h3>{m('marketing.diff.cards.title')}</h3>
					<p>{cardsBody}</p>
					<!-- A large, vivid dollar figure reads as a projection unless the
					     variability sits next to it. Derivation:
					     docs/marketing-substantiation.md. -->
					<p class="diff-note">{m('marketing.diff.cards.note')}</p>
				</div>
				<div class="diff" use:reveal={{ delay: 240 }}>
					<h3>{m('marketing.diff.mobile.title')}</h3>
					<p>{m('marketing.diff.mobile.body')}</p>
				</div>
			</div>
		</section>

		<Pricing />

		<MarketingCta />
</MarketingFrame>
{/if}

<style>
	/* ------------------------------- hero -------------------------------- */
	.hero {
		max-width: 1180px;
		margin: 26px auto 88px;
		padding: 36px 32px;
		display: grid;
		grid-template-columns: 1.05fr 0.95fr;
		gap: 64px;
		align-items: center;
	}
	@media (max-width: 1024px) {
		.hero { grid-template-columns: 1fr; gap: 48px; margin-bottom: 64px; }
	}
	@media (max-width: 640px) {
		.hero { padding: 24px 20px; }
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
	/* A German compound ("AP-Automatisierung") at the headline's size is wider
	   than a phone; hyphenate in the page's language, and break a word only
	   when even that is not enough. */
	h1,
	h2,
	h3 {
		hyphens: auto;
		overflow-wrap: break-word;
	}
	h1 {
		margin: 0 0 24px;
		font-size: clamp(2.5rem, 5.4vw, 3.9rem);
		line-height: 1.04;
		letter-spacing: -0.03em;
		font-weight: 800;
	}
	h1 .title-main,
	h1 .accent {
		display: block;
		/* `pretty`, not `balance`: balancing a three-line phone headline left
		   one short word alone on the middle line. */
		text-wrap: pretty;
	}
	h1 .accent {
		background: linear-gradient(100deg, var(--accent-on-tint) 0%, var(--brand-violet) 42%, var(--gilt) 100%);
		background-size: 220% 100%;
		-webkit-background-clip: text;
		background-clip: text;
		color: transparent;
		/* One pass of the gradient across the words and back, then rest. It
		   ends where it starts, so the resting frame — and the only frame under
		   reduced motion — is the intended one. 4s: nothing on this page moves
		   past five seconds (decisions §279). */
		animation: sheen 4s ease-in-out 1 forwards;
	}
	@keyframes sheen {
		0%, 100% { background-position: 0% 50%; }
		50% { background-position: 100% 50%; }
	}
	.lede {
		font-size: 1.08rem;
		line-height: 1.62;
		color: var(--text-muted);
		max-width: 540px;
		margin: 0 0 32px;
	}
	.cta-row {
		display: flex;
		gap: 12px;
		flex-wrap: wrap;
	}
	.primary,
	.secondary {
		display: inline-flex;
		align-items: center;
		gap: 8px;
		padding: 13px 24px;
		border-radius: 10px;
		font-weight: 600;
		font-size: 0.95rem;
		text-decoration: none;
		transition: transform 0.15s, box-shadow 0.15s, border-color 0.15s;
	}
	.primary {
		background: var(--accent-strong);
		color: #fff;
		box-shadow: 0 14px 34px -14px var(--accent-glow);
	}
	.primary:hover {
		transform: translateY(-2px);
		box-shadow: 0 20px 42px -16px color-mix(in srgb, var(--accent) 70%, transparent);
	}
	.secondary {
		background: color-mix(in srgb, var(--surface) 60%, transparent);
		color: var(--text);
		border: 1px solid var(--border);
	}
	.secondary:hover { border-color: var(--accent); transform: translateY(-2px); }
	.sub-note {
		margin: 18px 0 0;
		color: var(--text-muted);
		font-size: 0.82rem;
	}

	/* `min-width: 0` on both grid items: a grid item will not shrink below its
	   longest unbreakable word, and at the headline's size a French or German
	   word ("L’automatisation") is wider than a phone, which pushed the whole
	   column past the viewport instead of letting the headline hyphenate. */
	.hero-text {
		min-width: 0;
	}
	.hero-visual {
		position: relative;
		min-width: 0;
	}

	/* ------------------------------ sections ----------------------------- */
	.rail-section {
		margin: 0 auto 88px;
	}

	.stats {
		/* `width: min(…)` rather than `max-width` + `margin: auto`: the panel is
		   bordered, so unlike the unbordered sections it needs a gutter OUTSIDE
		   itself, and without one it ran edge to edge on a phone with its border
		   cut off by the viewport. */
		width: min(1116px, calc(100% - 40px));
		margin: 0 auto 110px;
		padding: 30px 32px;
		display: grid;
		grid-template-columns: repeat(4, 1fr);
		gap: 20px;
		border-radius: 18px;
		border: 1px solid var(--border);
		background: color-mix(in srgb, var(--surface) 40%, transparent);
		box-shadow: var(--shadow-card);
	}
	@media (max-width: 768px) {
		.stats { grid-template-columns: repeat(2, 1fr); margin-bottom: 80px; }
	}
	.stat {
		text-align: center;
		padding: 14px 8px;
	}
	.stat-value {
		font-size: clamp(2rem, 3.4vw, 2.5rem);
		font-weight: 800;
		letter-spacing: -0.03em;
		font-variant-numeric: tabular-nums;
		background: linear-gradient(135deg, var(--accent-on-tint), var(--brand-violet));
		-webkit-background-clip: text;
		background-clip: text;
		color: transparent;
	}
	.stat-label {
		font-size: 0.8rem;
		color: var(--text-muted);
		margin-top: 6px;
	}

	.section-head {
		max-width: 720px;
		margin: 0 auto 52px;
		text-align: center;
		padding: 0 24px;
	}
	.section-head h2 {
		font-size: clamp(1.7rem, 3.6vw, 2.4rem);
		font-weight: 700;
		letter-spacing: -0.025em;
		margin: 0 0 14px;
	}
	.section-head p {
		color: var(--text-muted);
		line-height: 1.62;
		margin: 0;
	}

	/* ------------------------------ features ----------------------------- */
	.features {
		max-width: 1180px;
		margin: 0 auto 110px;
		padding: 20px 32px;
	}
	.feature-grid {
		display: grid;
		grid-template-columns: repeat(3, 1fr);
		gap: 18px;
	}
	@media (max-width: 1024px) {
		.feature-grid { grid-template-columns: repeat(2, 1fr); }
	}
	@media (max-width: 640px) {
		.feature-grid { grid-template-columns: 1fr; }
	}
	.feature {
		position: relative;
		border-radius: 14px;
		padding: 24px;
		background: color-mix(in srgb, var(--surface) 62%, transparent);
		box-shadow: var(--shadow-card);
		border: 1px solid var(--border);
	}
	/* A hairline of accent along the top edge. A pseudo-element rather than a
	   border so it can be inset from the corners and not fight the card's own
	   radius. It does not react to the pointer: nothing here is clickable, and
	   a card that lifts or lights up under the cursor promises a link it does
	   not have (#635 finding 30). */
	.feature::before {
		content: '';
		position: absolute;
		top: -1px;
		left: 18%;
		right: 18%;
		height: 1px;
		background: linear-gradient(90deg, transparent, color-mix(in srgb, var(--accent) 55%, transparent), transparent);
	}
	.feature-icon {
		display: inline-flex;
		align-items: center;
		justify-content: center;
		width: 44px;
		height: 44px;
		border-radius: 12px;
		background: linear-gradient(140deg, color-mix(in srgb, var(--accent) 22%, transparent), color-mix(in srgb, var(--brand-violet) 14%, transparent));
		border: 1px solid color-mix(in srgb, var(--accent) 22%, transparent);
		color: var(--accent-on-tint);
		font-size: 22px;
		margin-bottom: 16px;
	}
	.feature h3 {
		font-size: 1.02rem;
		font-weight: 700;
		margin: 0 0 8px;
	}
	.feature p {
		color: var(--text-muted);
		font-size: 0.88rem;
		line-height: 1.6;
		margin: 0;
	}

	/* ------------------------------- how --------------------------------- */
	.how {
		max-width: 1180px;
		margin: 0 auto 110px;
		padding: 20px 32px;
	}
	.steps {
		display: grid;
		grid-template-columns: repeat(3, 1fr);
		gap: 20px;
	}
	@media (max-width: 768px) {
		.steps { grid-template-columns: 1fr; }
	}
	.step {
		position: relative;
		overflow: hidden;
		border-radius: 14px;
		padding: 28px 24px;
		background: color-mix(in srgb, var(--surface) 62%, transparent);
		box-shadow: var(--shadow-card);
		border: 1px solid var(--border);
	}
	.step-num {
		position: absolute;
		top: 12px;
		right: 20px;
		font-size: 4.2rem;
		font-weight: 800;
		line-height: 1;
		/* The fade lives in the colour, not in `opacity` — see the markup. */
		color: color-mix(in srgb, var(--text) 7%, transparent);
	}
	.step-icon {
		display: inline-flex;
		align-items: center;
		justify-content: center;
		width: 46px;
		height: 46px;
		border-radius: 12px;
		background: linear-gradient(135deg, color-mix(in srgb, var(--accent) 22%, transparent), color-mix(in srgb, var(--brand-violet) 18%, transparent));
		border: 1px solid color-mix(in srgb, var(--accent) 22%, transparent);
		color: var(--accent-on-tint);
		font-size: 24px;
		margin-bottom: 16px;
	}
	.step h3 {
		margin: 0 0 8px;
		font-size: 1.05rem;
		font-weight: 700;
	}
	.step p {
		color: var(--text-muted);
		font-size: 0.88rem;
		line-height: 1.6;
		margin: 0;
	}

	/* ------------------------------- tally ------------------------------- */
	.tally {
		max-width: 1180px;
		margin: 0 auto 110px;
		padding: 20px 32px;
	}
	.tally-intro {
		display: grid;
		grid-template-columns: 0.9fr 1.1fr;
		gap: 48px;
		align-items: center;
		margin-bottom: 48px;
	}
	@media (max-width: 1024px) {
		.tally-intro { grid-template-columns: 1fr; gap: 28px; }
	}
	.tally-copy h2 {
		font-size: clamp(1.7rem, 3.6vw, 2.4rem);
		font-weight: 700;
		letter-spacing: -0.025em;
		margin: 0 0 16px;
	}
	.tally-lede {
		color: var(--text-muted);
		line-height: 1.7;
		font-size: 1rem;
		margin: 0;
	}
	.tally-art {
		position: relative;
		/* The image's own ratio (TALLY_ORNAMENT_SIZE), held before it is
		   created after mount, so its arrival moves nothing. */
		aspect-ratio: 1100 / 460;
	}
	.tally-art img {
		/* Same reasoning as `AuthShell`'s `.panel-art`: illustration, not a file
		   the reader wants. The attribute stops the drag; these two stop the
		   selection highlight and WebKit's own image-drag, which it does not. */
		-webkit-user-drag: none;
		user-select: none;
		display: block;
		width: 100%;
		height: auto;
		/* The render is lit from above-left on a transparent film, so a warm
		   bloom under it reads as the object's own light on the page rather
		   than as a box around a picture. */
		filter: drop-shadow(0 26px 46px color-mix(in srgb, var(--gilt) 14%, transparent))
			drop-shadow(0 8px 18px var(--drop-shade));
	}
	.diff-grid {
		display: grid;
		grid-template-columns: repeat(2, 1fr);
		gap: 18px;
	}
	@media (max-width: 768px) {
		.diff-grid { grid-template-columns: 1fr; }
	}
	.diff {
		border-radius: 14px;
		padding: 26px;
		background: color-mix(in srgb, var(--surface) 62%, transparent);
		box-shadow: var(--shadow-card);
		border: 1px solid var(--border);
	}
	.diff h3 {
		margin: 0 0 10px;
		font-size: 1.05rem;
		font-weight: 700;
	}
	.diff p {
		color: var(--text-muted);
		line-height: 1.6;
		margin: 0;
		font-size: 0.9rem;
	}
	.diff .diff-note {
		margin-top: 12px;
		font-size: 0.8rem;
	}

</style>
