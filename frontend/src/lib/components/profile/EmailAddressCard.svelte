<script lang="ts">
	/**
	 * Profile → Account → Email address: the person changing their own
	 * account's address (`/api/auth/account/email`, decisions §952).
	 *
	 * Asking changes nothing. The new address gets a link that opens
	 * `/profile/confirm-email`, and the change happens when it is confirmed
	 * there, signed in as this account. The card shows the request that is
	 * waiting and lets the person cancel it.
	 *
	 * `GET` answers whether this session may ask and why not, so nobody types an
	 * address to be refused. The answer to asking never says whether the new
	 * address already has an account, and neither may this card.
	 */
	import { onMount, tick } from 'svelte';
	import { api, ApiError } from '#lib/api.ts';
	import AccountStepUpDialog from '#lib/components/ui/AccountStepUpDialog.svelte';
	import LoadError from '#lib/components/ui/LoadError.svelte';
	import LoadingState from '#lib/components/ui/LoadingState.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import ProfileCard from '#lib/components/profile/ProfileCard.svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
	import type { StepUpProof } from '#lib/stores/auth.svelte.ts';
	import { apiErrorMessage } from '#lib/utils/apiError.ts';
	import { isAddressRefusal, lockedAddressKey, type EmailChangeStatus } from '#lib/utils/emailChange.ts';

	let current = $state<EmailChangeStatus | null>(null);
	let loadError = $state<string | null>(null);
	let open = $state(false);
	let newEmail = $state('');
	/** What is wrong with the typed address, shown on its own field. */
	let addressError = $state<string | null>(null);
	let addressEl = $state<HTMLInputElement | null>(null);
	let cancelling = $state(false);
	let statusEl = $state<HTMLElement | null>(null);

	async function load() {
		loadError = null;
		try {
			current = await api.get<EmailChangeStatus>('/api/auth/account/email');
		} catch (err) {
			loadError = apiErrorMessage(err, m('workspaces.address.loadFailed'));
		}
	}
	onMount(() => void load());

	function start() {
		newEmail = '';
		addressError = null;
		open = true;
	}

	async function ask(proof: StepUpProof) {
		addressError = null;
		let pending: NonNullable<EmailChangeStatus['pending']>;
		try {
			pending = await api.post('/api/auth/account/email', {
				new_email: newEmail.trim(),
				step_up: proof
			});
		} catch (err) {
			// Refused before the proof is read, so what was typed there stands.
			// Every other refusal is the dialog's to show.
			if (!(err instanceof ApiError) || !isAddressRefusal(err.code)) throw err;
			addressError = err.message;
			await tick();
			addressEl?.focus();
			return;
		}
		current = { can_change: true, reason: null, pending };
		open = false;
	}

	async function cancel() {
		cancelling = true;
		try {
			await api.delete('/api/auth/account/email');
			if (current) current = { ...current, pending: null };
			toast(m('workspaces.address.cancelled'), 'success');
			// The button that had focus is gone.
			await tick();
			statusEl?.focus();
		} catch (err) {
			toast(apiErrorMessage(err, m('workspaces.address.cancelFailed')), 'error');
		} finally {
			cancelling = false;
		}
	}
</script>

<ProfileCard
	heading={m('workspaces.address.heading')}
	headingId="email-address-heading"
	testId="email-address-card"
>
	{#if loadError}
		<LoadError message={loadError} onretry={load} testId="email-address-load-failed" />
	{:else if !current}
		<LoadingState />
	{:else}
		<p class="hint" role="status" tabindex="-1" bind:this={statusEl} data-testid="email-address-status">
			{#if current.pending}
				{m('workspaces.address.pending', { email: current.pending.new_email })}
			{:else if current.can_change}
				{m('workspaces.address.hint')}
			{:else}
				{m(lockedAddressKey(current.reason))}
			{/if}
		</p>
		{#if current.pending || current.can_change}
			<div class="actions">
				{#if current.can_change}
					<button type="button" class="btn-secondary" onclick={start} data-testid="email-address-open">
						{current.pending ? m('workspaces.address.again') : m('workspaces.address.change')}
					</button>
				{/if}
				{#if current.pending}
					<button
						type="button"
						class="btn-secondary"
						onclick={cancel}
						disabled={cancelling}
						data-testid="email-address-cancel"
					>
						{m('workspaces.address.cancel')}
					</button>
				{/if}
			</div>
		{/if}
	{/if}
</ProfileCard>

<AccountStepUpDialog
	{open}
	operation="account_email_change"
	title={m('workspaces.address.dialogTitle')}
	confirmLabel={m('workspaces.address.send')}
	busyLabel={m('workspaces.address.sending')}
	testId="email-address-dialog"
	submit={ask}
	oncancel={() => (open = false)}
>
	<p class="modal-hint">{m('workspaces.address.dialogBody')}</p>
	<label>
		<span>{m('workspaces.address.newLabel')}</span>
		<input
			type="email"
			required
			maxlength="320"
			autocomplete="email"
			bind:value={newEmail}
			bind:this={addressEl}
			oninput={() => (addressError = null)}
			aria-invalid={addressError ? 'true' : undefined}
			aria-describedby={addressError ? 'email-address-new-error' : undefined}
			data-testid="email-address-new"
		/>
	</label>
	{#if addressError}
		<p class="field-error" id="email-address-new-error">{addressError}</p>
	{/if}
</AccountStepUpDialog>

<style>
	.field-error {
		margin: 0;
		color: var(--danger);
		font-size: 0.85rem;
	}
</style>
