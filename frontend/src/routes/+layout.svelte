<script lang="ts">
	import '../app.css';
	import Sidebar from '#lib/components/layout/Sidebar.svelte';
	import SectionTabs from '#lib/components/layout/SectionTabs.svelte';
	import Toast from '#lib/components/ui/Toast.svelte';
	import UnsavedChangesDialog from '#lib/components/ui/UnsavedChangesDialog.svelte';
	import SensitiveStepUpDialog from '#lib/components/ui/SensitiveStepUpDialog.svelte';
	import ConsentBanner from '#lib/components/ConsentBanner.svelte';
	import AccountLoadState from '#lib/components/layout/AccountLoadState.svelte';
	import SessionExpiryDialog from '#lib/components/layout/SessionExpiryDialog.svelte';
	import { sessionKeeper } from '#lib/stores/sessionKeeper.svelte.ts';
	import { sidebar } from '#lib/stores/sidebar.svelte.ts';
	import { auth } from '#lib/stores/auth.svelte.ts';
	import { brand } from '#lib/stores/brand.svelte.ts';
	import { notificationStore } from '#lib/stores/notifications.svelte.ts';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { hasTenantContext, isVanityHost } from '#lib/tenant.ts';
	import type { CustomDomainStatus } from '#lib/api/suspendedConfig.ts';
	import type { Component } from 'svelte';
	import { SHELL_NARROW_QUERY } from '#lib/breakpoints.ts';
	import { browser } from '$app/env';
	import { initLocale, m } from '#lib/i18n/store.svelte.ts';
	import { loadRefusalRegistry } from '#lib/api/refusalRegistry.svelte.ts';
	import { theme } from '#lib/stores/theme.svelte.ts';
	import { FIND_WORKSPACE_PATH, apexRoute, tenantHostRoute } from '#lib/utils/tenantHostRoute.ts';
	import { isPublicErpPage } from '#lib/utils/erpEntryPages.ts';
	import { isDownloadPage } from '#lib/utils/androidRelease.ts';
	import { isSignInPath } from '#lib/api/sessionRejection.ts';
	import { forgetsEndedSessionAt } from '#lib/api/signInBounce.ts';

	import type { Snippet } from 'svelte';

	let { children }: { children: Snippet } = $props();

	// Tri-state: `undefined` until the browser resolves it (render nothing, no
	// flash), then true/false. This asks "does this host carry a tenant at all",
	// NOT "what is its slug" — a white-label vanity host has a tenant but no
	// slug in the URL (the backend resolves it from `Host`), so gating on the
	// slug rendered the marketing Landing page to a customer on their own
	// domain. The slug itself is never needed here; `#lib/api` attaches it.
	let hasTenant = $state<boolean | undefined>(undefined);
	// On a workspace's own (vanity) domain: whether that domain is paused
	// (decisions §703). Asked once, on a vanity host only; a failed check
	// leaves the page as it was.
	let domainStatus = $state<CustomDomainStatus | null>(null);
	// Its page, loaded only when the domain is paused: no other visitor
	// downloads it (the shell's bundle budget).
	let DomainPausedPage = $state<Component<{ platformUrl: string | null }> | null>(null);
	$effect(() => {
		if (!browser || !isVanityHost()) return;
		import('#lib/api/suspendedConfig.ts')
			.then(({ getCustomDomainStatus }) => getCustomDomainStatus())
			.then(async (status) => {
				if (status.paused) {
					DomainPausedPage = (await import('#lib/components/auth/DomainPausedPage.svelte'))
						.default;
				}
				domainStatus = status;
			})
			.catch(() => {});
	});

	// The workspace-state notices (decisions §703), loaded only when
	// `/api/auth/me` says one applies: most sessions never need them.
	const noticeNeeded = $derived(
		!!auth.user &&
			(auth.user.workspace_without_admin === true ||
				auth.user.can_recover_admin === true ||
				(auth.user.can_claim_owner === true && auth.user.workspace_without_owner === true) ||
				(auth.user.suspended_config_count ?? 0) > 0 ||
				(auth.user.config_review_count ?? 0) > 0 ||
				!!auth.user.owner_claim_by ||
				auth.user.owner_confirmation_needed === true ||
				(auth.user.held_roles?.length ?? 0) > 0)
	);
	let WorkspaceNotices = $state<Component | null>(null);
	$effect(() => {
		if (!noticeNeeded || WorkspaceNotices) return;
		import('#lib/components/layout/WorkspaceNotices.svelte').then(
			(mod) => (WorkspaceNotices = mod.default),
			() => {}
		);
	});

	// Detect + apply the visitor's UI language once on first client mount
	// (stored choice → navigator.languages → English). This also sets the
	// <html lang/dir> attributes and the active Intl format locale. The
	// coded-refusal registry is a lazy chunk fetched beside the preloaded
	// refusal sentences it states (`api/refusalRegistry.svelte.ts`).
	$effect(() => {
		if (!browser) return;
		initLocale();
		void loadRefusalRegistry();
	});

	// Pick up the colour theme `app.html` already applied before first paint,
	// and keep `theme.resolved` true to the OS while System is chosen
	// (docs/decisions.md §289).
	$effect(() => {
		if (browser) theme.init();
	});

	// The apex has no sign-in form: each company signs in at its own workspace
	// host. `/find-workspace` asks which one (#635 finding 4), and an apex
	// `/login` — a bookmark, a typed URL, a legal page's "Sign in" — goes
	// there instead of quietly showing the marketing page.
	const FIND_WORKSPACE = FIND_WORKSPACE_PATH;

	// Standalone pages that render in their own `AuthShell` whatever the host
	// and whoever is signed in: the signup flow, and "find your workspace".
	// Each brings its own `<main>`, so none may fall through to the app shell's
	// branch below — on a workspace host with a signed-in user /find-workspace
	// once did, and the page briefly carried two `<main>` landmarks. On a
	// workspace host /find-workspace now renders nothing while the effect
	// below sends it on.
	const PUBLIC_PATHS = ['/signup', '/verify', FIND_WORKSPACE];

	// The published legal documents (/legal, /legal/privacy, …). Public by
	// design and by necessity: a data subject exercising a GDPR right, a
	// procurement reviewer reading the DPA, and a supplier checking what we do
	// with their bank details all arrive without an account, and often on the
	// apex domain where there is no tenant at all. A prefix, not a
	// PUBLIC_PATHS entry, because that list is matched exactly and these are a
	// subtree.
	const LEGAL_PREFIX = '/legal';

	// The public website — the marketing home, pricing and the landing pages,
	// the `(site)` route group (docs/decisions.md §711). Matched by route, not
	// path: the apex's `/` renders the home route through `hooks.ts`'s
	// reroute, while a workspace host's `/` is the dashboard.
	const publicSitePage = $derived(page.route.id?.startsWith('/(site)/') ?? false);

	// The supplier portal runs on the tenant subdomain but uses a separate
	// auth surface (VendorUser, not User). Bypass the root-layout's
	// employee-auth logic for any /portal path — `/portal/+layout.svelte`
	// handles portal-specific routing.
	const PORTAL_PREFIX = '/portal';

	$effect(() => {
		if (browser) {
			hasTenant = hasTenantContext();
		}
	});

	// The apex's own navigations — a `/login`, and QuickBooks' Connect/Reconnect
	// URL — both go to /find-workspace (`apexRoute`, decisions §692).
	const apexAction = $derived(hasTenant === false ? apexRoute(page.url.pathname) : null);

	$effect(() => {
		if (apexAction?.kind === 'goto') {
			goto(apexAction.to, { replace: true });
		}
	});

	// The path the auth effect below last ran on. Not reactive: it is read
	// and written by that effect only.
	let lastPath: string | null = null;

	$effect(() => {
		if (!hasTenant) return;
		// A paused custom domain shows its own page: nowhere to send anyone.
		if (domainStatus?.paused) return;

		const path = page.url.pathname;
		// Where the last run of this effect was (`forgetsEndedSessionAt`).
		const previousPath = lastPath;
		lastPath = path;

		// Portal has its own auth tree — don't interleave the two.
		if (path.startsWith(PORTAL_PREFIX)) return;

		// Never bounce a legal page to /login. On a tenant subdomain hasTenant
		// is true, so without this an anonymous reader following a link to the
		// privacy policy would land on a sign-in form instead — which for a
		// data subject with no account is a dead end, not a detour.
		if (path.startsWith(LEGAL_PREFIX)) return;

		// Nor a public website page (pricing, a landing page): the same page on
		// every host, signed in or not.
		if (publicSitePage) return;

		// QuickBooks' Disconnect URL lands here signed out, on whichever host
		// (decisions §692): a static page, never a sign-in form.
		if (isPublicErpPage(path)) return;

		// The Android download page (decisions §707): the app's update prompt
		// opens it, and a workspace user may follow a link to it from any host.
		if (isDownloadPage(path)) return;

		// A session that ended on this page (a refused call's bounce, decisions
		// §783) is signed out of the app's state once the sign-in page shows —
		// the bounce is a client-side navigation, so no reload does it — or
		// once the reader leaves the page an unsaved-changes prompt held it on
		// (`forgetsEndedSessionAt`); the auth wall below then takes them to
		// sign-in.
		if (forgetsEndedSessionAt(path, previousPath, isSignInPath)) auth.forgetEndedSession();

		// Every other path's destination — the auth wall (the page asked for
		// rides through sign-in as `?next=`), the account load, the forced
		// password change, and `/find-workspace`, which on a workspace host
		// goes to `/login` or `/` — is decided in ONE place, so no page races
		// this effect with a navigation of its own (`tenantHostRoute`).
		const action = tenantHostRoute({
			path,
			search: page.url.search,
			loggedIn: auth.loggedIn,
			userLoaded: !!auth.user,
			mustChangePassword: !!auth.user?.must_change_password
		});
		if (action.kind === 'goto') {
			goto(action.to, { replace: true });
		} else if (action.kind === 'loadUser') {
			// Start loading the account once; the shell's AccountLoadState shows
			// the load in flight, and a failure waits for the user's Retry rather
			// than looping here.
			if (auth.userStatus === 'idle') auth.fetchUser();
		}
	});

	// WCAG 1.4.10 Reflow: at or below the shell's narrow breakpoint (the scale's
	// `lg`, 768px — `lib/breakpoints.ts`) the sidebar is its icon rail, so the
	// 220px panel never forces the page wider than the screen. Nav stays
	// reachable (icon rail, every item named), and expanding it there opens the
	// panel as an OVERLAY over the page (`sidebar.overlay`) rather than pushing
	// the content into the ~100px a 320px screen has left beside it (#635
	// finding 39). The store keeps the reader's wide-viewport choice apart, so
	// widening the window again restores it (decisions §590).
	$effect(() => {
		if (!browser) return;
		const mq = window.matchMedia(SHELL_NARROW_QUERY);
		const apply = () => sidebar.setNarrow(mq.matches);
		apply();
		mq.addEventListener('change', apply);
		return () => mq.removeEventListener('change', apply);
	});

	// While the overlay is open the page behind it is inert (below) and must not
	// scroll under the backdrop either — the same lock `ui/Modal` takes.
	$effect(() => {
		if (!sidebar.overlay) return;
		const prev = document.body.style.overflow;
		document.body.style.overflow = 'hidden';
		return () => {
			document.body.style.overflow = prev;
		};
	});

	// White-label theming: once the user is fully signed into a tenant, load the
	// org's brand config and apply its accent colors as CSS custom properties on
	// <html>. Only the org-configured tokens are written — an unset accent leaves
	// the AA-passing app.css default in place (see brand.svelte.ts). The branding
	// read needs auth, so it's gated on the same signed-in condition as the bell.
	$effect(() => {
		const active =
			hasTenant === true &&
			auth.loggedIn &&
			!!auth.user &&
			!auth.user.must_change_password &&
			!auth.user.legal_acceptance_required &&
			!page.url.pathname.startsWith(PORTAL_PREFIX);
		if (active) {
			brand.ensureLoadedAndApply();
		}
	});

	// Keep the employee session alive while its user works, warn before it
	// ends, and end it on this page when it has (decisions §681). Runs for any
	// signed-in employee page — the shell, the forced password change, the
	// Terms step — and never on the supplier portal, which has its own tokens.
	$effect(() => {
		const active =
			hasTenant === true && auth.loggedIn && !page.url.pathname.startsWith(PORTAL_PREFIX);
		if (active) {
			sessionKeeper.start();
		} else {
			sessionKeeper.stop();
		}
	});

	// Drive the sidebar's unread-notification badge. Start the 60s poll once the
	// user is fully signed in (and past the change-password gate); stop it on
	// logout so a stale timer doesn't fire 401s after the token is cleared.
	$effect(() => {
		const active =
			hasTenant === true &&
			auth.loggedIn &&
			!!auth.user &&
			!auth.user.must_change_password &&
			!auth.user.legal_acceptance_required &&
			!page.url.pathname.startsWith(PORTAL_PREFIX);
		if (active) {
			notificationStore.startPolling();
		} else {
			notificationStore.stopPolling();
		}
	});
