<script lang="ts">
	import { replaceApprovalSteps } from '#lib/api/invoices.ts';
	import Modal from '#lib/components/ui/Modal.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { errorMessage } from '#lib/utils/apiError.ts';

	/**
	 * Confirm replacing an invoice's unreadable approval steps with the active
	 * workflow's (`POST /api/invoices/{id}/replace-approval-steps`, decisions
	 * §945). Opened by the invoice modal only when the server's `replace_steps`
	 * verdict is `null`; the server asks again under the row lock, and a refusal
	 * is stated here with nothing changed.
	 */
	let {
		invoiceId,
		onclose,
		onreplaced
	}: {
		invoiceId: string;
		onclose: () => void;
		onreplaced: () => void;
	} = $props();

	let replacing = $state(false);
	let failure = $state<string | null>(null);

	async function replace() {
		if (replacing) return;
		replacing = true;
		failure = null;
		try {
			await replaceApprovalSteps(invoiceId);
			toast(m('invoices.modal.replaceSteps.done'), 'success');
			onreplaced();
		} catch (err) {
			failure = errorMessage(err, m('invoices.modal.replaceSteps.failed'));
		} finally {
			replacing = false;
		}
	}
</script>

<Modal
	open
	ariaLabel={m('invoices.modal.replaceSteps.title')}
	title={m('invoices.modal.replaceSteps.title')}
	width="sm"
	{onclose}
>
	<p class="intro">{m('invoices.modal.replaceSteps.body')}</p>
	{#if failure}
		<p class="error" role="alert" data-testid="replace-steps-error">{failure}</p>
	{/if}
	<div class="modal-footer">
		<button type="button" class="btn-cancel" onclick={onclose}>{m('common.cancel')}</button>
		<button
			type="button"
			class="btn-primary"
			data-testid="replace-steps-confirm"
			disabled={replacing}
			onclick={replace}
		>
			{replacing ? m('invoices.modal.replaceSteps.replacing') : m('invoices.modal.replaceSteps.open')}
		</button>
	</div>
</Modal>

<style>
	.intro {
		margin: 0 0 12px;
		font-size: 13px;
		color: var(--text-muted);
	}
	.error {
		margin: 12px 0 0;
		font-size: 13px;
		color: var(--danger);
	}
</style>
