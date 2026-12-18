<script lang="ts">
	/**
	 * The intake address with its copy button: one row, rendered by the
	 * Organization → Email intake panel and by the Invoices page's
	 * "Or email bills to" line (#797). Pure view — the owner holds `copied`
	 * and does the clipboard write, so each surface keeps its own toast, and
	 * the owner passes the labels: the settings panel's live in the lazy
	 * `settings` catalogue slice, which the Invoices page never loads
	 * (`i18n/slices.test.ts`), so the row itself names no message key.
	 */

	let {
		address,
		copied,
		oncopy,
		copyLabel,
		copiedLabel,
		copyAria,
		testId = 'email-intake-address',
		addressId
	}: {
		address: string;
		copied: boolean;
		oncopy: () => void;
		copyLabel: string;
		copiedLabel: string;
		copyAria: string;
		testId?: string;
		/** An id for the address itself, for a field that names it in `aria-describedby`. */
		addressId?: string;
	} = $props();
</script>

<div class="intake-address-row">
	<code class="intake-address mono" id={addressId} data-testid={testId}>{address}</code>
	<!-- The shared .btn-secondary (app.css): copy is "any other action", and
	     the primitive owns the hover, disabled and theme rules a scoped copy
	     of the section-button recipe had lost. -->
	<button
		type="button"
		class="btn-secondary intake-copy"
		aria-label={copied ? undefined : copyAria}
		onclick={oncopy}
	>
		{copied ? copiedLabel : copyLabel}
	</button>
</div>

<style>
	.intake-address-row {
		display: flex;
		align-items: stretch;
		gap: 8px;
	}

	.intake-address {
		flex: 1;
		background: var(--bg);
		border: 1px solid var(--border);
		border-radius: 4px;
		padding: 8px 12px;
		font-size: 0.9rem;
		word-break: break-all;
		/* One click selects the whole address — it is copied by hand whenever
		   the clipboard API is unavailable. */
		user-select: all;
	}

	.intake-copy {
		flex-shrink: 0;
		white-space: nowrap;
	}
</style>
