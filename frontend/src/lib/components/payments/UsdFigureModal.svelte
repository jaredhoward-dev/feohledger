<script lang="ts">
	/**
	 * "USD figure" on a History row of /payments, and each payment of a vendor's
	 * list on /tax (`tax/UsdFiguresModal`): record, or correct, the US-dollar
	 * figure of a completed payment made in another currency, so the
	 * 1099 counts it (`PUT /api/payments/{id}/usd-reported-amount`,
	 * `payment.record_external`, decisions §901).
	 *
	 * Moves no money. The person states the figure, where its rate came from
	 * and the rate's date; nothing is converted here or on the server. The
	 * payment's own amount is shown beside the form for reference and is never
	 * compared with the figure. When a figure is already recorded it is shown
	 * and the form opens on it: saving is then a correction.
	 *
	 * Who sees the action and for which rows is the caller's
	 * (`utils/paymentUsdFigure.ts::usdFigureOffer` on /payments, from the row's
	 * server verdict). A refusal
	 * (`payment_usd_figure_*`: a dollar leg already on the payment, a rate date
	 * outside its window, a year already filed) is stated in place, localized by
	 * the API client, and the dialog stays open so nothing typed is lost.
	 *
	 * `payment_usd_figure_implausible` (decisions §908) is a question, not a
	 * wall: the sentence is shown, the button becomes "Save $X anyway" and
	 * re-sends the refused figure acknowledged. The question stands only while
	 * the fields still state the figure the server judged (`refused`): one
	 * edited since, even while the call ran, is checked like any other.
	 */
	import { tick, untrack } from 'svelte';
	import Modal from '#lib/components/ui/Modal.svelte';
	import Money from '#lib/components/ui/Money.svelte';
	import MoneyInput from '#lib/components/ui/MoneyInput.svelte';
	import { ApiError } from '#lib/api.ts';
	import { recordPaymentUsdFigure, type PaymentUsdFigureBody } from '#lib/api/payments.ts';
	import { USD_FIGURE_IMPLAUSIBLE } from '#lib/api/refusalCodes.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import type { MessageKey } from '#lib/i18n/messages.ts';
	import type { Payment } from '#lib/types/payment.ts';
	import { localToday } from '#lib/types/paymentExecution.ts';
	import { errorMessage } from '#lib/utils/apiError.ts';
	import {
		USD_FIGURE_SOURCE_MAX,
		hasRecordedUsdFigure,
		usdFigureBody,
		usdFigureConfirmBody,
		type UsdFigureField,
		type UsdFigurePayment
	} from '#lib/utils/paymentUsdFigure.ts';
	import { formatMoney } from '#lib/utils/money.ts';
	import { formatDate } from '#lib/utils/time.ts';

	type Props = {
		payment: UsdFigurePayment;
		onclose: () => void;
		/** Fired with the payment as the server now holds it. */
		onsaved: (payment: Payment) => void;
	};

	let { payment, onclose, onsaved }: Props = $props();

	const uid = $props.id();
	// The dialog is mounted per payment (`{#if target}`), so the form's
	// starting values are read once from the payment it opened on.
	const opened = untrack(() => payment);
	const correcting = hasRecordedUsdFigure(opened);
	const maxDate = localToday();

	let amount = $state(correcting ? String(opened.usd_reported_amount) : '');
	let source = $state(opened.usd_reported_rate_source ?? '');
	let asOf = $state(opened.usd_reported_as_of ?? '');
	let errors = $state<Partial<Record<UsdFigureField, MessageKey>>>({});
	let saving = $state(false);
	let error = $state('');
	/** The figure the server asked about, as sent, and its sentence. */
	let refused = $state.raw<{ body: PaymentUsdFigureBody; message: string } | null>(null);
	const confirmBody = $derived(
		usdFigureConfirmBody({ amount, source, asOf }, maxDate, refused?.body ?? null)
	);
	const shownError = $derived(confirmBody && refused ? refused.message : error);
	let form = $state<HTMLFormElement | null>(null);
	let submitButton = $state<HTMLButtonElement | null>(null);
	// The server's two refusals of the rate date (`services/payment_usd_figure`).
	const RATE_DATE_REFUSALS = new Set([
		'payment_usd_figure_as_of_future',
		'payment_usd_figure_as_of_out_of_range'
	]);
	let asOfRefusal = $state('');

	// Closing mid-call would drop the answer, a refusal included.
	function close() {
		if (!saving) onclose();
	}

	/** The button is disabled while saving, which drops its focus; a refusal
	 *  gives it back. Focus in a field was never lost and is left there. */
	async function restoreFocus() {
		await tick();
		if (!form?.contains(document.activeElement)) submitButton?.focus();
	}

	async function submit(e: SubmitEvent) {
		e.preventDefault();
		if (saving) return;
		const result = usdFigureBody({ amount, source, asOf }, maxDate);
		if (!result.ok) {
			errors = result.errors;
			// Field errors sit beside their inputs; focus lands on the first.
			const first = (['amount', 'source', 'asOf'] as const).find((f) => result.errors[f]);
			form?.querySelector<HTMLInputElement>(`[data-field="${first}"]`)?.focus();
			return;
		}
		const body = confirmBody ?? result.body;
		errors = {};
		error = '';
		asOfRefusal = '';
		refused = null;
		saving = true;
		let saved: Payment;
		try {
			saved = await recordPaymentUsdFigure(payment.id, body);
		} catch (err) {
			// A refusal about the rate date goes beside that field, already in
			// the reader's language; every other one is about the payment.
			if (err instanceof ApiError && RATE_DATE_REFUSALS.has(err.code ?? '')) {
				asOfRefusal = err.message;
				form?.querySelector<HTMLInputElement>('[data-field="asOf"]')?.focus();
			} else {
				const message = errorMessage(err, m('payments.usdFigure.failed'));
				if (err instanceof ApiError && err.code === USD_FIGURE_IMPLAUSIBLE) {
					refused = { body, message };
					// Edited while it was being checked: the answer is about a
					// figure no longer here, so say only that nothing was saved.
					if (!confirmBody) error = m('payments.usdFigure.changedMeanwhile');
				} else {
					error = message;
				}
				void restoreFocus();
			}
			return;
		} finally {
			saving = false;
		}
		onsaved(saved);
	}
