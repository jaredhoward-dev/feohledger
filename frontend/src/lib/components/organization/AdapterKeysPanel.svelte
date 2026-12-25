<script lang="ts">
	/**
	 * Organization → Provider keys: the sealed key of each single-key adapter
	 * block (sanctions, enrichment, financing, FX, QMS, PEPPOL, punch-out;
	 * decisions §659), one group per block from `ADAPTER_KEY_BLOCKS`.
	 *
	 * Keys are write-only. The status read gives the NAMES stored; a typed value
	 * lives in this component until the save that seals it, then is blanked, and
	 * goes with the component when the reader opens another section.
	 *
	 * A key is offered only for a provider that would use it (`adapterKeyState`).
	 * A key left on any other block can still be removed, with the same DELETE
	 * the unopenable-block recovery uses. The provider itself is chosen in
	 * `AdapterProviderForm` for every block that has one to choose (§936).
	 */
	import { tick } from 'svelte';
	import { ApiError } from '#lib/api.ts';
	import { CREDENTIAL_BLOCK_UNOPENABLE } from '#lib/api/refusalCodes.ts';
	import {
		getAdapterProviders,
		getProviderCredentials,
		resetProviderCredentials,
		updateProviderCredentials
	} from '#lib/api/providerCredentials.ts';
	import AdapterProviderForm from '#lib/components/organization/AdapterProviderForm.svelte';
	import CredentialResetPrompt from '#lib/components/organization/CredentialResetPrompt.svelte';
	import OrgSettingPanel from '#lib/components/organization/OrgSettingPanel.svelte';
	import PausedMarker from '#lib/components/organization/PausedMarker.svelte';
	import SecretField from '#lib/components/ui/SecretField.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
	import {
		credentialUpdate,
		type AdapterProviders,
		type CredentialBlock,
		type ProviderCredentialStatus
	} from '#lib/types/providerCredentials.ts';
	import {
		ADAPTER_KEY_BLOCKS,
		adapterKeyProblem,
		adapterKeyState,
		providerFormState,
		type AdapterKeyBlock,
		type ProviderDraft
	} from './adapterKeys.ts';

	let {
		settings,
		readOnly,
		userLoaded,
		initialStatus = null,
		initialProviders = null,
		drafts = $bindable({}),
		onstatus
	}: {
		/** `Organization.settings` as `GET /api/organization` serves it. */
		settings: unknown;
		/** Signed-in user is not an admin: every endpoint here would 403. */
		readOnly: boolean;
		/** `/auth/me` has resolved. */
		userLoaded: boolean;
		/** The stored names, when the page has them already. */
		initialStatus?: ProviderCredentialStatus | null;
		/** Which provider each block uses, when already read. */
		initialProviders?: AdapterProviders | null;
		/** Provider choices not saved yet, by block. The page's, so they outlive
		 *  this component; a typed key never goes in here. */
		drafts?: Record<string, ProviderDraft | undefined>;
		/** The stored names after a load, a save or a removal. */
		onstatus?: (status: ProviderCredentialStatus) => void;
	} = $props();

	const uid = $props.id();

	type Form = { value: string; clear: boolean; host: string; error: string; unopenable: boolean };
	const blank = (): Form => ({ value: '', clear: false, host: '', error: '', unopenable: false });

	// svelte-ignore state_referenced_locally
	let status = $state<ProviderCredentialStatus | null>(initialStatus);
	// svelte-ignore state_referenced_locally
	let providers = $state<AdapterProviders | null>(initialProviders);
	let loadFailed = $state(false);
	let forms = $state<Record<string, Form>>(
		Object.fromEntries(ADAPTER_KEY_BLOCKS.map((b) => [b.block, blank()]))
	);
	let busy = $state<CredentialBlock | null>(null);
	let armed = $state<CredentialBlock | null>(null);

	const stored = (block: CredentialBlock): string[] => status?.[block] ?? [];

	async function load() {
		loadFailed = false;
		try {
			const [names, chosen] = await Promise.all([
				status ?? getProviderCredentials(),
				getAdapterProviders()
			]);
			providers = chosen;
			accept(names);
		} catch {
			// Not "nothing is stored": that would be a claim about a key we could not read.
			loadFailed = true;
		}
	}
	// Once, and only for an admin: the read would 403 for anyone else.
	let requested = false;
	$effect(() => {
		if (!userLoaded || readOnly || requested) return;
		requested = true;
		if (!status || !providers) load();
	});

	function accept(next: ProviderCredentialStatus) {
		status = next;
		onstatus?.(next);
	}

	/** The server removed the block's key with the old provider or host. */
	function onProvider(block: CredentialBlock, next: AdapterProviders, keyDropped: boolean) {
		// This block's view alone: a new one resets its form, and another block's
		// form may hold a change not saved yet.
		if (providers) providers.blocks[block] = next.blocks[block];
		if (!keyDropped) return;
		forms[block] = blank();
		if (status) accept({ ...status, [block]: [] });
	}

	/** The provider form holds a new provider or host that is not saved, so a
	 *  key typed now would be stored for the old one. */
	function moving(b: AdapterKeyBlock): boolean {
		const view = providers?.blocks[b.block];
		if (!view || !b.config) return false;
		return providerFormState(b, view, drafts[b.block], status?.default_providers?.[b.block])
			.dropsKey;
	}

	/** The control just used may be gone now, so focus goes to its group. */
	async function focusGroup(block: CredentialBlock) {
		await tick();
		document.getElementById(`${uid}-${block}`)?.focus();
	}

	async function save(b: AdapterKeyBlock) {
		if (busy || moving(b)) return;
		const form = forms[b.block];
		const problem = adapterKeyProblem(b, form, form.host);
		form.error = problem ? m(problem) : '';
		if (problem) return;
		const body = credentialUpdate({
			[b.secret.path]: { value: form.value, clear: form.clear },
			...(b.hostPath ? { [b.hostPath]: { value: form.host, clear: false } } : {})
		});
		if (!body) return;
		busy = b.block;
		try {
			const next = await updateProviderCredentials(b.block, body);
			forms[b.block] = blank();
			accept(next);
			const name = m(b.titleKey);
			toast(
				body.set ? m('org.adapterKeys.saved', { name }) : m('org.adapterKeys.removed', { name }),
				'success'
			);
			// Another admin's save keeps a paused block paused (§703).
			if (next.paused_blocks?.includes(b.block)) toast(m('org.paused.savedStillPaused'), 'warning');
		} catch (err) {
			form.error = err instanceof Error ? err.message : m('org.toast.saveFailed');
			form.unopenable = err instanceof ApiError && err.code === CREDENTIAL_BLOCK_UNOPENABLE;
		} finally {
			busy = null;
		}
	}

	/** Remove a key no provider here uses. Two presses: the first arms. */
	async function removeUnused(b: AdapterKeyBlock) {
		if (busy) return;
		if (armed !== b.block) {
			armed = b.block;
			return;
		}
		armed = null;
		busy = b.block;
		forms[b.block].error = '';
		try {
			accept(await resetProviderCredentials(b.block));
			toast(m('org.adapterKeys.removed', { name: m(b.titleKey) }), 'success');
			await focusGroup(b.block);
		} catch (err) {
			forms[b.block].error = err instanceof Error ? err.message : m('org.toast.saveFailed');
		} finally {
			busy = null;
		}
	}

	function onCleared(block: CredentialBlock, next: ProviderCredentialStatus) {
		forms[block] = blank();
		accept(next);
		focusGroup(block);
	}
