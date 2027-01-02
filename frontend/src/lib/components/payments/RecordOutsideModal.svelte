<script lang="ts">
	/**
	 * Record a payment made outside FeohLedger (issue #517), opened from a
	 * payment-queue row's "Record as paid". Mounted only while open. Moves no
	 * money: it books what the customer already paid from its own bank or ERP,
	 * so the intro says so before anything else.
	 *
	 * Which rows offer it is the page's call, from the server's
	 * `record_outside_refusal`. A refusal of the record itself is stated here,
	 * localized by the API client, and the dialog stays open so nothing typed
	 * is lost.
	 */
	import { untrack } from 'svelte';
	import Modal from '#lib/components/ui/Modal.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import ErpPaymentSplit from '#lib/components/payments/ErpPaymentSplit.svelte';
	import RecordPaymentFields from '#lib/components/payments/RecordPaymentFields.svelte';
	import { api, ApiError } from '#lib/api.ts';
	import { recordPaymentOutside } from '#lib/api/payments.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import {
		erpPaymentParts,
		erpPrefill,
		spansSeveralRails,
		type QueueErpReportedPayment
	} from '#lib/types/erpReport.ts';
	import type { PaymentMethod } from '#lib/types/payment.ts';
	import { localToday } from '#lib/types/paymentExecution.ts';
	import { formatMoney } from '#lib/utils/money.ts';

	type Props = {
		/** The queue row being recorded. */
		item: {
			id: string;
			invoice_number: string;
			vendor_name: string;
			amount: string;
			payable_amount?: string;
			currency: string;
			erp_reported_payment?: QueueErpReportedPayment | null;
		};
		/** Asked with the id it was opened on, so a late call cannot close the
		 *  dialog of another row. */
		onclose: (id: string) => void;
		/** Fired with the invoice's id once its payment is recorded. */
		onrecorded: (invoiceId: string) => void;
	};

	let { item, onclose, onrecorded }: Props = $props();

	// Closing mid-call would drop the answer, and the row could be sent again
	// while the first call runs (decisions §998). Escape, the backdrop and the
	// buttons all come through here.
	function close() {
		if (!recording) onclose(item.id);
	}

	// The latest paid-on date offered: the reader's own calendar day. The
	// server allows one day past the UTC date for exactly this reader, so a
	// local "today" always passes and a later date is in the future anywhere.
	const recordMaxDate = localToday();

	// The ERP's report of the payment, and its breakdown, shown as `/exceptions`
	// shows it (decisions §413, §426), from the same server data: the row's
	// kept parts and the server's verdict on them. Shown only when it spans
	// more than one rail; one rail is just the method the form pre-fills.
	const recordReported = $derived(item.erp_reported_payment ?? null);
	const recordParts = $derived(erpPaymentParts(recordReported));
	const recordShowSplit = $derived(spansSeveralRails(recordParts));
	// The split is the record whatever rail is picked. `record-outside` would
	// book one rail and refuse (`external_payment_erp_split`), so the record
	// goes through the row's own one-click, which books the split, and names
	// no rail, as `/exceptions` does (decisions §426).
	const recordSplitStands = $derived(recordShowSplit && recordReported?.split_stands === true);
	// The ERP's product name for the pre-fill note, or the reader's own words
	// for "your ERP" when the adapter has none.
	const recordErpName = $derived(
		recordReported ? (recordReported.erp_name ?? m('payments.recordOutside.yourErp')) : null
	);

	// What the ERP already said — rail, reference, date — so nobody re-keys it.
	// A rail the ERP did not state stays unchosen rather than defaulting to ACH
	// (wrong for a cheque, which is how this started).
	const prefill = untrack(() => (recordReported ? erpPrefill(recordReported, recordMaxDate) : null));
	let recordMethod = $state<PaymentMethod | ''>(prefill ? prefill.method : 'ach');
	let recordReference = $state(prefill?.reference ?? '');
	let recordPaidOn = $state(prefill ? prefill.paidOn : recordMaxDate);
	let recording = $state(false);
	let recordError = $state('');
	// The exception a refusal points at (`external_payment_erp_split`: the ERP
	// reported a payment on several rails after this queue was loaded), so the
	// dialog can link to where it is recorded with its split; else null.
	let recordErrorExceptionId = $state<string | null>(null);

	async function commitRecordOutside() {
		if (recording) return;
		const reference = recordReference.trim();
		const method = recordMethod;
		const splitStands = recordSplitStands;
		const reported = recordReported;
		if (!reference || !recordPaidOn || (!method && !splitStands)) return;
		const target = item;
		recording = true;
		recordError = '';
		recordErrorExceptionId = null;
		try {
			if (splitStands && reported) {
				// The row's one-click: the payment and the row's resolve in one
				// transaction, at the figure the ERP states, with its split. No
				// `method`: the split is the record over any rail, so the audit's
				// `method_stated` stays null rather than a pick nobody made.
				await api.post(`/api/exceptions/${reported.exception_id}/record-erp-payment`, {
					reference,
					paid_on: recordPaidOn
				});
			} else if (method) {
				// No `amount`: the server binds it to what the invoice owes on
				// `paid_on` (net of credits, and of an accepted discount only while
				// its pay-by date holds). Sending the queue row's figure would 422 a
				// legitimate payment dated after the discount lapsed.
				await recordPaymentOutside({
					invoice_id: target.id,
					method,
					reference,
					paid_on: recordPaidOn
				});
			}
		} catch (err) {
			// Stated in the dialog (role="alert") beside the form, and only
			// there: a coded refusal names what to fix, and a second copy in a
			// toast would sit over the dialog (one error, one signal).
			recordError = err instanceof Error ? err.message : m('payments.recordOutside.failed');
			if (err instanceof ApiError && err.code === 'external_payment_erp_split') {
				const id = err.params.exception_id;
				recordErrorExceptionId = typeof id === 'string' && id ? id : null;
			}
			return;
		} finally {
			recording = false;
		}
		toast(m('payments.recordOutside.recorded', { invoice: target.invoice_number }), 'success');
		onrecorded(target.id);
	}
