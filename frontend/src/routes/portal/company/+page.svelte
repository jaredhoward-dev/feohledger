<script lang="ts">
	import { portalCompany, type PortalChangeRequest } from '#lib/stores/portalCompany.svelte.ts';
	import { portalAuth } from '#lib/stores/portalAuth.svelte.ts';
	import { onMount, tick } from 'svelte';
	import { currentLocale, m } from '#lib/i18n/store.svelte.ts';
	import LoadingState from '#lib/components/ui/LoadingState.svelte';
	import { authErrorMessage } from '#lib/api/authRefusals.ts';
	import type { MessageKey } from '#lib/i18n/messages.ts';
	import { formatDate } from '#lib/utils/time.ts';
	import LoadError from '#lib/components/ui/LoadError.svelte';
	import {
		COUNTRY_CODES,
		bankLayout,
		bankPayload,
		missingFields,
		serverFieldErrors,
		visibleFields,
		type BankField,
		type BankFieldError
	} from '#lib/utils/bankForm.ts';

	// `change_type` is backend vocabulary (`bank_details`); the same map the
	// portal home uses, so the banner never prints "bank details" in English
	// inside a translated sentence.
	const CHANGE_TYPE_KEY: Record<string, MessageKey> = {
		bank_details: 'portal.home.changeType.bankDetails',
		tax_id: 'portal.home.changeType.taxId',
		email: 'portal.home.changeType.email',
	};
	function changeTypeLabel(changeType: string): string {
		return m(CHANGE_TYPE_KEY[changeType] ?? 'portal.home.changeType.other');
	}

	let email = $state('');
	let phone = $state('');
	let address = $state('');
	let contactSaving = $state(false);
	let contactMsg = $state('');
	let contactErr = $state('');

	// --- MFA (two-factor) ---
	const mfaEnabled = $derived(portalAuth.user?.mfa_enabled ?? false);
	let mfaEnroll = $state<{ secret: string; qr_code_data_url: string } | null>(null);
	let mfaCode = $state('');
	let mfaBusy = $state(false);
	let mfaErr = $state('');
	let mfaMsg = $state('');
	// Disable form: a current code re-verifies before MFA is turned off.
	let disableMode = $state(false);
	let disableCode = $state('');

	async function startEnroll() {
		mfaErr = '';
		mfaMsg = '';
		mfaBusy = true;
		try {
			const res = await portalAuth.startMfaEnrollment();
			mfaEnroll = { secret: res.secret, qr_code_data_url: res.qr_code_data_url };
			mfaCode = '';
		} catch (err) {
			mfaErr = authErrorMessage(err, m, 'portal.company.mfa.startFailed');
		} finally {
			mfaBusy = false;
		}
	}

	async function confirmEnroll(e: Event) {
		e.preventDefault();
		mfaErr = '';
		mfaBusy = true;
		try {
			await portalAuth.verifyMfaEnrollment(mfaCode);
			mfaEnroll = null;
			mfaCode = '';
			mfaMsg = m('portal.company.mfa.enabledMsg');
		} catch (err) {
			mfaErr = err instanceof Error ? err.message : m('portal.company.mfa.invalidCode');
		} finally {
			mfaBusy = false;
		}
	}

	async function confirmDisable(e: Event) {
		e.preventDefault();
		mfaErr = '';
		mfaBusy = true;
		try {
			await portalAuth.disableMfa(disableCode);
			disableMode = false;
			disableCode = '';
			mfaMsg = m('portal.company.mfa.disabledMsg');
		} catch (err) {
			mfaErr = err instanceof Error ? err.message : m('portal.company.mfa.invalidCode');
		} finally {
			mfaBusy = false;
		}
	}

	// Bank-detail change fields (staged, not applied live). Which fields show
	// follows the destination country (`#lib/utils/bankForm.ts`, the backend's rule):
	// US routing + account, UK sort code + account, IBAN + SWIFT where IBANs
	// exist, SWIFT + account elsewhere. The backend re-checks everything and
	// answers each failing field by code, shown beside that field.
	let bankCountry = $state('');
	let bankValues = $state<Record<BankField, string>>({
		bank_name: '',
		country: '',
		account_number: '',
		routing_number: '',
		wire_routing_number: '',
		sort_code: '',
		iban: '',
		swift_bic: ''
	});
	const bankFields = $derived(visibleFields(bankLayout(bankCountry)));
	let bankFieldErrors = $state<Partial<Record<BankField, BankFieldError>>>({});
	let bankSaving = $state(false);
	let bankErr = $state('');
	let bankMsg = $state('');

	const regionNames = $derived(new Intl.DisplayNames([currentLocale()], { type: 'region' }));
	const countryOptions = $derived(
		COUNTRY_CODES.map((code) => ({ code, name: regionNames.of(code) ?? code })).sort((a, b) =>
			a.name.localeCompare(b.name, currentLocale())
		)
	);

	const BANK_FIELD_LABEL: Record<BankField, MessageKey> = {
		bank_name: 'portal.company.bank.name',
		country: 'portal.company.bank.country',
		account_number: 'portal.company.bank.account',
		routing_number: 'portal.company.bank.routing',
		wire_routing_number: 'portal.company.bank.wireRouting',
		sort_code: 'portal.company.bank.sortCode',
		iban: 'portal.company.bank.iban',
		swift_bic: 'portal.company.bank.swift'
	};
	const BANK_ERROR_KEY: Record<BankFieldError, MessageKey> = {
		required: 'portal.company.bank.error.required',
		invalid: 'portal.company.bank.error.invalid',
		country_mismatch: 'portal.company.bank.error.countryMismatch'
	};

	// The newest bank / tax request's outcome, once reviewed (a pending one is
	// the banner above). Rejected with a note is what used to be invisible.
	const latestBank = $derived(portalCompany.latestChange('bank_details'));
	const latestTax = $derived(portalCompany.latestChange('tax_id'));

	// Tax-ID change (staged, not applied live).
	let taxId = $state('');
	let taxSaving = $state(false);
	let taxErr = $state('');
	let taxMsg = $state('');

	// Tax-form (W-9 / W-8) upload — applies live (it's a document, not a routing target).
	let taxFormType = $state('w9');
	let taxFormFile = $state<File | null>(null);
	let taxFormSaving = $state(false);
	let taxFormErr = $state('');
	let taxFormMsg = $state('');
	let downloadingForm = $state(false);

	const info = $derived(portalCompany.info);

	// The Overview's "Finish setting up" links land on one section
	// (`#bank-details`, `#tax-id`, `#tax-form`). The sections render only once
	// the company has loaded, after the browser's own jump to the fragment, so
	// take the reader there (and move focus to its heading) when they appear.
	const SETUP_SECTIONS = new Set(['bank-details', 'tax-id', 'tax-form']);
	let fragmentHandled = false;
	$effect(() => {
		if (!info || fragmentHandled) return;
		fragmentHandled = true;
		const target = window.location.hash.slice(1);
		if (!SETUP_SECTIONS.has(target)) return;
		void tick().then(() => {
			document.getElementById(target)?.scrollIntoView({ block: 'start' });
			document.getElementById(`${target}-title`)?.focus({ preventScroll: true });
		});
	});
	const pending = $derived(portalCompany.info?.pending_change ?? null);
	const taxForm = $derived(portalCompany.taxForm);

	const FORM_TYPE_LABEL = $derived<Record<string, string>>({
		w9: m('portal.company.taxForm.w9Label'),
		w8: m('portal.company.taxForm.w8Label')
	});

	async function load() {
		await portalCompany.fetchCompany();
		const i = portalCompany.info;
		if (i) {
			email = i.email ?? '';
			phone = i.phone ?? '';
			address = i.address ?? '';
		}
		// The latest request's outcome: non-fatal, like the tax form.
		portalCompany.fetchChangeRequests().catch(() => {});
		try {
			await portalCompany.fetchTaxForm();
			if (portalCompany.taxForm) taxFormType = portalCompany.taxForm.suggested_form_type;
		} catch {
			// Non-fatal — the rest of the page still renders.
		}
	}

	function onTaxFormFile(e: Event) {
		const target = e.target as HTMLInputElement;
		taxFormFile = target.files && target.files.length ? target.files[0] : null;
	}

	async function submitTaxForm(e: Event) {
		e.preventDefault();
		if (!taxFormFile) return;
		taxFormSaving = true;
		taxFormErr = '';
		taxFormMsg = '';
		try {
			await portalCompany.uploadTaxForm(taxFormFile, taxFormType);
			taxFormFile = null;
			taxFormMsg = m('portal.company.taxForm.uploaded');
		} catch (err) {
			taxFormErr = err instanceof Error ? err.message : m('portal.company.taxForm.uploadFailed');
		} finally {
			taxFormSaving = false;
		}
	}

	async function downloadTaxForm() {
		downloadingForm = true;
		taxFormErr = '';
		try {
			const blob = await portalCompany.downloadTaxForm();
			const url = URL.createObjectURL(blob);
			const a = document.createElement('a');
			a.href = url;
			a.download = `tax-form-${taxForm?.form_type ?? 'document'}`;
			document.body.appendChild(a);
			a.click();
			a.remove();
			URL.revokeObjectURL(url);
		} catch (err) {
			taxFormErr = err instanceof Error ? err.message : m('portal.company.taxForm.downloadFailed');
		} finally {
			downloadingForm = false;
		}
	}

	async function saveContact(e: Event) {
		e.preventDefault();
		contactSaving = true;
		contactMsg = '';
		contactErr = '';
		try {
			const saved = await portalCompany.updateContact({ email, phone, address });
			// A new email is staged for the customer's approval, not applied: the
			// field goes back to the address still in force, and the message says
			// it was submitted rather than saved.
			email = saved.email ?? '';
			contactMsg = saved.email_change_submitted
				? m('portal.company.contact.emailSubmitted')
				: m('portal.company.contact.saved');
		} catch (err) {
			contactErr = err instanceof Error ? err.message : m('portal.company.contact.saveFailed');
		} finally {
			contactSaving = false;
		}
	}

	async function submitBankChange(e: Event) {
		e.preventDefault();
		bankErr = '';
		bankMsg = '';
		bankFieldErrors = missingFields(bankCountry, bankValues);
		if (Object.keys(bankFieldErrors).length) {
			bankErr = m('portal.company.bank.fixFields');
			return;
		}
		bankSaving = true;
		try {
			await portalCompany.requestBankChange(bankPayload(bankCountry, bankValues));
			for (const key of Object.keys(bankValues) as BankField[]) bankValues[key] = '';
			bankCountry = '';
			bankMsg = m('portal.company.bank.submitted');
		} catch (err) {
			const fields = serverFieldErrors(err);
			if (fields) {
				bankFieldErrors = fields;
				bankErr = m('portal.company.bank.fixFields');
			} else {
				bankErr = err instanceof Error ? err.message : m('portal.company.bank.requestFailed');
			}
		} finally {
			bankSaving = false;
		}
	}

	function onBankCountryChange() {
		// A field error from another country's layout no longer applies.
		bankFieldErrors = {};
		bankErr = '';
	}

	async function submitTaxChange(e: Event) {
		e.preventDefault();
		taxSaving = true;
		taxErr = '';
		taxMsg = '';
		try {
			const staged = await portalCompany.requestTaxIdChange(taxId);
			taxId = '';
			taxMsg = staged ? m('portal.company.tax.submitted') : m('portal.company.tax.unchanged');
		} catch (err) {
			taxErr = err instanceof Error ? err.message : m('portal.company.tax.requestFailed');
		} finally {
			taxSaving = false;
		}
	}

	onMount(load);
