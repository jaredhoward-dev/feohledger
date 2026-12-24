<script lang="ts">
	/**
	 * Which provider one adapter block uses, and the fields beside it (its host,
	 * the PEPPOL sender id). Part of `AdapterKeysPanel`, decisions §936.
	 *
	 * A new provider or host makes the server remove the stored key, so the form
	 * says so as soon as such a change is on it, before the save is pressed.
	 */
	import { ApiError } from '#lib/api.ts';
	import { updateAdapterProvider } from '#lib/api/providerCredentials.ts';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
	import type { AdapterProviders, AdapterProviderView } from '#lib/types/providerCredentials.ts';
	import {
		adapterProviderChange,
		adapterProviderOptions,
		chosenProvider,
		type AdapterKeyBlock
	} from './adapterKeys.ts';

	let {
		block,
		view,
		deploymentDefault,
		keyStored,
		onsaved
	}: {
		block: AdapterKeyBlock;
		view: AdapterProviderView;
		/** The live provider a block naming none falls back to, if there is one. */
		deploymentDefault?: string;
		keyStored: boolean;
		onsaved: (next: AdapterProviders, keyDropped: boolean) => void;
	} = $props();

	const uid = $props.id();
	const config = $derived(block.config ?? []);

	// Written by the controls; back to what is stored whenever a save lands.
	let provider = $derived(chosenProvider(view, deploymentDefault));
	let fields = $derived<Record<string, string>>(
		Object.fromEntries(config.map((f) => [f.path, view.fields[f.path] ?? '']))
	);
	let error = $state('');
	let badField = $state('');
	let saving = $state(false);

	const options = $derived(adapterProviderOptions(block, view, deploymentDefault));
	const live = $derived((provider || deploymentDefault || 'mock') !== 'mock');
	const change = $derived(
		adapterProviderChange(block, view, { provider, fields: live ? fields : {} }, deploymentDefault)
	);

	/** A host belongs to the provider it was entered for. */
	function pick(next: string) {
		const back = next === chosenProvider(view, deploymentDefault);
		provider = next;
		fields = {
			...fields,
			...Object.fromEntries(
				config.filter((f) => f.url).map((f) => [f.path, (back && view.fields[f.path]) || ''])
			)
		};
		clearError();
	}

	function clearError() {
		error = badField = '';
	}

	async function save() {
		if (saving || !change.body) return;
		const { body, dropsKey } = change;
		saving = true;
		clearError();
		try {
			onsaved(await updateAdapterProvider(block.block, body), dropsKey);
			toast(m('org.adapterKeys.providerSaved', { name: m(block.titleKey) }), 'success');
		} catch (err) {
			error = err instanceof Error ? err.message : m('org.toast.saveFailed');
			if (err instanceof ApiError) {
				if (typeof err.params.field === 'string') badField = err.params.field;
				else if (err.code === 'adapter_sender_invalid') badField = 'sender';
			}
		} finally {
			saving = false;
		}
	}
</script>

<div class="provider-form">
	<label>
		<span>{m('org.extraction.provider')}</span>
		<select
			value={provider}
			onchange={(e) => pick(e.currentTarget.value)}
			aria-describedby="{uid}-drop {uid}-error"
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
	</label>
	{#if live}
		{#each config as f (f.path)}
			<label>
				<span>{m(f.labelKey)}</span>
				<input
					type="text"
					inputmode={f.url ? 'url' : undefined}
					placeholder={f.url ? 'https://' : undefined}
					autocomplete="off"
					autocapitalize="off"
					spellcheck="false"
					value={fields[f.path]}
					oninput={(e) => {
						fields = { ...fields, [f.path]: e.currentTarget.value };
						clearError();
					}}
					aria-invalid={badField && f.path.startsWith(badField) ? 'true' : undefined}
					aria-describedby="{uid}-drop {uid}-error"
					data-testid="adapter-provider-{block.block}-{f.path}"
				/>
			</label>
		{/each}
	{/if}
	<!-- Both always mounted, so what they come to say is announced (WCAG 4.1.3). -->
	<p class="drop" role="status" id="{uid}-drop" data-testid="adapter-provider-{block.block}-drop">
		{keyStored && change.dropsKey ? m('org.adapterKeys.dropsKey') : ''}
	</p>
	<p class="error" role="alert" id="{uid}-error" data-testid="adapter-provider-{block.block}-error">
		{error}
	</p>
	<button
		type="button"
		class="btn-secondary"
		aria-disabled={saving || !change.body}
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

	label {
		display: grid;
		gap: 4px;
		width: 100%;
		min-width: 0;
	}

	label span {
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

	p:empty {
		display: none;
	}

	.drop {
		padding: 8px 12px;
		border-radius: 6px;
		background: var(--warning-tint);
		color: var(--warning-on-tint);
	}

	.error {
		color: var(--danger);
	}

	button[aria-disabled='true'] {
		opacity: 0.5;
		cursor: not-allowed;
	}
</style>
