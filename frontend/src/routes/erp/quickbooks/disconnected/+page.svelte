<script lang="ts">
	import { onMount } from 'svelte';
	import { replaceUrlSoon } from '#lib/utils/replaceUrlSoon.ts';
	import AuthShell from '#lib/components/auth/AuthShell.svelte';
	import AuthBrandMark from '#lib/components/auth/AuthBrandMark.svelte';
	import LinkedMessage from '#lib/components/ui/LinkedMessage.svelte';
	import { CONTACT } from '#lib/legal/operator.ts';
	import { DEFAULT_PRODUCT_NAME } from '#lib/stores/brandTheme.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { QBO_CONNECT_PATH, QBO_DISCONNECTED_PATH } from '#lib/utils/erpEntryPages.ts';

	/**
	 * QuickBooks' Disconnect URL (decisions §692): where Intuit sends someone
	 * who removed FeohLedger from their company inside QuickBooks. Registered
	 * once for the whole platform, so it lands on the apex (or any workspace
	 * host) with nobody signed in, and the root layout renders it standalone,
	 * ahead of the tenant probe and the auth wall.
	 *
	 * Static on purpose. Intuit may add `?realmId=…`; the page never reads it
	 * and drops it from the address bar on mount. Turning a company id into a
	 * workspace on a public page would tell anyone which QuickBooks companies
	 * use FeohLedger and where, and nothing here needs it: the connection
	 * itself already failed closed at Intuit, and the workspace learns that at
	 * its next call (`needs_reconnect`) or when an admin opens its settings
	 * through the button below.
	 */

	const product = DEFAULT_PRODUCT_NAME;
	// A proper noun, the same in every language.
	const erp = 'QuickBooks Online';

	onMount(() => {
		if (location.search || location.hash) replaceUrlSoon(QBO_DISCONNECTED_PATH);
	});
</script>

<svelte:head>
	<title>{m('marketing.erpDisconnected.pageTitle', { erp, product })}</title>
	<!-- The query Intuit may add never leaves this page in a Referer. -->
	<meta name="referrer" content="no-referrer" />
</svelte:head>

<AuthShell>
	<div class="disconnected" data-testid="erp-disconnected">
		<div class="head">
			<AuthBrandMark />
			<h1>{m('marketing.erpDisconnected.heading', { erp, product })}</h1>
		</div>

		<p>{m('marketing.erpDisconnected.what', { erp, product })}</p>
		<p>{m('marketing.erpDisconnected.kept', { erp, product, nav: m('nav.organization') })}</p>

		<h2>{m('marketing.erpDisconnected.againHeading')}</h2>
		<p>{m('marketing.erpDisconnected.again', { erp, nav: m('nav.organization') })}</p>

		<div class="actions">
			<a class="btn-primary" href={QBO_CONNECT_PATH} data-testid="erp-disconnected-reconnect">
				{m('marketing.erpDisconnected.reconnect', { erp })}
			</a>
			<a class="btn-secondary" href="/">{m('marketing.erpDisconnected.home', { product })}</a>
		</div>

		<p class="support">
			<LinkedMessage
				text={m('marketing.erpDisconnected.support')}
				links={{ mail: { href: `mailto:${CONTACT.support}`, label: CONTACT.support } }}
			/>
		</p>
	</div>
</AuthShell>

<style>
	.disconnected {
		display: flex;
		flex-direction: column;
		gap: 0.875rem;
	}
	.head {
		display: flex;
		flex-direction: column;
		gap: 1rem;
		margin-bottom: 0.25rem;
	}
	h1 {
		font-size: 1.5rem;
		line-height: 1.25;
		margin: 0;
	}
	h2 {
		font-size: 1.0625rem;
		margin: 0.5rem 0 0;
	}
	p {
		margin: 0;
		color: var(--text);
		line-height: 1.55;
	}
	.actions {
		display: flex;
		flex-wrap: wrap;
		gap: 0.75rem;
		margin-top: 0.25rem;
	}
	.support {
		font-size: 0.875rem;
	}
</style>
