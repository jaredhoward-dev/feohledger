<script lang="ts">
	/**
	 * Organization → Company profile.
	 *
	 * Pure view: the fields are the page's `company` state object, bound in, so
	 * an unsaved edit survives a panel switch (`panelState.ts`). The page owns
	 * the save (`saveProfile`, which also sends the org's `name`) and renders
	 * this inside its read-only `<fieldset>`.
	 */
	import CountrySelect from '#lib/components/ui/CountrySelect.svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { COUNTRY_CODES } from '#lib/utils/bankForm.ts';
	import type { CompanyContactField, CompanyFields } from './panelState.ts';

	let {
		fields = $bindable(),
		saving,
		onsave,
		nameError = $bindable(''),
		fieldErrors = $bindable({})
	}: {
		fields: CompanyFields;
		saving: boolean;
		onsave: () => void;
		/** The server's refusal of the name (decisions §809), shown under it. */
		nameError?: string;
		/** The server's refusal of a structured field (decisions §817), by key. */
		fieldErrors?: Partial<Record<CompanyContactField, string>>;
	} = $props();

	// The country list the backend's rule accepts (ISO 3166-1 alpha-2). Kosovo's
	// `XK` is user-assigned, not ISO: PEPPOL writes it `1A`, which no
	// `Intl.DisplayNames` names, so it is not offered here.
	const COMPANY_COUNTRY_CODES = COUNTRY_CODES.filter((c) => c !== 'XK');

	function clearError(field: CompanyContactField) {
		if (fieldErrors[field]) fieldErrors = { ...fieldErrors, [field]: undefined };
	}
</script>

