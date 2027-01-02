<script lang="ts">
	import { onMount } from 'svelte';
	import type { Catalog, PunchoutSession, PunchoutSessionSummary } from '#lib/types/catalog.ts';
	import HelpTip from '#lib/components/help/HelpTip.svelte';
	import {
		punchoutStatusLabelKey,
		punchoutStatusTone,
		resumablePunchoutSessions,
		supplierPageUrl
	} from '#lib/types/catalog.ts';
	import { auth } from '#lib/stores/auth.svelte.ts';
	import Badge from '#lib/components/ui/Badge.svelte';
	import LoadError from '#lib/components/ui/LoadError.svelte';
	import Modal from '#lib/components/ui/Modal.svelte';
	import Money from '#lib/components/ui/Money.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { refusalText } from '#lib/api/actionVerdicts.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { createRequestSequencer } from '#lib/utils/requestSequence.ts';
	import {
		startPunchout,
		getPunchoutSession,
		convertPunchoutSession,
		discardPunchoutSession,
		listOpenPunchoutSessions
	} from '#lib/api/catalogs.ts';
	import PunchoutResumeList from './PunchoutResumeList.svelte';
	import PunchoutTestPanel from './PunchoutTestPanel.svelte';

	let {
		catalog,
		onclose,
		onconverted
	}: {
		catalog: Catalog;
		onclose: () => void;
		// Called with the new requisition id once the cart is converted.
		onconverted: (requisitionId: string) => void;
	} = $props();

	// Buyers (admin / ap_manager / ap_clerk) may start + convert; cfo is read-only.
	const canAct = $derived(auth.hasAnyRole('admin', 'ap_manager', 'ap_clerk'));
	// The API refuses a new session on an inactive catalog; one already open is
	// still finished here (decisions §999).
	const canStart = $derived(canAct && catalog.is_active);

	let session = $state<PunchoutSession | null>(null);
	let starting = $state(false);
	let refreshing = $state(false);
	let converting = $state(false);

	// The panel holds only a session it started or was handed, so on opening it
	// asks for the ones this buyer left open on the catalog and offers a way
	// back into each (decisions §939). A returned cart is converted from there.
	let openSessions = $state<PunchoutSessionSummary[]>([]);
	let openSessionsFailed = $state(false);
	let openingId = $state<string | null>(null);

	async function loadOpenSessions() {
		openSessionsFailed = false;
		try {
			openSessions = resumablePunchoutSessions(await listOpenPunchoutSessions(catalog.id));
		} catch {
			openSessionsFailed = true;
		}
	}
	onMount(loadOpenSessions);

	// The same read a started session gets, so a session that has waited says
	// so on opening and the one timed re-read below covers it too (§916).
	async function resume(sessionId: string) {
		openingId = sessionId;
		try {
			session = await getPunchoutSession(sessionId);
		} catch (err) {
			toast(err instanceof Error ? err.message : m('catalogs.punchout.toast.resumeFailed'), 'error');
		} finally {
			openingId = null;
		}
	}

	// A session the buyer no longer wants is discarded from its row (decisions
	// §970): asked twice, then gone from the list. A refusal means the list is
	// stale (converted in another tab, or expired since), so it is read again.
	let confirmingId = $state<string | null>(null);
	let discardingId = $state<string | null>(null);

	async function discard(sessionId: string) {
		discardingId = sessionId;
		try {
			await discardPunchoutSession(sessionId);
			openSessions = openSessions.filter((s) => s.id !== sessionId);
			toast(m('catalogs.punchout.toast.discarded'), 'success');
		} catch (err) {
			toast(err instanceof Error ? err.message : m('catalogs.punchout.toast.discardFailed'), 'error');
			await loadOpenSessions();
		} finally {
			discardingId = null;
			confirmingId = null;
		}
	}

	// A return that is not verified writes nothing to the session (decisions
	// §913), so once the session has waited the panel says what to check. The
	// server decides when (`cart_overdue`) and says how long that is away; the
	// panel reads the session once more then, and never again by itself (§916).
	// A Refresh in between brings a newer answer, which re-times the read.
	const reads = createRequestSequencer();
	let rechecked = false;
	$effect(() => {
		const wait = session?.cart_overdue_in_seconds;
		if (wait == null || rechecked) return;
		const timer = setTimeout(recheck, wait * 1000);
		return () => clearTimeout(timer);
	});

	async function recheck() {
		if (!session) return;
		rechecked = true;
		const read = reads.start();
		try {
			const fresh = await getPunchoutSession(session.id);
			if (reads.canCommit(read)) session = fresh;
		} catch {
			// Nobody asked for this read; the Refresh button stays.
		}
	}

	// The session status is a message key, not an English literal — an
	// unrecognised value from the API renders raw rather than blank.
	const statusLabel = (s: string) => {
		const key = punchoutStatusLabelKey(s);
		return key ? m(key) : s;
	};

	const startUrl = $derived(supplierPageUrl(session?.start_url));

	const returned = $derived(session?.status === 'returned');
	const converted = $derived(session?.status === 'converted');
	// Discarded or expired (decisions §970): the return route drops a cart sent
	// from it, so the panel says so and offers a new start where the supplier
	// link and Refresh were (§999).
	const closed = $derived(session?.status === 'cancelled' || session?.status === 'expired');

	async function start() {
		starting = true;
		try {
			const res = await startPunchout(catalog.id);
			// Pull the full session so the modal can render the cart once it returns.
			const fresh = await getPunchoutSession(res.session_id);
			// A read of the session this one replaces must not land on it, and the
			// one timed re-read is owed to the new session too.
			reads.supersedeInFlight();
			rechecked = false;
			session = fresh;
			// Open the supplier start page in a new tab — the buyer shops there.
			const url = supplierPageUrl(res.start_url);
			if (url) window.open(url, '_blank', 'noopener');
		} catch (err) {
			toast(err instanceof Error ? err.message : m('catalogs.punchout.toast.startFailed'), 'error');
		} finally {
			starting = false;
		}
	}

	async function refresh() {
		if (!session) return;
		refreshing = true;
		try {
			const read = reads.start();
			const fresh = await getPunchoutSession(session.id);
			if (!reads.canCommit(read)) return;
			session = fresh;
			// A refused cart is stated in the panel; "no cart yet" would be untrue.
			// So is the note for a session that has waited.
			if (!session.cart_refusal && !returned && !converted && !closed && !session.cart_overdue) {
				toast(m('catalogs.punchout.toast.noCartYet'), 'info');
			}
		} catch (err) {
			toast(err instanceof Error ? err.message : m('catalogs.punchout.toast.refreshFailed'), 'error');
		} finally {
			refreshing = false;
		}
	}

	async function convert() {
		if (!session) return;
		converting = true;
		try {
			const res = await convertPunchoutSession(session.id);
			session = await getPunchoutSession(session.id);
			toast(
				res.created
					? m('catalogs.punchout.toast.converted', { number: res.requisition_number })
					: m('catalogs.punchout.toast.alreadyConverted', { number: res.requisition_number }),
				'success'
			);
			onconverted(res.requisition_id);
		} catch (err) {
			toast(err instanceof Error ? err.message : m('catalogs.punchout.toast.convertFailed'), 'error');
		} finally {
			converting = false;
		}
	}
