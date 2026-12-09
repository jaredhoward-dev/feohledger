<script lang="ts">
	// Accepting an invitation to another workspace (#614 Phase 3, decisions
	// §703). The emailed link opens HERE, on a workspace the invited account
	// already belongs to, so the person is signed in (the root layout's auth
	// wall carries `?token=` through sign-in as `?next=`). Nothing changes until
	// they press Accept; then they sign in on the new workspace's own page,
	// which this page links to. This session stays where it is.
	import PageHeader from '#lib/components/ui/PageHeader.svelte';
	import HelpTip from '#lib/components/help/HelpTip.svelte';
	import LoadingState from '#lib/components/ui/LoadingState.svelte';
	import { api } from '#lib/api.ts';
	import { auth } from '#lib/stores/auth.svelte.ts';
	import { page } from '$app/state';
	import { goto } from '$app/navigation';
	import { onMount, untrack } from 'svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { apiErrorMessage } from '#lib/utils/apiError.ts';
	import { ownWorkspaceSignInUrl } from '#lib/api/sessionRejection.ts';
	import { roleLabelKey } from '#lib/types/admin.ts';
	import { formatList } from '#lib/utils/list.ts';

	interface CheckResponse {
		workspace_name: string;
		role_names: string[];
		invited_by: string | null;
	}
	interface AcceptResponse {
		workspace_name: string;
		sign_in_url: string | null;
	}

	let phase = $state<
		'checking' | 'ready' | 'accepting' | 'declining' | 'accepted' | 'declined' | 'error'
	>('checking');
	let roleNames = $state<string[]>([]);
	let invitedBy = $state<string | null>(null);
	let workspace = $state('');
	let signInUrl = $state<string | null>(null);
	let errorMessage = $state('');
	let token: string | null = null;

	function readToken(): string | null {
		const fromUrl = page.url.searchParams.get('token');
		if (fromUrl) return fromUrl;
		const kept = page.state.invitationToken;
		return typeof kept === 'string' && kept ? kept : null;
	}

	/** Drop `?token=` from the address bar (history, copies, screenshots), keeping
	 *  it in this tab's history entry so a reload still works — the `/verify`
	 *  page's arrangement. */
	function stripToken(value: string) {
		const url = new URL(untrack(() => page.url.href));
		if (!url.searchParams.has('token')) return;
		url.searchParams.delete('token');
		goto(`${url.pathname}${url.search}${url.hash}`, {
			state: { ...untrack(() => page.state), invitationToken: value },
			shallow: true,
			replace: true,
			persistState: true
		}).catch(() => {});
	}

	onMount(async () => {
		token = readToken();
		if (!token) {
			phase = 'error';
			errorMessage = m('org.invitation.noToken');
			return;
		}
		try {
			const res = await api.post<CheckResponse>('/api/auth/invitations/check', { token });
			workspace = res.workspace_name;
			roleNames = res.role_names;
			invitedBy = res.invited_by;
			phase = 'ready';
		} catch (err) {
			phase = 'error';
			errorMessage = apiErrorMessage(err, m('org.invitation.failed'));
		} finally {
			stripToken(token);
		}
	});

	async function decline() {
		if (!token || phase !== 'ready') return;
		phase = 'declining';
		try {
			await api.post('/api/auth/invitations/decline', { token });
			phase = 'declined';
		} catch (err) {
			phase = 'error';
			errorMessage = apiErrorMessage(err, m('org.invitation.failed'));
		}
	}

	async function accept() {
		if (!token || phase !== 'ready') return;
		phase = 'accepting';
		try {
			const res = await api.post<AcceptResponse>('/api/auth/invitations/accept', { token });
			workspace = res.workspace_name;
			signInUrl = ownWorkspaceSignInUrl({ sign_in_url: res.sign_in_url });
			phase = 'accepted';
		} catch (err) {
			phase = 'error';
			errorMessage = apiErrorMessage(err, m('org.invitation.failed'));
		}
	}
</script>

<svelte:head>
	<title>{m('org.invitation.pageTitle')}</title>
</svelte:head>

<PageHeader title={m('org.invitation.heading')}>
	<section class="invitation" aria-live="polite" data-testid="invitation-accept">
		{#if phase === 'checking'}
			<LoadingState label={m('org.invitation.checking')} />
		{:else if phase === 'ready' || phase === 'accepting' || phase === 'declining'}
			<p>{m('org.invitation.intro', { workspace, email: auth.user?.email ?? '' })}</p>
			{#if invitedBy}<p class="note" data-testid="invitation-invited-by">{m('org.invitation.invitedBy', { name: invitedBy })}</p>{/if}
			<p class="note" data-testid="invitation-roles">
				{m('org.invitation.roles', {
					roles: formatList(
						roleNames.map((r) => {
							const key = roleLabelKey(r);
							return key ? m(key) : r;
						})
					)
				})}
			</p>
			<p class="note">{m('org.invitation.explain')} <HelpTip term="membership" /></p>
			<div class="actions">
				<button
					type="button"
					class="btn-primary"
					onclick={accept}
					disabled={phase !== 'ready'}
					data-testid="invitation-accept-btn"
				>
					{phase === 'accepting' ? m('org.invitation.accepting') : m('org.invitation.accept')}
				</button>
				<button
					type="button"
					class="btn-cancel"
					onclick={decline}
					disabled={phase !== 'ready'}
					data-testid="invitation-decline-btn"
				>
					{m('org.invitation.decline')}
				</button>
			</div>
		{:else if phase === 'declined'}
			<h2>{m('org.invitation.declinedHeading')}</h2>
			<p>{m('org.invitation.declinedBody')}</p>
		{:else if phase === 'accepted'}
			<h2>{m('org.invitation.acceptedHeading', { workspace })}</h2>
			<p>{m('org.invitation.acceptedBody')}</p>
			{#if signInUrl}
				<div class="actions">
					<a class="btn-primary" href={signInUrl} data-testid="invitation-sign-in">
						{m('org.invitation.goToWorkspace', { workspace })}
					</a>
				</div>
			{/if}
		{:else}
			<h2>{m('org.invitation.invalidHeading')}</h2>
			<p class="error" role="alert">{errorMessage}</p>
			<p class="note">{m('org.invitation.nextStep')}</p>
		{/if}
	</section>
</PageHeader>

<style>
	.invitation {
		max-width: 40rem;
		display: flex;
		flex-direction: column;
		gap: 12px;
	}
	.invitation h2 {
		margin: 0;
		font-size: 1.1rem;
	}
	.invitation p {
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
