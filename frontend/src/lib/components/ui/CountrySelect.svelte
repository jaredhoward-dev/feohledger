<script lang="ts">
	/**
	 * A country `<select>` over ISO 3166-1 alpha-2 codes, each named by
	 * `Intl.DisplayNames` in the reader's language and sorted by that name.
	 *
	 * A stored value outside `codes` (free text from before a select existed)
	 * is still offered, under its raw value, so opening a form never silently
	 * drops it. Bare: the caller wraps it in its own `<label>`.
	 */
	import { currentLocale } from '#lib/i18n/store.svelte.ts';
	import { COUNTRY_CODES } from '#lib/utils/bankForm.ts';

	let {
		value = $bindable(''),
		placeholder,
		codes = COUNTRY_CODES,
		id,
		testid,
		invalid = false,
		describedby
	}: {
		value: string;
		/** The blank first option's text ("Select a country", "Not set"). */
		placeholder: string;
		codes?: readonly string[];
		id?: string;
		testid?: string;
		invalid?: boolean;
		describedby?: string;
	} = $props();

	const regionNames = $derived(new Intl.DisplayNames([currentLocale()], { type: 'region' }));
	const options = $derived(
		codes
			.map((code) => ({ code, name: regionNames.of(code) ?? code }))
			.sort((a, b) => a.name.localeCompare(b.name, currentLocale()))
	);
	const storedMissing = $derived(value !== '' && !codes.includes(value.toUpperCase()));
</script>

<select
	bind:value
	{id}
	data-testid={testid}
	aria-invalid={invalid ? 'true' : undefined}
	aria-describedby={describedby}
>
	<option value="">{placeholder}</option>
	{#if storedMissing}
		<option {value}>{value}</option>
	{/if}
	{#each options as option (option.code)}
		<option value={option.code}>{option.name}</option>
	{/each}
</select>
