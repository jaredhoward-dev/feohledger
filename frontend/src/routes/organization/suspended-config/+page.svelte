<script lang="ts">
	// Settings suspended because a partner's team member who last wrote them
	// left the partner, or the partner stopped managing this workspace
	// (decisions §703). Each works as if it were not configured until the
	// workspace's owner or one of its own admins confirms it again here
	// (`POST /api/organization/suspended-config/{id}/confirm`, second factor
	// through the root step-up prompt), or discards it instead (`…/discard`).
	// Each choice opens a dialog naming the setting, what it points at, who
	// last changed it and why it was paused. `/me` is reread after each so the
	// banner's count follows. A payment control such a person set is listed for
	// review instead (decisions §948): it stays in force, is confirmed the same
	// way and is never discarded here.
	import PageHeader from '#lib/components/ui/PageHeader.svelte';
	import LoadingState from '#lib/components/ui/LoadingState.svelte';
	import LoadError from '#lib/components/ui/LoadError.svelte';
	import EmptyState from '#lib/components/ui/EmptyState.svelte';
	import RowAction from '#lib/components/ui/RowAction.svelte';
	import Modal from '#lib/components/ui/Modal.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import {
		discardSuspendedConfig,
		listSuspendedConfig,
		reconfirmSuspendedConfig,
		type ControlRail,
		type SuspendedConfigItem,
		type SuspendedConfigKind,
		type SuspendedConfigList
	} from '#lib/api/suspendedConfig.ts';
	import { auth } from '#lib/stores/auth.svelte.ts';
	import { isStepUpCancelled } from '#lib/utils/sensitiveStepUp.ts';
	import { apiErrorMessage } from '#lib/utils/apiError.ts';
	import { formatMoney } from '#lib/utils/money.ts';
	import { formatDate } from '#lib/utils/time.ts';
	import { currentLocale, m } from '#lib/i18n/store.svelte.ts';
	import type { MessageKey } from '#lib/i18n/messages.ts';
	import { onMount } from 'svelte';

	const KIND_LABEL: Record<SuspendedConfigKind, MessageKey> = {
		sso: 'org.suspendedConfig.kind.sso',
		credential: 'org.suspendedConfig.kind.credential',
		webhook: 'org.suspendedConfig.kind.webhook',
		custom_domain: 'org.suspendedConfig.kind.customDomain',
		email_intake: 'org.suspendedConfig.kind.emailIntake',
		control: 'org.suspendedConfig.kind.control'
	};

	/** A control's name by its key, or by the part before the row's id. */
	const CONTROL_LABEL: Record<string, MessageKey> = {
		cfo_approval_above: 'org.suspendedConfig.control.cfoApproval',
		exception_segregation: 'org.suspendedConfig.control.exceptionSegregation',
		run_segregation: 'org.suspendedConfig.control.runSegregation',
		payment_rail: 'org.suspendedConfig.control.paymentRail',
		originating_account: 'org.suspendedConfig.control.originatingAccount',
		bank_change_check: 'org.fraud.bankChange',
		bank_change_role: 'org.suspendedConfig.control.bankChangeRole',
		workflow: 'org.suspendedConfig.control.workflow',
		experiment: 'org.suspendedConfig.control.experiment'
	};

	const controlName = (item: SuspendedConfigItem) => item.item_key.split(':')[0];

	function settingLabel(item: SuspendedConfigItem): MessageKey {
		return (item.kind === 'control' && CONTROL_LABEL[controlName(item)]) || KIND_LABEL[item.kind];
	}

	/** Where a control with no value of its own to show is read. */
	function controlHref(item: SuspendedConfigItem): string | null {
		if (item.kind !== 'control') return null;
		const [name, id] = item.item_key.split(':');
		if (name === 'workflow') return `/workflows/${id}`;
		return name === 'experiment' ? '/experiments' : null;
	}

	function controlValue(item: SuspendedConfigItem): string {
		if (item.target === 'on') return m('org.suspendedConfig.control.on');
		if (item.target === 'off') return m('org.suspendedConfig.control.off');
		if (item.amount) return formatMoney(item.amount, { currency: item.currency ?? null });
		if (item.rails?.length) return item.rails.map(railText).join('; ');
		return item.target ?? m('org.suspendedConfig.control.notSet');
	}

	/** Provider names are proper nouns: the same in every language. */
	const PROVIDER_NAME: Record<string, string> = {
		modern_treasury: 'Modern Treasury',
		stripe_treasury: 'Stripe Treasury',
		increase: 'Increase',
		column: 'Column',
		dwolla: 'Dwolla',
		checkeeper: 'Checkeeper',
		lithic: 'Lithic',
		nium: 'Nium'
	};
	const regionNames = $derived(new Intl.DisplayNames([currentLocale()], { type: 'region' }));

	function regionName(code: string): string {
		try {
			return regionNames.of(code) ?? code;
		} catch {
			return code; // stored text that is no country code
		}
	}

	/** One rail in words: who sends it, in which environment, and how. */
	function railText(rail: ControlRail): string {
		const provider = !rail.provider
			? m('org.suspendedConfig.control.providerUnset')
			: rail.provider === 'mock'
				? m('org.payments.providerMock')
				: (PROVIDER_NAME[rail.provider] ?? rail.provider);
		const facts = [
			rail.provider_auto ? m('org.cards.providerAuto', { provider }) : provider,
			m(rail.environment === 'sandbox' ? 'org.cards.sandboxTesting' : 'org.cards.production')
		];
		if (rail.mode) {
			facts.push(
				m(
					rail.mode === 'record_only'
						? 'org.suspendedConfig.control.modeRecordOnly'
						: 'org.suspendedConfig.control.modeProcessor'
				)
			);
		}
		if (rail.program) {
			facts.push(m(rail.program === 'byok' ? 'org.cards.programByok' : 'org.cards.programPlatform'));
		}
		if (rail.region) facts.push(regionName(rail.region));
		return m('org.suspendedConfig.control.rail', {
			rail: m(rail.rail === 'cards' ? 'org.section.cardsSaved' : 'org.section.paymentsSaved'),
			facts: facts.join(' · ')
		});
	}

	/** The opt-outs that are treated as on until they are confirmed. */
	const HELD_ON: Record<string, { note: MessageKey; confirm: MessageKey }> = {
		exception_segregation: {
			note: 'org.suspendedConfig.control.heldOn',
			confirm: 'org.suspendedConfig.control.heldOnConfirm'
		},
		run_segregation: {
			note: 'org.suspendedConfig.control.runHeldOn',
			confirm: 'org.suspendedConfig.control.runHeldOnConfirm'
		}
	};
	const heldOn = (item: SuspendedConfigItem) =>
		item.flagged === true && item.target === 'off' ? HELD_ON[item.item_key] : undefined;

	const DISCARD_BODY: Partial<Record<SuspendedConfigKind, MessageKey>> = {
		sso: 'org.suspendedConfig.discardBody.sso',
		credential: 'org.suspendedConfig.discardBody.credential',
		webhook: 'org.suspendedConfig.discardBody.webhook',
		custom_domain: 'org.suspendedConfig.discardBody.customDomain',
		email_intake: 'org.suspendedConfig.discardBody.emailIntake'
	};

	const REASON: Record<string, MessageKey> = {
		partner_staff_removed: 'org.suspendedConfig.reason.staffRemoved',
		partner_detached: 'org.suspendedConfig.reason.detached',
		member_ended: 'org.suspendedConfig.reason.memberEnded'
	};

	/** A person as the roster shows them: name and address. */
	function person(name: string | null, email: string | null): string | null {
		if (name && email) return `${name} (${email})`;
		return name || email;
	}

	let data = $state<SuspendedConfigList | null>(null);
	/** The item a dialog is open for, and which choice it asks about. */
	let pending = $state<{ item: SuspendedConfigItem; action: 'confirm' | 'discard' } | null>(null);
	const owner = $derived(data ? person(data.owner_name, data.owner_email) : null);
	/** Paused items first, then the controls to review, then the live ones
	 *  that only need confirming. */
	const groups = $derived(
		data
			? [
					{ state: 'suspended', items: data.items.filter((i) => i.suspended) },
					{ state: 'flagged', items: data.items.filter((i) => !i.suspended && i.flagged) },
					{ state: 'unconfirmed', items: data.items.filter((i) => !i.suspended && !i.flagged) }
				].filter((g) => g.items.length > 0)
			: []
	);
	let loadError = $state('');
	let busyId = $state<string | null>(null);

	async function load() {
		loadError = '';
		try {
			data = await listSuspendedConfig();
		} catch (err) {
			loadError = apiErrorMessage(err, m('org.suspendedConfig.loadFailed'));
		}
	}

	async function decide() {
		if (busyId || !pending) return;
		const { item, action } = pending;
		busyId = item.id;
		try {
			if (action === 'confirm') {
				data = await reconfirmSuspendedConfig(item.id);
				toast(
					m(item.suspended ? 'org.suspendedConfig.confirmed' : 'org.suspendedConfig.adopted'),
					'success'
				);
			} else {
				data = await discardSuspendedConfig(item.id);
				toast(m('org.suspendedConfig.discarded'), 'success');
			}
			pending = null;
			await auth.fetchUser();
		} catch (err) {
			if (!isStepUpCancelled(err)) {
				const fallback =
					action === 'confirm'
						? m('org.suspendedConfig.confirmFailed')
						: m('org.suspendedConfig.discardFailed');
				toast(apiErrorMessage(err, fallback), 'error');
			}
		} finally {
			busyId = null;
		}
	}

	function dialogTitle(p: { item: SuspendedConfigItem; action: 'confirm' | 'discard' }): string {
		const key: MessageKey =
			p.action === 'discard'
				? 'org.suspendedConfig.discardTitle'
				: p.item.suspended
					? 'org.suspendedConfig.confirmTitle'
					: 'org.suspendedConfig.adoptTitle';
		return m(key, { setting: m(settingLabel(p.item)) });
	}

	onMount(load);
