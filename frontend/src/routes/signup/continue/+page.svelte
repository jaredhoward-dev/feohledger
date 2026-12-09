<script lang="ts">
	// Self-service signup by someone who already has an account (#614 Phase 3,
	// decisions §703). `/verify` sends an address that already has an account
	// here, on a workspace that account belongs to: proving the mailbox is not
	// proving the account, so the new workspace is created only once the
	// person is signed in (the root layout's auth wall carries `?token=`
	// through sign-in as `?next=`). It becomes a membership of this account,
	// with them as its admin; no second account, no new password.
	import PageHeader from '#lib/components/ui/PageHeader.svelte';
	import { api } from '#lib/api.ts';
	import { auth } from '#lib/stores/auth.svelte.ts';
	import { page } from '$app/state';
	import { goto } from '$app/navigation';
	import { onMount, untrack } from 'svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { apiErrorMessage } from '#lib/utils/apiError.ts';
	import { ownWorkspaceSignInUrl } from '#lib/api/sessionRejection.ts';

	interface ContinueResponse {
		slug: string;
		tenant_url: string;
		sign_in_url: string | null;
	}

	let phase = $state<'ready' | 'creating' | 'created' | 'error'>('ready');
	let errorMessage = $state('');
	let signInUrl = $state<string | null>(null);
	let token = $state<string | null>(null);
	// What will be created, shown before the person confirms.
	let pendingName = $state('');
	let pendingSlug = $state('');

	function readToken(): string | null {
		const fromUrl = page.url.searchParams.get('token');
		if (fromUrl) return fromUrl;
		const kept = page.state.signupToken;
		return typeof kept === 'string' && kept ? kept : null;
	}

	/** Drop `?token=` from the address bar, keeping it in this tab's history
	 *  entry so a reload still works (the `/verify` page's arrangement). */
	function stripToken(value: string) {
		const url = new URL(untrack(() => page.url.href));
		if (!url.searchParams.has('token')) return;
		url.searchParams.delete('token');
		goto(`${url.pathname}${url.search}${url.hash}`, {
			state: { ...untrack(() => page.state), signupToken: value },
			shallow: true,
			replace: true,
			persistState: true
		}).catch(() => {});
	}

	onMount(async () => {
		token = readToken();
		if (!token) {
			phase = 'error';
			errorMessage = m('org.signupContinue.noToken');
			return;
		}
		stripToken(token);
		try {
			const res = await api.post<{ company_name: string; slug: string }>(
				'/api/signup/continue/check',
				{ token }
			);
			pendingName = res.company_name;
			pendingSlug = res.slug;
		} catch (err) {
			phase = 'error';
			errorMessage = apiErrorMessage(err, m('org.signupContinue.failed'));
		}
	});

	async function create() {
		if (!token || phase !== 'ready') return;
		phase = 'creating';
		try {
			const res = await api.post<ContinueResponse>('/api/signup/continue', { token });
			signInUrl = ownWorkspaceSignInUrl({ sign_in_url: res.sign_in_url });
			phase = 'created';
		} catch (err) {
			phase = 'error';
			errorMessage = apiErrorMessage(err, m('org.signupContinue.failed'));
		}
	}
</script>

<svelte:head>
	<title>{m('org.signupContinue.pageTitle')}</title>
</svelte:head>

<PageHeader title={m('org.signupContinue.heading')}>
	<section class="continue" aria-live="polite" data-testid="signup-continue">
		{#if phase === 'ready' || phase === 'creating'}
			<p>{m('org.signupContinue.intro', { email: auth.user?.email ?? '' })}</p>
			{#if pendingName}
				<p class="note" data-testid="signup-continue-what">{m('org.signupContinue.what', { name: pendingName, slug: pendingSlug })}</p>
			{/if}
			<div class="actions">
				<button
					type="button"
					class="btn-primary"
					onclick={create}
					disabled={phase === 'creating' || !pendingName}
					data-testid="signup-continue-btn"
				>
					{phase === 'creating' ? m('org.signupContinue.creating') : m('org.signupContinue.create')}
				</button>
			</div>
		{:else if phase === 'created'}
			<h2>{m('org.signupContinue.doneHeading')}</h2>
			<p>{m('org.signupContinue.doneBody')}</p>
			{#if signInUrl}
				<div class="actions">
					<a class="btn-primary" href={signInUrl} data-testid="signup-continue-sign-in">
						{m('org.signupContinue.goToWorkspace')}
					</a>
				</div>
			{/if}
		{:else}
			<p class="error" role="alert">{errorMessage}</p>
		{/if}
	</section>
</PageHeader>

<style>
	.continue {
		max-width: 40rem;
		display: flex;
		flex-direction: column;
		gap: 12px;
	}
	.continue h2 {
		margin: 0;
		font-size: 1.1rem;
	}
	.continue p {
		margin: 0;
		line-height: 1.55;
	}
	.note {
		color: var(--text-muted);
		font-size: 0.9rem;
	}
	.error {
		color: var(--danger-strong);
	}
	.actions {
		display: flex;
		gap: 8px;
	}
</style>
