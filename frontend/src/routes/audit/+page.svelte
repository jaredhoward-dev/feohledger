<script lang="ts">
	import HelpTip from '#lib/components/help/HelpTip.svelte';
	import { auth } from '#lib/stores/auth.svelte.ts';
	import { getAuditExport, downloadAuditExportCsv } from '#lib/api/audit.ts';
	import {
		verifyInvoiceSignatures,
		verifySignaturesForPeriod,
		type InvoiceSignatureReport,
		type SignatureVerificationReport
	} from '#lib/api/auditVerification.ts';
	import type { AuditEntry, AuditFieldChange } from '#lib/types/audit.ts';
	import { auditActionLabel } from '#lib/types/auditActions.ts';
	import PageHeader from '#lib/components/ui/PageHeader.svelte';
	import Tabs from '#lib/components/ui/Tabs.svelte';
	import DataTable from '#lib/components/ui/DataTable.svelte';
	import KpiCard from '#lib/components/ui/KpiCard.svelte';
	import Badge from '#lib/components/ui/Badge.svelte';
	import RowLink from '#lib/components/ui/RowLink.svelte';
	import LoadError from '#lib/components/ui/LoadError.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { formatDate } from '#lib/utils/time.ts';
	import { createRequestSequencer } from '#lib/utils/requestSequence.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import LoadingState from '#lib/components/ui/LoadingState.svelte';
	import { untrack } from 'svelte';
	import { afterNavigate } from '$app/navigation';
	import { page } from '$app/state';
	import { replaceUrlSoon } from '#lib/utils/replaceUrlSoon.ts';

	// RBAC parity with the backend: the auditor export is admin/CFO only (the
	// backend 403s everyone else). Gate the page content on the loaded user's
	// role rather than redirecting — a redirect races the async /me load (the
	// user's roles aren't known on first paint). `auth.user` is non-null only
	// after /me resolves, so we wait for it before deciding access.
	const userLoaded = $derived(auth.user !== null);
	const allowed = $derived(auth.isCfo);

	// $derived so the column headers re-render when the locale changes.
	let COLUMNS = $derived([
		{ label: m('audit.col.when'), class: 'col-when' },
		{ label: m('audit.col.action') },
		{ label: m('audit.col.entity'), class: 'col-entity' },
		{ label: m('audit.col.actor'), class: 'col-actor' },
		{ label: m('audit.col.changes') }
	]);

	const today = new Date().toISOString().slice(0, 10);
	function daysAgo(n: number): string {
		const d = new Date();
		d.setDate(d.getDate() - n);
		return d.toISOString().slice(0, 10);
	}

	type QueryMode = 'range' | 'invoice';
	// The query mode is URL-backed (`?mode=invoice`; the default range is
	// omitted), so a reload, a pasted link and back/forward land on the same
	// view. An unrecognised value falls back to the default.
	function modeFromUrl(url: { searchParams: { get(name: string): string | null } }): QueryMode {
		return url.searchParams.get('mode') === 'invoice' ? 'invoice' : 'range';
	}
	let mode = $state<QueryMode>(modeFromUrl(page.url));

	// The single writer. Untracked: it writes URL state, it never depends on it.
	function setMode(next: QueryMode) {
		mode = next;
		untrack(() => {
			const url = new URL(page.url.href);
			if (next === 'invoice') url.searchParams.set('mode', next);
			else url.searchParams.delete('mode');
			replaceUrlSoon(`${url.pathname}${url.search}${url.hash}`);
		});
	}

	// SvelteKit reuses this component for a navigation within /audit (a link
	// to `?mode=invoice`, back/forward between two entries of the route), so
	// the mount-time read alone would leave the tab stale. Shallow
	// `replaceState` writes never fire this, so the writer cannot loop back.
	afterNavigate(({ from, to }) => {
		if (!to || from?.route.id !== to.route.id) return;
		const next = modeFromUrl(to.url);
		if (next !== mode) mode = next;
	});
	const modeTabs = $derived([
		{ key: 'range', label: m('audit.mode.dateRange') },
		{ key: 'invoice', label: m('audit.mode.byInvoice') }
	]);
	let start = $state(daysAgo(30));
	let end = $state(today);
	let invoiceId = $state('');
	let entityType = $state('');
	let entries = $state<AuditEntry[]>([]);
	let loading = $state(false);
	let ran = $state(false);
	// Two different failures, two different shapes: `inputError` is the form
	// refusing to run (fix the field, run again — no Retry would help), and
	// `queryError` is a run that failed on the way, which a Retry can recover.
	let inputError = $state('');
	let queryError = $state('');

	function changesOf(entry: AuditEntry): [string, AuditFieldChange][] {
		const changes = entry.details?.changes;
		if (!changes || typeof changes !== 'object') return [];
		return Object.entries(changes as Record<string, AuditFieldChange>);
	}

	// Snapshot of the last SUCCESSFUL query's parameters — what the table shows.
	let exportedParams = $state<ReturnType<typeof currentParams> | null>(null);

	function currentParams() {
		return mode === 'invoice'
			? { invoiceId: invoiceId.trim() }
			: { start, end, entityType: entityType.trim() || undefined };
	}

	async function runQuery() {
		if (mode === 'invoice' && !invoiceId.trim()) {
			inputError = m('audit.error.enterInvoiceId');
			return;
		}
		inputError = '';
		queryError = '';
		loading = true;
		ran = true;
		// The params that produced what is ON SCREEN. `downloadCsv` exports THIS,
		// not the live form: the controls stay editable after a run, so exporting
		// `currentParams()` handed an auditor a CSV covering a different set from
		// the table they were reading — silently, in the console whose output is
		// the evidence. It also let Download fire in a state `runQuery` refuses
		// (By-invoice with an empty id), producing a 400 from a control that
		// looked enabled.
		const params = currentParams();
		try {
			entries = await getAuditExport(params);
			exportedParams = params;
		} catch (e) {
			queryError = e instanceof Error ? e.message : m('audit.error.queryFailed');
			entries = [];
			exportedParams = null;
		} finally {
			loading = false;
		}
	}

	async function downloadCsv() {
		if (!exportedParams) return;
		try {
			const blob = await downloadAuditExportCsv(exportedParams);
			const url = URL.createObjectURL(blob);
			const a = document.createElement('a');
			a.href = url;
			a.download = `audit_export_${today}.csv`;
			document.body.appendChild(a);
			a.click();
			a.remove();
			URL.revokeObjectURL(url);
		} catch (e) {
			toast(e instanceof Error ? e.message : m('audit.error.downloadFailed'), 'error');
		}
	}

	// Seconds stay: an auditor orders same-minute events by this column. The
	// bare `toLocaleString()` ignored the in-app locale (a German UI read US
	// dates under an English-locale browser); formatDate follows the picker.
	const TIMESTAMP_OPTS: Intl.DateTimeFormatOptions = {
		year: 'numeric',
		month: 'short',
		day: 'numeric',
		hour: 'numeric',
		minute: '2-digit',
		second: '2-digit'
	};
	function fmt(iso: string): string {
		return formatDate(iso, '', TIMESTAMP_OPTS);
	}

	// ---------------------------------------------------------------------
	// Approval-signature verification (the SOX non-repudiation control test).
	//
	// Two scopes over one panel, mirroring the export controls above: a period
	// population sweep (`GET /api/audit/verify-signatures`) and the per-invoice
	// drill-down (`GET /api/audit/invoice/{id}/verify-signatures`). Both are
	// admin/CFO-gated and BOTH WRITE AN `audit.viewed` ACCESS ROW, so they run
	// only on an explicit click — never on mount, never polled. A speculative
	// fetch would put an access event nobody asked for into the auditor's own
	// evidence trail.
	// ---------------------------------------------------------------------

	// The findings list the backend caps at; the population counts it returns
	// are never truncated, which is why the truncation notice says so.
	const VERIFY_FINDINGS_LIMIT = 100;

	let verifyStart = $state(daysAgo(90));
	let verifyEnd = $state(today);
	let verifyLoading = $state(false);
	let verifyError = $state('');
	let report = $state<SignatureVerificationReport | null>(null);

	// The drill-down: one finding's invoice, re-checked approval by approval.
	// The population sweep names the rows to investigate; this is what an
	// auditor opens next. Loaded only when a specific finding is clicked.
	let drillInvoice = $state<{ id: string; label: string } | null>(null);
	let drillLoading = $state(false);
	let drillError = $state('');
	let invoiceReport = $state<InvoiceSignatureReport | null>(null);

	// The drill-down is a re-issuable fetch keyed on which finding was clicked,
	// so it takes a request-identity guard like every other one
	// (`frontend/CLAUDE.md` § Sequencing list fetches). Its own sequencer: the
	// population sweep above is an independent request stream.
	const drillSequence = createRequestSequencer();

	// Narrowed out of the possibly-null state so the DataTable `body()` snippet
	// (a closure, which loses `{#if report}` narrowing) can read them.
	const findings = $derived(report?.findings ?? []);
	const invoiceApprovals = $derived(invoiceReport?.approvals ?? []);

	let VERIFY_COLUMNS = $derived([
		{ label: m('audit.verify.col.invoice') },
		{ label: m('audit.verify.col.actor') },
		{ label: m('audit.verify.col.signedAt') },
		{ label: m('audit.verify.col.auditRow') },
		{ label: m('audit.verify.col.verdict') }
	]);

	let INVOICE_VERIFY_COLUMNS = $derived([
		{ label: m('audit.verify.col.signedAt') },
		{ label: m('audit.verify.col.actor') },
		{ label: m('audit.verify.col.auditRow') },
		{ label: m('audit.verify.col.verdict') }
	]);

	/** A row's `signed_at` is echoed back verbatim — including the unparseable
	 *  string that made it a finding — so render it as a date only when it
	 *  actually parses, and never swallow the claim itself. */
	function signedAtLabel(value: string | null): string {
		if (!value) return '—';
		const parsed = formatDate(value, '', { hour: 'numeric', minute: '2-digit' });
		return parsed || value;
	}

	async function runVerification() {
		verifyError = '';
		verifyLoading = true;
		// A fresh population run invalidates whatever drill-down was open. That
		// is a local mutation of drill state with no fetch of its own, so retire
		// any in-flight drill first — otherwise it lands afterwards and puts a
		// report back for a finding that is no longer on the page.
		drillSequence.supersedeInFlight();
		drillInvoice = null;
		invoiceReport = null;
		drillError = '';
		try {
			report = await verifySignaturesForPeriod({
				start: verifyStart,
				end: verifyEnd,
				limit: VERIFY_FINDINGS_LIMIT
			});
		} catch (e) {
			verifyError = e instanceof Error ? e.message : m('audit.verify.error');
			report = null;
		} finally {
			verifyLoading = false;
		}
	}

	async function drillIntoInvoice(invoiceId: string, label: string) {
		const token = drillSequence.start();
		drillInvoice = { id: invoiceId, label };
		drillError = '';
		drillLoading = true;
		invoiceReport = null;
		try {
			const res = await verifyInvoiceSignatures(invoiceId);
			// Click finding A, then finding B: A's report must not land under B's
			// heading. The drill-down is an auditor's evidence for one invoice, so
			// a response attributed to the wrong one is worse than none at all.
			if (!drillSequence.canCommit(token)) return;
			invoiceReport = res;
		} catch (e) {
			// `isCurrentRequest`, not `canCommit`: only the newest request reports.
			if (!drillSequence.isCurrentRequest(token)) return;
			drillError = e instanceof Error ? e.message : m('audit.verify.error');
		} finally {
			if (drillSequence.isCurrentRequest(token)) drillLoading = false;
		}
	}
