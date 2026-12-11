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
		testId = 'email-intake-address'
	}: {
		address: string;
		copied: boolean;
		oncopy: () => void;
		copyLabel: string;
		copiedLabel: string;
		copyAria: string;
		testId?: string;
	} = $props();
</script>

<div class="intake-address-row">
	<code class="intake-address mono" data-testid={testId}>{address}</code>
	<button
		type="button"
		class="intake-copy"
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
		padding: 8px 18px;
		border-radius: 6px;
		border: none;
		background: var(--accent-strong);
		color: #fff;
		font-size: 0.85rem;
		font-weight: 500;
		cursor: pointer;
		font-family: inherit;
		white-space: nowrap;
	}

	.intake-copy:hover {
		opacity: 0.85;
	}
</style>