</script>

{#snippet outcome(req: PortalChangeRequest)}
	<div
		class="outcome"
		class:rejected={req.status === 'rejected'}
		data-testid={`portal-change-outcome-${req.change_type}`}
	>
		<p>
			{req.status === 'rejected'
				? m('portal.company.outcome.rejected', {
						changeType: changeTypeLabel(req.change_type),
						date: formatDate(req.reviewed_at ?? req.created_at)
					})
				: m('portal.company.outcome.approved', {
						changeType: changeTypeLabel(req.change_type),
						date: formatDate(req.reviewed_at ?? req.created_at)
					})}
		</p>
		{#if req.supplier_message}
			<p class="outcome-note">
				{m('portal.company.outcome.note', { note: req.supplier_message })}
			</p>
		{/if}
	</div>
{/snippet}

<div class="page">
	<header>
		<h1>{m('portal.company.title')}</h1>
		{#if info}<p class="sub">{info.name}</p>{/if}
	</header>

	<!-- Nothing editable renders until the record has loaded: a contact form
	     shown blank after a failed read would save those blanks over the
	     supplier's real email, phone and address. -->
	{#if !info && portalCompany.error}
		<LoadError message={portalCompany.error} onretry={load} testId="portal-company-load-error" />
	{:else if !info}
		<LoadingState label={m('portal.common.loading')} />
	{:else}
		{#if pending}
			<div class="banner">
				{m('portal.company.pendingBanner', { changeType: changeTypeLabel(pending.change_type) })}
			</div>
		{/if}

		<!-- Live-apply contact fields -->
		<section class="card">
			<h2>{m('portal.company.contact.title')}</h2>
			<p class="note">{m('portal.company.contact.note')}</p>
			{#if contactErr}<div class="error" role="alert">{contactErr}</div>{/if}
			<div role="status">{#if contactMsg}<div class="message">{contactMsg}</div>{/if}</div>
			<form onsubmit={saveContact}>
				<label>
					{m('portal.company.contact.email')}
					<input
						type="email"
						bind:value={email}
						aria-describedby={info.pending_email_change ? 'portal-email-pending' : undefined}
					/>
				</label>
				{#if info.pending_email_change}
					<p class="note" id="portal-email-pending" data-testid="portal-email-pending">
						{m('portal.company.contact.emailPending')}
					</p>
				{/if}
				<label>
					{m('portal.company.contact.phone')}
					<input type="text" bind:value={phone} />
				</label>
				<label>
					{m('portal.company.contact.address')}
					<input type="text" bind:value={address} />
				</label>
				<button type="submit" class="btn-primary" disabled={contactSaving}>
					{contactSaving ? m('portal.company.contact.saving') : m('portal.company.contact.save')}
				</button>
			</form>
		</section>

		<!-- Staged: bank details -->
		<section class="card" id="bank-details" aria-labelledby="bank-details-title">
			<h2 id="bank-details-title" tabindex="-1">{m('portal.company.bank.title')}</h2>
			<p class="note">
				{m('portal.company.bank.note')}
				{#if info?.has_bank_details}<span class="tag">{m('portal.company.bank.onFile')}</span>{/if}
			</p>
			{#if latestBank && latestBank.status !== 'pending'}
				{@render outcome(latestBank)}
			{/if}
			{#if bankErr}<div class="error" role="alert">{bankErr}</div>{/if}
			<div role="status">{#if bankMsg}<div class="message">{bankMsg}</div>{/if}</div>
			<form onsubmit={submitBankChange} novalidate>
				<label>
					{m('portal.company.bank.country')}
					<select
						bind:value={bankCountry}
						onchange={onBankCountryChange}
						aria-invalid={bankFieldErrors.country ? 'true' : undefined}
						aria-describedby={bankFieldErrors.country ? 'bank-err-country' : undefined}
						data-testid="portal-bank-country"
					>
						<option value="">{m('portal.company.bank.countryPlaceholder')}</option>
						{#each countryOptions as option (option.code)}
							<option value={option.code}>{option.name}</option>
						{/each}
					</select>
					{#if bankFieldErrors.country}
						<span class="field-error" id="bank-err-country">
							{m(BANK_ERROR_KEY[bankFieldErrors.country])}
						</span>
					{/if}
				</label>
				{#each bankFields as field (field)}
					<label>
						{m(BANK_FIELD_LABEL[field])}
						<input
							type="text"
							bind:value={bankValues[field]}
							autocomplete="off"
							aria-invalid={bankFieldErrors[field] ? 'true' : undefined}
							aria-describedby={bankFieldErrors[field] ? `bank-err-${field}` : undefined}
							data-testid={`portal-bank-${field}`}
						/>
						{#if bankFieldErrors[field]}
							<span class="field-error" id={`bank-err-${field}`}>
								{m(BANK_ERROR_KEY[bankFieldErrors[field]!])}
							</span>
						{/if}
					</label>
					{#if field === 'wire_routing_number'}
						<p class="note">{m('portal.company.bank.wireRoutingHint')}</p>
					{/if}
				{/each}
				<button
					type="submit"
					class="btn-primary"
					disabled={bankSaving || !!pending || !bankCountry}
				>
					{bankSaving ? m('portal.company.bank.submitting') : m('portal.company.bank.request')}
				</button>
			</form>
		</section>

		<!-- Staged: tax ID -->
		<section class="card" id="tax-id" aria-labelledby="tax-id-title">
			<h2 id="tax-id-title" tabindex="-1">{m('portal.company.tax.title')}</h2>
			<p class="note">
				{m('portal.company.tax.note')}
				{#if info?.tax_id_last4}<span class="tag">{m('portal.company.tax.ending', { last4: info.tax_id_last4 })}</span>{/if}
			</p>
			{#if latestTax && latestTax.status !== 'pending'}
				{@render outcome(latestTax)}
			{/if}
			{#if taxErr}<div class="error" role="alert">{taxErr}</div>{/if}
			<div role="status">{#if taxMsg}<div class="message">{taxMsg}</div>{/if}</div>
			<form onsubmit={submitTaxChange}>
				<label>
					{m('portal.company.tax.new')}
					<input type="text" bind:value={taxId} autocomplete="off" />
				</label>
				<button type="submit" class="btn-primary" disabled={taxSaving || !!pending || !taxId}>
					{taxSaving ? m('portal.company.tax.submitting') : m('portal.company.tax.request')}
				</button>
			</form>
		</section>

		<!-- Tax forms: W-9 (US) / W-8 (foreign) — uploaded live -->
		<section class="card" id="tax-form" aria-labelledby="tax-form-title">
			<h2 id="tax-form-title" tabindex="-1">{m('portal.company.taxForm.title')}</h2>
			<p class="note">
				{m('portal.company.taxForm.note')}
				{#if taxForm?.on_file}
					<span class="tag">
						{FORM_TYPE_LABEL[taxForm.form_type ?? ''] ?? m('portal.company.taxForm.onFile')}
						{#if taxForm.received_date}{m('portal.company.taxForm.received', { date: formatDate(taxForm.received_date) })}{/if}
					</span>
				{/if}
			</p>
			{#if taxFormErr}<div class="error" role="alert">{taxFormErr}</div>{/if}
			<div role="status">{#if taxFormMsg}<div class="message">{taxFormMsg}</div>{/if}</div>

			{#if taxForm?.on_file}
				<p class="note">
					{m('portal.company.taxForm.onFileNote')}
					<button
						type="button"
						class="btn-ghost"
						onclick={downloadTaxForm}
						disabled={downloadingForm}
					>
						{downloadingForm ? m('portal.company.taxForm.preparing') : m('portal.company.taxForm.download')}
					</button>
				</p>
			{/if}

			<form onsubmit={submitTaxForm}>
				<label>
					{m('portal.company.taxForm.formType')}
					<select bind:value={taxFormType}>
						<option value="w9">{m('portal.company.taxForm.optionW9')}</option>
						<option value="w8">{m('portal.company.taxForm.optionW8')}</option>
					</select>
				</label>
				<label>
					{m('portal.company.taxForm.signedForm')}
					<input
						type="file"
						accept="application/pdf,image/png,image/jpeg,image/tiff"
						onchange={onTaxFormFile}
					/>
				</label>
				<button type="submit" class="btn-primary" disabled={taxFormSaving || !taxFormFile}>
					{taxFormSaving ? m('portal.company.taxForm.uploading') : taxForm?.on_file ? m('portal.company.taxForm.replace') : m('portal.company.taxForm.upload')}
				</button>
			</form>
		</section>

		<!-- Security: two-factor authentication (TOTP) -->
		<section class="card">
			<h2>{m('portal.company.mfa.title')}</h2>
			<p class="note">
				{m('portal.company.mfa.note')}
				{#if mfaEnabled}<span class="tag">{m('portal.company.mfa.on')}</span>{/if}
			</p>
			{#if mfaErr}<div class="error" role="alert">{mfaErr}</div>{/if}
			<div role="status">{#if mfaMsg}<div class="message">{mfaMsg}</div>{/if}</div>

			{#if mfaEnabled && !disableMode}
				<button type="button" class="btn-danger" onclick={() => (disableMode = true)}>
					{m('portal.company.mfa.turnOff')}
				</button>
			{:else if disableMode}
				<form onsubmit={confirmDisable}>
					<label>
						{m('portal.company.mfa.enterCodeToDisable')}
						<input
							type="text"
							inputmode="numeric"
							autocomplete="one-time-code"
							bind:value={disableCode}
							maxlength="8"
						/>
					</label>
					<div class="action-row">
						<button
							type="button"
							class="btn-cancel"
							onclick={() => {
								disableMode = false;
								disableCode = '';
								mfaErr = '';
							}}>{m('portal.company.mfa.cancel')}</button
						>
						<button type="submit" class="btn-danger" class:armed={!!disableCode} disabled={mfaBusy || !disableCode}>
							{mfaBusy ? m('portal.company.mfa.turningOff') : m('portal.company.mfa.turnOffBtn')}
						</button>
					</div>
				</form>
			{:else if mfaEnroll}
				<p class="note">{m('portal.company.mfa.scanHint')}</p>
				<img class="qr" src={mfaEnroll.qr_code_data_url} alt={m('portal.company.mfa.qrAlt')} />
				<p class="note">
					{m('portal.company.mfa.manualKey')} <code class="secret">{mfaEnroll.secret}</code>
				</p>
				<form onsubmit={confirmEnroll}>
					<label>
						{m('portal.company.mfa.authCode')}
						<input
							type="text"
							inputmode="numeric"
							autocomplete="one-time-code"
							bind:value={mfaCode}
							maxlength="8"
						/>
					</label>
					<div class="action-row">
						<button
							type="button"
							class="btn-cancel"
							onclick={() => {
								mfaEnroll = null;
								mfaCode = '';
								mfaErr = '';
							}}>{m('portal.company.mfa.cancel')}</button
						>
						<button type="submit" class="btn-primary" disabled={mfaBusy || !mfaCode}>
							{mfaBusy ? m('portal.company.mfa.verifying') : m('portal.company.mfa.confirm')}
						</button>
					</div>
				</form>
			{:else}
				<button type="button" class="btn-primary" onclick={startEnroll} disabled={mfaBusy}>
					{mfaBusy ? m('portal.company.mfa.starting') : m('portal.company.mfa.setUp')}
				</button>
			{/if}
		</section>
	{/if}
</div>

<style>
	.page {
		max-width: 700px;
		margin: 0 auto;
	}
	header {
		margin-bottom: 20px;
	}
	h1 {
		margin: 0;
		font-size: 1.25rem;
	}
	.sub {
		margin: 4px 0 0;
		color: var(--text-muted);
		font-size: 0.9rem;
	}
	.banner {
		background: color-mix(in srgb, var(--warning) 12%, transparent);
		border: 1px solid color-mix(in srgb, var(--warning) 40%, transparent);
		color: var(--warning);
		padding: 10px 14px;
		border-radius: 4px;
		margin-bottom: 16px;
		font-size: 0.9rem;
	}
	.card {
		background: var(--surface);
		border: 1px solid var(--border);
		border-radius: 6px;
		padding: 18px 20px;
		margin-bottom: 18px;
	}
	h2 {
		margin: 0 0 4px;
		font-size: 1rem;
	}
	.note {
		margin: 0 0 14px;
		color: var(--text-muted);
		font-size: 0.82rem;
	}
	.tag {
		display: inline-block;
		margin-left: 6px;
		padding: 1px 8px;
		border-radius: 999px;
		background: var(--bg);
		border: 1px solid var(--border);
		font-size: 0.72rem;
	}
	form {
		display: flex;
		flex-direction: column;
		gap: 12px;
	}
	label {
		display: flex;
		flex-direction: column;
		gap: 4px;
		font-size: 0.82rem;
		color: var(--text-muted);
	}
	input {
		padding: 8px 10px;
		border: 1px solid var(--border);
		border-radius: 4px;
		background: var(--bg);
		color: var(--text);
		font-size: 0.9rem;
	}
	/* Layout only: a lone action in a column form keeps its own width. */
	.btn-primary,
	.btn-danger {
		align-self: flex-start;
	}
	select {
		padding: 8px 10px;
		border: 1px solid var(--border);
		border-radius: 4px;
		background: var(--bg);
		color: var(--text);
		font-size: 0.9rem;
	}
	.error {
		background: color-mix(in srgb, var(--danger) 10%, transparent);
		border: 1px solid color-mix(in srgb, var(--danger) 30%, transparent);
		color: var(--danger);
		padding: 8px 12px;
		border-radius: 4px;
		margin-bottom: 10px;
		font-size: 0.85rem;
	}
	.message {
		background: color-mix(in srgb, var(--success) 12%, transparent);
		border: 1px solid color-mix(in srgb, var(--success) 35%, transparent);
		color: var(--success);
		padding: 8px 12px;
		border-radius: 4px;
		margin-bottom: 10px;
		font-size: 0.85rem;
	}
	.field-error {
		color: var(--danger);
		font-size: 0.78rem;
	}
	.outcome {
		border: 1px solid color-mix(in srgb, var(--success) 35%, transparent);
		background: color-mix(in srgb, var(--success) 8%, transparent);
		border-radius: 4px;
		padding: 8px 12px;
		margin-bottom: 12px;
		font-size: 0.85rem;
	}
	.outcome.rejected {
		border-color: color-mix(in srgb, var(--danger) 30%, transparent);
		background: color-mix(in srgb, var(--danger) 8%, transparent);
	}
	.outcome p {
		margin: 0;
	}
	.outcome-note {
		margin-top: 4px !important;
		white-space: pre-wrap;
	}
	.action-row {
		display: flex;
		gap: 8px;
	}
	.qr {
		display: block;
		width: 168px;
		height: 168px;
		border-radius: 6px;
		background: #fff;
		padding: 8px;
		margin-bottom: 12px;
	}
	.secret {
		font-family: monospace;
		background: var(--bg);
		border: 1px solid var(--border);
		border-radius: 4px;
		padding: 2px 6px;
		font-size: 0.8rem;
		word-break: break-all;
	}
</style>
