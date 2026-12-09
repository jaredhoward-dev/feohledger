<script lang="ts">
	/**
	 * Asking platform support to decide who owns the workspace (decisions
	 * §709): the last resort when an ownership claim cannot be backed. The
	 * claimant of an unbacked claim (anyone support's rules let file) writes
	 * why they speak for the business, confirms with their account step-up,
	 * then attaches documents; support answers within the stated number of
	 * business days, on its own screen. Admins and the owner see that a
	 * dispute runs and how it ended; the statement and documents stay the
	 * requester's.
	 */
	import { auth, type StepUpProof } from '#lib/stores/auth.svelte.ts';
	import RowAction from '#lib/components/ui/RowAction.svelte';
	import AccountStepUpDialog from '#lib/components/ui/AccountStepUpDialog.svelte';
	import {
		addOwnershipDisputeDocument,
		fileOwnershipDispute,
		getOwnershipDispute,
		withdrawOwnershipDispute,
		type OwnerClaim,
		type OwnershipDisputeState
	} from '#lib/api/workspaceOwner.ts';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { apiErrorMessage } from '#lib/utils/apiError.ts';
	import { formatDate } from '#lib/utils/time.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import type { MessageKey } from '#lib/i18n/messages.ts';

	type Props = {
		/** The open claim, if any: filing is offered to its claimant while it
		 *  is unbacked. */
		claim: OwnerClaim | null;
	};
	let { claim }: Props = $props();

	const MIN_STATEMENT = 20;
	const MAX_STATEMENT = 4000;
	const MAX_DOCUMENTS = 5;
	/** How long a decided dispute stays on the page. */
	const SHOWN_AFTER_DECISION_MS = 30 * 24 * 60 * 60 * 1000;
	const DATE_OPTS: Intl.DateTimeFormatOptions = { year: 'numeric', month: 'short', day: 'numeric' };
	const ENDED: Record<string, MessageKey> = {
		granted: 'admin.users.dispute.granted',
		denied: 'admin.users.dispute.denied',
		withdrawn: 'admin.users.dispute.withdrawn',
		closed: 'admin.users.dispute.closed'
	};

	let info = $state<OwnershipDisputeState | null>(null);
	let statement = $state('');
	let fileOpen = $state(false);
	let uploading = $state(false);
	let withdrawing = $state(false);

	async function load() {
		try {
			info = await getOwnershipDispute();
		} catch {
			// Admins and the owner only; anyone else simply sees nothing.
			info = null;
		}
	}

	$effect(() => {
		// Re-read whenever the claim above changes (started, backed, ended).
		void claim;
		void load();
	});

	const dispute = $derived(info?.dispute ?? null);
	const mine = $derived(!!dispute && dispute.requester_user_id === auth.user?.id);
	const isOpen = $derived(dispute?.status === 'open');
	const recentlyEnded = $derived(
		!!dispute &&
			!isOpen &&
			!!dispute.decided_at &&
			Date.now() - new Date(dispute.decided_at).getTime() < SHOWN_AFTER_DECISION_MS
	);
	const offerFiling = $derived(
		!!info?.available &&
			!!info.can_file &&
			!!claim &&
			!claim.backing &&
			claim.claimant_user_id === auth.user?.id
	);
	const statementReady = $derived(statement.trim().length >= MIN_STATEMENT);

	async function file(proof: StepUpProof) {
		info = await fileOwnershipDispute(statement.trim(), proof);
		fileOpen = false;
		statement = '';
		toast(m('admin.users.dispute.toast.filed'), 'success');
	}

	async function attach(event: Event) {
		const input = event.currentTarget as HTMLInputElement;
		const picked = input.files?.[0];
		input.value = '';
		if (!picked || uploading) return;
		uploading = true;
		try {
			info = await addOwnershipDisputeDocument(picked);
			toast(m('admin.users.dispute.toast.attached'), 'success');
		} catch (err) {
			toast(apiErrorMessage(err, m('admin.users.dispute.toast.attachFailed')), 'error');
		} finally {
			uploading = false;
		}
	}

	async function withdraw() {
		if (withdrawing) return;
		withdrawing = true;
		try {
			info = await withdrawOwnershipDispute();
			toast(m('admin.users.dispute.toast.withdrawn'), 'success');
		} catch (err) {
			toast(apiErrorMessage(err, m('admin.users.dispute.toast.withdrawFailed')), 'error');
		} finally {
			withdrawing = false;
		}
	}
