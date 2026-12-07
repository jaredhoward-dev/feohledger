<script lang="ts">
	/**
	 * A workspace with no active admin tells every user so, and who to contact
	 * (#614 Phase 3, decisions §703): a partner's team member who was its only
	 * admin left the partner. `/api/auth/me` reports it.
	 *
	 * Its OWNER is told instead that they can restore their own admin access
	 * (`can_recover_admin`): "Restore admin access" asks for the account
	 * step-up and emails them a single-use confirmation link, which
	 * `/owner-recovery` redeems while they are signed in.
	 */
	import { auth, type StepUpProof } from '#lib/stores/auth.svelte.ts';
	import { ensureSlices, m } from '#lib/i18n/store.svelte.ts';
	import AccountStepUpDialog from '#lib/components/ui/AccountStepUpDialog.svelte';
	import { requestAdminRecovery } from '#lib/api/workspaceOwner.ts';
	import { formatDate } from '#lib/utils/time.ts';

	let ready = $state(false);
	const canRecover = $derived(auth.user?.can_recover_admin === true);
	// The owner is offered recovery whenever no INDEPENDENT admin is left, even
	// while admins a partner's team granted remain (decisions §703).
	const show = $derived(auth.user?.workspace_without_admin === true || canRecover);

	let dialogOpen = $state(false);
	/** Where the confirmation link went and until when; or that it did not go. */
	let sent = $state<{ email: string; expiresAt: string } | 'not_sent' | null>(null);

	const EXPIRY_OPTS: Intl.DateTimeFormatOptions = {
		month: 'short',
		day: 'numeric',
		hour: 'numeric',
		minute: '2-digit'
	};

	$effect(() => {
		if (show && !ready) void ensureSlices('settings').then(() => (ready = true));
	});

	async function request(proof: StepUpProof) {
		const res = await requestAdminRecovery(proof);
		dialogOpen = false;
		sent = res.email_sent
			? { email: auth.user?.email ?? '', expiresAt: res.expires_at }
			: 'not_sent';
	}
</script>

{#if show && ready}
	<div class="no-admin-notice" role="status" data-testid="no-admin-notice">
		{#if canRecover}
			<p>
				{auth.user?.workspace_without_admin
					? m('org.noAdmin.ownerNotice')
					: m('org.noAdmin.ownerNoticeDependent')}
			</p>
			{#if sent === 'not_sent'}
				<p class="sent" data-testid="owner-recovery-not-sent">{m('org.noAdmin.restoreNotSent')}</p>
			{:else if sent}
				<p class="sent" data-testid="owner-recovery-sent">
					{m('org.noAdmin.restoreSent', {
						email: sent.email,
						expires: formatDate(sent.expiresAt, '—', EXPIRY_OPTS)
					})}
				</p>
			{/if}
			<button
				type="button"
				class="btn-primary"
				data-testid="owner-recovery-open"
				onclick={() => (dialogOpen = true)}
			>
				{m('org.noAdmin.restore')}
			</button>
		{:else}
			<p>
				{auth.user?.no_admin_contact
					? m('org.noAdmin.notice', { partner: auth.user.no_admin_contact })
					: m('org.noAdmin.noticeNoPartner')}
			</p>
		{/if}
	</div>
{/if}

{#if canRecover}
	<AccountStepUpDialog
		open={dialogOpen}
		operation="workspace_admin_recovery"
		title={m('org.noAdmin.restoreTitle')}
		confirmLabel={m('org.noAdmin.restoreConfirm')}
		busyLabel={m('org.noAdmin.restoreBusy')}
		testId="owner-recovery-dialog"
		submit={request}
		oncancel={() => (dialogOpen = false)}
	>
		<p class="modal-hint">{m('org.noAdmin.restoreBody', { email: auth.user?.email ?? '' })}</p>
	</AccountStepUpDialog>
{/if}

<style>
	.no-admin-notice {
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

	.no-admin-notice p {
		margin: 0;
	}

	.sent {
		font-size: 0.9rem;
	}
</style>
