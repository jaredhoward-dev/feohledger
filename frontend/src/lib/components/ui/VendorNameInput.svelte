<script lang="ts">
	/**
	 * The invoice forms' vendor field: free text, with the tenant's existing
	 * vendors suggested as you type (sandbox journey F04).
	 *
	 * The field stays a NAME, not a picked id: the server's matcher resolves it
	 * on save (`services/vendor_matching.match_and_link_vendor`) and creates an
	 * unverified vendor when nothing matches, which is how a first bill from a
	 * new supplier is entered. What was missing was any sight of the existing
	 * list, so one typo minted a duplicate supplier. The suggestions come from
	 * `GET /api/invoices/vendor-suggestions` (open to an AP clerk, names only)
	 * through a native `<datalist>`: keyboard and screen-reader support are the
	 * browser's, and typing a new name is never blocked.
	 *
	 * `ui/VendorPicker` is the id-valued picker for forms that must name an
	 * existing vendor; it reads `/api/vendors`, which a clerk cannot.
	 */
	import { listVendorSuggestions, type VendorSuggestion } from '#lib/api/vendors.ts';
	import { createRequestSequencer } from '#lib/utils/requestSequence.ts';

	let {
		value = $bindable(''),
		existing = $bindable(false),
		invoiceId = null,
		id,
		required = false,
		disabled = false,
		describedby,
		testid = 'vendor-name-input'
	}: {
		value?: string;
		/** Out: whether the name typed is exactly one of the vendors suggested. */
		existing?: boolean;
		/** Scopes the suggestions to this invoice's entity once it exists. */
		invoiceId?: string | null;
		id?: string;
		required?: boolean;
		disabled?: boolean;
		describedby?: string;
		testid?: string;
	} = $props();

	const uid = $props.id();
	const listId = `${uid}-vendors`;
	let suggestions = $state<VendorSuggestion[]>([]);
	const sequence = createRequestSequencer();
	let timer: ReturnType<typeof setTimeout> | undefined;

	$effect(() => {
		const key = value.trim().toLowerCase();
		existing = key !== '' && suggestions.some((s) => s.name.trim().toLowerCase() === key);
	});

	function refresh(term: string) {
		clearTimeout(timer);
		if (term.trim().length < 2) {
			sequence.start();
			suggestions = [];
			return;
		}
		timer = setTimeout(async () => {
			const ticket = sequence.start();
			try {
				const rows = await listVendorSuggestions(term, invoiceId);
				if (sequence.canCommit(ticket)) suggestions = rows;
			} catch {
				// Suggestions are a convenience: a failed read leaves the field a
				// plain text input, which is what it was before.
				if (sequence.canCommit(ticket)) suggestions = [];
			}
		}, 200);
	}

	$effect(() => () => clearTimeout(timer));
</script>

<input
	type="text"
	{id}
	bind:value
	{required}
	{disabled}
	list={listId}
	autocomplete="off"
	aria-describedby={describedby}
	data-testid={testid}
	oninput={(e) => refresh((e.currentTarget as HTMLInputElement).value)}
	onfocus={() => refresh(value)}
/>
<datalist id={listId} data-testid="{testid}-options">
	{#each suggestions as s (s.id)}
		<option value={s.name}></option>
	{/each}
</datalist>