</script>

<Modal
	ariaLabel={m('payments.recordOutside.title')}
	title={m('payments.recordOutside.title')}
	onclose={close}
>
	<p class="modal-hint">
		<strong>{item.invoice_number}</strong>
		· {item.vendor_name}
	</p>
	<p class="modal-note">{m('payments.recordOutside.intro')}</p>
	<form onsubmit={(e) => { e.preventDefault(); commitRecordOutside(); }}>
		<div class="record-owed">
			<span class="record-owed-label">{m('payments.recordOutside.amountOwed')}</span>
			<!-- What the queue says a payment today would move; the server is
			     the authority on the figure it books (see `commitRecordOutside`). -->
			<strong class="mono" data-testid="record-amount-owed">
				{formatMoney(item.payable_amount ?? item.amount, { currency: item.currency })}
			</strong>
			<span class="record-owed-hint">{m('payments.recordOutside.amountHint')}</span>
		</div>
		{#if recordReported?.amount && recordErpName}
			<!-- What the ERP says was paid, in the code it stated, beside what
			     is owed in the invoice's own: rendered, never compared here
			     (the server refuses a figure that differs, decisions §386). -->
			<div class="record-owed">
				<span class="record-owed-label">
					{m('exceptions.erpPayment.reportedAmount', { erp: recordErpName })}
				</span>
				<strong class="mono" data-testid="record-erp-amount">
					{formatMoney(recordReported.amount, { currency: recordReported.amount_currency ?? null })}
				</strong>
			</div>
		{/if}
		{#if recordErpName}
			<p class="modal-note" data-testid="record-prefilled-from-erp">
				{m('payments.recordOutside.prefilledFromErp', { erp: recordErpName })}
			</p>
		{/if}
		{#if recordShowSplit && recordErpName}
			<ErpPaymentSplit
				parts={recordParts}
				currency={recordReported?.amount_currency ?? null}
				erp={recordErpName}
				stands={recordReported?.split_stands}
				idPrefix="record"
				testid="record"
			/>
		{/if}
		<RecordPaymentFields
			bind:method={recordMethod}
			bind:reference={recordReference}
			bind:paidOn={recordPaidOn}
			maxDate={recordMaxDate}
			idPrefix="record"
			methodFixed={recordSplitStands ? m('exceptions.erpPayment.splitMethod') : null}
		/>
		{#if recordError}
			<p class="review-error" role="alert" data-testid="record-error">
				{recordError}
				{#if recordErrorExceptionId}
					<a href="/exceptions?id={recordErrorExceptionId}" data-testid="record-error-exception">
						{m('payments.queue.openException')}
					</a>
				{/if}
			</p>
		{/if}
		<div class="modal-footer">
			<button type="button" class="btn-cancel" disabled={recording} onclick={close}>
				{m('common.cancel')}
			</button>
			<button
				type="submit"
				class="btn-primary"
				data-testid="record-confirm"
				disabled={recording ||
					(!recordMethod && !recordSplitStands) ||
					!recordReference.trim() ||
					!recordPaidOn ||
					recordPaidOn > recordMaxDate}
			>
				{recording ? m('payments.recordOutside.submitting') : m('payments.recordOutside.submit')}
			</button>
		</div>
	</form>
</Modal>

<style>
	.modal-note {
		font-size: 0.82rem;
		color: var(--text);
		margin: 0 0 14px;
		padding: 10px 12px;
		background: var(--surface-2);
		border: 1px solid var(--border);
		border-radius: 4px;
	}

	.record-owed {
		display: flex;
		flex-direction: column;
		gap: 2px;
	}

	.record-owed-label {
		font-size: 0.78rem;
		font-weight: 500;
		color: var(--text-muted);
		text-transform: uppercase;
		letter-spacing: 0.03em;
	}

	/* The form's own hint lives in `RecordPaymentFields`. */
	.record-owed-hint {
		margin: 0;
		font-size: 0.75rem;
		color: var(--text-muted);
		line-height: 1.4;
	}

	.review-error {
		margin: 0 0 10px;
		padding: 10px 12px;
		border: 1px solid var(--danger);
		border-radius: 6px;
		background: var(--danger-tint);
		color: var(--text);
		font-size: 0.85rem;
		line-height: 1.4;
	}
</style>