<section class="card org-panel" id="org-company">
	<h2>{m('org.section.company')}</h2>
	<div class="form-grid">
		<label>
			<span>{m('org.company.name')}</span>
			<!-- The workspace-name rule's bound (decisions §809). -->
			<input
				id="org-company-name"
				type="text"
				bind:value={fields.name}
				maxlength="80"
				oninput={() => (nameError = '')}
				aria-invalid={nameError ? 'true' : undefined}
				aria-describedby={nameError ? 'org-company-name-error' : undefined}
			/>
			{#if nameError}
				<small id="org-company-name-error" class="field-error">{nameError}</small>
			{/if}
		</label>
		<label>
			<span>{m('org.company.taxId')}</span>
			<input type="text" bind:value={fields.taxId} placeholder={m('org.company.taxIdPlaceholder')} />
		</label>
		<label>
			<span>{m('org.company.vatNumber')}</span>
			<input type="text" bind:value={fields.vatNumber} />
		</label>
		<label>
			<span>{m('org.company.companiesHouseNumber')}</span>
			<input type="text" bind:value={fields.companiesHouseNumber} />
		</label>
		<label class="full-width">
			<span>{m('org.company.address')}</span>
			<textarea bind:value={fields.address} rows="2" placeholder={m('org.company.addressPlaceholder')}></textarea>
		</label>
		<label>
			<span>{m('org.company.city')}</span>
			<input
				id="org-company-city"
				type="text"
				bind:value={fields.city}
				maxlength="120"
				autocomplete="address-level2"
				oninput={() => clearError('city')}
				aria-invalid={fieldErrors.city ? 'true' : undefined}
				aria-describedby={fieldErrors.city ? 'org-company-city-error' : 'org-company-einvoice-hint'}
			/>
			{#if fieldErrors.city}
				<small id="org-company-city-error" class="field-error">{fieldErrors.city}</small>
			{/if}
		</label>
		<label>
			<span>{m('org.company.postalCode')}</span>
			<input
				id="org-company-postal_code"
				type="text"
				bind:value={fields.postalCode}
				maxlength="20"
				autocomplete="postal-code"
				oninput={() => clearError('postal_code')}
				aria-invalid={fieldErrors.postal_code ? 'true' : undefined}
				aria-describedby={fieldErrors.postal_code
					? 'org-company-postal_code-error'
					: 'org-company-einvoice-hint'}
			/>
			{#if fieldErrors.postal_code}
				<small id="org-company-postal_code-error" class="field-error">{fieldErrors.postal_code}</small>
			{/if}
		</label>
		<label>
			<span>{m('org.company.country')}</span>
			<CountrySelect
				id="org-company-country_code"
				bind:value={fields.countryCode}
				codes={COMPANY_COUNTRY_CODES}
				placeholder={m('org.company.countryNone')}
				invalid={!!fieldErrors.country_code}
				describedby={fieldErrors.country_code
					? 'org-company-country_code-error'
					: 'org-company-einvoice-hint'}
			/>
			{#if fieldErrors.country_code}
				<small id="org-company-country_code-error" class="field-error">{fieldErrors.country_code}</small>
			{/if}
		</label>
		<label>
			<span>{m('org.company.email')}</span>
			<input
				id="org-company-email"
				type="email"
				bind:value={fields.email}
				maxlength="254"
				autocomplete="email"
				oninput={() => clearError('email')}
				aria-invalid={fieldErrors.email ? 'true' : undefined}
				aria-describedby={fieldErrors.email ? 'org-company-email-error' : 'org-company-einvoice-hint'}
			/>
			{#if fieldErrors.email}
				<small id="org-company-email-error" class="field-error">{fieldErrors.email}</small>
			{/if}
		</label>
		<p id="org-company-einvoice-hint" class="hint full-width">{m('org.company.einvoiceHint')}</p>
		<label>
			<span>{m('org.company.phone')}</span>
			<input type="tel" bind:value={fields.phone} />
		</label>
		<label>
			<span>{m('org.company.website')}</span>
			<input type="url" bind:value={fields.website} placeholder={'https://'} />
		</label>
	</div>
	<div class="section-footer">
		<button class="btn-save-section" disabled={saving} onclick={onsave}>
			{saving ? m('org.common.saving') : m('org.company.save')}
		</button>
	</div>
</section>

<style>
	.field-error {
		color: var(--danger);
	}
	.hint {
		margin: 0;
		font-size: 0.8rem;
		color: var(--text-muted);
	}
	/* The page's panel recipe, copied: Svelte scopes a page's <style> to the
	   page, so a panel carries the rules its own markup needs. The form layout
	   (`.form-grid`, `.full-width`, `.section-footer`) is shared instead, from
	   app.css under `.org-panel` (decisions §530). */
	.card {
		background: var(--surface);
		border: 1px solid var(--border);
		border-radius: 8px;
		padding: 20px 24px;
	}

	.card h2 {
		font-size: 1rem;
		font-weight: 600;
		margin: 0 0 4px;
	}

	label {
		display: flex;
		flex-direction: column;
		gap: 4px;
	}

	label > span:first-child {
		font-size: 0.78rem;
		font-weight: 500;
		color: var(--text-muted);
		text-transform: uppercase;
		letter-spacing: 0.03em;
	}

	/* The page's text-entry recipe; see its comment on the checkbox / radio /
	   colour carve-outs. */
	input:not([type='checkbox']):not([type='radio']):not([type='color']),
	label :global(select),
	textarea {
		background: var(--bg);
		border: 1px solid var(--border);
		border-radius: 4px;
		padding: 8px 10px;
		font-size: 0.88rem;
		color: var(--text);
		font-family: inherit;
		width: 100%;
		box-sizing: border-box;
	}

	textarea {
		resize: vertical;
	}

	input:not([type='checkbox']):not([type='radio']):focus,
	label :global(select:focus),
	textarea:focus {
		outline: none;
		border-color: var(--accent);
		box-shadow: 0 0 0 2px color-mix(in srgb, var(--accent) 15%, transparent);
	}

	.btn-save-section {
		padding: 8px 18px;
		border-radius: 6px;
		border: none;
		background: var(--accent-strong);
		color: #fff;
		font-size: 0.85rem;
		font-weight: 500;
		cursor: pointer;
		font-family: inherit;
		white-space: nowrap;
	}

	.btn-save-section:hover:not(:disabled) {
		opacity: 0.85;
	}

	.btn-save-section:disabled {
		opacity: 0.5;
		cursor: not-allowed;
	}
</style>
