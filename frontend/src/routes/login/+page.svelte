<script lang="ts">
	import { apiErrorMessage } from '#lib/utils/apiError.ts';
	import AuthShell from '#lib/components/auth/AuthShell.svelte';
	import PasswordInput from '#lib/components/auth/PasswordInput.svelte';
	import WorkspacePicker from '#lib/components/auth/WorkspacePicker.svelte';
	import AuthBrandMark from '#lib/components/auth/AuthBrandMark.svelte';
	import Spinner from '#lib/components/ui/Spinner.svelte';
	import { auth } from '#lib/stores/auth.svelte.ts';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { onMount } from 'svelte';
	import { emailFromQuery } from '#lib/utils/prefillEmail.ts';
	import { api, ApiError } from '#lib/api.ts';
	import { loginNoticeKey, ownWorkspaceSignInUrl } from '#lib/api/sessionRejection.ts';
	import { pickerWorkspaces, type PickerWorkspace } from '#lib/utils/workspaces.ts';
	import {
		apexPage,
		getApiBase,
		getTenantSlug,
		hasTenantContext,
		isPlatformWorkspaceHost
	} from '#lib/tenant.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { storageAvailable, storageSet } from '#lib/utils/safeStorage.ts';
	import type { MessageKey } from '#lib/i18n/messages.ts';
	import { SSO_PROVIDER_LABELS } from '#lib/types/ssoSettings.ts';
	import {
		nextFromParams,
		postLoginTarget,
		rememberNextForSso,
		wantsResume,
		withNext
	} from '#lib/utils/postLoginRedirect.ts';

	interface SSOConfigPublic {
		enabled: boolean;
		provider: string | null;
		sso_only?: boolean;
	}

	let email = $state('');
	let password = $state('');
	let error = $state('');
	// Why the user is on this page, when `api.ts` sent them here (a session for
	// another workspace). Information, not a failure: it renders as a neutral
	// notice in a polite live region, and a submit clears it.
	let notice = $state('');
	let noticeOffersLookup = $state(false);
	// The session token lives in localStorage; where the browser blocks it a
	// sign-in cannot last, so say so rather than fail silently (decisions §514).
	// Read on mount: there is no storage to ask while the page is built.
	let storageBlocked = $state(false);
	// The account's own sign-in page, when the server refused a sign-in made
	// on another workspace's page (`wrong_workspace`, decisions §288).
	let ownWorkspaceUrl = $state<string | null>(null);
	// The workspaces that refusal names instead, when this password opens
	// several: the picker (#614 Phase 4, decisions §718). Only ever set by
	// a refusal that followed a correct password — nothing on this page lists
	// a workspace before that, whatever brought the visitor here.
	let pickerList = $state<PickerWorkspace[]>([]);
	let loading = $state(false);
	let ssoEnabled = $state(false);
	let ssoProviderLabel = $state<string>('');
	let samlEnabled = $state(false);
	let samlProviderLabel = $state<string>('');
	// When the tenant requires SSO, hide the password form entirely. Only ever
	// true alongside an enabled config, so a broken IdP can't lock everyone out.
	let ssoOnly = $state(false);
	// Both SSO config answers are in (either way). Until then the page shows a
	// short loading state instead of the password form: an SSO-only workspace
	// used to draw the form and then pull it away (issue #635 finding 33).
	let configLoaded = $state(false);
	// The workspace this page signs in to, by its address — the host the
	// visitor is on, so it says nothing a public endpoint would have to.
	// `null` on the platform apex, which has no workspace. Read at init (the
	// app is static, there is no server render), so it is there on first paint.
	const workspaceHost = hasTenantContext() ? window.location.host : null;

	// A failed sign-in may be the wrong workspace altogether: the apex's
	// "email me my workspace address" form (decisions §518). `null` when the
	// build declares no apex.
	const lookupUrl = apexPage('/find-workspace#email');

	// The page the user was sent here from (the auth wall, an ended session),
	// already validated as a same-origin path; `null` means the dashboard.
	const next = $derived(nextFromParams(page.url.searchParams));

	// Arrived from another workspace's switcher (`?resume=1`) with a session
	// already stored for THIS origin: the root layout loads the account and
	// carries the visitor in (`utils/tenantHostRoute.ts`, decisions §741),
	// so the form is held back rather than flashed. If the account cannot be
	// loaded the form comes back; a session the server refuses is cleared by
	// `api.ts`, which also brings it back.
	// The same test the layout forwards on (exactly `/login`, the marker, a
	// session): whenever this holds the form back, a navigation is on its way.
	const resuming = $derived(
		page.url.pathname === '/login' &&
			wantsResume(page.url.searchParams) &&
			auth.loggedIn &&
			auth.userStatus !== 'error'
	);

	// Typed as `MessageKey` pairs rather than built from a template literal:
	// the catalogue's types are what turn a renamed or missing key into a
	// compile error, and `as never` would have thrown that away to save a line.
	const PROOFS: ReadonlyArray<{ title: MessageKey; body: MessageKey }> = [
		{ title: 'auth.login.proof1Title', body: 'auth.login.proof1Body' },
		{ title: 'auth.login.proof2Title', body: 'auth.login.proof2Body' },
		{ title: 'auth.login.proof3Title', body: 'auth.login.proof3Body' }
	];

	// Shared with the `/organization` SSO panel's picker, so an admin can only
	// pick a provider this page knows how to label.
	const PROVIDER_LABELS = SSO_PROVIDER_LABELS;

	// `?slug=` is now OPTIONAL on every SSO/SAML entry point: on a customer's
	// vanity host there is no slug in the hostname (`#lib/hostRouting.ts`
	// classifies it and `getTenantSlug()` returns null so no `X-Tenant-Slug`
	// header suppresses the backend's lookup), and the backend resolves the
	// tenant from the request `Host` against its registered custom domains
	// instead. Omitting the param is therefore the correct call there — a
	// guessed slug would be wrong, and returning early hid the buttons entirely.
	function ssoQuery(): string {
		const slug = getTenantSlug();
		return slug ? `?slug=${encodeURIComponent(slug)}` : '';
	}

	onMount(async () => {
		// A sign-in link we built (the signup welcome email, the reset page's
		// "go to sign in") names the account; the field is still editable.
		email = emailFromQuery(page.url.searchParams);
		storageBlocked = !storageAvailable();
		// A session ended elsewhere arrives with the reason in the URL — a
		// token for another workspace than this page's (`api.ts`), or one
		// that ran out while nobody was at the keyboard (the session keeper).
		const noticeKey = loginNoticeKey(page.url.searchParams);
		if (noticeKey) notice = m(noticeKey);
		// Someone who just left this workspace needs another one's address; so
		// may someone whose session belonged to a different workspace. That
		// notice names no workspace and lists none: there is no session and no
		// password yet, so the mailbox is the only channel (#614 Security 4).
		noticeOffersLookup =
			noticeKey === 'auth.login.leftWorkspace' ||
			noticeKey === 'auth.login.signedOutOtherWorkspace';
		// A tenant is configured for at most one protocol; query both — at once,
		// not one after the other — and render whichever is enabled. Both are
		// non-fatal: a failed call leaves password sign-in, as before. On the
		// platform apex (marketing / signup host) there is neither a slug nor a
		// matching custom domain, so both calls 404 and are ignored. Each is
		// bounded, so a config endpoint that hangs (a stalled proxy) falls back
		// to the password form rather than holding the page on the spinner.
		try {
			const [oidc, saml] = await Promise.allSettled([
				withinConfigWait(api.get<SSOConfigPublic>(`/api/auth/sso/config${ssoQuery()}`)),
				withinConfigWait(api.get<SSOConfigPublic>(`/api/auth/saml/config${ssoQuery()}`))
			]);
			if (oidc.status === 'fulfilled') {
				ssoEnabled = oidc.value.enabled;
				ssoProviderLabel = PROVIDER_LABELS[oidc.value.provider ?? 'oidc'] ?? 'SSO';
				if (oidc.value.enabled && oidc.value.sso_only) ssoOnly = true;
			}
			if (saml.status === 'fulfilled') {
				samlEnabled = saml.value.enabled;
				samlProviderLabel = PROVIDER_LABELS[saml.value.provider ?? 'saml'] ?? 'SSO';
				if (saml.value.enabled && saml.value.sso_only) ssoOnly = true;
			}
		} finally {
			configLoaded = true;
		}
	});

	/** How long the page waits for one SSO config answer before treating it
	 *  as unavailable — the same outcome as a failed call: password sign-in. */
	const CONFIG_WAIT_MS = 5000;

	function withinConfigWait<T>(call: Promise<T>): Promise<T> {
		return new Promise<T>((resolve, reject) => {
			const timer = setTimeout(() => reject(new Error('sso config timed out')), CONFIG_WAIT_MS);
			call.then(resolve, reject).finally(() => clearTimeout(timer));
		});
	}

	function signInWithSSO() {
		// 302 directly to the backend authorize endpoint — it builds the IdP
		// URL and redirects the browser onward. Full page nav, not fetch,
		// because we need the browser to follow the IdP's redirects.
		//
		// `getApiBase()`, not the build-time `PUBLIC_API_URL`: on a vanity host
		// it resolves to same-origin, which is the ONLY way the vanity hostname
		// reaches the backend in the `Host` header it resolves the tenant from.
		//
		// The IdP round trip cannot carry `next`, so it waits in sessionStorage
		// for the callback page (`#lib/utils/postLoginRedirect.ts`).
		rememberNextForSso(next);
		window.location.href = `${getApiBase()}/api/auth/sso/authorize${ssoQuery()}`;
	}

	function signInWithSAML() {
		// Full page nav to the backend SAML login endpoint — it builds the
		// AuthnRequest and 302s onward to the IdP (same reason as OIDC).
		rememberNextForSso(next);
		window.location.href = `${getApiBase()}/api/auth/saml/login${ssoQuery()}`;
	}

	async function handleSubmit(e: Event) {
		e.preventDefault();
		error = '';
		notice = '';
		ownWorkspaceUrl = null;
		pickerList = [];
		loading = true;
		try {
			const result = await auth.login(email, password);
			if (result.kind === 'mfa') {
				// Stash the challenge in sessionStorage so the verify page can
				// pick it up. sessionStorage clears on tab close — won't outlive
				// the login attempt.
				storageSet('mfa_challenge', JSON.stringify(result.challenge), 'session');
				goto(withNext('/login/mfa', next));
				return;
			}
			// A fresh document when a session ended here (`auth.openApp`, §783).
			auth.openApp(postLoginTarget(next));
		} catch (err) {
			error = apiErrorMessage(err, m('auth.login.failed'));
			const wrongWorkspace = err instanceof ApiError && err.code === 'wrong_workspace';
			// Several workspaces → the picker; one → its link (decisions §288);
			// none the server will name → the lookup mail, as for any failure.
			pickerList = wrongWorkspace ? pickerWorkspaces(err.params, isPlatformWorkspaceHost) : [];
			ownWorkspaceUrl =
				wrongWorkspace && pickerList.length === 0 ? ownWorkspaceSignInUrl(err.params) : null;
		} finally {
			loading = false;
		}
	}
