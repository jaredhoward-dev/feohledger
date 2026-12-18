<script lang="ts">
	import MoneyInput from '#lib/components/ui/MoneyInput.svelte';
	import CurrencyInput from '#lib/components/ui/CurrencyInput.svelte';
	import { orgCurrency } from '#lib/stores/orgSettings.svelte.ts';
	import HelpTip from '#lib/components/help/HelpTip.svelte';
	import type {
		Contract,
		ContractType,
		ContractLineItemInput
	} from '#lib/types/contract.ts';
	import {
		CONTRACT_TYPES,
		CONTRACT_TYPE_LABEL_KEYS,
		contractCurrencyField,
		contractStatusLabelKey,
		contractUpdateBody,
		STATUS_TONES
	} from '#lib/types/contract.ts';
	import { currencyCodeProblem } from '#lib/utils/currencyCode.ts';
	import { auth } from '#lib/stores/auth.svelte.ts';
	import { isAllowed, refusalText, ROLE_NOT_PERMITTED } from '#lib/api/actionVerdicts.ts';
	import Badge from '#lib/components/ui/Badge.svelte';
	import Modal from '#lib/components/ui/Modal.svelte';
	import Money from '#lib/components/ui/Money.svelte';
	import VendorPicker from '#lib/components/ui/VendorPicker.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { ApiError } from '#lib/api.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { formatCount } from '#lib/utils/count.ts';
	import { type MoneyAmount } from '#lib/utils/money.ts';
	import { isMoneyInput } from '#lib/utils/moneyInput.ts';
	import {
		createContract,
		updateContract,
		uploadContractFile,
		fetchContractFile,
		activateContract,
		terminateContract,
		cancelContract,
		renewContract,
		createPoFromContract
	} from '#lib/api/contracts.ts';

	let {
		contract,
		onclose,
		onsaved
	}: {
		// null → create mode; a Contract → detail/edit mode.
		contract: Contract | null;
		onclose: () => void;
		onsaved: (c: Contract) => void;
	} = $props();

	const isCreate = $derived(contract === null);
	// create/update/lifecycle/upload/create-po = admin/ap_manager.
	const canEdit = $derived(auth.isManager);

	// --- Editable fields (seeded from the contract snapshot in edit mode) ---
	/* eslint-disable svelte/state-referenced-locally -- modal receives a snapshot */
	let contract_number = $state(contract?.contract_number ?? '');
	let vendor_id = $state(contract?.vendor_id ?? '');
	let title = $state(contract?.title ?? '');
	let description = $state(contract?.description ?? '');
	let contract_type = $state<ContractType>(contract?.contract_type ?? 'service');
	// Blank, never a literal default: `CurrencyInput` fills a new contract's
	// field from the org currency (`preferred`). An existing record opens on its
	// own code — or on none, when it states none: marked touched so the field
	// is never filled with a code the contract does not hold (decisions §160).
	let currency = $state(contract?.currency ?? '');
	let currencyTouched = $state(contract !== null);
	$effect(() => {
		void orgCurrency.ensureLoaded();
	});
	let total_value = $state<string | null>(moneyText(contract?.total_value));
	let spend_limit = $state<string | null>(moneyText(contract?.spend_limit));
	let not_to_exceed = $state(contract?.not_to_exceed ?? false);
	let start_date = $state(contract?.start_date ?? '');
	let end_date = $state(contract?.end_date ?? '');
	let signed_date = $state(contract?.signed_date ?? '');
	let auto_renew = $state(contract?.auto_renew ?? false);
	let renewal_term_months = $state<number | null>(contract?.renewal_term_months ?? null);
	let renewal_notice_days = $state<number>(contract?.renewal_notice_days ?? 30);
	let payment_terms = $state(contract?.payment_terms ?? '');
	let lineItems = $state<ContractLineItemInput[]>(
		(contract?.line_items ?? []).map((li) => ({
			line_number: li.line_number ?? undefined,
			item_code: li.item_code,
			description: li.description,
			quantity: li.quantity,
			unit_price: li.unit_price,
			total: li.total,
			gl_account: li.gl_account
		}))
	);
	/* eslint-enable svelte/state-referenced-locally */

	let saving = $state(false);
	let busy = $state(false);

	const status = $derived(contract?.status ?? 'draft');
	const spend = $derived(contract?.spend ?? null);

	// Which lifecycle buttons show is NOT decided here: every contract response
	// carries the server's verdict on each action (`contract.actions`, built from
	// the gates the endpoints raise from — backend `services/contract_controls`,
	// decisions §507), read through `actionVerdicts.ts`. The modal used to
	// restate the status rules, and its copy had drifted (no Activate or
	// Terminate on an expired contract, no Create PO on a draft — all accepted
	// by the server). Every refusal here is a status or role one, which hides
	// the control rather than explaining it.
	const actions = $derived(contract?.actions);
	const canActivate = $derived(isAllowed(actions?.activate));
	const canTerminate = $derived(isAllowed(actions?.terminate));
	const canCancel = $derived(isAllowed(actions?.cancel));
	const canRenew = $derived(isAllowed(actions?.renew));
	const canCreatePo = $derived(isAllowed(actions?.create_po));
	// The committed figures (backend `CONTRACT_LOCKED_FIGURE_FIELDS`) follow
	// `actions.edit_figures`: refused on a terminated / cancelled contract, so
	// they render disabled with the reason beside them instead of looking
	// editable and failing on Save. A new contract has no verdict and every
	// figure is its own to state; an existing one whose verdict has not
	// arrived fails closed.
	const figuresRefusal = $derived(actions?.edit_figures);
	const figuresLocked = $derived(!isCreate && !isAllowed(figuresRefusal));
	const canEditFigures = $derived(canEdit && !figuresLocked);
	// The reason is shown only when the reader could otherwise edit: a role
	// refusal is already the whole form being read-only.
	const figuresLockedReason = $derived(
		canEdit && figuresLocked && figuresRefusal && figuresRefusal.code !== ROLE_NOT_PERMITTED
			? refusalText(figuresRefusal, m)
			: ''
	);
	const figuresNoteId = $props.id();

	function addLine() {
		// After the highest number in use: the table keeps the contract's own
		// numbers (10, 20, …), so a count could collide with one of them.
		const next = lineItems.reduce((max, li) => Math.max(max, li.line_number ?? 0), 0) + 1;
		lineItems = [
			...lineItems,
			{
				line_number: next,
				item_code: null,
				description: '',
				quantity: 1,
				unit_price: null,
				total: null,
				gl_account: null
			}
		];
	}

	function updateLine(idx: number, field: keyof ContractLineItemInput, value: unknown) {
		lineItems = lineItems.map((li, i) => (i === idx ? { ...li, [field]: value } : li));
	}

	function removeLine(idx: number) {
		lineItems = lineItems.filter((_, i) => i !== idx);
	}

	function numOrNull(v: unknown): number | null {
		if (v === '' || v === null || v === undefined) return null;
		const n = parseFloat(String(v));
		return Number.isFinite(n) ? n : null;
	}

	/**
	 * Every money field this modal EDITS holds the raw decimal text the user
	 * typed, all the way to the wire.
	 *
	 * `schemas/contract.py` declares each of them `Decimal`, and `json.loads`
	 * has already collapsed a fractional JSON number to a float by the time
	 * pydantic sees it — the rounding cannot be undone server-side. The
	 * contract's `total_value` / `spend_limit` are what the not-to-exceed gate
	 * measures spend against, so this is a control value, not a display one.
	 */
	function moneyText(value: MoneyAmount): string | null {
		return value === null || value === undefined || value === '' ? null : String(value);
	}

	/**
	 * Every editable money field on the form, for the one save-time shape check.
	 *
	 * `String(...)` because a line item's `unit_price` / `total` arrive from the
	 * server (as pydantic's exact decimal string) rather than from this form —
	 * the money grammar reads text, and coercing keeps a numeric wire value
	 * from throwing inside the guard.
	 */
	function unreadableMoney(...values: MoneyAmount[]): boolean {
		return values.some(
			(v) => v !== null && v !== undefined && v !== '' && !isMoneyInput(String(v))
		);
	}

	function buildPayload() {
		return {
			contract_number: contract_number.trim(),
			vendor_id,
			title: title.trim() || null,
			description: description.trim() || null,
			contract_type,
			...contractCurrencyField(currency),
			total_value,
			spend_limit,
			not_to_exceed,
			start_date: start_date || null,
			end_date: end_date || null,
			signed_date: signed_date || null,
			auto_renew,
			renewal_term_months,
			renewal_notice_days,
			payment_terms: payment_terms.trim() || null,
			// The contract's own numbers are kept (an API-made contract may run
			// 10, 20, …): renumbering made every save a line-item change — an
			// audit row each time, and a refusal on an ended contract.
			line_items: lineItems.map((li, idx) => ({
				line_number: li.line_number ?? idx + 1,
				item_code: li.item_code,
				description: li.description,
				quantity: li.quantity,
				unit_price: li.unit_price,
				total: li.total,
				gl_account: li.gl_account
			}))
		};
	}

	// Surface the backend's 409 conflict text (illegal lifecycle transition,
	// delete of a non-draft, etc.) verbatim — it's user-actionable.
	function handleError(err: unknown, fallback: string) {
		toast(err instanceof Error ? err.message : fallback, 'error');
	}

	async function handleSave() {
		if (!contract_number.trim() || !vendor_id) return;
		// The field's own rule (`CurrencyInput`): a blank or malformed code is
		// refused, never sent as a default. Native validity already blocks the
		// submit; this shows the field's message if anything got past it. A
		// locked figure is not the user's to state, so it is not checked.
		if (!figuresLocked && currencyCodeProblem(currency) !== null) {
			currencyTouched = true;
			return;
		}
		if (
			!figuresLocked &&
			unreadableMoney(
				total_value,
				spend_limit,
				...lineItems.flatMap((li) => [li.unit_price, li.total])
			)
		) {
			toast(m('common.amountInvalid'), 'error');
			return;
		}
		saving = true;
		try {
			const saved = isCreate
				? await createContract(buildPayload())
				: await updateContract(contract!.id, contractUpdateBody(buildPayload(), contract!));
			toast(isCreate ? m('contracts.modal.toast.created') : m('contracts.modal.toast.saved'), 'success');
			onsaved(saved);
			onclose();
		} catch (err) {
			handleError(err, isCreate ? m('contracts.modal.toast.createFailed') : m('contracts.modal.toast.saveFailed'));
		} finally {
			saving = false;
		}
	}

	async function runLifecycle(fn: () => Promise<Contract>, successMsg: string, fallback: string) {
		busy = true;
		try {
			const updated = await fn();
			toast(successMsg, 'success');
			onsaved(updated);
		} catch (err) {
			handleError(err, fallback);
		} finally {
			busy = false;
		}
	}

	// --- Document upload ---
	let fileInput = $state<HTMLInputElement>();
	let uploading = $state(false);

	async function handleUpload(e: Event) {
		const input = e.target as HTMLInputElement;
		const file = input.files?.[0];
		if (!file || !contract) return;
		uploading = true;
		try {
			const updated = await uploadContractFile(contract.id, file);
			toast(m('contracts.modal.toast.uploaded'), 'success');
			onsaved(updated);
		} catch (err) {
			handleError(err, m('contracts.modal.toast.uploadFailed'));
		} finally {
			uploading = false;
			input.value = '';
		}
	}

	async function downloadDocument() {
		if (!contract?.file_key) return;
		try {
			const url = await fetchContractFile(contract.file_key);
			window.open(url, '_blank');
			// Revoke shortly after the new tab has had a chance to load it.
			setTimeout(() => URL.revokeObjectURL(url), 60_000);
		} catch (err) {
			handleError(err, m('contracts.modal.toast.docLoadFailed'));
		}
	}

	// --- Renew form ---
	let showRenew = $state(false);
	let renewEndDate = $state('');
	let renewTotalValue = $state<string | null>(null);
	let renewSpendLimit = $state<string | null>(null);

	async function handleRenew() {
		if (!contract || !renewEndDate) return;
		if (unreadableMoney(renewTotalValue, renewSpendLimit)) {
			toast(m('common.amountInvalid'), 'error');
			return;
		}
		busy = true;
		try {
			const updated = await renewContract(contract.id, {
				end_date: renewEndDate,
				total_value: renewTotalValue,
				spend_limit: renewSpendLimit
			});
			toast(m('contracts.modal.toast.renewed'), 'success');
			showRenew = false;
			onsaved(updated);
		} catch (err) {
			handleError(err, m('contracts.modal.toast.renewFailed'));
		} finally {
			busy = false;
		}
	}

	// --- Create PO form ---
	let showCreatePo = $state(false);
	let poNumber = $state('');
	let poTotal = $state<string | null>(null);
	// One key per PO being made: a double click or a retried request — even
	// after closing and reopening the form — replays the PO the first submit
	// made (the server answers 200 with it) instead of ordering twice.
	// Re-minted after a PO is made, or when the server refuses the key reused.
	let poRequestKey = $state(crypto.randomUUID());
	// The server's refusal of this form's request (cap exceeded, unmeasurable,
	// number taken, key reused), shown in the sub-form beside the figures it
	// is about rather than in a toast that disappears.
	let poError = $state('');

	function toggleCreatePo() {
		showCreatePo = !showCreatePo;
		showRenew = false;
		// The key is NOT re-minted on reopening: a submit whose response was
		// lost, resent after closing and reopening the form, must replay the
		// PO it made, not order a second one. A changed request under the same
		// key is refused (`contract_po_request_key_reused`), and only then, or
		// after a success, does the form take a new key.
		if (showCreatePo) poError = '';
	}

	async function handleCreatePo() {
		if (!contract) return;
		if (unreadableMoney(poTotal)) {
			toast(m('common.amountInvalid'), 'error');
			return;
		}
		poError = '';
		busy = true;
		try {
			const po = await createPoFromContract(
				contract.id,
				{ po_number: poNumber.trim() || undefined, total: poTotal },
				poRequestKey
			);
			poRequestKey = crypto.randomUUID();
			toast(m('contracts.modal.toast.poCreated', { number: po.po_number }), 'success');
			showCreatePo = false;
			poNumber = '';
			poTotal = null;
		} catch (err) {
			poError = err instanceof Error ? err.message : m('contracts.modal.toast.poCreateFailed');
			// The refusal's remedy is a new request: the next submit gets a new key.
			if (err instanceof ApiError && err.code === 'contract_po_request_key_reused') {
				poRequestKey = crypto.randomUUID();
			}
		} finally {
			busy = false;
		}
	}

	const modalTitle = $derived(
		isCreate
			? m('contracts.modal.title.new')
			: canEdit
				? m('contracts.modal.title.edit', { number: contract!.contract_number })
				: m('contracts.modal.title.view', { number: contract!.contract_number })
	);
	const ariaLabel = $derived(isCreate ? m('contracts.modal.aria.new') : m('contracts.modal.aria.detail'));
	// The status name is a message key, not an English literal — an
	// unrecognised value from the API renders raw rather than blank.
	const statusLabel = $derived.by(() => {
		const key = contractStatusLabelKey(status);
		return key ? m(key) : status;
	});
