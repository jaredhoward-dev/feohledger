<script lang="ts">
	/**
	 * Release or dismiss a payment the sanctions / KYC gate parked at
	 * `pending_compliance`, opened from a row of the /payments History tab.
	 * Mounted only while open. Confirm-then-act: release re-runs the gate (and
	 * can dispatch money), dismiss gives up on the payment — neither should be a
	 * single stray click on a table row. Which rows offer which is the server's
	 * verdict (`release_refusal` / `dismiss_refusal`), read by the page.
	 */
	import Modal from '#lib/components/ui/Modal.svelte';
	import HelpTip from '#lib/components/help/HelpTip.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { api } from '#lib/api.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import type { Payment } from '#lib/types/payment.ts';
	import { formatMoney } from '#lib/utils/money.ts';

	type Props = {
		payment: Payment;
		mode: 'release' | 'dismiss';
		/** Asked with the id it was opened on, so a late call cannot close the
		 *  dialog of another row. */
		onclose: (id: string) => void;
		/** Fired once the release or dismissal landed. */
		onresolved: () => void;
	};

	let { payment, mode, onclose, onresolved }: Props = $props();

	// Closing mid-call would drop the answer, and the row could be sent again
	// while the first call runs (decisions §998). Escape, the backdrop and the
	// buttons all come through here.
	function close() {
		if (!complianceBusy) onclose(payment.id);
	}

	let complianceReason = $state('');
	// The dismiss reason's own error — set on submit, cleared as it is edited.
	let complianceReasonError = $state('');
	let complianceReasonInput = $state<HTMLInputElement | null>(null);
	let complianceBusy = $state(false);

	async function commitCompliance() {
		if (complianceBusy) return;
		const id = payment.id;
		const act = mode;
		const reason = complianceReason.trim();
		if (act === 'dismiss' && !reason) {
			// A field error beside the input (§ Field validation), not a toast.
			complianceReasonError = m('payments.compliance.reasonRequired');
			complianceReasonInput?.focus();
			return;
		}
		complianceBusy = true;
		try {
			if (act === 'release') {
				// The response carries the REAL post-release status: the backend
				// re-runs the gate, so a payment whose hold hasn't actually cleared
				// comes back still `pending_compliance`. Report what happened
				// instead of claiming success — this is never a bypass.
				const updated = await api.post<Payment>(`/api/payments/${id}/compliance/release`, {});
				toast(
					updated.status === 'pending_compliance'
						? m('payments.compliance.release.stillHeld')
						: m('payments.compliance.release.released'),
					updated.status === 'pending_compliance' ? 'error' : 'success'
				);
			} else {
				await api.post<Payment>(`/api/payments/${id}/compliance/dismiss`, { reason });
				toast(m('payments.compliance.dismiss.done'), 'success');
			}
		} catch (err) {
			const fallback =
				act === 'release'
					? m('payments.compliance.release.failed')
					: m('payments.compliance.dismiss.failed');
			toast(err instanceof Error ? err.message : fallback, 'error');
			return;
		} finally {
			complianceBusy = false;
		}
		// The release / dismiss landed. The page's refresh is outside the try, so
		// a list that fails to reload never reads as a failed release — which
		// would invite a second one.
		onclose(id);
		onresolved();
	}
</script>

<Modal
	ariaLabel={m('payments.compliance.dialogLabel')}
	title={mode === 'release'
		? m('payments.compliance.release.title')
		: m('payments.compliance.dismiss.title')}
	onclose={close}
>
	<p class="modal-hint">
		<strong>{payment.invoice_number ?? payment.id.slice(0, 8)}</strong>
		{#if payment.vendor_name}· {payment.vendor_name}{/if}
		· {formatMoney(payment.amount, { currency: payment.currency })}
	</p>
	<p class="modal-warn">
		{mode === 'release'
			? m('payments.compliance.release.warning')
			: m('payments.compliance.dismiss.warning')}
		<HelpTip term="compliance-hold" />
	</p>
	<form onsubmit={(e) => { e.preventDefault(); commitCompliance(); }}>
		{#if mode === 'dismiss'}
			<label>
				<span>{m('payments.compliance.reason')}</span>
				<input
					type="text"
					bind:value={complianceReason}
					bind:this={complianceReasonInput}
					oninput={() => (complianceReasonError = '')}
					placeholder={m('payments.compliance.reasonPlaceholder')}
					maxlength="1000"
					data-testid="compliance-reason"
					aria-invalid={complianceReasonError ? 'true' : undefined}
					aria-describedby="compliance-reason-error"
					data-autofocus
				/>
			</label>
			<p class="field-error" id="compliance-reason-error" data-testid="compliance-reason-error">{complianceReasonError}</p>
		{/if}
		<div class="modal-footer">
			<button type="button" class="btn-cancel" disabled={complianceBusy} onclick={close}>
				{m('common.cancel')}
			</button>
			{#if mode === 'release'}
				<button type="submit" class="btn-primary" disabled={complianceBusy}>
					{complianceBusy
						? m('payments.compliance.release.busy')
						: m('payments.compliance.release.confirm')}
				</button>
			{:else}
				<button
					type="submit"
					class="btn-danger armed"
					disabled={complianceBusy}
				>
					{complianceBusy
						? m('payments.compliance.dismiss.busy')
						: m('payments.compliance.dismiss.confirm')}
				</button>
			{/if}
		</div>
	</form>
</Modal>

<style>
	.field-error {
		margin: -8px 0 0;
		font-size: 0.82rem;
		line-height: 1.4;
		color: var(--danger);
	}

	.field-error:empty {
		display: none;
	}

	input[aria-invalid='true'] {
		border-color: var(--danger);
	}

	.modal-warn {
		font-size: 0.82rem;
		color: var(--text);
		margin: 0 0 14px;
		padding: 10px 12px;
		background: color-mix(in srgb, var(--danger) 8%, transparent);
		border: 1px solid color-mix(in srgb, var(--danger) 30%, transparent);
		border-radius: 4px;
	}
</style>
