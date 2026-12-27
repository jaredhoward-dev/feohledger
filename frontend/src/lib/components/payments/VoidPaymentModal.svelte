<script lang="ts">
	/**
	 * Void a completed or in-flight payment, opened from a row of the /payments
	 * History tab. Mounted only while open. Which rows offer it is the server's
	 * verdict (`void_refusal`), read by the page.
	 */
	import Modal from '#lib/components/ui/Modal.svelte';
	import HelpTip from '#lib/components/help/HelpTip.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { retryVoidCardCancel, voidPayment } from '#lib/api/payments.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { voidCardOutcomeLabelKey, type Payment } from '#lib/types/payment.ts';
	import { errorMessage } from '#lib/utils/apiError.ts';
	import { formatMoney } from '#lib/utils/money.ts';

	type Props = {
		payment: Payment;
		/** Asked with the id it was opened on, so a late call cannot close the
		 *  dialog of another row. */
		onclose: (id: string) => void;
		/** Fired once the void (or a later card close) landed, so the page
		 *  re-reads what it changed. Never rejects into this dialog. */
		onchanged: () => void;
	};

	let { payment, onclose, onchanged }: Props = $props();

	// A settled payment's void holds the invoice instead of re-opening it, so
	// the dialog states that hold in place of the generic re-pay warning.
	const voidSettled = $derived(payment.status === 'completed');
	let voidReason = $state('');
	let voiding = $state(false);
	// The voided payment's card verdict, once the void has run. The dialog stays
	// open on it: both legs of a void are best-effort, so a bare success toast
	// would let the operator read "voided" as "the card is shut" — and a card
	// the provider did not close is still live and bearer-spendable. `null` is
	// the pre-void state and every case with nothing to report (`closed`,
	// `no_card`, a non-card payment), which closes the dialog as before.
	let voidCardResult = $state<Payment | null>(null);
	let retryingCardCancel = $state(false);
	// Why the last card-close retry did not close the card ('' = it did, or
	// none was tried). Stated in the dialog, never also toasted.
	let cardRetryError = $state('');

	const voidCardDisposition = $derived(voidCardResult?.void_card_disposition ?? null);
	// Only the retryable verdict gets a button. `not_closed_final` (the card was
	// already charged) is shown, because the card was NOT closed and the
	// operator must know — but a retry there can only fail forever, so offering
	// one would be a control that cannot work.
	const canRetryCardCancel = $derived(voidCardDisposition === 'not_closed_retryable');

	// The reason field's own error — set on submit, cleared as it is edited.
	let voidReasonError = $state('');
	let voidReasonInput = $state<HTMLInputElement | null>(null);

	// Closing mid-call would drop the answer (a card the void did not close,
	// still spendable), and the payment could be sent again while the first call
	// runs (decisions §998). Escape, the backdrop and the buttons all come
	// through here.
	const busy = $derived(voiding || retryingCardCancel);
	function close() {
		if (!busy) onclose(payment.id);
	}

	async function commitVoid() {
		if (busy) return;
		const id = payment.id;
		const reason = voidReason.trim();
		if (!reason) {
			// A field error, not a toast: beside the input, read with it through
			// `aria-describedby` when focus lands there (`docs/ui-patterns.md`
			// § Field validation).
			voidReasonError = m('payments.void.reasonRequired');
			voidReasonInput?.focus();
			return;
		}
		voiding = true;
		let voided: Payment;
		try {
			voided = await voidPayment(id, reason);
		} catch (err) {
			voiding = false;
			toast(errorMessage(err, m('payments.void.failed')), 'error');
			return;
		}
		// The void has landed. Nothing below may report it as failed: the
		// page's refresh reports its own failure, as a stale list.
		toast(m('payments.void.done'), 'success');
		// Branch on the SERVER's verdict, never on the raw outcome tag: a tag
		// this build doesn't know must not read as "closed" (decisions §132).
		const disposition = voided.void_card_disposition ?? null;
		if (disposition === 'not_closed_retryable' || disposition === 'not_closed_final') {
			voidCardResult = voided;
		} else {
			onclose(id);
		}
		voidReason = '';
		// Re-enabled only once the dialog has left the submit state, so no
		// second submit can reach a void that already landed.
		voiding = false;
		onchanged();
	}

	/**
	 * Finish the void's card leg. Server-side this is `payment.void`-gated and
	 * 409s on anything but an already-voided card payment, so it can only ever
	 * complete a reversal — never close a card while a payment still claims the
	 * money is in flight (decisions §96).
	 */
	async function commitCardCancelRetry() {
		if (!voidCardResult || busy) return;
		retryingCardCancel = true;
		cardRetryError = '';
		try {
			const retried = await retryVoidCardCancel(voidCardResult.id);
			voidCardResult = retried;
			if ((retried.void_card_disposition ?? null) === 'closed') {
				toast(m('payments.void.card.closed'), 'success');
			} else {
				cardRetryError = m('payments.void.card.retryFailed');
			}
		} catch (err) {
			cardRetryError = errorMessage(err, m('payments.void.card.retryFailed'));
			return;
		} finally {
			retryingCardCancel = false;
		}
		// Outside the try: a list that fails to refresh reports itself, and is
		// not a failed card close — the dialog must not say both.
		onchanged();
	}
