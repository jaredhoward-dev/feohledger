<script lang="ts">
	/**
	 * "Register this address at your provider": the hint line, the per-tenant
	 * webhook URL and its copy button. Shared by Organization → Payments and
	 * → Virtual cards (decisions §842), so the two panels cannot drift on how
	 * the URL is built (`#lib/utils/webhookUrl.ts`) or shown.
	 *
	 * The URL is not a secret: it carries the workspace sub-domain and the
	 * provider's name, and deliveries are authenticated by the signing secret.
	 *
	 * Accessibility: the hint is `#{id}-hint` and the URL `#{id}-url`, so the
	 * signing-secret field beside it names both in `aria-describedby`
	 * (`webhookUrlDescribedBy(id)`). The copy button's name says what it copies;
	 * the result is announced by the toast (a polite live region; an assertive
	 * one for the failure), and the URL stays selectable when the clipboard is
	 * refused.
	 */
	import IntakeAddressRow from '#lib/components/organization/IntakeAddressRow.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { m } from '#lib/i18n/store.svelte.ts';

	let {
		id,
		hint,
		url,
		testId
	}: {
		/** Unique per page; the hint and URL ids derive from it. */
		id: string;
		/** The sentence above the URL, naming the provider. */
		hint: string;
		/** From `tenantWebhookUrl`; `''` renders nothing. */
		url: string;
		testId: string;
	} = $props();

	// Which URL was last copied, so switching the provider (a different URL)
	// puts the button back to "Copy" instead of claiming the new one is copied.
	let copiedUrl = $state('');
	const copied = $derived(url !== '' && copiedUrl === url);

	async function copy() {
		try {
			await navigator.clipboard.writeText(url);
			copiedUrl = url;
			toast(m('org.webhookUrl.toast.copied'), 'success');
		} catch {
			// Denied permission or an insecure context: the address stays
			// selectable on the page, so say so rather than fail silently.
			toast(m('org.webhookUrl.toast.copyFailed'), 'error');
		}
	}
</script>

{#if url}
	<div class="webhook-url" data-testid="{testId}-block">
		<p class="webhook-url-hint" id="{id}-hint">{hint}</p>
		<IntakeAddressRow
			address={url}
			addressId="{id}-url"
			{copied}
			oncopy={copy}
			copyLabel={m('org.webhookUrl.copy')}
			copiedLabel={m('org.webhookUrl.copied')}
			copyAria={m('org.webhookUrl.copyAria')}
			{testId}
		/>
	</div>
{/if}

<style>
	.webhook-url {
		margin: 12px 0 14px;
	}

	.webhook-url-hint {
		font-size: 0.82rem;
		color: var(--text-muted);
		margin: 0 0 6px;
	}
</style>