</script>

<PageHeader title={m('org.suspendedConfig.heading')}>
	<section class="suspended-config" data-testid="suspended-config">
		{#if !data || data.items.length === 0 || data.items.some((i) => i.suspended)}
			<p class="intro">{m('org.suspendedConfig.intro')}</p>
		{/if}
		{#if data?.deferred_erp_writebacks}
			<p class="hint" role="status" data-testid="suspended-config-deferred-writebacks">
				{m('org.suspendedConfig.deferredErpWritebacks', { n: data.deferred_erp_writebacks })}
			</p>
		{/if}
		{#if loadError}
			<LoadError message={loadError} onretry={load} />
		{:else if !data}
			<LoadingState label={m('org.suspendedConfig.loading')} />
		{:else if data.items.length === 0}
			<EmptyState
				heading={m('org.suspendedConfig.emptyHeading')}
				description={m('org.suspendedConfig.emptyBody')}
				testId="suspended-config-empty"
			/>
		{:else}
			{#if !data.can_confirm}
				<p class="hint" data-testid="suspended-config-cannot-confirm">
					{owner
						? m('org.suspendedConfig.cannotConfirmOwner', { owner })
						: m('org.suspendedConfig.cannotConfirm')}
				</p>
			{/if}
			{#each groups as group (group.state)}
				{#if group.state === 'flagged'}
					<h2 class="group" data-testid="suspended-config-flagged">
						{m('org.suspendedConfig.reviewHeading')}
					</h2>
					<p class="hint">{m('org.suspendedConfig.reviewIntro')}</p>
				{:else if group.state === 'unconfirmed'}
					<h2 class="group" data-testid="suspended-config-unconfirmed">
						{m('org.suspendedConfig.unconfirmedHeading')}
					</h2>
					<p class="hint">{m('org.suspendedConfig.unconfirmedIntro')}</p>
				{/if}
				<ul class="items">
					{#each group.items as item (item.id)}
						{@const held = heldOn(item)}
						<li data-testid="suspended-config-item" data-kind={item.kind}>
							<div>
								<strong>{m(settingLabel(item))}</strong>
								{#if item.label}<span class="label">{item.label}</span>{/if}
								{#if controlHref(item)}
									<div class="sub">
										<a href={controlHref(item)} data-testid="suspended-config-open">
											{m('org.suspendedConfig.control.open')}
										</a>
									</div>
								{:else if item.kind === 'control'}
									<div class="sub target" data-testid="suspended-config-target">
										{m('org.suspendedConfig.control.value', { value: controlValue(item) })}
									</div>
								{:else if item.target}
									<div class="sub target" data-testid="suspended-config-target">
										{m('org.suspendedConfig.target', { target: item.target })}
									</div>
								{/if}
								{#if held}
									<div class="sub" data-testid="suspended-config-held-on">
										{m(held.note)}
									</div>
								{/if}
								{#if person(item.written_by_name, item.written_by_email)}
									<div class="sub" data-testid="suspended-config-writer">
										{m('org.suspendedConfig.writtenBy', {
											name: person(item.written_by_name, item.written_by_email) ?? ''
										})}
									</div>
								{/if}
								{#if item.suspended_at}
									<div class="sub">
										{m('org.suspendedConfig.since', { date: formatDate(item.suspended_at) })}
									</div>
								{/if}
							</div>
							{#if data.can_confirm}
								<div class="actions">
									<RowAction
										busy={busyId === item.id && pending?.action === 'confirm'}
										onclick={() => (pending = { item, action: 'confirm' })}
									>
										{m(item.suspended ? 'org.suspendedConfig.reconfirm' : 'org.suspendedConfig.adopt')}
									</RowAction>
									{#if item.suspended}
										<RowAction
											variant="danger"
											busy={busyId === item.id && pending?.action === 'discard'}
											onclick={() => (pending = { item, action: 'discard' })}
											ariaLabel={m('common.rowActionAria', { action: m('org.suspendedConfig.discard'), name: item.label ?? item.target ?? item.kind })}
										>
											{m('org.suspendedConfig.discard')}
										</RowAction>
									{/if}
								</div>
							{/if}
						</li>
					{/each}
				</ul>
			{/each}
		{/if}
	</section>
</PageHeader>

<Modal
	open={pending !== null}
	ariaLabel={pending
		? dialogTitle(pending)
		: ''}
	title={pending
		? dialogTitle(pending)
		: ''}
	width="sm"
	onclose={() => {
		if (!busyId) pending = null;
	}}
>
	{#if pending}
		{@const item = pending.item}
		<div data-testid="suspended-config-dialog" data-action={pending.action}>
			<dl class="facts">
				<dt>{m('org.suspendedConfig.fact.setting')}</dt>
				<dd>{m(settingLabel(item))}{#if item.label && item.label !== item.target} ({item.label}){/if}</dd>
				{#if item.kind === 'control' && !controlHref(item)}
					<dt>{m('org.suspendedConfig.control.fact')}</dt>
					<dd class="target" data-testid="suspended-config-dialog-target">{controlValue(item)}</dd>
				{:else if item.target}
					<dt>{m('org.suspendedConfig.fact.target')}</dt>
					<dd class="target" data-testid="suspended-config-dialog-target">{item.target}</dd>
				{/if}
				<dt>{m('org.suspendedConfig.fact.writer')}</dt>
				<dd data-testid="suspended-config-dialog-writer">
					{person(item.written_by_name, item.written_by_email) ??
						m('org.suspendedConfig.fact.writerUnknown')}
				</dd>
				{#if item.suspended || item.flagged}
					<dt>
						{m(item.suspended ? 'org.suspendedConfig.fact.reason' : 'org.suspendedConfig.control.reason')}
					</dt>
					<dd data-testid="suspended-config-dialog-reason">
						{m(REASON[item.reason ?? ''] ?? 'org.suspendedConfig.reason.other')}
					</dd>
				{/if}
			</dl>
			{#if pending.action === 'confirm'}
				<p class="modal-hint">
					{m(
						item.suspended
							? 'org.suspendedConfig.confirmBody'
							: (heldOn(item)?.confirm ?? 'org.suspendedConfig.adoptBody')
					)}
				</p>
				{#if item.kind === 'sso'}
					<p class="warning" role="alert" data-testid="suspended-config-sso-warning">
						{m('org.suspendedConfig.confirmSsoWarning')}
					</p>
				{/if}
				{#if item.kind === 'webhook'}
					<p class="modal-hint" data-testid="suspended-config-webhook-note">
						{m('org.suspendedConfig.confirmWebhookNote')}
					</p>
				{/if}
			{:else}
				<p class="modal-hint" data-testid="suspended-config-discard-body">
					{m(DISCARD_BODY[item.kind] ?? 'org.suspendedConfig.discard')}
				</p>
			{/if}
			<div class="modal-footer">
				<button
					type="button"
					class="btn-cancel"
					disabled={busyId !== null}
					onclick={() => (pending = null)}>{m('common.cancel')}</button
				>
				<button
					type="button"
					class={pending.action === 'confirm' ? 'btn-primary' : 'btn-danger'}
					disabled={busyId !== null}
					data-testid="suspended-config-dialog-submit"
					onclick={decide}
				>
					{pending.action === 'discard'
						? m('org.suspendedConfig.discardAction')
						: m(item.suspended ? 'org.suspendedConfig.confirmAction' : 'org.suspendedConfig.adopt')}
				</button>
			</div>
		</div>
	{/if}
</Modal>

<style>
	.intro,
	.hint {
		margin: 0 0 1rem;
		color: var(--text-muted);
	}

	.items {
		list-style: none;
		margin: 0;
		padding: 0;
		display: flex;
		flex-direction: column;
		gap: 0.5rem;
	}

	.items li {
		display: flex;
		justify-content: space-between;
		align-items: center;
		gap: 1rem;
		padding: 0.75rem 1rem;
		border: 1px solid var(--border);
		border-radius: 6px;
		background: var(--surface);
	}

	.group {
		margin: 1.5rem 0 0.25rem;
		font-size: 1rem;
	}

	.label {
		margin-left: 0.5rem;
		overflow-wrap: anywhere;
	}

	.sub {
		font-size: 0.85rem;
		color: var(--text-muted);
	}

	.target {
		overflow-wrap: anywhere;
	}

	.actions {
		display: flex;
		gap: 0.5rem;
		flex-shrink: 0;
	}

	.facts {
		display: grid;
		grid-template-columns: max-content 1fr;
		gap: 0.25rem 0.75rem;
		margin: 0 0 1rem;
	}

	.facts dt {
		color: var(--text-muted);
	}

	.facts dd {
		margin: 0;
		overflow-wrap: anywhere;
	}

	.warning {
		margin: 0 0 1rem;
		padding: 0.5rem 0.75rem;
		border-left: 3px solid var(--danger);
		background: var(--surface);
	}
</style>