</script>

<!-- A public page sets its own title and description (`SeoHead`). -->
<svelte:head>
	{#if !publicSitePage && !page.url.pathname.startsWith(LEGAL_PREFIX)}
		<title>{brand.productName}</title>
	{/if}
</svelte:head>

{#if publicSitePage || page.url.pathname.startsWith(LEGAL_PREFIX) || isPublicErpPage(page.url.pathname) || isDownloadPage(page.url.pathname)}
	<!--
		Legal documents render standalone and first — ahead of the tenant probe,
		because they are identical on the apex and on every tenant subdomain and
		need no tenant to be resolved. Gating them on `hasTenant` would blank
		them for a beat on load, and on the apex would hand the reader the
		marketing Landing page instead of the document they asked for. The
		QuickBooks disconnect page and the Android download page are the same:
		static, signed-out, any host. So is the public website, the `(site)`
		group — and it must be: those pages are prerendered (decisions §711),
		and a branch that waited on `hasTenant` would write an empty document.
	-->
	{@render children()}
{:else if hasTenant === undefined}
	<!-- SSR / hydration: tenant not resolved yet, render nothing to avoid flash -->
{:else if domainStatus?.paused && DomainPausedPage}
	<DomainPausedPage platformUrl={domainStatus.platform_url} />
{:else if page.url.pathname.startsWith(PORTAL_PREFIX)}
	{@render children()}
{:else if hasTenant && page.url.pathname === FIND_WORKSPACE}
	<!-- A workspace host's /find-workspace: on its way to /login or / (the
	     effect above); the apex-only page never mounts here. -->
{:else if PUBLIC_PATHS.includes(page.url.pathname)}
	{@render children()}
{:else if apexAction?.kind === 'goto'}
	<!-- Apex /login or the QuickBooks connect entry: on its way to
	     /find-workspace (above); nothing to flash. -->
{:else if hasTenant === false}
	<!-- The apex landing page is a lazy chunk: every workspace page loads this
	     layout, and none of them renders it (web bundle budget, 2026-12-06).
	     The page draws nothing until its marketing slice lands anyway. -->
	{#await import('#lib/components/marketing/Landing.svelte') then { default: Landing }}
		<Landing />
	{/await}
{:else if page.url.pathname.startsWith('/login') || page.url.pathname === '/change-password'}
	{@render children()}
{:else if auth.loggedIn && auth.user && !auth.user.must_change_password && auth.user.legal_acceptance_required}
	<!-- The Terms / Privacy re-prompt (decisions §497): in the shell's place,
	     so no page behind it mounts or fetches. The URL is untouched, so
	     accepting renders the page the user asked for. -->
	<!-- A lazy chunk: the step shows once per Terms / Privacy version, and
	     every other page load paid for it in the shell (web bundle budget,
	     2026-12-10). Nothing renders in its place while the chunk is in flight,
	     as nothing behind the step may. -->
	{#await import('#lib/components/layout/LegalAcceptStep.svelte') then { default: LegalAcceptStep }}
		<LegalAcceptStep onaccept={() => auth.acceptLegal()} onlogout={() => auth.logout()} />
	{:catch}
		<!-- The chunk did not arrive (offline, or a deploy since this tab
		     loaded): never a blank page with no way out. Retry reloads, which
		     also picks up the new build. -->
		<AccountLoadState
			status="error"
			onretry={() => window.location.reload()}
			onlogout={() => auth.logout()}
		/>
	{/await}
{:else if auth.loggedIn && auth.user && !auth.user.must_change_password}
	<div class="app-shell">
		<!-- WCAG 2.4.1 Bypass Blocks: first focusable element jumps past the
		     sidebar nav straight to the page content. -->
		<a href="#main-content" class="skip-link" inert={sidebar.overlay}>{m('shell.skipToMain')}</a>
		<Sidebar />
		<!-- On a narrow viewport the expanded sidebar floats OVER the page, so
		     the page keeps the rail's 60px offset and is inert behind the
		     overlay: no focus, no clicks, hidden from assistive tech until the
		     panel closes (`sidebar.overlay`). -->
		<main
			id="main-content"
			tabindex="-1"
			class="main-content"
			inert={sidebar.overlay}
			style="margin-left: {sidebar.collapsed || sidebar.narrow ? 60 : 220}px"
		>
			<SectionTabs />
			{#if WorkspaceNotices}<WorkspaceNotices />{/if}
			{@render children()}
		</main>
	</div>
{:else if auth.loggedIn && !auth.user}
	<!-- Signed in, account not loaded yet (or it failed): never a blank page. -->
	<AccountLoadState
		status={auth.userStatus}
		onretry={() => auth.fetchUser()}
		onlogout={() => auth.logout()}
	/>
{/if}

<Toast />

<!-- The one unsaved-changes dialog; pages opt in with `guardUnsavedChanges`. -->
<UnsavedChangesDialog />

<!-- The warning before the session ends (`stores/sessionKeeper.svelte.ts`). -->
<SessionExpiryDialog />

<!-- The one second-factor prompt for sensitive admin actions (`withSensitiveStepUp`). -->
<SensitiveStepUpDialog />

<!--
	Consent banner is mounted here, outside the routed `{@render children()}`, so it renders
	on every surface — the app shell, the no-tenant marketing landing, the
	signup/verify flow, and the supplier portal (whose `/portal/+layout.svelte`
	only owns the routed content; this root layout still wraps it). It governs
	non-essential/analytics storage only — essential JWT auth is exempt.
-->
<ConsentBanner />

<style>
	.app-shell {
		display: flex;
		min-height: 100vh;
		isolation: isolate;
	}
	/* The shell's ambient light: a faint wash of the tenant's accent from the
	   top of the page and a ruled grid that fades out below the header — the
	   same ledger ground the public pages stand on, held still. Fixed, and on a
	   pseudo-element, so it is composited once and never repaints on scroll;
	   `z-index: -1` inside the isolated shell keeps it under every page without
	   a page having to know it exists. No continuous motion, so the app shell
	   owes no WCAG 2.2.2 control. */
	.app-shell::before {
		content: '';
		position: fixed;
		inset: 0;
		z-index: -1;
		pointer-events: none;
		background:
			radial-gradient(1100px 480px at 72% -14%, var(--accent-wash), transparent 70%),
			linear-gradient(to right, color-mix(in srgb, var(--text) 2%, transparent) 1px, transparent 1px) 0 0 / 64px 64px,
			linear-gradient(to bottom, color-mix(in srgb, var(--text) 2%, transparent) 1px, transparent 1px) 0 0 / 64px 64px;
		mask-image: linear-gradient(to bottom, #000 0, #000 360px, transparent 720px);
	}

	.main-content {
		flex: 1;
		/* Without min-width: 0, a flex item's intrinsic minimum is its content
		   width — wide tables/grids would push the page wider than the
		   viewport, breaking the sidebar and clipping headers/buttons. */
		min-width: 0;
		transition: margin-left 0.2s ease;
	}
</style>
