<script lang="ts">
	/**
	 * Profile → Account → Your data: the person's own privacy requests
	 * (`POST /api/auth/account/export`, `POST /api/auth/account/erasure`; #614
	 * Phase 5, decisions §731, §733).
	 *
	 * Both act on the ACCOUNT, in every workspace it belongs to, so both are
	 * the person's own act and take the account step-up
	 * (`ui/AccountStepUpDialog`): no workspace admin can ask for either. A
	 * session a workspace's identity provider issued is refused (403
	 * `account_proof_required`), and the dialog says so.
	 *
	 * Deleting is asked in two steps, as the endpoint is built. The first call
	 * carries no proof: it answers with what still holds the account (409
	 * `account_erasure_blocked` — a workspace still joined, owned, or left
	 * without an admin, or open records that still name the person), which
	 * this card lists with a way to each, or with the
	 * step-up it needs, and only then is a password asked for. The server
	 * never deletes on that first call: it demands the step-up after the
	 * blockers. On success every session is over, so the token is cleared and
	 * the browser goes to this host's sign-in page, which says what happened.
	 */
	import { api, ApiError, clearToken } from '#lib/api.ts';
	import { ACCOUNT_DELETED_LOGIN_PATH } from '#lib/api/sessionRejection.ts';
	import AccountStepUpDialog from '#lib/components/ui/AccountStepUpDialog.svelte';
	import ProfileCard from '#lib/components/profile/ProfileCard.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
	import type { StepUpProof } from '#lib/stores/auth.svelte.ts';
	import { isPlatformWorkspaceHost } from '#lib/tenant.ts';
	import { errorMessage } from '#lib/utils/apiError.ts';
	import {
		erasureBlockers,
		erasureDeferrals,
		type ErasureBlocker,
		type ErasureDeferral
	} from '#lib/utils/accountPrivacy.ts';
	import { formatDate } from '#lib/utils/time.ts';
	import { triggerDownload } from '#lib/utils/download.ts';

	let exportOpen = $state(false);
	let eraseOpen = $state(false);
	let checking = $state(false);
	/** What holds the account, from the last check; `null` before one. */
	let blockers = $state<ErasureBlocker[] | null>(null);
	/** Each workspace whose open records hold the account: when its answer to
	 *  this request is due, or that it could not be recorded there (§867). */
	let deferrals = $state<ErasureDeferral[]>([]);
	let eraseError = $state<string | null>(null);

	const BLOCKER_KEYS = {
		workspace_member: 'workspaces.account.blocker.member',
		workspace_owner: 'workspaces.account.blocker.owner',
		last_admin: 'workspaces.account.blocker.lastAdmin',
		// Open records that still rest on the account id (decisions §754):
		// a count per kind, never which records or who else is on them.
		open_invoices: 'workspaces.account.blocker.openInvoices',
		open_receiving: 'workspaces.account.blocker.openReceiving',
		open_quality_inspections: 'workspaces.account.blocker.openQualityInspections',
		open_exceptions: 'workspaces.account.blocker.openExceptions',
		open_approvals: 'workspaces.account.blocker.openApprovals',
		open_approval_steps: 'workspaces.account.blocker.openApprovalSteps',
		workflow_approver: 'workspaces.account.blocker.workflowApprover',
		open_payment_runs: 'workspaces.account.blocker.openPaymentRuns',
		open_expenses: 'workspaces.account.blocker.openExpenses',
		open_expense_preapprovals: 'workspaces.account.blocker.openExpensePreapprovals',
		open_requisitions: 'workspaces.account.blocker.openRequisitions',
		open_vendor_changes: 'workspaces.account.blocker.openVendorChanges',
		open_vendor_reviews: 'workspaces.account.blocker.openVendorReviews',
		open_portal_logins: 'workspaces.account.blocker.openPortalLogins',
		// Standing references on a live row (decisions §767).
		recurring_templates: 'workspaces.account.blocker.recurringTemplates',
		open_intake_requests: 'workspaces.account.blocker.openIntakeRequests'
	} as const;

	/** The date is the server's, from the first time the person asked, or none
	 *  is stated. */
	function deferralLine(d: ErasureDeferral): string {
		if (d.state === 'failed') return m('workspaces.account.deferral.failed', { name: d.name });
		if (d.state === 'recorded') return m('workspaces.account.deferral.recorded', { name: d.name });
		const date = formatDate(d.answerDue);
		return d.state === 'extended'
			? m('workspaces.account.deferral.extended', { name: d.name, date, reason: d.reason })
			: m('workspaces.account.deferral.due', { name: d.name, date });
	}

	/** Whether any blocker is an open record: those have their own way out. */
	const heldByRecords = $derived((blockers ?? []).some((b) => b.count !== null));
	const heldByMore = $derived((blockers ?? []).some((b) => b.count === null));

	async function download(proof: StepUpProof) {
		const blob = await api.downloadBlobPost('/api/auth/account/export', { step_up: proof });
		exportOpen = false;
		triggerDownload(blob, 'account-data.json');
		toast(m('workspaces.account.export.done'), 'success');
	}

	function finished() {
		clearToken();
		window.location.assign(ACCOUNT_DELETED_LOGIN_PATH);
	}

	/** A refusal that lists blockers: show them here, in place of a dialog. */
	function showBlockers(err: unknown): boolean {
		if (!(err instanceof ApiError) || err.code !== 'account_erasure_blocked') return false;
		blockers = erasureBlockers(err.params, isPlatformWorkspaceHost);
		deferrals = erasureDeferrals(err.params);
		eraseOpen = false;
		return true;
	}

	/** Step one: ask what holds the account, with no proof. */
	async function check() {
		checking = true;
		eraseError = null;
		blockers = null;
		deferrals = [];
		try {
			await api.post('/api/auth/account/erasure', { confirm: true });
			finished();
		} catch (err) {
			if (showBlockers(err)) return;
			// Nothing holds the account: the server now wants the proof, which
			// the dialog collects. Any other refusal (a session that cannot
			// prove the account, the rate limit) is stated here, with no
			// password asked for that could not help.
			if (err instanceof ApiError && err.code === 'account_step_up_required') {
				eraseOpen = true;
				return;
			}
			eraseError = errorMessage(err, m('workspaces.account.erase.failed'));
		} finally {
			checking = false;
		}
	}

	async function erase(proof: StepUpProof) {
		try {
			await api.post('/api/auth/account/erasure', { confirm: true, step_up: proof });
		} catch (err) {
			// A workspace joined since the check: back to the list.
			if (showBlockers(err)) return;
			throw err;
		}
		eraseOpen = false;
		finished();
	}