</script>

{#if dispute && isOpen}
	<div class="dispute" role="status" data-testid="ownership-dispute">
		<p>
			{mine
				? m('admin.users.dispute.openMine', {
						filed: formatDate(dispute.filed_at, '—', DATE_OPTS),
						date: formatDate(dispute.respond_by, '—', DATE_OPTS)
					})
				: m('admin.users.dispute.openOther', {
						requester: dispute.requester_name,
						date: formatDate(dispute.respond_by, '—', DATE_OPTS)
					})}
		</p>
		{#if mine}
			{#if dispute.documents.length}
				<ul class="documents" data-testid="ownership-dispute-documents">
					{#each dispute.documents as doc (doc.id)}
						<li>{doc.filename}</li>
					{/each}
				</ul>
			{/if}
			<div class="actions">
				{#if dispute.documents.length < MAX_DOCUMENTS}
					<label class="attach">
						<span>{uploading ? m('admin.users.dispute.attaching') : m('admin.users.dispute.attach')}</span>
						<input
							type="file"
							accept="application/pdf,image/png,image/jpeg"
							disabled={uploading}
							data-testid="ownership-dispute-file"
							onchange={attach}
						/>
					</label>
				{/if}
				<RowAction busy={withdrawing} onclick={withdraw}>{m('admin.users.dispute.withdraw')}</RowAction>
			</div>
			<p class="hint">{m('admin.users.dispute.attachHint', { n: MAX_DOCUMENTS })}</p>
		{/if}
	</div>
{:else if dispute && recentlyEnded && dispute.status in ENDED}
	<div class="dispute" role="status" data-testid="ownership-dispute">
		<p>{m(ENDED[dispute.status])}</p>
		{#if dispute.decision_note && (dispute.status === 'granted' || dispute.status === 'denied')}
			<p>{m('admin.users.dispute.reason', { reason: dispute.decision_note })}</p>
		{/if}
	</div>
{/if}

{#if offerFiling && !isOpen}
	<section class="dispute" data-testid="ownership-dispute-file-form">
		<h3>{m('admin.users.dispute.title')}</h3>
		<p>{m('admin.users.dispute.hint', { days: info?.response_business_days ?? 5 })}</p>
		<label class="statement">
			<span>{m('admin.users.dispute.statement')}</span>
			<textarea
				bind:value={statement}
				rows="4"
				maxlength={MAX_STATEMENT}
				data-testid="ownership-dispute-statement"
			></textarea>
		</label>
		<p class="hint">{m('admin.users.dispute.statementHint', { n: MIN_STATEMENT })}</p>
		<RowAction disabled={!statementReady} onclick={() => (fileOpen = true)}>
			{m('admin.users.dispute.file')}
		</RowAction>
	</section>
{/if}

<AccountStepUpDialog
	open={fileOpen}
	operation="ownership_dispute_file"
	title={m('admin.users.dispute.title')}
	confirmLabel={m('admin.users.dispute.file')}
	busyLabel={m('admin.users.dispute.filing')}
	testId="ownership-dispute-dialog"
	submit={file}
	oncancel={() => (fileOpen = false)}
>
	<p class="modal-hint">{m('admin.users.dispute.body', { days: info?.response_business_days ?? 5 })}</p>
</AccountStepUpDialog>

<style>
	.dispute {
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		gap: 0.5rem;
		margin: 0 0 0.75rem;
		padding: 0.6rem 0.9rem;
		border: 1px solid var(--border);
		border-radius: 6px;
		background: var(--surface);
	}

	.dispute p,
	.dispute h3 {
		margin: 0;
	}

	.dispute h3 {
		font-size: 0.95rem;
	}

	.hint {
		color: var(--text-muted);
	}

	.statement {
		display: flex;
		flex-direction: column;
		gap: 0.25rem;
		width: 100%;
	}

	.statement textarea {
		width: 100%;
		max-width: 40rem;
	}

	.documents {
		margin: 0;
		padding-left: 1.25rem;
	}

	.actions {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.5rem 1rem;
	}

	.attach {
		display: inline-flex;
		align-items: center;
		gap: 0.5rem;
	}
</style>