</script>

<Modal
	ariaLabel={m('payments.usdFigure.title')}
	title={m('payments.usdFigure.title')}
	onclose={close}
>
	<p class="modal-hint">
		<strong>{payment.invoice_number ?? payment.id.slice(0, 8)}</strong>
		{#if payment.vendor_name}· {payment.vendor_name}{/if}
	</p>
	<p class="uf-note">{m('payments.usdFigure.intro')}</p>
	<dl class="uf-facts">
		<div>
			<dt>{m('payments.usdFigure.paid')}</dt>
			<dd data-testid="usd-figure-paid">
				<Money amount={payment.amount} currency={payment.currency ?? null} mono />
				{#if payment.completed_at}· {formatDate(payment.completed_at)}{/if}
			</dd>
		</div>
		{#if correcting}
			<div>
				<dt>{m('payments.usdFigure.current')}</dt>
				<dd data-testid="usd-figure-current">
					<Money amount={payment.usd_reported_amount} currency="USD" mono />
					· {payment.usd_reported_rate_source}
					· {formatDate(payment.usd_reported_as_of)}
				</dd>
			</div>
		{/if}
	</dl>
	<form bind:this={form} onsubmit={submit} oninput={() => (error = '')} novalidate>
		<label>
			<span>{m('payments.usdFigure.amount')}</span>
			<MoneyInput
				currency="USD"
				minStep
				value={amount}
				oninput={(e) => {
					amount = e.currentTarget.value;
					errors.amount = undefined;
				}}
				error={errors.amount ? m(errors.amount) : null}
				required
				data-field="amount"
				data-autofocus
				testid="usd-figure-amount"
			/>
		</label>
		<label>
			<span>{m('payments.usdFigure.source')}</span>
			<input
				type="text"
				bind:value={source}
				oninput={() => (errors.source = undefined)}
				maxlength={USD_FIGURE_SOURCE_MAX}
				required
				aria-invalid={errors.source ? 'true' : undefined}
				aria-describedby="{uid}-source-note"
				data-field="source"
				data-testid="usd-figure-source"
			/>
		</label>
		<p class="uf-field-note" class:uf-bad={!!errors.source} id="{uid}-source-note">
			{errors.source ? m(errors.source) : m('payments.usdFigure.sourceHint')}
		</p>
		<label>
			<span>{m('payments.usdFigure.asOf')}</span>
			<input
				type="date"
				bind:value={asOf}
				oninput={() => {
					errors.asOf = undefined;
					asOfRefusal = '';
				}}
				max={maxDate}
				required
				aria-invalid={errors.asOf || asOfRefusal ? 'true' : undefined}
				aria-describedby={errors.asOf || asOfRefusal ? `${uid}-date-note` : undefined}
				data-field="asOf"
				data-testid="usd-figure-as-of"
			/>
		</label>
		{#if errors.asOf || asOfRefusal}
			<p class="uf-field-note uf-bad" id="{uid}-date-note" data-testid="usd-figure-as-of-error">
				{errors.asOf ? m(errors.asOf) : asOfRefusal}
			</p>
		{/if}
		{#if shownError}
			<p
				class="uf-error"
				class:uf-ask={!!confirmBody}
				role="alert"
				id="{uid}-error"
				data-testid="usd-figure-error"
			>
				{shownError}
			</p>
		{/if}
		<div class="modal-footer">
			<button type="button" class="btn-cancel" disabled={saving} onclick={close}>
				{m('common.cancel')}
			</button>
			<button
				bind:this={submitButton}
				type="submit"
				class="btn-primary"
				data-testid="usd-figure-submit"
				disabled={saving}
				aria-describedby={confirmBody ? `${uid}-error` : undefined}
			>
				{saving
					? m('payments.recordOutside.submitting')
					: confirmBody
						? m('payments.usdFigure.confirm', {
								amount: formatMoney(confirmBody.usd_amount, { currency: 'USD' })
							})
						: correcting
							? m('payments.usdFigure.correct')
							: m('payments.usdFigure.submit')}
			</button>
		</div>
	</form>
</Modal>

<style>
	.uf-note {
		margin: 0 0 0.75rem;
		font-size: 0.82rem;
		line-height: 1.45;
		color: var(--text-muted);
	}

	.uf-facts {
		margin: 0 0 1rem;
		display: flex;
		flex-direction: column;
		gap: 0.375rem;
		font-size: 0.85rem;
	}

	.uf-facts div {
		display: flex;
		flex-wrap: wrap;
		gap: 0.25rem 0.75rem;
	}

	.uf-facts dt {
		color: var(--text-muted);
		min-width: 6rem;
	}

	.uf-facts dd {
		margin: 0;
		overflow-wrap: anywhere;
	}

	.uf-field-note {
		margin: -8px 0 0;
		font-size: 0.75rem;
		line-height: 1.4;
		color: var(--text-muted);
	}

	.uf-bad,
	.uf-error {
		color: var(--danger-on-tint);
	}

	.uf-error {
		margin: 0;
		font-size: 0.85rem;
	}

	.uf-ask {
		padding: 0.625rem 0.75rem;
		border-radius: 6px;
		background: var(--warning-tint);
		color: var(--warning-on-tint);
	}
</style>
