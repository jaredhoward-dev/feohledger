<script lang="ts">
	/**
	 * Organization → Privacy contact (decisions §950).
	 *
	 * One optional address (`settings.privacy_contact`) that receives the
	 * sub-processor change notice as well as every active administrator, never
	 * instead of them, through its one audited writer,
	 * `PUT /api/organization/privacy-contact`.
	 *
	 * Removing it is its own button: an emptied field is not a request to
	 * remove. Admin-only: `readOnly` renders the notice, reads nothing.
	 */
	import { tick } from 'svelte';
	import OrgSettingPanel from '#lib/components/organization/OrgSettingPanel.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { getPrivacyContact, savePrivacyContact } from '#lib/api/orgControls.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { errorMessage } from '#lib/utils/apiError.ts';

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

	/** `undefined` until the read lands; `null` when there is no contact. */
	let stored = $state<string | null | undefined>(undefined);
	let email = $state('');
	let error = $state<string | null>(null);
	let loading = $state(false);
	let loadFailed = $state(false);
	let saving = $state(false);
	let requested = false;

	function adopt(next: string | null) {
		stored = next;
		email = next ?? '';
		error = null;
	}

	async function load() {
		loading = true;
		loadFailed = false;
		try {
			adopt((await getPrivacyContact()).email);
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

	async function put(next: string | null) {
		saving = true;
		error = null;
		try {
			adopt((await savePrivacyContact(next)).email);
			toast(m(next ? 'org.privacyContact.saved' : 'org.privacyContact.removed'), 'success');
		} catch (err) {
			// Stated and announced on the field, so no toast repeats it.
			error = errorMessage(err, m('org.toast.saveFailed'));
		} finally {
			saving = false;
		}
	}

	function submit(e: SubmitEvent) {
		e.preventDefault();
		if (saving || !email.trim()) return;
		void put(email.trim());
	}

	async function remove() {
		await put(null);
		// The button goes away with the address; keep the keyboard in the form.
		await tick();
		if (!stored) document.getElementById(`${uid}-email`)?.focus();
	}
</script>

<OrgSettingPanel
	title={m('org.section.privacyContact')}
	intro={m('org.privacyContact.intro')}
	testId="privacy-contact"
	{readOnly}
	loading={loading || (stored === undefined && !loadFailed)}
	{loadFailed}
	loadFailedMessage={m('org.privacyContact.loadFailed')}
	onretry={load}
>
	<form id="{uid}-form" onsubmit={submit}>
		<label for="{uid}-email">{m('org.privacyContact.field')}</label>
		<input
			id="{uid}-email"
			type="email"
			maxlength="254"
			autocomplete="off"
			bind:value={email}
			disabled={saving}
			aria-invalid={error ? 'true' : undefined}
			aria-describedby={error ? `${uid}-error ${uid}-hint` : `${uid}-hint`}
			data-testid="privacy-contact-email"
		/>
		{#if error}
			<p id="{uid}-error" class="error" role="alert">{error}</p>
		{/if}
		<p id="{uid}-hint" class="hint">{m('org.privacyContact.hint')}</p>
	</form>
	{#snippet footer()}
		<button
			type="submit"
			form="{uid}-form"
			class="btn-primary"
			disabled={saving || !email.trim() || email.trim() === stored}
			data-testid="privacy-contact-save"
		>
			{saving ? m('org.common.saving') : m('org.privacyContact.save')}
		</button>
		{#if stored}
			<button
				type="button"
				class="btn-secondary"
				disabled={saving}
				onclick={remove}
				data-testid="privacy-contact-remove"
			>
				{m('org.privacyContact.remove')}
			</button>
		{/if}
	{/snippet}
</OrgSettingPanel>

<style>
	label {
		display: block;
		margin-bottom: 4px;
		font-size: 0.82rem;
		font-weight: 500;
		color: var(--text-muted);
	}

	input {
		width: 100%;
		max-width: 360px;
		box-sizing: border-box;
		padding: 8px 10px;
		border: 1px solid var(--border);
		border-radius: 4px;
		background: var(--bg);
		color: var(--text);
		font: inherit;
		font-size: 0.88rem;
	}

	.hint,
	.error {
		margin: 6px 0 0;
		font-size: 0.82rem;
	}

	.hint {
		color: var(--text-muted);
	}

	.error {
		color: var(--danger-on-tint);
	}
</style>
