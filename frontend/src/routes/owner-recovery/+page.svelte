<script lang="ts">
	// Redeeming an admin-recovery link (decisions §703). The owner of a
	// workspace with no active admin asked for it from the no-admin notice
	// (`layout/NoAdminNotice`); the emailed link opens HERE, on that workspace,
	// and the root layout's auth wall carries `?token=` through sign-in as
	// `?next=`, so the owner is signed in by the time this runs. The page posts
	// the token once and says what happened: the admin role is back (then `/me`
	// is reread so the notice goes), the link is unusable (`410
	// owner_recovery_invalid`), or an admin exists already (`409
	// workspace_has_admin`). The token leaves the address bar as soon as it is
	// read and is not kept: the link is single-use, so a reload has nothing to
	// redeem.
	import PageHeader from '#lib/components/ui/PageHeader.svelte';
	import LoadingState from '#lib/components/ui/LoadingState.svelte';
	import { ApiError } from '#lib/api.ts';
	import { confirmAdminRecovery } from '#lib/api/workspaceOwner.ts';
	import { auth } from '#lib/stores/auth.svelte.ts';
	import { page } from '$app/state';
	import { goto } from '$app/navigation';
	import { onMount, untrack } from 'svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { apiErrorMessage } from '#lib/utils/apiError.ts';

	let phase = $state<'checking' | 'done' | 'invalid' | 'has_admin' | 'no_token' | 'error'>(
		'checking'
	);
	let errorMessage = $state('');

	/** Drop `?token=` from the address bar (history, copies, screenshots). */
	function stripToken() {
		const url = new URL(untrack(() => page.url.href));
		if (!url.searchParams.has('token')) return;
		url.searchParams.delete('token');
		goto(`${url.pathname}${url.search}${url.hash}`, { shallow: true, replace: true }).catch(
			() => {}
		);
	}

	onMount(async () => {
		const token = page.url.searchParams.get('token');
		stripToken();
		if (!token) {
			phase = 'no_token';
			return;
		}
		try {
			await confirmAdminRecovery(token);
			phase = 'done';
			await auth.fetchUser();
		} catch (err) {
			const code = err instanceof ApiError ? err.code : null;
			if (code === 'owner_recovery_invalid') phase = 'invalid';
			else if (code === 'workspace_has_admin') phase = 'has_admin';
			else {
				phase = 'error';
				errorMessage = apiErrorMessage(err, m('org.ownerRecovery.failed'));
			}
		}
	});
</script>

<svelte:head>
	<title>{m('org.ownerRecovery.pageTitle')}</title>
</svelte:head>

<PageHeader title={m('org.ownerRecovery.heading')}>
	<section class="owner-recovery" aria-live="polite" data-testid="owner-recovery" data-phase={phase}>
		{#if phase === 'checking'}
			<LoadingState label={m('org.ownerRecovery.checking')} />
		{:else if phase === 'done'}
			<h2>{m('org.ownerRecovery.doneHeading')}</h2>
			<p>{m('org.ownerRecovery.doneBody')}</p>
			<div class="actions">
				<a class="btn-primary" href="/admin" data-testid="owner-recovery-users">
					{m('org.ownerRecovery.goToUsers')}
				</a>
			</div>
		{:else if phase === 'invalid'}
			<h2>{m('org.ownerRecovery.invalidHeading')}</h2>
			<p>{m('org.ownerRecovery.invalidBody')}</p>
		{:else if phase === 'has_admin'}
			<h2>{m('org.ownerRecovery.hasAdminHeading')}</h2>
			<p>{m('org.ownerRecovery.hasAdminBody')}</p>
		{:else if phase === 'no_token'}
			<p>{m('org.ownerRecovery.noToken')}</p>
		{:else}
			<p class="error" role="alert">{errorMessage}</p>
		{/if}
	</section>
</PageHeader>

<style>
	.owner-recovery {
		max-width: 40rem;
		display: flex;
		flex-direction: column;
		gap: 12px;
	}
	.owner-recovery h2 {
		margin: 0;
		font-size: 1.1rem;
	}
	.owner-recovery p {
		margin: 0;
		line-height: 1.55;
	}
	.error {
		color: var(--danger-strong);
	}
	.actions {
		display: flex;
		gap: 8px;
	}
</style>
