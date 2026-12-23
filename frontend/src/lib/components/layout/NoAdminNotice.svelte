<script lang="ts">
	/**
	 * A workspace with no INDEPENDENT active admin tells every user so (#614
	 * Phase 3, decisions §703): a partner's team member who was its last admin
	 * of its own left the partner, and any admins left were added by that
	 * team. `/api/auth/me` reports it, and names who can act: the owner, who
	 * can restore their admin access, and the managing partner.
	 *
	 * Its OWNER is told instead that they can restore their own admin access
	 * (`can_recover_admin`): "Restore admin access" asks for the account
	 * step-up and emails them a single-use confirmation link, which
	 * `/owner-recovery` redeems while they are signed in.
	 *
	 * An admin who may claim ownership (`can_claim_owner`, the claim route's
	 * own verdict) is offered the claim here when the roster has no row to
	 * offer it from, or they would not look there: the workspace has no owner,
	 * or no admin of its own (a stale handover). Decisions §898.
	 */
	import { auth, type StepUpProof } from '#lib/stores/auth.svelte.ts';
	import { ensureSlices, m } from '#lib/i18n/store.svelte.ts';
	import AccountStepUpDialog from '#lib/components/ui/AccountStepUpDialog.svelte';
	import { confirmOwnership, requestAdminRecovery, startOwnerClaim } from '#lib/api/workspaceOwner.ts';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { formatDate } from '#lib/utils/time.ts';

	let ready = $state(false);
	const canRecover = $derived(auth.user?.can_recover_admin === true);
	// No INDEPENDENT admin is left, even while admins a partner's team granted
	// remain (decisions §703): the backend's one definition.
	// The owner of a workspace a partner named them owner of confirms it is
	// theirs first (decisions §703): until then they are not its own admin.
	const confirmOwner = $derived(auth.user?.owner_confirmation_needed === true);
	const noAdmin = $derived(auth.user?.workspace_without_admin === true);
	const canClaim = $derived(
		auth.user?.can_claim_owner === true &&
			(noAdmin || auth.user?.workspace_without_owner === true)
	);
	const show = $derived(noAdmin || canRecover || confirmOwner || canClaim);
	const dependentOnly = $derived(auth.user?.no_admin_dependent_only === true);
	const lead = $derived(dependentOnly ? m('org.noAdmin.leadDependent') : m('org.noAdmin.lead'));
	const next = $derived.by(() => {
		const owner = auth.user?.no_admin_owner;
		const partner = auth.user?.no_admin_contact;
		if (owner) {
			return partner
				? m('org.noAdmin.askOwnerOrPartner', { owner, partner })
				: m('org.noAdmin.askOwner', { owner });
		}
		// Never "has not joined yet" when nobody was named (decisions §703).
		const state = auth.user?.no_admin_owner_state;
		if (partner && state === 'pending') return m('org.noAdmin.noOwner', { partner });
		if (partner && state === 'partner_can_name') return m('org.noAdmin.nameOwner', { partner });
		return m('org.noAdmin.noOwnerNoPartner');
	});

	let dialogOpen = $state(false);
	let confirmOpen = $state(false);
	let claimOpen = $state(false);

	async function claim(proof: StepUpProof) {
		await startOwnerClaim(proof);
		claimOpen = false;
		toast(m('org.noOwner.claimed'), 'success');
		await auth.fetchUser();
	}

	async function confirm(proof: StepUpProof) {
		await confirmOwnership(proof);
		confirmOpen = false;
		toast(m('org.ownerConfirm.done'), 'success');
		await auth.fetchUser();
	}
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
		{#if confirmOwner}
			<p data-testid="owner-confirm-notice">{m('org.ownerConfirm.notice')}</p>
			<button
				type="button"
				class="btn-primary"
				data-testid="owner-confirm-open"
				onclick={() => (confirmOpen = true)}
			>
				{m('org.ownerConfirm.action')}
			</button>
		{:else if canRecover}
			<p>
				{dependentOnly ? m('org.noAdmin.ownerNoticeDependent') : m('org.noAdmin.ownerNotice')}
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
			{#if noAdmin}<p>{lead} {next}</p>{/if}
			{#if canClaim}
				<p data-testid="owner-claim-offer">{m('org.noOwner.claim')}</p>
				<button
					type="button"
					class="btn-primary"
					data-testid="owner-claim-open"
					onclick={() => (claimOpen = true)}
				>
					{m('admin.users.claim.action')}
				</button>
			{/if}
		{/if}
	</div>
{/if}

{#if confirmOwner}
	<AccountStepUpDialog
		open={confirmOpen}
		operation="workspace_owner_confirm"
		title={m('org.ownerConfirm.title')}
		confirmLabel={m('org.ownerConfirm.action')}
		busyLabel={m('org.ownerConfirm.busy')}
		testId="owner-confirm-dialog"
		submit={confirm}
		oncancel={() => (confirmOpen = false)}
	>
		<p class="modal-hint">{m('org.ownerConfirm.body')}</p>
	</AccountStepUpDialog>
{/if}

{#if canClaim}
	<AccountStepUpDialog
		open={claimOpen}
		operation="workspace_owner_claim"
		title={m('admin.users.claim.title')}
		confirmLabel={m('admin.users.claim.action')}
		busyLabel={m('admin.users.claim.busy')}
		testId="owner-claim-offer-dialog"
		submit={claim}
		oncancel={() => (claimOpen = false)}
	>
		<p class="modal-hint">{m('org.noOwner.claim')}</p>
	</AccountStepUpDialog>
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
