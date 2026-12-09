<script lang="ts">
	/**
	 * Platform support's ownership-dispute screen (decisions §709). When an
	 * ownership claim cannot be backed, a workspace's admin asks support to
	 * decide who owns it; support reads the statement and documents here and
	 * grants (the requester becomes the owner) or denies, with a reason both
	 * sides are told, confirmed with support's account step-up. Never a
	 * script. Only an admin of the platform-support workspace
	 * (`/api/auth/me` `is_platform_support`) reaches it.
	 */
	import { goto } from '$app/navigation';
	import { auth, type StepUpProof } from '#lib/stores/auth.svelte.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import type { MessageKey } from '#lib/i18n/messages.ts';
	import PageHeader from '#lib/components/ui/PageHeader.svelte';
	import SegmentedControl from '#lib/components/ui/SegmentedControl.svelte';
	import Badge from '#lib/components/ui/Badge.svelte';
	import type { BadgeTone } from '#lib/components/ui/badgeTone.ts';
	import EmptyState from '#lib/components/ui/EmptyState.svelte';
	import LoadError from '#lib/components/ui/LoadError.svelte';
	import LoadingState from '#lib/components/ui/LoadingState.svelte';
	import RowAction from '#lib/components/ui/RowAction.svelte';
	import AccountStepUpDialog from '#lib/components/ui/AccountStepUpDialog.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { apiErrorMessage } from '#lib/utils/apiError.ts';
	import { triggerDownload } from '#lib/utils/download.ts';
	import { formatDate } from '#lib/utils/time.ts';
	import {
		decideSupportDispute,
		downloadSupportDocument,
		listSupportDisputes,
		type SupportDispute
	} from '#lib/api/platformSupport.ts';
	import type { OwnershipDisputeStatus } from '#lib/api/workspaceOwner.ts';

	const userLoaded = $derived(auth.user !== null);
	const allowed = $derived(auth.user?.is_platform_support === true);
	$effect(() => {
		if (userLoaded && !allowed) goto('/');
	});

	type View = 'open' | 'all';
	let view = $state<View>('open');
	let items = $state<SupportDispute[]>([]);
	let loading = $state(true);
	let error = $state('');

	async function load() {
		loading = true;
		error = '';
		try {
			items = (await listSupportDisputes(view === 'open' ? 'open' : null)).items;
		} catch (err) {
			error = apiErrorMessage(err, m('admin.disputes.loadFailed'));
		} finally {
			loading = false;
		}
	}

	$effect(() => {
		if (!allowed) return;
		void view;
		void load();
	});

	const DATE_OPTS: Intl.DateTimeFormatOptions = { year: 'numeric', month: 'short', day: 'numeric' };
	const STATUS: Record<OwnershipDisputeStatus, { key: MessageKey; tone: BadgeTone }> = {
		open: { key: 'admin.disputes.status.open', tone: 'warning' },
		granted: { key: 'admin.disputes.status.granted', tone: 'success' },
		denied: { key: 'admin.disputes.status.denied', tone: 'neutral' },
		withdrawn: { key: 'admin.disputes.status.withdrawn', tone: 'neutral' },
		closed: { key: 'admin.disputes.status.closed', tone: 'neutral' }
	};
	const MIN_NOTE = 10;

	function overdue(d: SupportDispute): boolean {
		return d.status === 'open' && new Date(d.respond_by).getTime() < Date.now();
	}

	let notes = $state<Record<string, string>>({});
	let deciding = $state<{ dispute: SupportDispute; decision: 'grant' | 'deny' } | null>(null);

	async function decide(proof: StepUpProof) {
		if (!deciding) return;
		const { dispute, decision } = deciding;
		const updated = await decideSupportDispute(
			dispute.id,
			decision,
			(notes[dispute.id] ?? '').trim(),
			proof
		);
		deciding = null;
		items = view === 'open' ? items.filter((d) => d.id !== updated.id) : items.map((d) => (d.id === updated.id ? updated : d));
		toast(m(decision === 'grant' ? 'admin.disputes.toast.granted' : 'admin.disputes.toast.denied'), 'success');
	}

	async function download(d: SupportDispute, docId: string, filename: string) {
		try {
			triggerDownload(await downloadSupportDocument(d.id, docId), filename);
		} catch (err) {
			toast(apiErrorMessage(err, m('admin.disputes.downloadFailed')), 'error');
		}
	}
</script>

