<script lang="ts">
	/**
	 * Which provider one adapter block uses, and the fields beside it (its host,
	 * the PEPPOL sender id). Part of `AdapterKeysPanel`, decisions §936.
	 *
	 * A new provider or host makes the server remove the stored key, so the form
	 * says so as soon as such a change is on it, before the save is pressed.
	 */
	import { tick } from 'svelte';
	import { ApiError } from '#lib/api.ts';
	import { updateAdapterProvider } from '#lib/api/providerCredentials.ts';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
	import type { AdapterProviders, AdapterProviderView } from '#lib/types/providerCredentials.ts';
	import {
		adapterProviderOptions,
		chosenProvider,
		providerFormState,
		type AdapterKeyBlock,
		type ProviderDraft
	} from './adapterKeys.ts';

	let {
		block,
		view,
		deploymentDefault,
		keyStored,
		draft = $bindable(),
		onsaved
	}: {
		block: AdapterKeyBlock;
		view: AdapterProviderView;
		/** The live provider a block naming none falls back to, if there is one. */
		deploymentDefault?: string;
		keyStored: boolean;
		/** What is typed and not saved; undefined shows what is stored. */
		draft?: ProviderDraft;
		onsaved: (next: AdapterProviders, keyDropped: boolean) => void;
	} = $props();

	const uid = $props.id();
	const config = $derived(block.config ?? []);
	const form = $derived(providerFormState(block, view, draft, deploymentDefault));
	const options = $derived(adapterProviderOptions(block, view, deploymentDefault));

	let error = $state('');
	/** The control the error is about, by path (`provider` is the picker). */
	let badField = $state('');
	let saving = $state(false);
	let root = $state<HTMLElement>();

	const note = $derived.by(() => {
		if (!form.dropsKey) return '';
		if (!keyStored) return form.live ? m('org.adapterKeys.saveProviderFirst') : '';
		return form.live ? m('org.adapterKeys.dropsKey') : m('org.adapterKeys.dropsKeyOff');
	});
	/** The sender's scheme and id are refused together. */
	const isBad = (path: string) =>
		badField !== '' && (path === badField || (badField === 'sender_scheme' && path === 'sender_value'));

	/** A host belongs to the provider it was entered for. */
	function pick(next: string) {
		const back = next === chosenProvider(view, deploymentDefault);
		const hosts = config
			.filter((f) => f.url)
			.map((f) => [f.path, (back && view.fields[f.path]) || '']);
		draft = { provider: next, fields: { ...form.fields, ...Object.fromEntries(hosts) } };
		clearError();
	}

	function type(path: string, value: string) {
		draft = { provider: form.provider, fields: { ...form.fields, [path]: value } };
		clearError();
	}

	function clearError() {
		error = badField = '';
	}

	/** The field a refusal is about, or `''` when it is about none on the form. */
	function refusedField(err: unknown): string {
		if (!(err instanceof ApiError)) return '';
		if (err.code === 'adapter_provider_unknown') return 'provider';
		const path = err.code === 'adapter_sender_invalid' ? 'sender_scheme' : err.params.field;
		return config.some((f) => f.path === path) ? String(path) : '';
	}

	async function save() {
		if (saving) return;
		clearError();
		const { body, dropsKey } = form;
		const keyWasStored = keyStored;
		if (!body) {
			error = m('org.adapterKeys.providerUnchanged');
			return;
		}
		saving = true;
		try {
			onsaved(await updateAdapterProvider(block.block, body), dropsKey);
			draft = undefined;
			const name = m(block.titleKey);
			toast(
				dropsKey && keyWasStored
					? m('org.adapterKeys.providerSavedKeyRemoved', { name })
					: m('org.adapterKeys.providerSaved', { name }),
				'success'
			);
		} catch (err) {
			error = err instanceof Error ? err.message : m('org.toast.saveFailed');
			badField = refusedField(err);
		} finally {
			saving = false;
		}
		if (badField) {
			// The fields are editable again, and focus is what reads the message.
			await tick();
			root?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus();
		}
	}
</script>

