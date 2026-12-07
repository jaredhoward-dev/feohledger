<script lang="ts">
	import HelpTip from '#lib/components/help/HelpTip.svelte';
	import Modal from '#lib/components/ui/Modal.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { currentLocale, m } from '#lib/i18n/store.svelte.ts';
	import type { MessageKey } from '#lib/i18n/messages.ts';
	import { api } from '#lib/api.ts';
	import { auth } from '#lib/stores/auth.svelte.ts';
	import type { Vendor } from '#lib/types/vendor.ts';
	import { errorMessage } from '#lib/utils/apiError.ts';
	import {
		COUNTRY_CODES,
		LAYOUT_FIELDS,
		apBankChangePayload,
		bankLayout,
		hasNumbers,
		visibleFields,
		type ApBankForm,
		type BankField
	} from '#lib/utils/bankForm.ts';

	/**
	 * The AP team's bank-details change for one vendor. Saving STAGES a
	 * dual-control request (the BEC / bank-redirect gate) — nothing applies
	 * until a second approver signs it off on /vendors/change-requests.
	 *
	 * Written for a bookkeeper (sandbox finding F11): the vendor's bank account
	 * is asked for in full, by the fields its country uses (the supplier
	 * portal's own rule, `#lib/utils/bankForm.ts`), because a record-only
	 * tenant's NACHA file and the payee-readiness check need the full numbers
	 * (`docs/decisions.md` §251). The payment-processor reference and the
	 * display-only last-4s sit under an "advanced" disclosure, open only when
	 * the vendor already has a processor link.
	 */
	let {
		vendor,
		onclose,
		onsubmitted
	}: {
		vendor: Vendor;
		onclose: () => void;
		/** A request was staged: the parent refreshes the pending count. */
		onsubmitted: () => void;
	} = $props();

	function initialForm(v: Vendor): ApBankForm {
		const b = v.bank_details;
		return {
			country: b?.country ?? '',
			bank_name: b?.bank_name ?? '',
			numbers: {},
			counterparty_id: b?.counterparty_id ?? '',
			account_last4: b?.account_last4 ?? '',
			routing_last4: b?.routing_last4 ?? '',
			wire_routing_last4: b?.wire_routing_last4 ?? '',
			mailing_address: {
				street: b?.mailing_address?.street ?? '',
				city: b?.mailing_address?.city ?? '',
				state: b?.mailing_address?.state ?? '',
				postal: b?.mailing_address?.postal ?? '',
				country: b?.mailing_address?.country ?? ''
			}
		};
	}

	// Seeded once per opened vendor; the parent mounts this per vendor.
	// svelte-ignore state_referenced_locally
	let form = $state<ApBankForm>(initialForm(vendor));
	let saving = $state(false);
	// svelte-ignore state_referenced_locally
	let advancedOpen = $state(Boolean(vendor.bank_details?.counterparty_id));

	const layout = $derived(bankLayout(form.country));
	const numberFields = $derived(visibleFields(layout).filter((f) => f !== 'bank_name'));
	// Typing one number of an account makes the rest of that country's
	// required numbers required: half an account (a new account number under
	// the old bank's routing number) is the misdirected payment this form
	// must not stage. Untouched, the numbers on file stay as they are.
	const numbersTyped = $derived(hasNumbers(form.country, form.numbers));
	const requiredNumbers = $derived(new Set<BankField>(layout ? LAYOUT_FIELDS[layout] : []));
	const isUK = $derived(layout === 'gb');

	const regionNames = $derived(new Intl.DisplayNames([currentLocale()], { type: 'region' }));
	const countryOptions = $derived(
		COUNTRY_CODES.map((code) => ({ code, name: regionNames.of(code) ?? code })).sort((a, b) =>
			a.name.localeCompare(b.name, currentLocale())
		)
	);
	// A stored country outside the list (a free-text value from before the
	// select) is still offered, so opening the dialog never silently drops it.
	const storedCountryMissing = $derived(
		form.country !== '' && !COUNTRY_CODES.includes(form.country.toUpperCase())
	);

	const FIELD_LABEL: Record<BankField, MessageKey> = {
		bank_name: 'vendors.bank.bankName',
		country: 'vendors.bank.destinationCountry',
		account_number: 'vendors.bank.accountNumber',
		routing_number: 'vendors.bank.routingNumber',
		wire_routing_number: 'vendors.bank.wireRoutingNumber',
		sort_code: 'vendors.bank.sortCode',
		iban: 'vendors.bank.iban',
		swift_bic: 'vendors.bank.swiftBic'
	};

	/** The last 4 already on file for a field, shown under it as a hint. */
	function onFile(field: BankField): string | null {
		const b = vendor.bank_details;
		if (!b) return null;
		if (field === 'account_number') return b.account_last4 ?? null;
		if (field === 'routing_number') return b.routing_last4 ?? null;
		if (field === 'wire_routing_number') return b.wire_routing_last4 ?? null;
		return null;
	}

	async function save() {
		saving = true;
		try {
			// Stages, never applies — so no optimistic row update, and the toast
			// says "submitted" and names the queue it is waiting in.
			await api.post(`/api/vendors/${vendor.id}/bank-change`, {
				bank_details: apBankChangePayload(form)
			});
			toast(m('vendors.bank.toast.submitted'), 'success');
			onsubmitted();
			onclose();
		} catch (err) {
			toast(errorMessage(err, m('vendors.bank.toast.submitFailed')), 'error');
		} finally {
			saving = false;
		}
	}
