<script lang="ts">
	/**
	 * The closing call to action every public page ends on: create a
	 * workspace. Its copy states the steps signup really takes — the address,
	 * the confirmation email, then the set-password link (decisions §283).
	 */
	import IconArrow from '~icons/material-symbols/arrow-forward';
	import { reveal } from '#lib/actions/reveal.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
</script>

<section class="cta-section" use:reveal>
	<div class="cta-inner">
		<h2>{m('marketing.final.heading')}</h2>
		<p>{m('marketing.final.body')}</p>
		<a href="/signup" class="primary">{m('marketing.cta.create')}<IconArrow aria-hidden="true" /></a>
	</div>
</section>

<style>
	/* ---------------------------- cta-section ---------------------------- */
	.cta-section {
		max-width: 1180px;
		margin: 0 auto 100px;
		padding: 0 32px;
	}
	.cta-inner {
		position: relative;
		overflow: hidden;
		border-radius: 22px;
		padding: 64px 40px;
		text-align: center;
		background:
			radial-gradient(640px 320px at 50% 0%, color-mix(in srgb, var(--accent) 22%, transparent), transparent 70%),
			linear-gradient(180deg, color-mix(in srgb, var(--surface-2) 60%, var(--surface)), var(--surface));
		border: 1px solid color-mix(in srgb, var(--accent) 22%, transparent);
	}
	.cta-inner h2 {
		font-size: clamp(1.7rem, 3.6vw, 2.4rem);
		font-weight: 700;
		letter-spacing: -0.025em;
		margin: 0 0 14px;
	}
	.cta-inner p {
		color: var(--text-muted);
		line-height: 1.62;
		margin: 0 auto 26px;
		max-width: 520px;
	}
	.primary {
		display: inline-flex;
		align-items: center;
		gap: 8px;
		padding: 15px 30px;
		border-radius: 10px;
		font-weight: 600;
		font-size: 1rem;
		text-decoration: none;
		background: var(--accent-strong);
		color: #fff;
		box-shadow: 0 14px 34px -14px var(--accent-glow);
		transition: transform 0.15s, box-shadow 0.15s;
	}
	.primary:hover {
		transform: translateY(-2px);
		box-shadow: 0 20px 42px -16px color-mix(in srgb, var(--accent) 70%, transparent);
	}
</style>
