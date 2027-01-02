<script lang="ts">
	/**
	 * Accept a short / unverifiable settlement as final, opened from a row of
	 * the /payments History tab. Mounted only while open. Confirm-then-act: the
	 * money has already moved, so this closes the payable out at the figure the
	 * rail actually settled. Irreversible — it is not a void. Which rows offer
	 * it is the server's verdict (`accept_settlement_refusal`), read by the page.
	 */
	import Modal from '#lib/components/ui/Modal.svelte';
	import HelpTip from '#lib/components/help/HelpTip.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { acceptPaymentSettlement } from '#lib/api/payments.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import type { Payment } from '#lib/types/payment.ts';
	import { formatMoney } from '#lib/utils/money.ts';

	type Props = {
		payment: Payment;
		/** Asked with the id it was opened on, so a late call cannot close the
		 *  dialog of another row. */
		onclose: (id: string) => void;
		/** Fired once the acceptance landed. */
		onaccepted: () => void;
	};

	let { payment, onclose, onaccepted }: Props = $props();

	// Closing mid-call would drop the answer, and the row could be sent again
	// while the first call runs (decisions §998). Escape, the backdrop and the
	// buttons all come through here.
	function close() {
		if (!settlementBusy) onclose(payment.id);
	}

	let settlementReason = $state('');
	// The reason field's own error — set on submit, cleared as it is edited.
	let settlementReasonError = $state('');
	let settlementReasonInput = $state<HTMLInputElement | null>(null);
	let settlementBusy = $state(false);
	let settlementError = $state<string | null>(null);

	async function commitSettlement() {
		if (settlementBusy) return;
		const id = payment.id;
		const reason = settlementReason.trim();
		if (!reason) {
			// A field error beside the input (§ Field validation), not a toast.
			settlementReasonError = m('payments.settlement.reasonRequired');
			settlementReasonInput?.focus();
			return;
		}
		settlementBusy = true;
		settlementError = null;
		try {
			await acceptPaymentSettlement(id, reason);
		} catch (err) {
			// Persistent, not a toast that fades: the backend's 409 detail
			// ("already covers", "no held invoice") is the actionable half of
			// the refusal and the operator needs it while the dialog is open.
			settlementError = err instanceof Error ? err.message : m('payments.settlement.failed');
			return;
		} finally {
			settlementBusy = false;
		}
		// The acceptance landed; the page's refresh is outside the try so a list
		// that fails to reload can never read as a failed acceptance.
		toast(m('payments.settlement.done'), 'success');
		onclose(id);
		onaccepted();
	}
</script>

<Modal
	ariaLabel={m('payments.settlement.title')}
	title={m('payments.settlement.title')}
	onclose={close}
>
	<p class="modal-hint">
		<strong>{payment.invoice_number ?? payment.id.slice(0, 8)}</strong>
		{#if payment.vendor_name}· {payment.vendor_name}{/if}
	</p>
	<!-- Both figures side by side, neither derived from the other — and each
	     under the currency the SERVER stated for it. The authorized half used
	     to fall back to the org default while the settled half rendered
	     `settled_currency`, so a EUR payment read "Authorized $1,200.00"
	     above "Settled €1,150.00": a fabricated code, on the one screen whose
	     entire job is to let a human compare these two figures, and which
	     exists because a rail can settle in a currency we never authorized. -->
	<dl class="settlement-figures" data-testid="settlement-figures">
		<div>
			<dt>{m('payments.settlement.authorized')}</dt>
			<dd class="mono" data-testid="settlement-authorized-figure">
				{formatMoney(payment.amount, { currency: payment.currency })}
			</dd>
		</div>
		<div>
			<dt>{m('payments.settlement.settled')}</dt>
			<dd class="mono" data-testid="settlement-settled-figure">
				{formatMoney(payment.settled_amount, { currency: payment.settled_currency })}
			</dd>
		</div>
	</dl>

	<p class="modal-warn" data-testid="settlement-warning">
		{m('payments.settlement.warning')}
		<HelpTip term="settlement" />
	</p>
	{#if settlementError}
		<p class="state error" role="alert" data-testid="settlement-error">{settlementError}</p>
	{/if}
	<form onsubmit={(e) => { e.preventDefault(); commitSettlement(); }}>
		<label>
			<span>{m('payments.settlement.reason')}</span>
			<input
				type="text"
				bind:value={settlementReason}
				bind:this={settlementReasonInput}
				oninput={() => (settlementReasonError = '')}
				placeholder={m('payments.settlement.reasonPlaceholder')}
				maxlength="1000"
				data-testid="settlement-reason"
				aria-invalid={settlementReasonError ? 'true' : undefined}
				aria-describedby="settlement-reason-error"
				data-autofocus
			/>
		</label>
		<p class="field-error" id="settlement-reason-error" data-testid="settlement-reason-error">{settlementReasonError}</p>
		<div class="modal-footer">
			<button type="button" class="btn-cancel" disabled={settlementBusy} onclick={close}>
				{m('common.cancel')}
			</button>
			<button
				type="submit"
				class="btn-danger armed"
				data-testid="settlement-confirm"
				disabled={settlementBusy}
			>
				{settlementBusy
					? m('payments.settlement.busy')
					: m('payments.settlement.confirm')}
			</button>
		</div>
	</form>
</Modal>

<style>
	.state {
		color: var(--text-muted);
		padding: 0.75rem 0;
	}

	.state.error {
		color: var(--danger);
	}

	.settlement-figures {
		display: flex;
		flex-wrap: wrap;
		gap: 8px 20px;
		margin: 0 0 12px;
	}

	.settlement-figures dt {
		font-size: 0.72rem;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--text-muted);
	}

	.settlement-figures dd {
		margin: 2px 0 0;
		font-size: 0.95rem;
	}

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