</script>

<Modal open ariaLabel={m('vendors.bank.dialogAria')} {onclose}>
	<div class="help-row">
		<h2>{m('vendors.bank.title', { vendor: vendor.name })}</h2>
		<HelpTip term="bank-change-request" />
	</div>
	<p class="modal-hint">{m('vendors.bank.processorHint')}</p>
	<p class="dual-control-hint">
		{m('vendors.bank.dualControlHint')}
		{#if auth.isManager}
			<a href="/vendors/change-requests">{m('vendors.bank.reviewQueueLink')}</a>
		{/if}
	</p>
	<form
		onsubmit={(e) => {
			e.preventDefault();
			save();
		}}
	>
		<label>
			<span>{m('vendors.bank.destinationCountry')}</span>
			<select bind:value={form.country} data-testid="vendor-bank-country">
				<option value="">{m('vendors.bank.countryPlaceholder')}</option>
				{#if storedCountryMissing}
					<option value={form.country}>{form.country}</option>
				{/if}
				{#each countryOptions as option (option.code)}
					<option value={option.code}>{option.name}</option>
				{/each}
			</select>
		</label>
		<label>
			<span>{m('vendors.bank.bankName')}</span>
			<input type="text" maxlength="255" bind:value={form.bank_name} />
		</label>
		{#each numberFields as field (field)}
			{@const last4 = onFile(field)}
			<label>
				<span>{m(FIELD_LABEL[field])}</span>
				<input
					type="text"
					autocomplete="off"
					spellcheck="false"
					inputmode={field === 'iban' || field === 'swift_bic' ? 'text' : 'numeric'}
					maxlength="40"
					required={numbersTyped && requiredNumbers.has(field)}
					aria-describedby={last4 ? `vendor-bank-onfile-${field}` : undefined}
					bind:value={form.numbers[field]}
					data-testid={`vendor-bank-${field}`}
				/>
				{#if last4}
					<span class="on-file" id={`vendor-bank-onfile-${field}`}>
						{m('vendors.bank.onFile', { last4 })}
					</span>
				{/if}
			</label>
			<!-- Larger US banks publish a SEPARATE Fedwire ABA from their ACH one.
			     Blank when the bank has one number: wires then use the ACH one. -->
			{#if field === 'wire_routing_number'}
				<p class="modal-hint">{m('vendors.bank.wireRoutingHint')}</p>
			{/if}
		{/each}

		<h3>{m('vendors.bank.mailingAddressSection')}</h3>
		<p class="modal-hint">{m('vendors.bank.mailingHint')}</p>
		<label>
			<span>{m('vendors.bank.mailingStreet')}</span>
			<input type="text" maxlength="255" bind:value={form.mailing_address.street} />
		</label>
		<div class="form-row">
			<label>
				<span>{m('vendors.bank.mailingCity')}</span>
				<input type="text" maxlength="100" bind:value={form.mailing_address.city} />
			</label>
			<label>
				<span>{m('vendors.bank.mailingState')}</span>
				<input type="text" maxlength="100" bind:value={form.mailing_address.state} />
			</label>
		</div>
		<div class="form-row">
			<label>
				<span>{m('vendors.bank.mailingPostal')}</span>
				<input type="text" maxlength="20" bind:value={form.mailing_address.postal} />
			</label>
			<label>
				<span>{m('vendors.bank.mailingCountry')}</span>
				<input type="text" maxlength="2" bind:value={form.mailing_address.country} />
			</label>
		</div>

		<!-- Processor plumbing a bookkeeper never needs unless the tenant pays
		     through a connected processor that already holds the account. -->
		<details class="advanced" bind:open={advancedOpen} data-testid="vendor-bank-advanced">
			<summary>{m('vendors.bank.advanced')}</summary>
			<p class="modal-hint">{m('vendors.bank.advancedHint')}</p>
			<label>
				<span>{m('vendors.bank.counterpartyId')}</span>
				<input type="text" maxlength="255" bind:value={form.counterparty_id} />
			</label>
			<div class="form-row">
				<label>
					<span>{m('vendors.bank.accountLast4')}</span>
					<input
						type="text"
						maxlength="4"
						disabled={numbersTyped}
						bind:value={form.account_last4}
					/>
				</label>
				<label>
					<span>{isUK ? m('vendors.bank.sortCodeLast2') : m('vendors.bank.achRoutingLast4')}</span>
					<input
						type="text"
						maxlength={isUK ? 2 : 4}
						disabled={numbersTyped}
						bind:value={form.routing_last4}
					/>
				</label>
			</div>
			{#if !isUK}
				<label>
					<span>{m('vendors.bank.wireRoutingLast4')}</span>
					<input
						type="text"
						maxlength="4"
						disabled={numbersTyped}
						bind:value={form.wire_routing_last4}
					/>
				</label>
			{/if}
		</details>

		<div class="modal-footer">
			<button type="button" class="btn-cancel" onclick={onclose}>
				{m('common.cancel')}
			</button>
			<button type="submit" class="btn-primary" disabled={saving}>
				{saving ? m('common.saving') : m('common.save')}
			</button>
		</div>
	</form>
</Modal>

<style>
	/* Saving stages a request; it does not change where money goes. */
	.dual-control-hint {
		margin: -4px 0 14px;
		font-size: 0.8rem;
		color: var(--text-muted);
	}
	.dual-control-hint a {
		color: var(--accent);
	}
	form {
		display: flex;
		flex-direction: column;
		gap: 12px;
	}
	.on-file {
		font-size: 0.78rem;
		color: var(--text-muted);
		text-transform: none;
		letter-spacing: normal;
	}
	/* `minmax(0, 1fr)`, not `1fr`: a bare `1fr` track never shrinks below its
	   input's intrinsic width, so at 320px paired fields overflowed the dialog
	   and the form scrolled sideways (WCAG 1.4.10). */
	.form-row {
		display: grid;
		grid-template-columns: repeat(2, minmax(0, 1fr));
		gap: 12px;
	}
	h3 {
		margin: 4px 0 0;
		font-size: 0.95rem;
		font-weight: 600;
	}
	.advanced {
		border: 1px solid var(--border);
		border-radius: 6px;
		padding: 10px 14px;
		display: flex;
		flex-direction: column;
		gap: 12px;
	}
	.advanced summary {
		cursor: pointer;
		font-size: 0.85rem;
		font-weight: 500;
		/* 24px pointer target (WCAG 2.5.8). */
		min-height: 24px;
		display: flex;
		align-items: center;
	}
	.advanced[open] summary {
		margin-bottom: 4px;
	}
</style>