</script>

<PageHeader title={m('audit.title')}>
	{#snippet views()}
		<!-- The two query modes are two views of this page's query form, so
		     they are the shared segmented tablist beside the title (decisions
		     §593); the fields below are its tabpanel. Hidden from a caller who
		     cannot run a query at all. -->
		{#if userLoaded && allowed}
			<div class="audit-views">
				<Tabs
					tabs={modeTabs}
					active={mode}
					onchange={(key) => setMode(key as QueryMode)}
					ariaLabel={m('audit.queryMode')}
					idPrefix="audit"
				/>
				<HelpTip term="audit-trail" />
			</div>
		{/if}
	{/snippet}
	{#snippet actions()}
		{#if userLoaded && allowed}
			<button class="btn-primary" onclick={downloadCsv} disabled={!exportedParams || entries.length === 0}>
				{m('audit.downloadCsv')}
			</button>
		{/if}
	{/snippet}

	{#if userLoaded && !allowed}
		<p class="audit-denied" role="alert">
			{m('audit.denied')}
		</p>
	{:else if !userLoaded}
		<LoadingState />
	{:else}
	<div class="audit-controls">
		<div
			class="mode-fields"
			id={`audit-panel-${mode}`}
			role="tabpanel"
			aria-labelledby={`audit-tab-${mode}`}
		>
		{#if mode === 'range'}
			<label>
				{m('audit.field.from')}
				<input type="date" bind:value={start} max={end} />
			</label>
			<label>
				{m('audit.field.to')}
				<input type="date" bind:value={end} min={start} max={today} />
			</label>
			<label>
				{m('audit.field.entity')}
				<input
					type="text"
					bind:value={entityType}
					placeholder={m('audit.field.entityPlaceholder')}
				/>
			</label>
		{:else}
			<label class="invoice-input">
				{m('audit.field.invoiceId')}
				<input type="text" bind:value={invoiceId} placeholder={m('audit.field.invoiceIdPlaceholder')} />
			</label>
		{/if}
		</div>

		<button class="btn-primary" onclick={runQuery} disabled={loading}>
			{loading ? m('common.loading') : m('audit.runQuery')}
		</button>
	</div>

	{#if inputError}
		<p class="audit-error" role="alert">{inputError}</p>
	{:else if queryError}
		<LoadError message={queryError} onretry={runQuery} testId="audit-query-error" />
	{/if}

	<!-- A failed run is not an empty trail: "no entries" under the error would
	     tell an auditor the period had no activity. Before the first run the
	     row says a query has not been run, which is not a claim about the trail.
	     A first run in flight has no rows yet, so the row says it is loading
	     rather than leaving the reserved height blank; a re-run keeps the
	     previous rows on screen until the new ones land.

	     The trail is the result of a run, and the verification panel sits
	     below it, so the trail's region has a reserved height and scrolls
	     under a sticky header: a run returning 400 rows used to push the panel
	     down by all of them as the response landed. -->
	<div class="audit-trail">
	<DataTable
		fixed
		stickyHeader
		columns={COLUMNS}
		isEmpty={!ran || (!queryError && entries.length === 0)}
		loading={loading && entries.length === 0}
		empty={ran ? m('audit.empty') : m('audit.notRun')}
		ariaLabel={m('audit.title')}
	>
		{#snippet body()}
			{#each entries as entry (entry.id)}
				{@const actionLabel = auditActionLabel(entry.action, m)}
				<tr>
					<td class="mono" title={entry.created_at}>{fmt(entry.created_at)}</td>
					<!-- The label reads; the token is the evidence. Auditors cite
					     `invoice.approved` verbatim (the CSV carries only the token),
					     so it stays visible and selectable, not tucked in a title. -->
					<td>
						{#if actionLabel !== entry.action}
							<span class="action-label">{actionLabel}</span>
						{/if}
						<code class="action-token" data-testid="audit-action-token">{entry.action}</code>
						{#if typeof entry.details?.partner_name === 'string' && entry.details.partner_name}
							<span class="via-partner" data-testid="audit-via-partner"
								>{m('audit.viaPartner', { partner: entry.details.partner_name })}</span
							>
						{/if}
					</td>
					<td title={entry.entity_id ?? undefined}>
						{entry.entity_type ?? ''}{#if entry.entity_id}
							{#if entry.action === 'user.deleted' || entry.action === 'user.left_workspace'}
								<!-- The departed person's account id, whole and selectable:
								     it is how /admin/privacy addresses a former member. -->
								· <code class="entity-id" data-testid="audit-former-member-id">{entry.entity_id}</code>
							{:else}
								{` · ${entry.entity_id.slice(0, 8)}`}
							{/if}
						{/if}
					</td>
					<td>{entry.actor_name ?? entry.actor_email ?? '—'}</td>
					<td>
						{#if changesOf(entry).length > 0}
							<ul class="cell-changes">
								{#each changesOf(entry) as [field, change] (field)}
									<li>
										<span class="cf">{field}:</span>
										<span class="co">{change.old ?? '—'}</span>
										→
										<span class="cn">{change.new ?? '—'}</span>
									</li>
								{/each}
							</ul>
						{:else if entry.details?.fields}
							<span class="muted">{m('audit.viewed', { fields: (entry.details.fields as string[]).join(', ') })}</span>
						{:else}
							<span class="muted">—</span>
						{/if}
					</td>
				</tr>
			{/each}
		{/snippet}
	</DataTable>
	</div>

	<!--
		Approval-signature verification — the SOX non-repudiation control test.
		`invalid` and `unsigned` are rendered as two separate counts, with their
		own wording and their own colour, because they are different claims:
		`invalid` means the digest no longer re-derives (investigate), while
		`unsigned` means there is no signature to check at all — what a
		signing-key rollout backlog looks like. Merging them into one "problems"
		figure would read a key rollout as fraud.
	-->
	<section class="verify-panel" aria-labelledby="verify-heading">
		<h2 id="verify-heading">{m('audit.verify.title')}</h2>
		<p class="verify-intro">{m('audit.verify.intro')}</p>

		<div class="audit-controls">
			<label>
				{m('audit.field.from')}
				<input type="date" bind:value={verifyStart} max={verifyEnd} />
			</label>
			<label>
				{m('audit.field.to')}
				<input type="date" bind:value={verifyEnd} min={verifyStart} max={today} />
			</label>
			<button
				class="btn-primary"
				data-testid="run-verification"
				onclick={runVerification}
				disabled={verifyLoading}
			>
				{verifyLoading ? m('audit.verify.running') : m('audit.verify.run')}
			</button>
		</div>

		{#if verifyError}
			<LoadError message={verifyError} onretry={runVerification} testId="verify-error" />
		{/if}

		<!-- Rendered from the moment a sweep is ASKED FOR, not from the moment it
		     answers — `docs/decisions.md` §125, with the one adjustment this
		     panel needs.

		     The row is still gated, and deliberately: unlike a page-level KPI row
		     this one reports the result of a sweep the operator RUNS, and the
		     read is audited (`audit.viewed`), so nothing is fetched on mount.
		     Five dashes before anyone has pressed Run would be a card claiming a
		     figure is on its way for a question nobody asked. `report ||
		     verifyLoading` is the honest gate: the row appears on the click,
		     reserves its space through the wait, and re-runs keep the previous
		     period's counts on screen (`pending` is only consulted when a value
		     is missing) rather than blanking a row somebody is reading. -->
		{#if report || verifyLoading}
			<div class="kpi-row" data-testid="verify-counts">
				<KpiCard
					value={report ? String(report.approvals_checked) : null}
					label={m('audit.verify.kpi.checked')}
					helpTerm="approval-chain"
					pending={verifyLoading}
				/>
				<KpiCard
					value={report ? String(report.invoices_covered) : null}
					label={m('audit.verify.kpi.invoices')}
					pending={verifyLoading}
				/>
				<KpiCard
					value={report ? String(report.valid) : null}
					label={m('audit.verify.kpi.valid')}
					highlight={report && report.valid > 0 ? 'green' : null}
					pending={verifyLoading}
				/>
				<!-- Red only for `invalid`: a tampered row is the alarm. And the
				     alarm is withheld while there is no figure — a SOX control
				     test must not paint "0 tampered rows" before it has looked. -->
				<KpiCard
					value={report ? String(report.invalid) : null}
					label={m('audit.verify.kpi.invalid')}
					highlight={report && report.invalid > 0 ? 'red' : null}
					sub={m('audit.verify.sub.invalid')}
					pending={verifyLoading}
				/>
				<!-- Deliberately never red, and never folded into `invalid`. -->
				<KpiCard
					value={report ? String(report.unsigned) : null}
					label={m('audit.verify.kpi.unsigned')}
					sub={m('audit.verify.sub.unsigned')}
					pending={verifyLoading}
				/>
			</div>
		{/if}

		{#if report}
			{#if !report.signing_configured}
				<p class="verify-notice" data-testid="verify-not-configured">
					{m('audit.verify.notConfigured')}
				</p>
			{/if}

			<p class="verify-legend">{m('audit.verify.legend')}</p>

			{#if report.approvals_checked === 0}
				<p class="verify-state" data-testid="verify-none">{m('audit.verify.noApprovals')}</p>
			{:else if report.invalid === 0 && report.unsigned === 0}
				<p class="verify-clean" data-testid="verify-clean">{m('audit.verify.clean')}</p>
			{:else}
				<h3 class="verify-findings-heading">{m('audit.verify.findings')}</h3>
				{#if report.findings_truncated}
					<p class="verify-state">
						{m('audit.verify.truncated', { limit: String(VERIFY_FINDINGS_LIMIT) })}
					</p>
				{/if}
				<DataTable columns={VERIFY_COLUMNS} isEmpty={findings.length === 0} empty={m('audit.verify.noApprovals')}>
					{#snippet body()}
						{#each findings as f (f.audit_row_id)}
							<tr data-testid="verify-finding" data-verdict={f.verdict}>
								<td>
									<RowLink
										ariaLabel={m('audit.verify.drillTitle', {
											invoice: f.invoice_number ?? f.invoice_id
										})}
										onclick={() => drillIntoInvoice(f.invoice_id, f.invoice_number ?? f.invoice_id)}
									>
										{f.invoice_number ?? f.invoice_id.slice(0, 8)}
									</RowLink>
								</td>
								<td>{f.actor ?? '—'}</td>
								<td class="mono">{signedAtLabel(f.signed_at)}</td>
								<td class="mono">{f.audit_row_id.slice(0, 8)}</td>
								<td>
									{#if f.verdict === 'invalid'}
										<Badge tone="danger" variant="verdict-invalid">
											{m('audit.verify.verdict.invalid')}
										</Badge>
									{:else}
										<Badge tone="muted" variant="verdict-unsigned">
											{m('audit.verify.verdict.unsigned')}
										</Badge>
									{/if}
								</td>
							</tr>
						{/each}
					{/snippet}
				</DataTable>
			{/if}
		{/if}

		{#if drillInvoice}
			{@const drill = drillInvoice}
			<div
				class="verify-drill"
				data-testid="verify-drill"
				data-invoice-id={drillInvoice.id}
				data-report-for={invoiceReport?.invoice_id ?? ''}
			>
				<h3>{m('audit.verify.drillTitle', { invoice: drillInvoice.label })}</h3>
				{#if drillLoading}
					<p class="verify-state">{m('audit.verify.running')}</p>
				{:else if drillError}
					<LoadError
						message={drillError}
						onretry={() => drillIntoInvoice(drill.id, drill.label)}
						testId="verify-drill-error"
					/>
				{:else if invoiceReport}
					{#if !invoiceReport.signing_configured}
						<p class="verify-notice">{m('audit.verify.notConfigured')}</p>
					{/if}
					<DataTable
						columns={INVOICE_VERIFY_COLUMNS}
						isEmpty={invoiceApprovals.length === 0}
						empty={m('audit.verify.noApprovals')}
					>
						{#snippet body()}
							{#each invoiceApprovals as a (a.audit_row_id)}
								<tr data-testid="verify-approval">
									<td class="mono">{signedAtLabel(a.signed_at)}</td>
									<td>{a.actor ?? '—'}</td>
									<td class="mono">{a.audit_row_id.slice(0, 8)}</td>
									<td>
										{#if !a.signed}
											<Badge tone="muted" variant="verdict-unsigned">
												{m('audit.verify.verdict.unsigned')}
											</Badge>
										{:else if a.valid}
											<Badge tone="success" variant="verdict-valid">
												{m('audit.verify.verdict.valid')}
											</Badge>
										{:else}
											<Badge tone="danger" variant="verdict-invalid">
												{m('audit.verify.verdict.invalid')}
											</Badge>
										{/if}
									</td>
								</tr>
							{/each}
						{/snippet}
					</DataTable>
				{/if}
			</div>
		{/if}
	</section>
	{/if}
</PageHeader>

<style>
	.entity-id {
		font-size: 0.78rem;
		overflow-wrap: anywhere;
		user-select: all;
	}

	.audit-controls {
		display: flex;
		align-items: flex-end;
		gap: 16px;
		flex-wrap: wrap;
		margin-bottom: 8px;
	}

	.audit-controls label {
		display: flex;
		flex-direction: column;
		gap: 4px;
		font-size: 0.85em;
		color: var(--text-muted);
	}

	.audit-controls input {
		padding: 7px 10px;
		border: 1px solid var(--border);
		border-radius: 6px;
		background: var(--surface);
		color: var(--text);
		font-size: 0.95rem;
	}

	.invoice-input input {
		min-width: 320px;
	}

	.audit-views {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 8px;
	}

	/* The active mode's fields: a row of their own inside the controls row,
	   so the tabpanel wraps exactly the inputs the selected tab governs. */
	.mode-fields {
		display: flex;
		align-items: flex-end;
		gap: 16px;
		flex-wrap: wrap;
	}

	/* The trail is `fixed` (DataTable's `fixed`), so its columns hold from
	   first paint instead of re-flowing against each run's rows. Widths are
	   sized to the six locales, measured with the header's own font metrics
	   (frontend/docs/ui-patterns.md § Data tables): pt-BR "QUANDO" and
	   "ENTIDADE", de "AKTEUR" — and to the cells, which wrap: a seconds
	   timestamp, an entity type with its short id, an actor's name. Action
	   and Changes take the rest; the `min-width` keeps them readable, past
	   which the table scrolls inside its region. */
	.audit-trail {
		min-width: 0;
	}
	.audit-trail :global(.grid-container) {
		height: 28rem;
		overflow-y: auto;
	}
	.audit-trail :global(table) { min-width: 1000px; }
	.audit-trail :global(th.col-when) { width: 190px; }
	.audit-trail :global(th.col-entity) { width: 200px; }
	.audit-trail :global(th.col-actor) { width: 200px; }
	.audit-trail :global(td) {
		overflow-wrap: anywhere;
	}

	.audit-error {
		color: var(--danger);
		margin: 0 0 8px;
	}

	.audit-denied {
		color: var(--text-muted);
		padding: 24px;
		text-align: center;
	}

	.cell-changes {
		list-style: none;
		margin: 0;
		padding: 0;
		display: flex;
		flex-direction: column;
		gap: 2px;
		font-size: 0.85em;
	}

	.cf {
		font-weight: 600;
		color: var(--text-muted);
	}

	.co {
		text-decoration: line-through;
		color: var(--text-muted);
	}

	.cn {
		color: var(--text);
		font-weight: 500;
	}

	.muted {
		color: var(--text-muted);
	}

	.action-label {
		display: block;
	}

	.action-token {
		display: block;
		font-size: 0.8em;
		color: var(--text-muted);
		overflow-wrap: anywhere;
	}
	.via-partner {
		display: block;
		font-size: 0.85em;
	}

	/* --- Approval-signature verification panel --- */
	.verify-panel {
		margin-top: 32px;
		padding-top: 24px;
		border-top: 1px solid var(--border);
		display: flex;
		flex-direction: column;
		gap: 12px;
	}

	.verify-panel h2 {
		margin: 0;
		font-size: 1.1rem;
	}

	.verify-panel h3 {
		margin: 0;
		font-size: 0.95rem;
	}

	.verify-intro,
	.verify-legend {
		margin: 0;
		color: var(--text-muted);
		font-size: 0.85rem;
		max-width: 900px;
	}

	/* The "signing is off" explanation. Warning-toned, never danger-toned:
	   an unconfigured key is a deployment fact, not a forensic finding. */
	.verify-notice {
		margin: 0;
		padding: 10px 12px;
		border-radius: 6px;
		background: var(--warning-tint);
		color: var(--warning-on-tint);
		font-size: 0.85rem;
		max-width: 900px;
	}

	.verify-clean {
		margin: 0;
		padding: 10px 12px;
		border-radius: 6px;
		background: var(--success-tint);
		color: var(--success-on-tint);
		font-size: 0.9rem;
		max-width: 900px;
	}

	.verify-state {
		margin: 0;
		color: var(--text-muted);
		font-size: 0.85rem;
	}

	.verify-drill {
		display: flex;
		flex-direction: column;
		gap: 10px;
	}
</style>