</script>

<ProfileCard
	heading={m('workspaces.account.heading')}
	headingId="account-privacy-heading"
	hint={m('workspaces.account.hint')}
	testId="account-privacy"
>
	<p class="hint">{m('workspaces.account.export.body')}</p>
	<div class="actions block">
		<button
			type="button"
			class="btn-secondary"
			data-testid="account-export-open"
			onclick={() => (exportOpen = true)}
		>
			{m('workspaces.account.export.button')}
		</button>
	</div>

	<p class="hint">{m('workspaces.account.erase.body')}</p>
	{#if blockers}
		<div class="blocked" role="alert" data-testid="account-erase-blocked">
			{#if blockers.length === 0}
				<p>{m('workspaces.account.erase.blockedAgain')}</p>
			{:else}
				<p>{m('workspaces.account.erase.blocked')}</p>
				<ul>
					{#each blockers as b (b.kind + b.slug)}
						<li>
							{m(BLOCKER_KEYS[b.kind], { name: b.name, n: b.count ?? 0 })}
							{#if b.sign_in_url}
								<a href={b.sign_in_url}>{m('workspaces.account.blocker.signIn', { name: b.name })}</a>
							{/if}
						</li>
					{/each}
				</ul>
				{#if heldByRecords}
					<p class="way-out" data-testid="account-erase-way-out">
						{m('workspaces.account.erase.openRecordsWayOut')}
					</p>
				{/if}
				{#if deferrals.length > 0}
					<ul data-testid="account-erase-deferrals">
						{#each deferrals as d (d.slug)}
							<li>{deferralLine(d)}</li>
						{/each}
					</ul>
					<p class="way-out" data-testid="account-erase-rights">
						{m('workspaces.account.deferral.rights')}
					</p>
				{:else if heldByRecords && heldByMore}
					<!-- Only open records make it a request the workspaces answer:
					     with anything else in the way, nothing was recorded. -->
					<p class="way-out" data-testid="account-erase-not-sent">
						{m('workspaces.account.deferral.notSent')}
					</p>
				{/if}
			{/if}
		</div>
	{/if}
	{#if eraseError}
		<p class="blocked" role="alert" data-testid="account-erase-error">{eraseError}</p>
	{/if}
	<div class="actions">
		<button
			type="button"
			class="btn-danger"
			data-testid="account-erase-open"
			aria-disabled={checking || undefined}
			onclick={() => !checking && check()}
		>
			{checking ? m('workspaces.account.erase.checking') : m('workspaces.account.erase.button')}
		</button>
	</div>
</ProfileCard>

<AccountStepUpDialog
	open={exportOpen}
	operation="account_export"
	title={m('workspaces.account.export.title')}
	confirmLabel={m('workspaces.account.export.confirm')}
	busyLabel={m('workspaces.account.export.busy')}
	testId="account-export-dialog"
	submit={download}
	oncancel={() => (exportOpen = false)}
>
	<p class="modal-hint">{m('workspaces.account.export.body')}</p>
</AccountStepUpDialog>

<AccountStepUpDialog
	open={eraseOpen}
	operation="account_erasure"
	title={m('workspaces.account.erase.title')}
	confirmLabel={m('workspaces.account.erase.confirm')}
	busyLabel={m('workspaces.account.erase.busy')}
	danger
	testId="account-erase-dialog"
	submit={erase}
	oncancel={() => (eraseOpen = false)}
>
	<p class="modal-hint">{m('workspaces.account.erase.dialogBody')}</p>
</AccountStepUpDialog>

<style>
	.block {
		margin-bottom: 20px;
	}
	.blocked {
		margin: 0 0 16px;
		padding: 10px 14px;
		border: 1px solid color-mix(in srgb, var(--danger) 35%, transparent);
		border-radius: 6px;
		background: var(--danger-tint);
		color: var(--danger-on-tint);
		font-size: 0.85rem;
		overflow-wrap: anywhere;
	}
	.blocked p {
		margin: 0;
	}
	.blocked ul {
		margin: 6px 0 0;
		padding-left: 18px;
	}
	.blocked .way-out {
		margin-top: 8px;
	}
	.blocked li {
		margin: 4px 0;
	}
	.blocked a {
		display: inline-block;
		padding: 2px 0;
		color: inherit;
		font-weight: 600;
		text-decoration: underline;
		text-underline-offset: 2px;
	}
</style>