</script>

<OrgSettingPanel
	title={m('org.section.adapterKeys')}
	intro={m('org.adapterKeys.intro')}
	testId="adapter-keys"
	{readOnly}
	loading={(status === null || providers === null) && !loadFailed}
	{loadFailed}
	loadFailedMessage={m('org.adapterKeys.loadFailed')}
	onretry={load}
>
	{#each ADAPTER_KEY_BLOCKS as b (b.block)}
		{@const view = providers?.blocks[b.block]}
		{@const state = adapterKeyState(
			b,
			view ? { [b.block]: { provider: view.in_force } } : settings
		)}
		{@const form = forms[b.block]}
		{@const id = `${uid}-${b.block}`}
		{@const isMoving = moving(b)}
		{@const isStored = stored(b.block).includes(b.secret.path)}
		<fieldset {id} tabindex="-1" data-testid="adapter-keys-{b.block}" data-state={state.kind}>
			<legend>{m(b.titleKey)}</legend>
			{#if status?.paused_blocks?.includes(b.block)}
				<PausedMarker testId="paused-marker-{b.block}" />
			{/if}
			{#if view && b.config}
				<AdapterProviderForm
					block={b}
					{view}
					deploymentDefault={status?.default_providers?.[b.block]}
					keyStored={stored(b.block).length > 0}
					bind:draft={drafts[b.block]}
					onsaved={(next, keyDropped) => onProvider(b.block, next, keyDropped)}
				/>
			{/if}
			{#if state.kind === 'offered' && isMoving}
				<!-- No key field: the form above says to save the provider first. -->
			{:else if state.kind === 'offered'}
				{#if !view}
					<p class="note">{m('org.adapterKeys.provider', { provider: state.provider.label })}</p>
				{/if}
				{#if state.provider.stage === 'untested'}
					<p class="note caution" data-testid="adapter-keys-{b.block}-untested">
						{m('org.adapterKeys.untested', { provider: state.provider.label })}
					</p>
				{/if}
				{#if b.hostPath && isStored && !stored(b.block).includes(b.hostPath)}
					<p class="note caution">{m('org.adapterKeys.hostUnbound')}</p>
				{/if}
				<div class="fields">
					<SecretField
						id="{id}-secret"
						label={m(b.secret.labelKey)}
						bind:value={form.value}
						bind:clear={form.clear}
						configured={isStored}
						invalid={form.error !== '' && form.value.trim() === ''}
						describedBy={form.error ? `${id}-error` : undefined}
						oninput={() => (form.error = '')}
						testId="adapter-keys-{b.block}-secret"
					/>
					{#if b.hostPath}
						<div class="host">
							<label for="{id}-host">{m('org.adapterKeys.host')}</label>
							<input
								id="{id}-host"
								type="text"
								inputmode="url"
								autocomplete="off"
								autocapitalize="off"
								spellcheck="false"
								bind:value={form.host}
								oninput={() => (form.error = '')}
								aria-invalid={form.error !== '' && form.value.trim() !== '' ? 'true' : undefined}
								aria-describedby={form.error ? `${id}-host-hint ${id}-error` : `${id}-host-hint`}
								data-testid="adapter-keys-{b.block}-host"
							/>
							<p class="hint" id="{id}-host-hint">{m('org.adapterKeys.hostHint')}</p>
						</div>
					{/if}
				</div>
			{:else}
				{#if state.kind !== 'none' || !view}
					<p class="note">
						{#if state.kind === 'unfinished'}
							{m('org.adapterKeys.unfinished')}
						{:else if state.kind === 'unsupported'}
							{m(b.config ? 'org.adapterKeys.unsupportedPick' : 'org.adapterKeys.unsupported', {
								provider: state.name
							})}
						{:else}
							{m('org.adapterKeys.noProvider')}
						{/if}
					</p>
				{/if}
				{#if stored(b.block).length > 0}
					<p class="note">{m('org.adapterKeys.storedUnused')}</p>
				{/if}
			{/if}

			<!-- Always mounted, so a refusal is announced when it arrives (WCAG 4.1.3). -->
			<p class="error" role="alert" id="{id}-error" data-testid="adapter-keys-{b.block}-error">
				{isMoving ? '' : form.error}
			</p>
			{#if form.unopenable}
				<CredentialResetPrompt block={b.block} oncleared={(next) => onCleared(b.block, next)} />
			{/if}

			{#if state.kind === 'offered' && isMoving}
				<!-- Nor its button. -->
			{:else if state.kind === 'offered'}
				<!-- `aria-disabled`, not `disabled`: the button keeps the focus it was pressed with. -->
				<button
					type="button"
					class="btn-primary"
					aria-disabled={busy !== null}
					onclick={() => save(b)}
					data-testid="adapter-keys-{b.block}-save"
				>
					{busy === b.block ? m('org.common.saving') : m('org.adapterKeys.save')}
				</button>
			{:else if stored(b.block).length > 0}
				<button
					type="button"
					class="btn-danger"
					class:armed={armed === b.block}
					aria-disabled={busy !== null}
					onclick={() => removeUnused(b)}
					onblur={() => (armed = null)}
					data-testid="adapter-keys-{b.block}-remove"
				>
					{armed === b.block ? m('org.adapterKeys.removeConfirm') : m('org.adapterKeys.remove')}
				</button>
			{/if}
		</fieldset>
	{/each}
</OrgSettingPanel>

<style>
	/* `min-width: 0`: a fieldset's default is its min-content width, which
	   would scroll the page sideways at 320px (WCAG 1.4.10). */
	fieldset {
		border: 1px solid var(--border);
		border-radius: 6px;
		padding: 12px 14px;
		margin: 0 0 16px;
		min-width: 0;
	}

	legend {
		font-weight: 600;
		font-size: 0.9rem;
		padding: 0 4px;
	}

	.note {
		margin: 0 0 10px;
		font-size: 0.85rem;
		color: var(--text-muted);
		overflow-wrap: anywhere;
	}

	.note.caution {
		padding: 8px 12px;
		border-radius: 6px;
		background: var(--warning-tint);
		color: var(--warning-on-tint);
	}

	.fields {
		display: grid;
		gap: 14px;
		max-width: 480px;
		margin-bottom: 12px;
	}

	.host {
		display: flex;
		flex-direction: column;
		gap: 4px;
		min-width: 0;
	}

	/* The look of the `SecretField` beside it. */
	.host label {
		font-size: 0.78rem;
		font-weight: 500;
		color: var(--text-muted);
		text-transform: uppercase;
		letter-spacing: 0.03em;
	}

	.host input {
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

	.hint {
		margin: 2px 0 0;
		font-size: 0.78rem;
		line-height: 1.5;
		color: var(--text-muted);
	}

	.error {
		margin: 0 0 10px;
		font-size: 0.85rem;
		color: var(--danger);
	}

	.error:empty {
		margin: 0;
	}

	button[aria-disabled='true'] {
		opacity: 0.5;
		cursor: not-allowed;
	}
</style>
