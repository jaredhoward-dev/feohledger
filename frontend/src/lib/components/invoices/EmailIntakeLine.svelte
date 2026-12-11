<script lang="ts">
	/**
	 * "Or email bills to <address>" under the Invoices page header, for whoever
	 * may enter invoices (#797). The bookkeeper who forwards a client's bills is
	 * an AP clerk or manager and never opens Organization settings, where the
	 * address used to be the only place it was shown.
	 *
	 * Owns its own read of `GET /api/organization/email-intake` (open to every
	 * employee role) and its copy state. States: loading, a load error with
	 * retry, "no address yet" when the deployment has an intake domain but the
	 * org has no token (an admin creates one; a clerk cannot), and NOTHING when
	 * the deployment has no intake domain at all — there is nothing a clerk
	 * can do about that, so no line is better than a line about it.
	 *
	 * Nothing is rendered WHILE loading either. This is a secondary affordance
	 * under the header, and the committed dev default (no intake domain) ends
	 * in nothing at all: a loading block here was a ~38 px row that vanished
	 * on every visit, dropping the filters and the table beneath it
	 * (`reactivity/layout-stability.spec.ts` holds this read). The read is not
	 * announced because there is nothing the reader is waiting for.
	 */
	import { getEmailIntake } from '#lib/api/emailIntake.ts';
	import IntakeAddressRow from '#lib/components/organization/IntakeAddressRow.svelte';
	import LoadError from '#lib/components/ui/LoadError.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { errorMessage } from '#lib/utils/apiError.ts';

	let loading = $state(true);
	let loadError = $state('');
	let address = $state<string | null>(null);
	let enabled = $state(false);
	let domainConfigured = $state(true);
	let copied = $state(false);

	// Same reading as the settings panel: a token that renders no address
	// proves the platform has no domain; a domain with no token is "not yet".
	const unavailable = $derived(!domainConfigured || (enabled && address === null));
	const unprovisioned = $derived(domainConfigured && !enabled && address === null);

	async function load() {
		loading = true;
		loadError = '';
		try {
			const data = await getEmailIntake();
			address = data.address;
			enabled = data.enabled;
			domainConfigured = data.domain_configured ?? true;
		} catch (err) {
			loadError = errorMessage(err, m('invoices.emailIntake.loadFailed'));
		} finally {
			loading = false;
		}
	}

	$effect(() => {
		void load();
	});

	async function copy() {
		if (!address) return;
		try {
			await navigator.clipboard.writeText(address);
			copied = true;
			toast(m('invoices.emailIntake.toast.copied'), 'success');
		} catch {
			// Clipboard access can be denied (permissions, insecure context). The
			// address stays selectable in the DOM, so say so instead of nothing.
			toast(m('invoices.emailIntake.toast.copyFailed'), 'error');
		}
	}
</script>

{#if loading}
	<!-- Nothing: see the note above. -->
{:else if loadError}
	<div class="intake-line">
		<LoadError message={loadError} onretry={load} testId="invoices-email-intake-error" />
	</div>
{:else if unavailable}
	<!-- No intake domain on this deployment: nothing to show, nothing to do. -->
{:else if unprovisioned}
	<p class="intake-line intake-hint" data-testid="invoices-email-intake-unprovisioned">
		{m('invoices.emailIntake.notProvisioned')}
	</p>
{:else if address}
	<div class="intake-line" data-testid="invoices-email-intake">
		<span class="intake-lead">{m('invoices.emailIntake.lead')}</span>
		<IntakeAddressRow
			{address}
			{copied}
			oncopy={copy}
			copyLabel={m('invoices.emailIntake.copy')}
			copiedLabel={m('invoices.emailIntake.copied')}
			copyAria={m('invoices.emailIntake.copyAria')}
			testId="invoices-email-intake-address"
		/>
	</div>
{/if}

<style>
	.intake-line {
		display: flex;
		align-items: center;
		flex-wrap: wrap;
		gap: 0.5rem 0.75rem;
		margin: -0.25rem 0 1rem;
		font-size: 0.85rem;
		color: var(--text-muted);
	}

	.intake-hint {
		display: block;
	}

	.intake-lead {
		white-space: nowrap;
	}
</style>
