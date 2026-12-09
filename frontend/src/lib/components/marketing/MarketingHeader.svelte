<script lang="ts">
	/**
	 * The public site's header: the brand, the site links, Sign in, the signup
	 * call to action and the theme switch, with the narrow-screen disclosure
	 * menu. Shared by the home page (`Landing.svelte`) and every other page in
	 * the `(site)` group through `MarketingFrame` (guard rail 9).
	 *
	 * Its width is measured in every locale by `tests-e2e/marketing/
	 * landing.spec.ts` (the bar must never wrap): add a link to the footer,
	 * not here, unless that spec says it still fits.
	 */
	import IconArrow from '~icons/material-symbols/arrow-forward';
	import IconMenu from '~icons/material-symbols/menu';
	import IconClose from '~icons/material-symbols/close';
	import BrandMark from '#lib/components/ui/BrandMark.svelte';
	import ThemePicker from '#lib/components/ui/ThemePicker.svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { DEFAULT_PRODUCT_NAME } from '#lib/stores/brandTheme.ts';

	let { home = false }: { /** On the home page the site links are in-page anchors. */ home?: boolean } = $props();

	// The platform's own name: the public site has no tenant, so no brand.
	const product = DEFAULT_PRODUCT_NAME;

	// A section of the home page: an anchor there, the home page's anchor
	// anywhere else. Pricing has a page of its own off the home page.
	const sectionHref = (id: string) => (home ? `#${id}` : `/#${id}`);
	const pricingHref = $derived(home ? '#pricing' : '/pricing');

	// Whether the page has scrolled past the hero's top edge, which is the only
	// thing the sticky header changes about itself. Kept as a boolean rather
	// than a scroll offset so the class flips once instead of on every frame.
	let scrolled = $state(false);

	// The narrow header's disclosure menu (#635 finding 25). Below 1024px the
	// in-page links and the theme switch move into it; the signup call to
	// action stays in the bar, and so does Sign in down to 360px.
	let menuOpen = $state(false);
	let menuToggle = $state<HTMLButtonElement | null>(null);

	let header = $state<HTMLElement | null>(null);

	function closeMenu(returnFocus = false) {
		if (!menuOpen) return;
		menuOpen = false;
		if (returnFocus) menuToggle?.focus();
	}

	// The open panel is part of the sticky header, so it would cover whatever
	// focus or a tap moves to below it (WCAG 2.4.11). It closes as soon as
	// either leaves the header — without taking focus back.
	function onHeaderFocusOut(event: FocusEvent) {
		const next = event.relatedTarget as Node | null;
		if (next && !header?.contains(next)) closeMenu();
	}
	function onPointerDown(event: PointerEvent) {
		if (menuOpen && !header?.contains(event.target as Node)) closeMenu();
	}
	// Escape closes it from anywhere, and returns focus to the toggle only
	// when focus was in the menu — never pulling it up from the page.
	function onKeydown(event: KeyboardEvent) {
		if (event.key !== 'Escape' || !menuOpen) return;
		const active = document.activeElement;
		const inMenu = !!active && (active === menuToggle || !!document.getElementById('landing-menu')?.contains(active));
		closeMenu(inMenu);
	}
</script>

<svelte:window
	onscroll={() => (scrolled = window.scrollY > 12)}
	onkeydown={onKeydown}
	onpointerdown={onPointerDown}