</script>

<Modal
	ariaLabel={m('payments.void.title')}
	title={voidCardResult && voidCardDisposition !== 'closed'
		? m('payments.void.card.title')
		: m('payments.void.title')}
	onclose={close}
>
	<p class="modal-hint">
		<strong>{payment.invoice_number ?? payment.id.slice(0, 8)}</strong>
		{#if payment.vendor_name}· {payment.vendor_name}{/if}
		· {formatMoney(payment.amount, { currency: payment.currency })}
	</p>
	{#if voidCardResult}
		<!-- The void landed; its card leg did not. Both legs are best-effort so
		     the accounting void is never blocked by a provider outage — which
		     is exactly why the outcome has to be SAID here rather than left on
		     the audit row. Retry is offered only where it can work. -->
		{#if voidCardDisposition === 'closed'}
			<!-- A retry landed. Confirm it here rather than closing on a toast:
			     this panel is the record of the card being chased, so the
			     operator sees the outcome that ends the chase. -->
			<p class="modal-hint" data-testid="void-card-closed">
				{m('payments.void.card.closed')}
			</p>
		{:else}
			<p class="modal-warn" role="alert" data-testid="void-card-warning">
				{voidCardDisposition === 'not_closed_final'
					? m('payments.void.card.final')
					: m('payments.void.card.retryable')}
			</p>
		{/if}
		{#if voidCardResult.void_card_outcome}
			{@const labelKey = voidCardOutcomeLabelKey(voidCardResult.void_card_outcome)}
			<p class="modal-hint" data-testid="void-card-outcome">
				<!-- An unknown tag renders raw rather than being dropped or dressed
				     up as something friendlier: it is PII-free by construction
				     (`card_cancel_error:*` carries an exception TYPE, never the
				     provider's body) and the operator needs the literal value to
				     quote at support. -->
				{labelKey ? m(labelKey) : voidCardResult.void_card_outcome}
			</p>
		{/if}
		{#if cardRetryError}
			<p class="state error" role="alert" data-testid="void-card-retry-failed">
				{cardRetryError}
			</p>
		{/if}
		<div class="modal-footer">
			<button type="button" class="btn-cancel" disabled={busy} onclick={close} data-testid="void-card-close">
				{m('payments.close')}
			</button>
			{#if canRetryCardCancel}
				<button
					type="button"
					class="btn-primary"
					data-testid="void-card-retry"
					disabled={retryingCardCancel}
					onclick={commitCardCancelRetry}
				>
					{retryingCardCancel
						? m('payments.void.card.retrying')
						: m('payments.void.card.retry')}
				</button>
			{/if}
		</div>
	{:else}
		{#if voidSettled}
			<!-- The backend always holds a settled payment's invoice on void
			     (`services/settled_void_hold`): nothing records the money
			     coming back, and the voider is refused as the one who clears
			     that hold (decisions §646). Said before the click, not after,
			     and IN PLACE of the generic warning — its "re-opens for
			     re-payment" is exactly what does not happen here. -->
			<p class="modal-warn" id="void-settled-hold" data-testid="void-settled-hold">
				{m('payments.void.settledHold')}
				<HelpTip term="void" />
			</p>
		{:else}
			<p class="modal-warn" data-testid="void-repay-warning">
				{m('payments.void.warning')}
				<HelpTip term="void" />
			</p>
		{/if}
		<form onsubmit={(e) => { e.preventDefault(); commitVoid(); }}>
			<label>
				<span>{m('payments.void.reason')}</span>
				<input
					type="text"
					bind:value={voidReason}
					bind:this={voidReasonInput}
					oninput={() => (voidReasonError = '')}
					placeholder={m('payments.void.reasonPlaceholder')}
					maxlength="500"
					data-testid="void-reason"
					aria-invalid={voidReasonError ? 'true' : undefined}
					aria-describedby={voidSettled
						? 'void-settled-hold void-reason-error'
						: 'void-reason-error'}
					data-autofocus
				/>
			</label>
			<!-- Always in the DOM, so `aria-describedby` always resolves; empty
			     until a submit finds the reason missing. Focus moving to the
			     input is what reads it — no live region (§ Field validation). -->
			<p class="field-error" id="void-reason-error" data-testid="void-reason-error">{voidReasonError}</p>
			<div class="modal-footer">
				<button type="button" class="btn-cancel" disabled={busy} onclick={close}>
					{m('common.cancel')}
				</button>
				<button
					type="submit"
					class="btn-danger armed"
					data-testid="void-confirm"
					disabled={voiding}
				>
					{voiding ? m('payments.void.voiding') : m('payments.void.confirm')}
				</button>
			</div>
		</form>
	{/if}
</Modal>

<style>
	.state {
		color: var(--text-muted);
		padding: 0.75rem 0;
	}

	.state.error {
		color: var(--danger);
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
