<script lang="ts">
	import { untrack, type Snippet } from 'svelte';
	import Modal from '#lib/components/ui/Modal.svelte';
	import PasswordInput from '#lib/components/auth/PasswordInput.svelte';
	import { auth, type StepUpOperation, type StepUpProof } from '#lib/stores/auth.svelte.ts';
	import { authErrorMessage } from '#lib/api/authRefusals.ts';
	import { ensureSlices, m } from '#lib/i18n/store.svelte.ts';
	import {
		buildAccountProof,
		initialNeeds,
		isWrongProof,
		needsFromRefusal,
		proofReady,
		type AccountProof
	} from '#lib/utils/accountStepUp.ts';
	import { isWebAuthnSupported } from '#lib/webauthn.ts';

	/**
	 * Confirm an owner-level action with the ACCOUNT step-up (decisions §703):
	 * the account's password, plus its second factor when it has one — a
	 * current authenticator code or a passkey (`utils/accountStepUp.ts`).
	 *
	 * Unlike `StepUpPrompt` (a second factor only, shown after the server asks),
	 * this IS the confirmation dialog: the action's own words come first, the
	 * proof fields under them, and the one button does the action. Which fields
	 * show is read off the account first and then off the server: a `403
	 * account_step_up_required` names in `needs` exactly the proofs it wants,
	 * and the dialog shows those and says so.
	 *
	 * `submit` performs the action with the collected proof and throws on any
	 * refusal; every refusal is shown here, in the reader's language, and the
	 * dialog stays open so the reader can correct it or cancel. On success the
	 * caller closes it (`open = false`).
	 *
	 * Renders settings-slice keys, so it loads that slice itself (it can open
	 * on any page: `layout/NoAdminNotice` mounts in the root layout).
	 */
	type Props = {
		open: boolean;
		/** The operation a passkey assertion is bound to (the server checks it). */
		operation: StepUpOperation;
		title: string;
		confirmLabel: string;
		busyLabel: string;
		/** A destructive / irreversible action styles its button as danger. */
		danger?: boolean;
		testId?: string;
		/** The action's own explanation, above the proof fields. */
		children?: Snippet;
		submit: (proof: StepUpProof) => Promise<void>;
		oncancel: () => void;
	};

	let {
		open,
		operation,
		title,
		confirmLabel,
		busyLabel,
		danger = false,
		testId = 'account-step-up',
		children,
		submit,
		oncancel
	}: Props = $props();

	void ensureSlices('settings');

	let password = $state('');
	let code = $state('');
	let needs = $state<AccountProof[]>(['password']);
	let error = $state<string | null>(null);
	let working = $state(false);
	const passkeyAvailable = isWebAuthnSupported();

	// A fresh dialog starts empty, with the account's own first guess: a
	// password or code typed for an earlier attempt is stale.
	$effect(() => {
		if (open) {
			password = '';
			code = '';
			error = null;
			needs = initialNeeds(untrack(() => auth.user));
		}
	});

	const wantsPassword = $derived(needs.includes('password'));
	const wantsSecond = $derived(needs.includes('second_factor'));
	const hint = $derived(
		wantsPassword && wantsSecond
			? m('org.accountStepUp.hintBoth')
			: wantsPassword
				? m('org.accountStepUp.hintPassword')
				: m('org.accountStepUp.hintSecondFactor')
	);

	async function send(values: { assertion?: unknown }) {
		working = true;
		error = null;
		try {
			await submit(buildAccountProof(needs, { password, code, ...values }));
		} catch (err) {
			const asked = needsFromRefusal(err);
			if (asked) needs = asked;
			// A code is single-use on the server: a refused one is stale.
			code = '';
			error = isWrongProof(err)
				? m('org.accountStepUp.failed')
				: authErrorMessage(err, m, 'stepUpPrompt.failed');
		} finally {
			working = false;
		}
	}

	function onsubmit(e: SubmitEvent) {
		e.preventDefault();
		if (working || !proofReady(needs, password, code)) return;
		void send({});
	}

	async function usePasskey() {
		if (working || (wantsPassword && !password)) return;
		working = true;
		error = null;
		let assertion: unknown;
		try {
			assertion = (await auth.passkeyStepUp(operation)).assertion;
		} catch (err) {
			error = authErrorMessage(err, m, 'stepUpPrompt.failed');
			working = false;
			return;
		}
		working = false;
		await send({ assertion });
	}
</script>

<Modal {open} ariaLabel={title} {title} width="sm" onclose={() => !working && oncancel()}>
	<form class="account-step-up" data-testid={testId} {onsubmit}>
		{@render children?.()}
		<p class="modal-hint" data-testid="account-step-up-hint">{hint}</p>
		{#if wantsPassword}
			<PasswordInput
				id="account-step-up-password"
				label={m('org.accountStepUp.passwordLabel')}
				autocomplete="current-password"
				bind:value={password}
			/>
		{/if}
		{#if wantsSecond}
			<label>
				<span>{m('stepUpPrompt.codeLabel')}</span>
				<input
					type="text"
					inputmode="numeric"
					pattern="[0-9]*"
					maxlength="8"
					autocomplete="one-time-code"
					data-testid="account-step-up-code"
					bind:value={code}
					disabled={working}
				/>
			</label>
			{#if passkeyAvailable}
				<button
					type="button"
					class="btn-cancel passkey"
					onclick={usePasskey}
					disabled={working || (wantsPassword && !password)}
				>
					{m('stepUpPrompt.usePasskey')}
				</button>
			{/if}
		{/if}
		{#if error}
			<p class="step-up-error" role="alert" data-testid="account-step-up-error">{error}</p>
		{/if}
		<div class="modal-footer">
			<button type="button" class="btn-cancel" onclick={oncancel} disabled={working}>
				{m('common.cancel')}
			</button>
			<button
				type="submit"
				class={danger ? 'btn-danger' : 'btn-primary'}
				disabled={working || !proofReady(needs, password, code)}
				data-testid="account-step-up-confirm"
			>
				{working ? busyLabel : confirmLabel}
			</button>
		</div>
	</form>
</Modal>

<style>
	.account-step-up {
		display: flex;
		flex-direction: column;
		gap: 12px;
	}

	.step-up-error {
		margin: 0;
		color: var(--danger);
		font-size: 0.85rem;
	}

	.passkey {
		align-self: flex-start;
	}
</style>