/>

	<header class="nav" class:scrolled bind:this={header} onfocusout={onHeaderFocusOut}>
		<a href="/" class="brand">
			<BrandMark size={28} />
			<span class="brand-name">{product}</span>
		</a>
		<div class="nav-end">
			<!-- The wide header's site links. Below 1024px this is `display: none`,
			     which takes it out of the accessibility tree too, and the same
			     links are in the menu panel below instead — so there is only ever
			     one "Main" navigation landmark to land on. -->
			<nav class="nav-links nav-wide" aria-label={m('marketing.nav.label')}>
				<a href={sectionHref("features")}>{m('marketing.nav.features')}</a>
				<a href={sectionHref("how")}>{m('marketing.nav.how')}</a>
				<a href={pricingHref}>{m('marketing.nav.pricing')}</a>
			</nav>
			<!-- The apex has no sign-in form of its own: each company signs in at
			     its own workspace host, so this asks which one (#635 finding 4). -->
			<a href="/find-workspace" class="nav-signin">{m('marketing.nav.signIn')}</a>
			<a href="/signup" class="nav-cta">
				<!-- Two labels, one shown per breakpoint. `display: none` on the
				     hidden one takes it out of the accessibility tree too, so the
				     link's name is always exactly the label in view. -->
				<span class="cta-long">{m('marketing.cta.create')}</span><span class="cta-short"
					>{m('marketing.cta.short')}</span
				>
				<IconArrow aria-hidden="true" />
			</a>
			<!-- An anonymous visitor has no /profile, so the theme is chosen here:
			     the auth pages' picker, drawn as three icons. Beside the <nav>, not
			     in it — it is a setting, not a destination. -->
			<div class="theme-wide">
				<ThemePicker name="landing-theme" compact />
			</div>
			<!-- A disclosure, not a menu widget: a button that shows and hides a
			     panel of ordinary links (WAI-ARIA APG "Disclosure Navigation
			     Menu"), so Tab walks it and no arrow-key model is owed. The panel
			     follows the button in the DOM, so opening it puts its links next
			     in the focus order. -->
			<button
				type="button"
				class="menu-toggle"
				bind:this={menuToggle}
				aria-expanded={menuOpen}
				aria-controls="landing-menu"
				onclick={() => (menuOpen = !menuOpen)}
			>
				{#if menuOpen}<IconClose aria-hidden="true" />{:else}<IconMenu aria-hidden="true" />{/if}
				<span class="visually-hidden">{m('marketing.nav.menu')}</span>
			</button>
		</div>
		<div id="landing-menu" class="menu-panel" hidden={!menuOpen}>
			<nav aria-label={m('marketing.nav.label')}>
				<a href={sectionHref("features")} onclick={() => closeMenu()}>{m('marketing.nav.features')}</a>
				<a href={sectionHref("how")} onclick={() => closeMenu()}>{m('marketing.nav.how')}</a>
				<a href={pricingHref} onclick={() => closeMenu()}>{m('marketing.nav.pricing')}</a>
				<!-- Shown only below 360px, where the bar's own Sign in is hidden:
				     one of the two is ever on screen (or in the accessibility tree). -->
				<a href="/find-workspace" class="menu-signin">{m('marketing.nav.signIn')}</a>
			</nav>
			<ThemePicker name="landing-theme-menu" compact />
		</div>
	</header>

<style>
	/* -------------------------------- nav -------------------------------- */
	.nav {
		position: sticky;
		top: 0;
		z-index: 40;
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		justify-content: space-between;
		gap: 16px;
		padding: 18px 32px;
		/* The header spans the viewport; only its contents are held to the
		   page's measure, so the blur reaches the window edges on wide screens
		   instead of ending mid-air. */
		max-width: none;
		border-bottom: 1px solid transparent;
		transition: background 0.25s, border-color 0.25s, backdrop-filter 0.25s;
	}
	.nav.scrolled {
		background: color-mix(in srgb, var(--bg) 72%, transparent);
		backdrop-filter: blur(14px) saturate(140%);
		border-bottom-color: var(--border);
	}
	.brand {
		display: inline-flex;
		align-items: center;
		gap: 10px;
		text-decoration: none;
		color: var(--text);
	}
	.brand-name {
		font-weight: 700;
		font-size: 1rem;
		letter-spacing: -0.01em;
	}
	.nav-end,
	.nav-links {
		display: flex;
		align-items: center;
		gap: 22px;
	}
	.nav-end {
		gap: 16px;
	}
	/* Sign in is the returning customer's one control on this page: padded to
	   a 36px target rather than leaning on 2.5.8's spacing exception. */
	.nav-end .nav-signin {
		display: inline-flex;
		align-items: center;
		min-height: 36px;
		padding: 0 4px;
	}
	.nav-links a,
	.nav-end .nav-signin {
		color: var(--text-muted);
		text-decoration: none;
		font-size: 0.9rem;
		white-space: nowrap;
		transition: color 0.15s;
	}
	.nav-links a:hover,
	.nav-end .nav-signin:hover {
		color: var(--text);
	}
	/* The CTA is no longer inside `.nav-links` (it is an action, not one of the
	   page's sections), so nothing out-specifies it any more. It once lost to
	   `.nav-links a` (0,1,1) and rendered --text-muted on --accent-strong —
	   about 1.5:1; the two-class selector keeps it ahead of any future link
	   rule in this header without reaching for `!important`. */
	.nav-end .nav-cta {
		display: inline-flex;
		align-items: center;
		gap: 6px;
		text-decoration: none;
		white-space: nowrap;
		font-size: 0.9rem;
		background: var(--accent-strong);
		color: #fff;
		padding: 9px 17px;
		border-radius: 8px;
		font-weight: 500;
		box-shadow: 0 8px 22px -12px var(--accent-glow);
		transition: transform 0.15s, box-shadow 0.15s;
	}
	/* Restates the fill beside the white, so the pair is decided in one rule
	   the token audit can read. */
	.nav-end .nav-cta:hover {
		background: var(--accent-strong);
		color: #fff;
		transform: translateY(-1px);
		box-shadow: 0 12px 26px -12px color-mix(in srgb, var(--accent) 70%, transparent);
	}
	.cta-short {
		display: none;
	}

	/* The phone menu: a toggle in the bar and a panel under it. Neither exists
	   above 1024px, where the same links sit in the bar. */
	.menu-toggle {
		display: none;
		align-items: center;
		justify-content: center;
		width: 40px;
		height: 40px;
		flex: none;
		padding: 0;
		border-radius: 10px;
		border: 1px solid var(--border);
		background: color-mix(in srgb, var(--surface) 60%, transparent);
		color: var(--text);
		font-size: 22px;
		cursor: pointer;
	}
	.menu-toggle:hover {
		border-color: var(--border-strong);
	}
	.menu-toggle:focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: 2px;
	}
	.menu-panel {
		display: none;
	}

	/* The menu takes over at 1024px, not at the phone breakpoint: with Sign
	   in beside them, the section links, the CTA and the theme switch need
	   about 970px in French with Noto Sans as `system-ui`, and about 1030px
	   with DejaVu Sans (CI's Ubuntu runner; it sets wider). A bar that wraps
	   onto a second row is a taller sticky header than `scroll-padding-top`
	   allows for (WCAG 2.4.11). landing.spec.ts measures the bar from 320px to
	   1025px in every locale.

	   So just above the breakpoint the bar's gaps close up a little, which
	   gives the widest locale (French) about 25px to spare at 1025px in
	   DejaVu Sans; from 1201px there is room for the full spacing. */
	@media (max-width: 1200px) {
		.nav-links {
			gap: 16px;
		}
		.nav-end {
			gap: 12px;
		}
	}
	@media (max-width: 1024px) {
		.nav {
			row-gap: 0;
		}
		/* The panel is open: the bar takes the solid ground the scrolled header
		   has, so the links are not read over the hero. */
		.nav:has(.menu-panel:not([hidden])) {
			background: var(--bg);
			border-bottom-color: var(--border);
		}
		.nav-end {
			gap: 12px;
		}
		.nav-wide,
		.theme-wide {
			display: none;
		}
		.menu-toggle {
			display: inline-flex;
		}
		.menu-panel:not([hidden]) {
			display: flex;
			flex-direction: column;
			align-items: flex-start;
			gap: 14px;
			flex-basis: 100%;
			padding: 14px 0 6px;
		}
		.menu-panel nav {
			display: flex;
			flex-direction: column;
			align-self: stretch;
		}
		/* Each row a full-width, 44px target (WCAG 2.5.8 asks 24px; a thumb
		   asks more). */
		.menu-panel nav a {
			display: flex;
			align-items: center;
			min-height: 44px;
			color: var(--text);
			text-decoration: none;
			font-size: 1rem;
			border-bottom: 1px solid var(--hairline);
		}
	}
	@media (max-width: 768px) {
		.nav {
			padding: 14px 20px;
		}
		.nav-end .nav-cta {
			padding: 8px 14px;
			white-space: nowrap;
		}
		.cta-long { display: none; }
		.cta-short { display: inline; }
	}
	.menu-panel nav a.menu-signin {
		display: none;
	}
	/* WCAG 1.4.10 Reflow, at the criterion's own 320px. With the wordmark
	   beside them, the mark, Sign in, the short CTA and the menu toggle run
	   past that viewport in the longer locales, and `.landing` clips
	   horizontal overflow — so the last control's edge would be cut off rather
	   than scrollable (landing.spec.ts measures every locale). The wordmark goes, and
	   the mark alone carries the brand; its TEXT stays in the accessibility tree
	   (clipped, not `display: none`), because the mark image is decorative and
	   that text is the home link's only accessible name. */
	@media (max-width: 400px) {
		.nav {
			padding: 12px 14px;
			column-gap: 8px;
		}
		.nav .brand-name {
			position: absolute;
			width: 1px;
			height: 1px;
			margin: -1px;
			overflow: hidden;
			clip-path: inset(50%);
			white-space: nowrap;
		}
		.nav-end {
			gap: 8px;
		}
		.nav-end .nav-cta {
			padding: 8px 12px;
		}
		/* The arrow is decoration; at this width its 22px are worth more to a
		   long translated label. */
		.nav-end .nav-cta :global(svg) {
			display: none;
		}
		.menu-toggle {
			width: 36px;
			height: 36px;
		}
	}
	/* Below 360px the bar holds the mark, the signup call to action and the
	   menu toggle; Sign in moves into the menu. "Iniciar sesión" beside
	   "Empezar gratis" does not fit 320px, and a label that did would be a
	   worse label. Measured in every locale by landing.spec.ts. */
	@media not all and (min-width: 360px) {
		.nav-end .nav-signin {
			display: none;
		}
		.menu-panel nav a.menu-signin {
			display: flex;
		}
	}

</style>
