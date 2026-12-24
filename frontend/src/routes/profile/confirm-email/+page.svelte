<script lang="ts">
	// Confirming a change of the account's address (decisions §952). The link
	// mailed to the NEW address opens here; the root layout's auth wall carries
	// `?token=` through sign-in, because the token alone changes nothing. Nor
	// does opening the page: mail scanners do that. The person presses Confirm.
	import { onMount, tick, untrack } from 'svelte';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { api } from '#lib/api.ts';
	import LoadError from '#lib/components/ui/LoadError.svelte';
	import LoadingState from '#lib/components/ui/LoadingState.svelte';
	import PageHeader from '#lib/components/ui/PageHeader.svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { auth } from '#lib/stores/auth.svelte.ts';
	import { apiErrorMessage } from '#lib/utils/apiError.ts';
	import {
		confirmFailure,
		lockedAddressKey,
		type EmailChangeStatus
	} from '#lib/utils/emailChange.ts';

	let phase = $state<
		'loading' | 'unread' | 'ready' | 'busy' | 'done' | 'error'
	>('loading');
	let newEmail = $state('');
	let errorMessage = $state('');
	/** Said beside a finished change: the other sessions may not have ended. */
	let warning = $state('');
	let doneEl = $state<HTMLElement | null>(null);
	let token: string | null = null;

	/** Off the address bar and into this tab's history entry, as
	 *  `/invitations/accept` does, so a reload still has it. */
	function takeToken(): string | null {
		const url = new URL(untrack(() => page.url.href));
		const fromUrl = url.searchParams.get('token');
		if (!fromUrl) return untrack(() => page.state.emailChangeToken) || null;
		url.searchParams.delete('token');
		goto(`${url.pathname}${url.search}${url.hash}`, {
			state: { ...untrack(() => page.state), emailChangeToken: fromUrl },
			shallow: true,
			replace: true,
			persistState: true
		}).catch(() => {});
		return fromUrl;
	}

	function fail(message: string) {
		phase = 'error';
		errorMessage = message;
	}

	async function finish(email: string, note = '') {
		newEmail = email;
		warning = note;
		phase = 'done';
		// The address shown across the app is read from the account.
		void auth.fetchUser();
		// The button that had focus is gone.
		await tick();
		doneEl?.focus();
	}

	async function load() {
		phase = 'loading';
		errorMessage = '';
		try {
			const status = await api.get<EmailChangeStatus>('/api/auth/account/email');
			if (!status.can_change) return fail(m(lockedAddressKey(status.reason)));
			// Nothing waits on the account signed in here: another account's
			// link, or one that has expired. The same words as the refusal.
			if (!status.pending) return fail(m('workspaces.address.confirm.invalid'));
			newEmail = status.pending.new_email;
			phase = 'ready';
		} catch (err) {
			errorMessage = apiErrorMessage(err, m('workspaces.address.loadFailed'));
			phase = 'unread';
		}
	}

	onMount(() => {
		token = takeToken();
		if (!token) return fail(m('workspaces.address.confirm.noToken'));
		void load();
	});

	async function confirm() {
		if (!token || phase !== 'ready') return;
		phase = 'busy';
		errorMessage = '';
		try {
			const res = await api.post<{ email: string }>('/api/auth/account/email/confirm', { token });
			await finish(res.email);
		} catch (err) {
			const message = apiErrorMessage(err, m('workspaces.address.confirm.failed'));
			const failure = confirmFailure(err);
			if (failure === 'changed') return finish(newEmail, message);
			if (failure === 'spent') {
				// Perhaps by the press before, whose answer was lost.
				await auth.fetchUser();
				if (auth.user?.email?.toLowerCase() === newEmail.toLowerCase()) return finish(newEmail);
			}
			if (failure !== 'retry') return fail(message);
			// The link still stands: say so beside the button, which stays.
			errorMessage = message;
			phase = 'ready';
		}
	}
</script>

<svelte:head>
	<title>{m('workspaces.address.confirm.pageTitle')}</title>
</svelte:head>

<PageHeader title={m('workspaces.address.confirm.heading')}>
	<section class="confirm" aria-live={phase === 'done' ? 'off' : 'polite'} data-testid="confirm-email">
		{#if phase === 'loading'}
			<LoadingState />
		{:else if phase === 'unread'}
			<LoadError message={errorMessage} onretry={load} testId="confirm-email-load-failed" />
		{:else if phase === 'ready' || phase === 'busy'}
			<p>
				{m('workspaces.address.confirm.body', { email: newEmail, current: auth.user?.email ?? '' })}
			</p>
			<p class="note">{m('workspaces.address.confirm.effect')}</p>
			{#if errorMessage}
				<p class="error" role="alert" data-testid="confirm-email-retry">{errorMessage}</p>
			{/if}
			<div class="actions">
				<button
					type="button"
					class="btn-primary"
					onclick={confirm}
					disabled={phase === 'busy'}
					data-testid="confirm-email-btn"
				>
					{phase === 'busy'
						? m('workspaces.address.confirm.busy')
						: m('workspaces.address.confirm.button')}
				</button>
			</div>
		{:else if phase === 'done'}
			<h2 tabindex="-1" bind:this={doneEl}>{m('workspaces.address.confirm.doneHeading')}</h2>
			<p>{m('workspaces.address.confirm.doneBody', { email: newEmail })}</p>
			{#if warning}
				<p class="error" role="alert" data-testid="confirm-email-warning">{warning}</p>
			{/if}
		{:else}
			<p class="error" role="alert">{errorMessage}</p>
		{/if}
		{#if phase === 'done' || phase === 'error'}
			<div class="actions">
				<a class="btn-secondary" href="/profile">{m('workspaces.address.confirm.back')}</a>
			</div>
		{/if}
	</section>
</PageHeader>

<style>
	.confirm {
		max-width: 40rem;
		display: flex;
		flex-direction: column;
		gap: 12px;
	}
	.confirm h2 {
		margin: 0;
		font-size: 1.1rem;
	}
	.confirm p {
		margin: 0;
		line-height: 1.55;
		overflow-wrap: anywhere;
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