</script>

{#snippet startButton()}
	<button class="btn-primary" onclick={start} disabled={starting || openingId !== null}>
		{starting ? m('catalogs.punchout.starting') : m('catalogs.punchout.start')}
	</button>
{/snippet}

<Modal open ariaLabel={m('catalogs.punchout.aria')} title={m('catalogs.punchout.title', { name: catalog.name })} width="md" {onclose}>
	<div class="punchout-body">
		{#if !session}
			<p class="muted">
				{m('catalogs.punchout.intro')}
				<HelpTip term="punch-out" />
			</p>
			{#if canStart}
				{@render startButton()}
			{:else}
				<p class="muted" data-testid="punchout-cannot-start">
					{canAct ? m('catalogs.punchout.inactive') : m('catalogs.punchout.noRole')}
				</p>
			{/if}
			{#if openSessionsFailed}
				<LoadError
					message={m('catalogs.punchout.resume.loadFailed')}
					onretry={loadOpenSessions}
					testId="punchout-resume-error"
				/>
			{:else if openSessions.length > 0}
				<PunchoutResumeList
					sessions={openSessions}
					{openingId}
					{confirmingId}
					{discardingId}
					busy={starting}
					onresume={resume}
					onaskdiscard={(id) => (confirmingId = id)}
					onkeep={() => (confirmingId = null)}
					ondiscard={discard}
				/>
			{/if}
			{#if auth.hasAnyRole('admin')}
				<PunchoutTestPanel catalogId={catalog.id} />
			{/if}
		{:else}
			<!-- The live region is here before the note is, so the note is
			     announced when it appears, and only then. -->
			<div role="status">
				<div class="status-row">
					<span class="label">{m('catalogs.punchout.status')}</span>
					<Badge tone={punchoutStatusTone(session.status)} variant={session.status}>
						{statusLabel(session.status)}
					</Badge>
				</div>
				{#if session.cart_overdue}
					<p class="cart-overdue" data-testid="punchout-cart-overdue">
						{m('catalogs.punchout.cartNotArrived')}
					</p>
				{/if}
				{#if closed}
					<p class="session-closed" data-testid="punchout-session-closed">
						{canAct && !catalog.is_active
							? m('catalogs.punchout.inactive')
							: m('catalogs.punchout.sessionClosed')}
					</p>
				{/if}
			</div>

			{#if session.cart_refusal}
				<p class="cart-refusal" role="alert" data-testid="punchout-cart-refusal">
					{refusalText(session.cart_refusal, m)}
				</p>
			{/if}

			{#if startUrl && !converted && !closed}
				<p class="muted">
					{m('catalogs.punchout.shoppingPrompt')}
					<a href={startUrl} target="_blank" rel="noopener">{m('catalogs.punchout.reopen')}</a>.
				</p>
			{/if}

			{#if !returned && !converted && !closed}
				<button class="btn-secondary" onclick={refresh} disabled={refreshing}>
					{refreshing ? m('catalogs.punchout.checking') : m('catalogs.punchout.refresh')}
				</button>
			{:else if closed && canStart}
				{@render startButton()}
			{/if}

			{#if (returned || converted) && session.cart_items.length > 0}
				<table class="cart">
					<thead>
						<tr>
							<th>{m('catalogs.punchout.col.item')}</th>
							<th class="right">{m('catalogs.punchout.col.qty')}</th>
							<th class="right">{m('catalogs.punchout.col.unitPrice')}</th>
						</tr>
					</thead>
					<tbody>
						{#each session.cart_items as it, i (i)}
							<tr>
								<td>{it.description}{#if it.sku}<span class="sku"> · {it.sku}</span>{/if}</td>
								<td class="right">{it.quantity ?? '—'}</td>
								<td class="right">
									{#if it.unit_price != null}
										<Money amount={it.unit_price} currency={it.currency} />
									{:else}—{/if}
								</td>
							</tr>
						{/each}
					</tbody>
					<tfoot>
						<tr>
							<td colspan="2" class="right"><strong>{m('catalogs.punchout.cartTotal')}</strong></td>
							<td class="right">
								<strong><Money amount={session.cart_total} currency={session.currency} /></strong>
							</td>
						</tr>
					</tfoot>
				</table>
			{/if}

			{#if converted && session.converted_requisition_id}
				<p class="muted">{m('catalogs.punchout.convertedNote')}</p>
			{/if}
		{/if}

		<div class="modal-footer">
			<button type="button" class="btn-cancel" onclick={onclose}>{m('catalogs.punchout.close')}</button>
			{#if returned && canAct}
				<button type="button" class="btn-primary" onclick={convert} disabled={converting}>
					{converting ? m('catalogs.punchout.converting') : m('catalogs.punchout.convert')}
				</button>
			{/if}
		</div>
	</div>
</Modal>

<style>
	.punchout-body {
		display: flex;
		flex-direction: column;
		gap: 12px;
	}
	.muted {
		color: var(--text-muted);
		font-size: 0.86rem;
		margin: 0;
	}
	.cart-refusal {
		margin: 0;
		font-size: 0.86rem;
		color: var(--danger);
	}
	.cart-overdue,
	.session-closed {
		margin: 12px 0 0;
		font-size: 0.86rem;
		color: var(--text);
	}
	.status-row {
		display: flex;
		align-items: center;
		gap: 10px;
	}
	.label {
		font-size: 0.78rem;
		text-transform: uppercase;
		letter-spacing: 0.03em;
		color: var(--text-muted);
	}
	/* The session pill is `<Badge>` now — the grey base plus its two tinted
	   variants were a third spelling of tones the palette already names. The
	   tone per status lives beside the labels in `types/catalog`; `.status-row`
	   above still owns the placement. */
	.cart {
		width: 100%;
		border-collapse: collapse;
		font-size: 0.86rem;
	}
	.cart th,
	.cart td {
		padding: 6px 8px;
		border-bottom: 1px solid var(--border);
		text-align: left;
	}
	.cart .right {
		text-align: right;
	}
	.cart .sku {
		color: var(--text-muted);
	}
</style>