<PageHeader title={m('admin.disputes.title')}>
	{#if allowed}
		<p class="intro">{m('admin.disputes.intro')}</p>
		<SegmentedControl
			legend={m('admin.disputes.show')}
			name="dispute-view"
			options={[
				{ value: 'open', label: m('admin.disputes.view.open') },
				{ value: 'all', label: m('admin.disputes.view.all') }
			]}
			value={view}
			onchange={(v) => (view = v)}
		/>
		{#if loading}
			<LoadingState />
		{:else if error}
			<LoadError message={error} onretry={load} />
		{:else if items.length === 0}
			<EmptyState heading={m(view === 'open' ? 'admin.disputes.emptyOpen' : 'admin.disputes.empty')} />
		{:else}
			<ul class="disputes">
				{#each items as d (d.id)}
					<li class="dispute" data-testid="support-dispute">
						<div class="head">
							<h2>{d.organization_name} <span class="slug">({d.organization_slug})</span></h2>
							<Badge tone={STATUS[d.status].tone}>{m(STATUS[d.status].key)}</Badge>
							{#if overdue(d)}
								<Badge tone="danger">{m('admin.disputes.overdue')}</Badge>
							{/if}
						</div>
						<dl class="facts">
							<dt>{m('admin.disputes.requester')}</dt>
							<dd>{d.requester_name} &lt;{d.requester_email}&gt;</dd>
							<dt>{m('admin.disputes.owner')}</dt>
							<dd>{d.owner_name ? `${d.owner_name} <${d.owner_email ?? ''}>` : '—'}</dd>
							<dt>{m('admin.disputes.filed')}</dt>
							<dd>{formatDate(d.filed_at, '—', DATE_OPTS)}</dd>
							<dt>{m('admin.disputes.respondBy')}</dt>
							<dd>{formatDate(d.respond_by, '—', DATE_OPTS)}</dd>
						</dl>
						<blockquote class="statement">{d.statement}</blockquote>
						{#if d.documents.length}
							<ul class="documents">
								{#each d.documents as doc (doc.id)}
									<li>
										<RowAction onclick={() => download(d, doc.id, doc.filename)}>
											{m('admin.disputes.download', { name: doc.filename })}
										</RowAction>
									</li>
								{/each}
							</ul>
						{:else}
							<p class="muted">{m('admin.disputes.noDocuments')}</p>
						{/if}
						{#if d.status === 'open'}
							<label class="note">
								<span>{m('admin.disputes.note')}</span>
								<textarea
									rows="3"
									maxlength="2000"
									bind:value={notes[d.id]}
									data-testid="support-dispute-note"
								></textarea>
							</label>
							<p class="muted">{m('admin.disputes.noteHint', { n: MIN_NOTE })}</p>
							<div class="actions">
								<RowAction
									disabled={(notes[d.id] ?? '').trim().length < MIN_NOTE}
									onclick={() => (deciding = { dispute: d, decision: 'grant' })}
								>
									{m('admin.disputes.grant')}
								</RowAction>
								<RowAction
									disabled={(notes[d.id] ?? '').trim().length < MIN_NOTE}
									onclick={() => (deciding = { dispute: d, decision: 'deny' })}
								>
									{m('admin.disputes.deny')}
								</RowAction>
							</div>
						{:else if d.decision_note}
							<p>{m('admin.disputes.decided', { reason: d.decision_note })}</p>
						{/if}
					</li>
				{/each}
			</ul>
		{/if}
	{/if}
</PageHeader>

<AccountStepUpDialog
	open={deciding !== null}
	operation="ownership_dispute_decide"
	title={m(deciding?.decision === 'grant' ? 'admin.disputes.grantTitle' : 'admin.disputes.denyTitle')}
	confirmLabel={m(deciding?.decision === 'grant' ? 'admin.disputes.grant' : 'admin.disputes.deny')}
	busyLabel={m('admin.disputes.deciding')}
	danger={deciding?.decision === 'grant'}
	testId="support-dispute-dialog"
	submit={decide}
	oncancel={() => (deciding = null)}
>
	<p class="modal-hint">
		{deciding?.decision === 'grant'
			? m('admin.disputes.grantBody', {
					requester: deciding.dispute.requester_name,
					workspace: deciding.dispute.organization_name
				})
			: m('admin.disputes.denyBody')}
	</p>
</AccountStepUpDialog>

<style>
	.intro,
	.muted {
		margin: 0;
		color: var(--text-muted);
	}

	.disputes {
		display: flex;
		flex-direction: column;
		gap: 16px;
		margin: 0;
		padding: 0;
		list-style: none;
	}

	.dispute {
		display: flex;
		flex-direction: column;
		gap: 0.6rem;
		padding: 0.9rem 1rem;
		border: 1px solid var(--border);
		border-radius: 6px;
		background: var(--surface);
	}

	.head {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.5rem;
	}

	.head h2 {
		margin: 0;
		font-size: 1rem;
	}

	.slug {
		color: var(--text-muted);
		font-weight: 400;
	}

	.facts {
		display: grid;
		grid-template-columns: max-content minmax(0, 1fr);
		gap: 0.25rem 0.75rem;
		margin: 0;
	}

	.facts dt {
		font-weight: 600;
	}

	.facts dd {
		margin: 0;
		overflow-wrap: anywhere;
	}

	.statement {
		margin: 0;
		padding: 0.5rem 0.75rem;
		border-left: 3px solid var(--border);
		white-space: pre-wrap;
		overflow-wrap: anywhere;
	}

	.documents {
		margin: 0;
		padding-left: 1.25rem;
	}

	.note {
		display: flex;
		flex-direction: column;
		gap: 0.25rem;
	}

	.note textarea {
		width: 100%;
		max-width: 40rem;
	}

	.actions {
		display: flex;
		flex-wrap: wrap;
		gap: 0.5rem 1rem;
	}
</style>
