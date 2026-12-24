<script lang="ts">
	/**
	 * Organization → Close-readiness threshold (decisions §919).
	 *
	 * The workspace's own figure for the vendor-statements close-readiness
	 * check (`settings.close_readiness`), through its one audited writer,
	 * `PUT /api/organization/close-materiality`. A figure is entered in the
	 * reporting currency, which the label names and the save sends, so one
	 * typed on a stale page is refused rather than read in another currency. A
	 * figure set before the reporting currency changed is stated in its own
	 * currency and never offered for editing as if it were in the new one.
	 *
	 * Clearing is its own button: an emptied field is not a request to go back
	 * to the default. Admin-only: `readOnly` renders the notice, reads nothing.
	 */
	import { tick } from 'svelte';
	import OrgSettingPanel from '#lib/components/organization/OrgSettingPanel.svelte';
	import MoneyInput from '#lib/components/ui/MoneyInput.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { getCloseMateriality, saveCloseMateriality } from '#lib/api/orgControls.ts';
	import type { CloseMaterialitySetting } from '#lib/types/orgControls.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { errorMessage } from '#lib/utils/apiError.ts';
	import { formatMoney } from '#lib/utils/money.ts';

	let {
		readOnly,
		userLoaded
	}: {
		/** The caller is not an admin: render the notice, read nothing. */
		readOnly: boolean;
		/** `/auth/me` has resolved, so `readOnly` is final. */
		userLoaded: boolean;
	} = $props();

	const uid = $props.id();

	let stored = $state<CloseMaterialitySetting | null>(null);
	/** The exact text typed, never a float. */
	let figure = $state('');
	let error = $state<string | null>(null);
	let loading = $state(false);
	let loadFailed = $state(false);
	let saving = $state(false);
	let requested = false;

	const currency = $derived(stored?.reporting_currency ?? '');
	const editable = $derived(
		stored?.materiality && stored.currency === currency ? stored.materiality : ''
	);

	function adopt(res: CloseMaterialitySetting) {
		stored = res;
		figure = editable;
		error = null;
	}

	async function load() {
		loading = true;
		loadFailed = false;
		try {
			adopt(await getCloseMateriality());
		} catch {
			loadFailed = true;
		} finally {
			loading = false;
		}
	}

	$effect(() => {
		if (requested || !userLoaded || readOnly) return;
		requested = true;
		void load();
	});

	async function put(next: Parameters<typeof saveCloseMateriality>[0]) {
		saving = true;
		error = null;
		try {
			adopt(await saveCloseMateriality(next));
			toast(m(next ? 'org.closeMateriality.saved' : 'org.closeMateriality.cleared'), 'success');
		} catch (err) {
			error = errorMessage(err, m('org.toast.saveFailed'));
			toast(error, 'error');
		} finally {
			saving = false;
		}
	}

	function submit(e: SubmitEvent) {
		e.preventDefault();
		if (saving || !figure) return;
		void put({ materiality: figure, currency });
	}

	async function clear() {
		await put(null);
		// The button goes away with the figure; keep the keyboard in the form.
		await tick();
		if (!stored?.materiality) document.getElementById(`${uid}-figure`)?.focus();
	}
</script>

<OrgSettingPanel
	title={m('org.section.closeMateriality')}
	intro={m('org.closeMateriality.intro')}
	testId="close-materiality"
	{readOnly}
	loading={loading || (stored === null && !loadFailed)}
	{loadFailed}
	loadFailedMessage={m('org.closeMateriality.loadFailed')}
	onretry={load}
>
	{#if stored}
		<div id="{uid}-state" data-testid="close-materiality-state">
			{#if stored.materiality && stored.currency !== currency}
				<p>
					{m('org.closeMateriality.otherCurrency', {
						amount: formatMoney(stored.materiality, { currency: stored.currency }),
						currency: currency || '—'
					})}
				</p>
			{:else if currency}
				<p>
					{m(
						stored.materiality ? 'org.closeMateriality.usingOwn' : 'org.closeMateriality.usingDefault',
						{ amount: formatMoney(stored.platform_default, { currency }) }
					)}
				</p>
			{/if}
			{#if !currency}
				<p data-testid="close-materiality-no-currency">{m('org.closeMateriality.noCurrency')}</p>
			{/if}
		</div>
		{#if currency}
			<form id="{uid}-form" onsubmit={submit}>
				<label for="{uid}-figure">{m('org.closeMateriality.field', { currency })}</label>
				<MoneyInput
					id="{uid}-figure"
					{currency}
					value={figure}
					oninput={(e) => (figure = e.currentTarget.value)}
					min="0"
					max="999999999999999"
					disabled={saving}
					{error}
					describedBy="{uid}-state"
					testid="close-materiality-figure"
				/>
			</form>
		{/if}
	{/if}
	{#snippet footer()}
		<button
			type="submit"
			form="{uid}-form"
			class="btn-primary"
			disabled={saving || !figure || figure === editable}
			data-testid="close-materiality-save"
		>
			{saving ? m('org.common.saving') : m('org.closeMateriality.save')}
		</button>
		{#if stored?.materiality}
			<button
				type="button"
				class="btn-secondary"
				disabled={saving}
				onclick={clear}
				data-testid="close-materiality-clear"
			>
				{m('org.closeMateriality.useDefault')}
			</button>
		{/if}
	{/snippet}
</OrgSettingPanel>

<style>
	p {
		margin: 0 0 12px;
		font-size: 0.85rem;
		color: var(--text);
	}

	label {
		display: block;
		margin-bottom: 4px;
		font-size: 0.82rem;
		font-weight: 500;
		color: var(--text-muted);
	}

	form :global(input.money-input) {
		width: 100%;
		max-width: 240px;
		box-sizing: border-box;
		padding: 8px 10px;
		border: 1px solid var(--border);
		border-radius: 4px;
		background: var(--bg);
		color: var(--text);
		font: inherit;
		font-size: 0.88rem;
	}
</style>