</script>

<Modal open {ariaLabel} title={modalTitle} width="lg" {onclose}>
	<form onsubmit={(e) => { e.preventDefault(); handleSave(); }}>
		{#if !isCreate}
			<div class="status-row">
				<Badge tone={STATUS_TONES[status]} variant={status}>{statusLabel}</Badge>
				<HelpTip term="contract" />
				{#if contract!.auto_renew}<span class="meta-pill">{m('contracts.modal.autoRenewPill')}</span>{/if}
			</div>
		{/if}

		<div class="form-grid">
			{#if figuresLockedReason}
				<p class="figures-locked full-width" id={figuresNoteId} data-testid="contract-figures-locked">
					{figuresLockedReason}
				</p>
			{/if}
			<label>
				<span>{m('contracts.modal.field.contractNumber')} <em class="required">*</em></span>
				<input type="text" bind:value={contract_number} required disabled={!canEdit} />
			</label>
			<VendorPicker
				bind:value={vendor_id}
				label={m('contracts.modal.field.vendor')}
				placeholder={m('contracts.modal.field.vendorSelect')}
				selectedLabel={contract?.vendor_name ?? null}
				required
				disabled={!canEdit || !isCreate}
			/>
			<label class="full-width">
				<span>{m('contracts.modal.field.title')}</span>
				<input type="text" bind:value={title} disabled={!canEdit} />
			</label>
			<label>
				<span>{m('contracts.modal.field.type')}</span>
				<select bind:value={contract_type} disabled={!canEdit}>
					{#each CONTRACT_TYPES as t}
						<option value={t}>{m(CONTRACT_TYPE_LABEL_KEYS[t])}</option>
					{/each}
				</select>
			</label>
			<label>
				<span>{m('contracts.modal.field.currency')}</span>
				{#if figuresLocked}
					<!-- Locked: the code the contract states (or none), read-only.
					     Not `CurrencyInput`, whose required-field error would
					     flag a NULL code the reader cannot change. -->
					<input type="text" class="currency-locked" value={contract?.currency ?? ''} disabled aria-describedby={figuresLockedReason ? figuresNoteId : undefined} data-testid="contract-currency" />
				{:else}
					<CurrencyInput bind:value={currency} bind:touched={currencyTouched} preferred={orgCurrency.currency} disabled={!canEdit} testid="contract-currency" />
				{/if}
			</label>
			<label>
				<span>{m('contracts.modal.field.totalValue')}</span>
				<MoneyInput
					currency={currency}
					min="0"
					value={total_value ?? ''}
					oninput={(e) => (total_value = e.currentTarget.value.trim() || null)}
					disabled={!canEditFigures}
					aria-describedby={figuresLockedReason ? figuresNoteId : undefined}
				/>
			</label>
			<label>
				<span>{m('contracts.modal.field.spendLimit')}</span>
				<MoneyInput
					currency={currency}
					min="0"
					value={spend_limit ?? ''}
					oninput={(e) => (spend_limit = e.currentTarget.value.trim() || null)}
					disabled={!canEditFigures}
					aria-describedby={figuresLockedReason ? figuresNoteId : undefined}
				/>
			</label>
			<label class="checkbox-label">
				<input type="checkbox" bind:checked={not_to_exceed} disabled={!canEditFigures} aria-describedby={figuresLockedReason ? figuresNoteId : undefined} />
				<span>{m('contracts.modal.field.notToExceed')}</span>
			</label>
			<label>
				<span>{m('contracts.modal.field.paymentTerms')}</span>
				<input type="text" bind:value={payment_terms} placeholder={m('contracts.modal.field.paymentTermsPlaceholder')} disabled={!canEdit} />
			</label>
			<label>
				<span>{m('contracts.modal.field.startDate')}</span>
				<input type="date" bind:value={start_date} disabled={!canEditFigures} aria-describedby={figuresLockedReason ? figuresNoteId : undefined} />
			</label>
			<label>
				<span>{m('contracts.modal.field.endDate')}</span>
				<input type="date" bind:value={end_date} disabled={!canEditFigures} aria-describedby={figuresLockedReason ? figuresNoteId : undefined} />
			</label>
			<label>
				<span>{m('contracts.modal.field.signedDate')}</span>
				<input type="date" bind:value={signed_date} disabled={!canEditFigures} aria-describedby={figuresLockedReason ? figuresNoteId : undefined} />
			</label>
			<label class="checkbox-label">
				<input type="checkbox" bind:checked={auto_renew} disabled={!canEdit} />
				<span>{m('contracts.modal.field.autoRenew')}</span>
			</label>
			<label>
				<span>{m('contracts.modal.field.renewalTerm')}</span>
				<input
					type="number"
					min="1"
					value={renewal_term_months ?? ''}
					oninput={(e) => (renewal_term_months = numOrNull(e.currentTarget.value))}
					disabled={!canEdit}
				/>
			</label>
			<label>
				<span>{m('contracts.modal.field.renewalNotice')}</span>
				<input type="number" min="0" bind:value={renewal_notice_days} disabled={!canEdit} />
			</label>
			<label class="full-width">
				<span>{m('contracts.modal.field.description')}</span>
				<textarea bind:value={description} rows="2" disabled={!canEdit}></textarea>
			</label>
		</div>

		<!-- Spend summary (detail mode only) -->
		{#if spend}
			<div class="spend-panel" class:over={spend.over_limit}>
				<div class="spend-title">{m('contracts.modal.spend.title')}</div>
				<div class="spend-grid">
					<div>
						<span class="spend-label">{m('contracts.modal.spend.invoiced')}</span>
						<span class="spend-value"><Money amount={spend.invoiced_total} currency={currency} mono /></span>
					</div>
					<div>
						<span class="spend-label">{m('contracts.modal.spend.invoices')}</span>
						<span class="spend-value">{formatCount(spend.invoice_count)}</span>
					</div>
					{#if spend.spend_limit !== null}
						<div>
							<span class="spend-label">{m('contracts.modal.spend.limit')}</span>
							<span class="spend-value"><Money amount={spend.spend_limit} currency={currency} mono /></span>
						</div>
						<div>
							<span class="spend-label">{m('contracts.modal.spend.remaining')}</span>
							<span class="spend-value" class:neg={spend.over_limit}>
								<Money amount={spend.remaining} currency={currency} mono accounting />
							</span>
						</div>
					{/if}
				</div>
				{#if spend.over_limit}
					<div class="spend-warning">{m('contracts.modal.spend.overLimit')}</div>
				{/if}
			</div>
		{/if}

		<!-- Line items -->
		<div class="line-items-section">
			<div class="line-items-header">
				<span class="line-items-title">{m('contracts.modal.lineItems')}</span>
				{#if canEditFigures}
					<button type="button" class="btn-secondary" onclick={addLine}>{m('contracts.modal.addLine')}</button>
				{/if}
			</div>
			{#if lineItems.length > 0}
				<table class="line-items-table">
					<thead>
						<tr>
							<th>{m('contracts.modal.col.num')}</th>
							<th>{m('contracts.modal.col.description')}</th>
							<th class="right">{m('contracts.modal.col.qty')}</th>
							<th class="right">{m('contracts.modal.col.unitPrice')}</th>
							<th class="right">{m('contracts.modal.col.total')}</th>
							<th>{m('contracts.modal.col.gl')}</th>
							{#if canEditFigures}<th></th>{/if}
						</tr>
					</thead>
					<tbody>
						{#each lineItems as li, idx (idx)}
							<tr>
								<td class="li-num">{idx + 1}</td>
								<td><input type="text" class="li-input" aria-label={m('contracts.modal.line.descriptionAria', { n: idx + 1 })} value={li.description ?? ''} oninput={(e) => updateLine(idx, 'description', e.currentTarget.value)} disabled={!canEditFigures} /></td>
								<td><input type="number" class="li-input right" step="0.01" aria-label={m('contracts.modal.line.quantityAria', { n: idx + 1 })} value={li.quantity ?? ''} oninput={(e) => updateLine(idx, 'quantity', numOrNull(e.currentTarget.value))} disabled={!canEditFigures} /></td>
								<td><MoneyInput class="li-input right" currency={currency} aria-label={m('contracts.modal.line.unitPriceAria', { n: idx + 1 })} value={li.unit_price ?? ''} oninput={(e) => updateLine(idx, 'unit_price', e.currentTarget.value.trim() || null)} disabled={!canEditFigures} /></td>
								<td><MoneyInput class="li-input right" currency={currency} aria-label={m('contracts.modal.line.totalAria', { n: idx + 1 })} value={li.total ?? ''} oninput={(e) => updateLine(idx, 'total', e.currentTarget.value.trim() || null)} disabled={!canEditFigures} /></td>
								<td><input type="text" class="li-input li-gl" aria-label={m('contracts.modal.line.glAria', { n: idx + 1 })} value={li.gl_account ?? ''} oninput={(e) => updateLine(idx, 'gl_account', e.currentTarget.value)} disabled={!canEditFigures} /></td>
								{#if canEditFigures}
									<td><button type="button" class="li-delete" aria-label={m('contracts.modal.line.removeAria', { n: idx + 1 })} onclick={() => removeLine(idx)}>&times;</button></td>
								{/if}
							</tr>
						{/each}
					</tbody>
				</table>
			{:else}
				<p class="line-items-empty">{m('contracts.modal.noLineItems')}</p>
			{/if}
		</div>

		<!-- Document -->
		{#if !isCreate}
			<div class="document-section">
				<span class="document-title">{m('contracts.modal.document.title')}</span>
				{#if contract!.file_key}
					<button type="button" class="btn-secondary" onclick={downloadDocument}>{m('contracts.modal.document.view')}</button>
				{:else}
					<span class="document-empty">{m('contracts.modal.document.empty')}</span>
				{/if}
				{#if canEdit}
					<input type="file" accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.doc,.docx" bind:this={fileInput} onchange={handleUpload} hidden />
					<button type="button" class="btn-secondary" disabled={uploading} onclick={() => fileInput?.click()}>
						{uploading ? m('contracts.modal.document.uploading') : contract!.file_key ? m('contracts.modal.document.replace') : m('contracts.modal.document.upload')}
					</button>
				{/if}
			</div>
		{/if}

		<!-- Renew sub-form -->
		{#if showRenew}
			<div class="sub-form">
				<div class="sub-form-title">{m('contracts.modal.renew.title')}</div>
				<div class="sub-form-grid">
					<label>
						<span>{m('contracts.modal.renew.newEndDate')} <em class="required">*</em></span>
						<input type="date" bind:value={renewEndDate} required />
					</label>
					<label>
						<span>{m('contracts.modal.renew.totalValue')}</span>
						<MoneyInput currency={contract?.currency ?? currency} min="0" value={renewTotalValue ?? ''} oninput={(e) => (renewTotalValue = e.currentTarget.value.trim() || null)} />
					</label>
					<label>
						<span>{m('contracts.modal.renew.spendLimit')}</span>
						<MoneyInput currency={contract?.currency ?? currency} min="0" value={renewSpendLimit ?? ''} oninput={(e) => (renewSpendLimit = e.currentTarget.value.trim() || null)} />
					</label>
				</div>
				<div class="sub-form-actions">
					<button type="button" class="btn-cancel" onclick={() => (showRenew = false)}>{m('contracts.modal.renew.cancel')}</button>
					<button type="button" class="btn-primary" disabled={busy || !renewEndDate} onclick={handleRenew}>
						{busy ? m('contracts.modal.renew.renewing') : m('contracts.modal.renew.confirm')}
					</button>
				</div>
			</div>
		{/if}

		<!-- Create PO sub-form -->
		{#if showCreatePo}
			<div class="sub-form">
				<div class="sub-form-title">{m('contracts.modal.createPo.title')} <HelpTip term="purchase-order" /></div>
				<div class="sub-form-grid">
					<label>
						<span>{m('contracts.modal.createPo.poNumber')}</span>
						<input type="text" bind:value={poNumber} placeholder={m('contracts.modal.createPo.poNumberPlaceholder')} />
					</label>
					<label>
						<span>{m('contracts.modal.createPo.total')}</span>
						<MoneyInput currency={contract?.currency ?? currency} min="0" value={poTotal ?? ''} oninput={(e) => (poTotal = e.currentTarget.value.trim() || null)} />
					</label>
				</div>
				{#if poTotal !== null && (contract?.line_items?.length ?? 0) > 0}
					<!-- A stated total carries none of the contract's lines, so the
					     PO's lines never state more than it (decisions §831). -->
					<p class="sub-form-hint" data-testid="contract-po-no-lines">{m('contracts.modal.createPo.totalNoLines')}</p>
				{/if}
				{#if poError}
					<p class="sub-form-error" role="alert" data-testid="contract-po-error">{poError}</p>
				{/if}
				<div class="sub-form-actions">
					<button type="button" class="btn-cancel" onclick={() => (showCreatePo = false)}>{m('contracts.modal.createPo.cancel')}</button>
					<button type="button" class="btn-primary" disabled={busy} onclick={handleCreatePo}>
						{busy ? m('contracts.modal.createPo.creating') : m('contracts.modal.createPo.confirm')}
					</button>
				</div>
			</div>
		{/if}

		<!-- Lifecycle actions (detail mode). Each shows only when its server
		     verdict allows it — the verdict already folds in the role. When
		     every verdict refuses (a CFO or clerk, a terminated / cancelled
		     contract) the block is not rendered at all, so its divider and
		     padding don't frame an empty row. -->
		{#if !isCreate && (canActivate || canTerminate || canCancel || canRenew || canCreatePo)}
			<div class="lifecycle-actions" data-testid="contract-lifecycle-actions">
				{#if canActivate}
					<button type="button" class="btn-secondary" disabled={busy} onclick={() => runLifecycle(() => activateContract(contract!.id), m('contracts.modal.toast.activated'), m('contracts.modal.toast.activateFailed'))}>{m('contracts.modal.lifecycle.activate')}</button>
				{/if}
				{#if canTerminate}
					<button type="button" class="btn-danger" disabled={busy} onclick={() => runLifecycle(() => terminateContract(contract!.id), m('contracts.modal.toast.terminated'), m('contracts.modal.toast.terminateFailed'))}>{m('contracts.modal.lifecycle.terminate')}</button>
				{/if}
				{#if canCancel}
					<button type="button" class="btn-danger" disabled={busy} onclick={() => runLifecycle(() => cancelContract(contract!.id), m('contracts.modal.toast.cancelled'), m('contracts.modal.toast.cancelFailed'))}>{m('contracts.modal.lifecycle.cancel')}</button>
				{/if}
				{#if canRenew}
					<button type="button" class="btn-secondary" disabled={busy} onclick={() => { showRenew = !showRenew; showCreatePo = false; renewEndDate = end_date || ''; }}>{m('contracts.modal.lifecycle.renew')}</button>
				{/if}
				{#if canCreatePo}
					<button type="button" class="btn-secondary" disabled={busy} onclick={toggleCreatePo}>{m('contracts.modal.lifecycle.createPo')}</button>
				{/if}
			</div>
		{/if}

		<div class="modal-footer">
			<button type="button" class="btn-cancel" onclick={onclose}>{m('contracts.modal.close')}</button>
			{#if canEdit}
				<!-- One lead per modal: while the Renew / Create PO sub-form is open,
				     its confirm is the .btn-primary and Save steps back to secondary.
				     `.btn-save` is an e2e hook with no CSS. -->
				<button
					type="submit"
					class="btn-save {showRenew || showCreatePo ? 'btn-secondary' : 'btn-primary'}"
					disabled={saving}
				>
					{saving ? m('contracts.modal.saving') : isCreate ? m('contracts.modal.create') : m('contracts.modal.save')}
				</button>
			{/if}
		</div>
	</form>
</Modal>

<style>
	.status-row {
		display: flex;
		align-items: center;
		gap: 8px;
		margin-bottom: 12px;
	}

	/* The status pill is `<Badge>` now — its recipe (and the five tones) lives
	   in `ui/Badge.svelte`, so this file no longer carries a private copy. */

	.meta-pill {
		font-size: 0.72rem;
		padding: 2px 8px;
		border-radius: 8px;
		background: var(--bg);
		color: var(--text-muted);
	}

	.form-grid {
		display: grid;
		grid-template-columns: 1fr 1fr;
		gap: 12px;
	}

	.form-grid label {
		display: flex;
		flex-direction: column;
		gap: 4px;
		font-size: 0.82rem;
		color: var(--text-muted);
	}

	.form-grid label.full-width,
	.form-grid .full-width {
		grid-column: 1 / -1;
	}

	.currency-locked {
		max-width: 8rem;
	}

	.figures-locked {
		margin: 0;
		font-size: 0.82rem;
		color: var(--text-muted);
	}

	.form-grid label.checkbox-label {
		flex-direction: row;
		align-items: center;
		gap: 8px;
	}

	/* The TEXT-entry recipe, carved away from the checkbox/radio it also
	   reached. Svelte scopes this to `.form-grid.svelte-x input:where(.svelte-x)`,
	   which outranks the global control base in `app.css`, and `background:`
	   is a SHORTHAND — it reset `background-image`, the drawn tick, so the
	   Not-to-exceed / Auto-renew toggle rendered identically checked and unchecked. */
	.form-grid input:not([type='checkbox']):not([type='radio']),
	.form-grid :global(input:where(.money-input):not([type='checkbox']):not([type='radio'])),
	.form-grid select,
	.form-grid textarea {
		padding: 7px 9px;
		border-radius: 5px;
		border: 1px solid var(--border);
		background: var(--bg);
		color: var(--text);
		font-family: inherit;
		font-size: 0.88rem;
	}

	.form-grid input:disabled,
	.form-grid :global(input:where(.money-input):disabled),
	.form-grid select:disabled,
	.form-grid textarea:disabled {
		opacity: 0.7;
		cursor: not-allowed;
	}

	/* --- Spend panel --- */
	.spend-panel {
		margin-top: 16px;
		padding: 12px 14px;
		border: 1px solid var(--border);
		border-radius: 8px;
		background: var(--bg);
	}
	.spend-panel.over {
		border-color: var(--danger);
	}
	.spend-title {
		font-size: 0.8rem;
		font-weight: 600;
		color: var(--text);
		margin-bottom: 8px;
	}
	.spend-grid {
		display: grid;
		grid-template-columns: repeat(4, 1fr);
		gap: 10px;
	}
	.spend-grid > div {
		display: flex;
		flex-direction: column;
		gap: 2px;
	}
	.spend-label {
		font-size: 0.7rem;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--text-muted);
	}
	.spend-value {
		font-size: 0.9rem;
		font-weight: 600;
		color: var(--text);
	}
	.spend-value.neg {
		color: var(--danger);
	}
	.spend-warning {
		margin-top: 8px;
		font-size: 0.78rem;
		font-weight: 600;
		color: var(--danger);
	}

	/* --- Line items --- */
	.line-items-section {
		margin-top: 16px;
	}
	.line-items-header {
		display: flex;
		justify-content: space-between;
		align-items: center;
		margin-bottom: 8px;
	}
	.line-items-title {
		font-size: 0.8rem;
		font-weight: 600;
		color: var(--text);
	}
	.line-items-table {
		width: 100%;
		border-collapse: collapse;
		font-size: 0.82rem;
	}
	.line-items-table th {
		text-align: left;
		padding: 4px 6px;
		color: var(--text-muted);
		font-weight: 500;
		border-bottom: 1px solid var(--border);
	}
	.line-items-table th.right { text-align: right; }
	.line-items-table td {
		padding: 3px 4px;
	}
	.li-num {
		color: var(--text-muted);
		width: 24px;
	}
	.li-input,
	.line-items-table :global(input:where(.money-input).li-input) {
		width: 100%;
		padding: 5px 7px;
		border-radius: 4px;
		border: 1px solid var(--border);
		background: var(--bg);
		color: var(--text);
		font-family: inherit;
		font-size: 0.82rem;
	}
	.li-input.right,
	.line-items-table :global(input:where(.money-input).li-input.right) { text-align: right; }
	.li-input.li-gl { width: 80px; }
	.li-input:disabled,
	.line-items-table :global(input:where(.money-input).li-input:disabled) { opacity: 0.7; }
	.li-delete {
		border: none;
		background: none;
		color: var(--text-muted);
		font-size: 1.1rem;
		cursor: pointer;
		line-height: 1;
	}
	.li-delete:hover { color: var(--danger); }
	.line-items-empty {
		font-size: 0.82rem;
		color: var(--text-muted);
		margin: 0;
	}

	/* --- Document --- */
	.document-section {
		display: flex;
		align-items: center;
		gap: 10px;
		margin-top: 16px;
		flex-wrap: wrap;
	}
	.document-title {
		font-size: 0.8rem;
		font-weight: 600;
		color: var(--text);
	}
	.document-empty {
		font-size: 0.82rem;
		color: var(--text-muted);
	}
	/* --- Sub-forms (renew / create-po) --- */
	.sub-form {
		margin-top: 16px;
		padding: 12px 14px;
		border: 1px solid var(--accent);
		border-radius: 8px;
		background: var(--bg);
	}
	.sub-form-title {
		font-size: 0.8rem;
		font-weight: 600;
		margin-bottom: 8px;
		color: var(--text);
	}
	.sub-form-grid {
		display: grid;
		grid-template-columns: repeat(3, 1fr);
		gap: 10px;
	}
	.sub-form-grid label {
		display: flex;
		flex-direction: column;
		gap: 4px;
		font-size: 0.78rem;
		color: var(--text-muted);
	}
	/* Text-entry recipe. No checkbox sits under this selector today, but it
	   outranks the global control base in `app.css`, so the carve-out keeps a
	   later one from losing its tick (`background:` resets the drawn mark). */
	.sub-form-grid input:not([type='checkbox']):not([type='radio']),
	.sub-form-grid :global(input:where(.money-input):not([type='checkbox']):not([type='radio'])) {
		padding: 6px 8px;
		border-radius: 5px;
		border: 1px solid var(--border);
		background: var(--surface);
		color: var(--text);
		font-family: inherit;
		font-size: 0.85rem;
	}
	.sub-form-hint {
		margin: 10px 0 0;
		font-size: 0.82rem;
		color: var(--text-muted);
	}
	.sub-form-error {
		margin: 10px 0 0;
		font-size: 0.82rem;
		color: var(--danger);
	}
	.sub-form-actions {
		display: flex;
		justify-content: flex-end;
		gap: 8px;
		margin-top: 10px;
	}
	/* --- Lifecycle actions --- */
	.lifecycle-actions {
		display: flex;
		flex-wrap: wrap;
		gap: 8px;
		margin-top: 16px;
		padding-top: 12px;
		border-top: 1px solid var(--border);
	}
</style>