{#snippet fieldError(path: string)}
	<!-- Not a live region: focus moves to the field, which reads it. -->
	<p class="field-error" id="{uid}-{path}-error">{badField === path ? error : ''}</p>
{/snippet}

<div class="provider-form" bind:this={root}>
	<div class="field">
		<label for="{uid}-provider">{m('org.extraction.provider')}</label>
		<select
			id="{uid}-provider"
			value={form.provider}
			disabled={saving}
			onchange={(e) => pick(e.currentTarget.value)}
			aria-invalid={isBad('provider') ? 'true' : undefined}
			aria-describedby={isBad('provider') ? `${uid}-provider-error ${uid}-drop` : `${uid}-drop`}
			data-testid="adapter-provider-{block.block}"
		>
			{#each options as o (o.value)}
				<option value={o.value}>
					{#if o.kind === 'none'}
						{m('org.adapterKeys.none')}
					{:else if o.kind === 'default'}
						{m('org.adapterKeys.deploymentDefault', { provider: o.label })}
					{:else if o.kind === 'untested'}
						{m('org.adapterKeys.optionUntested', { provider: o.label })}
					{:else}
						{o.label}
					{/if}
				</option>
			{/each}
		</select>
		{@render fieldError('provider')}
	</div>
	{#if form.live}
		{#each config as f (f.path)}
			<div class="field">
				<label for="{uid}-{f.path}">{m(f.labelKey)}</label>
				<input
					id="{uid}-{f.path}"
					type="text"
					inputmode={f.url ? 'url' : undefined}
					placeholder={f.url ? 'https://' : undefined}
					autocomplete="off"
					autocapitalize="off"
					spellcheck="false"
					readonly={saving}
					value={form.fields[f.path]}
					oninput={(e) => type(f.path, e.currentTarget.value)}
					aria-invalid={isBad(f.path) ? 'true' : undefined}
					aria-describedby={isBad(f.path) ? `${uid}-${badField}-error` : undefined}
					data-testid="adapter-provider-{block.block}-{f.path}"
				/>
				{@render fieldError(f.path)}
			</div>
		{/each}
	{/if}
	<!-- Always rendered, so what it comes to say is announced (WCAG 4.1.3). -->
	<div role="status" id="{uid}-drop" data-testid="adapter-provider-{block.block}-drop">
		{#if note}<p class="drop">{note}</p>{/if}
	</div>
	{#if error && !badField}
		<p class="error" role="alert" data-testid="adapter-provider-{block.block}-error">{error}</p>
	{/if}
	<!-- `aria-disabled`, not `disabled`: the button keeps the focus it was pressed with. -->
	<button
		type="button"
		class="btn-secondary"
		aria-disabled={saving}
		onclick={save}
		data-testid="adapter-provider-{block.block}-save"
	>
		{saving ? m('org.common.saving') : m('org.adapterKeys.saveProvider')}
	</button>
</div>

<style>
	.provider-form {
		display: grid;
		gap: 12px;
		justify-items: start;
		max-width: 480px;
		margin-bottom: 16px;
	}

	.field {
		display: grid;
		gap: 4px;
		width: 100%;
		min-width: 0;
	}

	label {
		font-size: 0.78rem;
		font-weight: 500;
		color: var(--text-muted);
		text-transform: uppercase;
		letter-spacing: 0.03em;
	}

	select,
	input {
		width: 100%;
		box-sizing: border-box;
	}

	input {
		background: var(--bg);
		border: 1px solid var(--border);
		border-radius: 4px;
		padding: 8px 10px;
		font: inherit;
		font-size: 0.88rem;
		color: var(--text);
	}

	p {
		margin: 0;
		font-size: 0.85rem;
	}

	.drop {
		padding: 8px 12px;
		border-radius: 6px;
		background: var(--warning-tint);
		color: var(--warning-on-tint);
	}

	.error,
	.field-error {
		color: var(--danger);
	}

	.field-error:empty {
		display: none;
	}

	button[aria-disabled='true'] {
		border-color: var(--border);
		color: var(--text-muted);
		cursor: not-allowed;
	}
</style>
