<script lang="ts">
	/**
	 * Profile → Signed-in devices → Sign out everywhere (`POST
	 * /api/auth/sessions/revoke-others {"scope": "account"}`, #614 Phase 5,
	 * decisions §NEW-A-5).
	 *
	 * The device list and "sign out other sessions" act on THIS workspace's
	 * sessions. This is the account-wide remedy — every other sign-in, in every
	 * workspace the account belongs to — for someone who thinks their password
	 * is out. It reaches past this workspace, so it asks first, in a dialog
	 * rather than the list's two-click arming.
	 *
	 * The server allows it only from a session the account established with its
	 * own password or passkey (403 `account_proof_required` otherwise: a
	 * workspace's identity provider must not be able to end the person's
	 * sessions elsewhere). The page cannot know which kind of session it holds,
	 * so the refusal is stated here, in the reader's language, and the dialog
	 * stays open.
	 */
	import Modal from '#lib/components/ui/Modal.svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { auth } from '#lib/stores/auth.svelte.ts';
	import { errorMessage } from '#lib/utils/apiError.ts';

	let {
		open,
		onclose,
		ondone
	}: {
		open: boolean;
		onclose: () => void;
		/** Called with how many sessions ended, after the dialog has closed. */
		ondone: (revoked: number) => void;
	} = $props();

	let busy = $state(false);
	let error = $state<string | null>(null);

	$effect(() => {
		if (open) error = null;
	});

	async function confirm() {
		busy = true;
		error = null;
		try {
			const revoked = await auth.revokeOtherSessions('account');
			onclose();
			ondone(revoked);
		} catch (err) {
			error = errorMessage(err, m('profile.sessions.revokeOthersFailed'));
		} finally {
			busy = false;
		}
	}
</script>

<Modal
	{open}
	ariaLabel={m('workspaces.sessions.everywhereTitle')}
	title={m('workspaces.sessions.everywhereTitle')}
	width="sm"
	onclose={() => !busy && onclose()}
>
	<div data-testid="sign-out-everywhere-dialog">
		<p class="modal-hint">{m('workspaces.sessions.everywhereBody')}</p>
		{#if error}
			<p class="dialog-error" role="alert" data-testid="sign-out-everywhere-error">{error}</p>
		{/if}
		<div class="modal-footer">
			<button type="button" class="btn-cancel" onclick={onclose} disabled={busy}>
				{m('common.cancel')}
			</button>
			<button
				type="button"
				class="btn-danger"
				onclick={confirm}
				disabled={busy}
				data-testid="sign-out-everywhere-confirm"
			>
				{busy ? m('workspaces.sessions.everywhereBusy') : m('workspaces.sessions.everywhere')}
			</button>
		</div>
	</div>
</Modal>

<style>
	.dialog-error {
		margin: 0 0 12px;
		padding: 8px 12px;
		border: 1px solid color-mix(in srgb, var(--danger) 35%, transparent);
		border-radius: 6px;
		background: var(--danger-tint);
		color: var(--danger-on-tint);
		font-size: 0.85rem;
	}
</style>
