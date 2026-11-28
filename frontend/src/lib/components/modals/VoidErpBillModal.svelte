<script lang="ts">
	import { voidErpBill, type VoidErpResult } from '#lib/api/invoices.ts';
	import Modal from '#lib/components/ui/Modal.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { errorMessage } from '#lib/utils/apiError.ts';

	/**
	 * Void the invoice's bill in the ERP, with the reason the audit trail keeps
	 * (`POST /api/invoices/{id}/void-erp`, decisions §595). Opened by the
	 * invoice modal only when the server's `void_erp` verdict is `null`; the
	 * server re-checks everything and reads the bill in the ERP first, so a
	 * refusal (a bill paid there, a payment staged meanwhile) is stated here, in
	 * the reader's language, and nothing moves.
	 */
	let {
		invoiceId,
		erpDocumentId,
		onclose,
		onvoided
	}: {
		invoiceId: string;
		/** The bill the reader saw: the void's idempotency key. */
		erpDocumentId: string;
		onclose: () => void;
		onvoided: (result: VoidErpResult) => void;
	} = $props();

	let reason = $state('');
	let voiding = $state(false);
	let voidError = $state<string | null>(null);

	async function handleSubmit() {
		const text = reason.trim();
		if (!text || voiding) return;
		voiding = true;
		voidError = null;
		try {
			const result = await voidErpBill(invoiceId, erpDocumentId, text);
			toast(m('invoices.modal.toast.erpBillVoided'), 'success');
			onvoided(result);
		} catch (err) {
			voidError = errorMessage(err, m('invoices.modal.toast.erpBillVoidFailed'));
		} finally {
			voiding = false;
		}
	}
</script>

<Modal
	open
	ariaLabel={m('invoices.modal.voidErp.title')}
	title={m('invoices.modal.voidErp.title')}
	width="sm"
	{onclose}
>
	<form
		data-testid="void-erp-form"
		onsubmit={(e) => {
			e.preventDefault();
			handleSubmit();
		}}
	>
		<p class="intro">{m('invoices.modal.voidErp.body')}</p>
		<p class="intro"><code>{erpDocumentId}</code></p>
		<label>
			<span>{m('invoices.modal.voidErp.reasonLabel')}</span>
			<textarea
				data-testid="void-erp-reason"
				placeholder={m('invoices.modal.voidErp.reasonPlaceholder')}
				bind:value={reason}
				rows="3"
				maxlength="500"
				required
			></textarea>
		</label>
		{#if voidError}
			<p class="error" role="alert" data-testid="void-erp-error">{voidError}</p>
		{/if}
		<div class="modal-footer">
			<button type="button" class="btn-cancel" onclick={onclose}>{m('common.cancel')}</button>
			<button
				type="submit"
				class="btn-danger"
				data-testid="void-erp-confirm"
				disabled={voiding || !reason.trim()}
			>
				{voiding ? m('invoices.modal.voidErp.voiding') : m('invoices.modal.voidErp.confirm')}
			</button>
		</div>
	</form>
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
