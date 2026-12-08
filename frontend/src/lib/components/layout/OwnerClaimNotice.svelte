<script lang="ts">
	/**
	 * The owner is told an admin has claimed ownership of the workspace (#614
	 * Phase 3, decisions §703, Ownership claim), on every page, with a
	 * one-click Cancel. `/api/auth/me` carries the claim for the owner only
	 * (`owner_claim_by`, `owner_claim_completes_at`); unless cancelled,
	 * ownership moves to the claimant when it completes. The owner is also
	 * emailed at once and every day while it is open.
	 */
	import { auth } from '#lib/stores/auth.svelte.ts';
	import { ensureSlices, m } from '#lib/i18n/store.svelte.ts';
	import { cancelOwnerClaim } from '#lib/api/workspaceOwner.ts';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { apiErrorMessage } from '#lib/utils/apiError.ts';
	import { formatDate } from '#lib/utils/time.ts';

	let ready = $state(false);
	let busy = $state(false);
	const claimant = $derived(auth.user?.owner_claim_by ?? null);
	const completesAt = $derived(auth.user?.owner_claim_completes_at ?? null);
	const show = $derived(!!claimant && !!completesAt);

	const WHEN_OPTS: Intl.DateTimeFormatOptions = {
		month: 'short',
		day: 'numeric',
		hour: 'numeric',
		minute: '2-digit'
	};

	$effect(() => {
		if (show && !ready) void ensureSlices('settings').then(() => (ready = true));
	});

	async function cancel() {
		if (busy) return;
		busy = true;
		try {
			await cancelOwnerClaim();
			toast(m('org.ownerClaim.cancelled'), 'success');
			await auth.fetchUser();
		} catch (err) {
			toast(apiErrorMessage(err, m('admin.users.toast.claimCancelFailed')), 'error');
		} finally {
			busy = false;
		}
	}
</script>

{#if show && ready}
	<div class="owner-claim-notice" role="status" data-testid="owner-claim-notice">
		<p>
			{m('org.ownerClaim.notice', {
				claimant: claimant ?? '',
				date: formatDate(completesAt, '—', WHEN_OPTS)
			})}
		</p>
		<button
			type="button"
			class="btn-primary"
			data-testid="owner-claim-cancel"
			disabled={busy}
			onclick={cancel}
		>
			{m('admin.users.claim.cancel')}
		</button>
	</div>
{/if}

<style>
	/* Same shape as `NoAdminNotice`. */
	.owner-claim-notice {
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		gap: 0.5rem;
		margin: 0 0 1rem;
		padding: 0.75rem 1rem;
		border: 1px solid var(--border);
		border-left: 4px solid var(--warning);
		border-radius: 6px;
		background: var(--surface);
		color: var(--text);
	}

	.owner-claim-notice p {
		margin: 0;
	}
</style>
