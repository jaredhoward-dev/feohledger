<script lang="ts">
	/**
	 * An amount of money in one known currency: a number input whose `step`
	 * (and, with `minStep`, whose `min`) comes from the currency, never a
	 * literal (decisions §838, §850). A literal two-place step makes the browser
	 * refuse a dinar amount with fils before it is sent, while the server
	 * accepts it; `moneyInputStep` mirrors the backend's `input_step`.
	 *
	 * Pass the currency the amount is DENOMINATED in: the form's own currency
	 * field, the stored record's, or `orgCurrency.currency` for a
	 * reporting-currency threshold. With none in scope the step is `0.01`.
	 *
	 * Everything else is the caller's: `bind:value` (a number, as a bound
	 * `type="number"` gives) or `value` plus an `oninput` that reads the exact
	 * text, `id`, `name`, `min`, `required`, `disabled`, `aria-label`,
	 * `data-testid`, `class`. Those pass straight through to the `<input>`, so a
	 * converted site renders the same element it wrote by hand.
	 *
	 * Styling: a parent's scoped `input` rules do not reach a child component's
	 * element, so the input carries the global class `money-input`; a form that
	 * styles its inputs adds `:global(input.money-input)` to that rule
	 * (frontend/docs/component-library.md § MoneyInput).
	 *
	 * `error` is a sentence saying why the amount is wrong; when given, the
	 * input is `aria-invalid` and described by it (WCAG 3.3.1 / 3.3.3).
	 * `describedBy` ties a caller's own note to the same input.
	 */
	import type { HTMLInputAttributes } from 'svelte/elements';
	import { moneyInputStep } from '#lib/utils/money.ts';

	type Props = Omit<HTMLInputAttributes, 'type' | 'step' | 'value' | 'inputmode'> & {
		value?: number | string | null;
		/** ISO 4217 code the amount is in; blank or unknown steps at 0.01. */
		currency: string | null | undefined;
		/** Set `min` to one step (a strictly positive amount). */
		minStep?: boolean;
		error?: string | null;
		describedBy?: string;
		testid?: string;
		class?: string;
	};

	let {
		value = $bindable(),
		currency,
		minStep = false,
		error = null,
		describedBy,
		testid,
		class: className = '',
		min,
		...rest
	}: Props = $props();

	const uid = $props.id();
	const errorId = `${uid}-error`;
	const step = $derived(moneyInputStep(currency));
	const ids = $derived(
		[error ? errorId : null, describedBy ?? (rest['aria-describedby'] as string | undefined) ?? null]
			.filter(Boolean)
			.join(' ')
	);
</script>

<input
	{...rest}
	type="number"
	inputmode="decimal"
	{step}
	min={minStep ? step : min}
	class={['money-input', className]}
	bind:value
	aria-invalid={error ? 'true' : rest['aria-invalid']}
	aria-describedby={ids || undefined}
	data-testid={testid ?? rest['data-testid']}
/>
{#if error}
	<small id={errorId} class="money-error" data-testid={testid ? `${testid}-error` : undefined}>
		{error}
	</small>
{/if}

<style>
	.money-error {
		display: block;
		margin-top: 4px;
		font-size: 0.72rem;
		line-height: 1.35;
		color: var(--danger-on-tint);
		text-align: left;
	}
</style>