</script>

<AuthShell>
	<form class="login-form" onsubmit={handleSubmit}>
		<div class="head">
			<AuthBrandMark />
			<h1>{m('auth.login.heading')}</h1>
			{#if workspaceHost}
				<p class="subtitle workspace-host">{m('auth.login.workspace', { workspace: workspaceHost })}</p>
			{:else}
				<p class="subtitle">{m('auth.login.subtitle')}</p>
			{/if}
		</div>

		<div role="status" aria-live="polite">
			{#if storageBlocked}
				<div class="info storage-blocked">{m('auth.login.storageBlocked')}</div>
			{/if}
			{#if notice}
				<div class="info">
					<span>{notice}</span>
					{#if noticeOffersLookup && lookupUrl}
						<a class="own-workspace-link" href={lookupUrl}>{m('auth.login.findWorkspace')}</a>
					{/if}
				</div>
			{/if}
		</div>

		<div role="alert" aria-live="assertive">
			{#if error}
				<!-- AuthShell stacks the banner: the sentence, then the link on its
				     own full-width line. The sentence names the workspace by host
				     only; the URL lives in the link (codedRefusals `wrong_workspace`). -->
				<div class="error">
					<span>{error}</span>
					{#if pickerList.length > 0}
						<!-- The picker: each a full navigation to that workspace's own
						     sign-in page, with the lookup mail offered under it. -->
						<WorkspacePicker workspaces={pickerList} {lookupUrl} />
					{:else if ownWorkspaceUrl}
						<a class="own-workspace-link" href={ownWorkspaceUrl}>
							{m('auth.login.goToOwnWorkspace')}
						</a>
					{:else if lookupUrl}
						<a class="own-workspace-link" href={lookupUrl}>{m('auth.login.findWorkspace')}</a>
					{/if}
				</div>
			{/if}
		</div>

		{#if !configLoaded || resuming}
			<!-- Held until both SSO config answers are in, so an SSO-only
			     workspace never shows the password form first. The text fades
			     in only if the wait is noticeable. -->
			<div class="config-loading">
				<Spinner size={22} label={m('auth.login.loadingOptions')} />
			</div>
		{:else if !ssoOnly}
			<label>
				<span>{m('auth.login.email')}</span>
				<input type="email" bind:value={email} required autocomplete="username" />
			</label>
			<PasswordInput
				id="login-password"
				label={m('auth.login.password')}
				bind:value={password}
				required
				autocomplete="current-password"
			/>

			<button type="submit" disabled={loading}>
				{loading ? m('auth.login.signingIn') : m('auth.login.signIn')}
			</button>
			<a class="forgot-link" href="/login/forgot-password">{m('auth.login.forgotPassword')}</a>
		{:else}
			<p class="sso-only-note">{m('auth.login.ssoOnly')}</p>
		{/if}

		{#if configLoaded && !resuming && !ssoOnly && (ssoEnabled || samlEnabled)}
			<div class="divider"><span>{m('auth.login.or')}</span></div>
		{/if}
		{#if ssoEnabled && !resuming}
			<button type="button" class="sso-btn" onclick={signInWithSSO}>
				{m('auth.login.signInWith', { provider: ssoProviderLabel })}
			</button>
		{/if}
		{#if samlEnabled && !resuming}
			<button type="button" class="sso-btn" onclick={signInWithSAML}>
				{m('auth.login.signInWith', { provider: samlProviderLabel })}
			</button>
		{/if}
	</form>

	<!-- Local development only: `import.meta.env.DEV` is a compile-time
	     constant, so `pnpm build` drops this branch AND the dynamic import with
	     it — no seeded address reaches the deployed bundle
	     (`scripts/check_dev_accounts_stripped.mjs` checks the build). -->
	{#if import.meta.env.DEV && configLoaded && !resuming && !ssoOnly}
		{#await import('#lib/dev/DevAccountsPanel.svelte') then { default: DevAccountsPanel }}
			<DevAccountsPanel
				slug={getTenantSlug()}
				onpick={(account) => {
					email = account.email;
					password = account.password;
				}}
			/>
		{/await}
	{/if}

	{#snippet panel()}
		<!-- Three proofs, not one line. The shell gives signup a three-step list,
		     so sign-in carrying a single sentence left a visibly emptier column
		     on the identical layout — the panel had a tagline, a stray line, then
		     a gap before the art. Three is the ceiling on purpose: this is a
		     returning user's daily screen, and a wall of claims on the way to a
		     password field is worse than the gap it fills. -->
		<p class="panel-line">{m('auth.login.panelBody')}</p>
		<ul class="proofs">
			{#each PROOFS as proof (proof.title)}
				<li>
					<span class="proof-rule" aria-hidden="true"></span>
					<span class="proof-text">
						<strong>{m(proof.title)}</strong>
						<span>{m(proof.body)}</span>
					</span>
				</li>
			{/each}
		</ul>
	{/snippet}
</AuthShell>

<style>
	/* Field chrome, the submit button, the error banner and the entrance come
	   from AuthShell; this is only what sign-in has that the others do not. */
	.login-form {
		display: flex;
		flex-direction: column;
		gap: 18px;
	}
	.head {
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		gap: 10px;
		margin-bottom: 6px;
	}
	.subtitle {
		margin: 0;
		font-size: 0.93rem;
		color: var(--text-muted);
	}
	/* A host can be long and has no spaces to break at. */
	.subtitle.workspace-host {
		overflow-wrap: anywhere;
	}

	/* Roughly the height of the password form it stands in for, so the page
	   does not collapse and regrow while the config loads. Scoped under the
	   form so its own delayed fade wins over AuthShell's field entrance. */
	.login-form .config-loading {
		display: flex;
		align-items: center;
		justify-content: center;
		gap: 10px;
		min-height: 200px;
		font-size: 0.88rem;
		color: var(--text-muted);
		animation: config-wait-in 0.2s ease 0.4s backwards;
	}
	@keyframes config-wait-in {
		from {
			opacity: 0;
		}
	}

	.sso-only-note {
		margin: 4px 0;
		font-size: 0.9rem;
		color: var(--text-muted);
		text-align: center;
	}

	.forgot-link {
		align-self: center;
		margin-top: -4px;
		font-size: 0.85rem;
		color: var(--accent-on-tint);
		text-decoration: underline;
		text-underline-offset: 2px;
	}
	.forgot-link:hover {
		color: var(--text);
	}

	.own-workspace-link {
		color: inherit;
		font-weight: 600;
		text-decoration: underline;
		text-underline-offset: 2px;
	}

	.divider {
		display: flex;
		align-items: center;
		gap: 12px;
		color: var(--text-muted);
		font-size: 0.72rem;
		text-transform: uppercase;
		letter-spacing: 0.1em;
		margin: 2px 0;
	}
	.divider::before,
	.divider::after {
		content: '';
		flex: 1;
		height: 1px;
		background: var(--border);
	}

	.sso-btn {
		min-height: 46px;
		padding: 11px 16px;
		border-radius: 10px;
		border: 1px solid var(--border);
		background: var(--surface);
		color: var(--text);
		font-family: inherit;
		font-size: 0.93rem;
		font-weight: 500;
		cursor: pointer;
		transition: border-color 0.15s, background 0.15s;
	}
	.sso-btn:hover {
		border-color: var(--accent);
	}

	.panel-line {
		margin: 0;
		max-width: 38ch;
		font-size: 1rem;
		line-height: 1.6;
		color: var(--text-muted);
	}

	.proofs {
		margin: 26px 0 0;
		padding: 0;
		list-style: none;
		display: flex;
		flex-direction: column;
		gap: 18px;
		max-width: 40ch;
	}

	.proofs li {
		display: flex;
		gap: 14px;
		align-items: flex-start;
	}

	/* A hairline rather than a dot, tick or icon. A tick would assert the
	   reader has done something; an icon would need three more assets and a
	   meaning each. The rule is a margin marker — it separates without
	   claiming, which is the whole brief for a panel beside a password field.
	   `--border` over an accent: this sits next to the one token a white-label
	   tenant may override, and a row of accent bars would fight the brand
	   rather than frame it. */
	.proof-rule {
		flex: none;
		width: 2px;
		align-self: stretch;
		border-radius: 1px;
		background: var(--border);
	}

	.proof-text {
		display: flex;
		flex-direction: column;
		gap: 3px;
		min-width: 0;
	}

	.proof-text strong {
		font-size: 0.92rem;
		font-weight: 600;
		color: var(--text);
	}

	/* `--text-muted` on the panel gradient, not an opacity fade: the token is
	   already contrast-calibrated, and dimming it further is exactly what
	   `a11y/tokenPairing.test.ts` measures and rejects. */
	.proof-text span {
		font-size: 0.88rem;
		line-height: 1.5;
		color: var(--text-muted);
	}

	@media not all and (min-width: 1024px) {
		/* The proofs are the first thing to go, before the tagline or the art,
		   because they are the part a returning user has already read. Today
		   AuthShell already hides sign-in's whole panel below its 1024px breakpoint
		   (sign-in does not pass `panelOnMobile`), so this only acts if that
		   ever changes: the panel would come back without the proofs. */
		.proofs {
			display: none;
		}
	}
</style>
