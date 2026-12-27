<script lang="ts">
	import { onMount } from 'svelte';
	import type { PunchoutTest } from '#lib/types/catalog.ts';
	import { supplierPageUrl } from '#lib/types/catalog.ts';
	import { getPunchoutTest, startPunchoutTest } from '#lib/api/catalogs.ts';
	import LoadError from '#lib/components/ui/LoadError.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { errorMessage } from '#lib/utils/apiError.ts';
	import PunchoutTestStatus from './PunchoutTestStatus.svelte';

	// An administrator's test of whether this supplier's carts come back signed
	// (decisions §991). This owns the calls; `PunchoutTestStatus` says where the
	// test stands. The catalog's latest test is read on opening, so closing the
	// panel while shopping loses nothing. `PunchoutModal` mounts it for an
	// administrator only; the API refuses anyone else.
	let { catalogId }: { catalogId: string } = $props();

	let test = $state<PunchoutTest | null>(null);
	let loadFailed = $state(false);
	let loaded = $state(false);
	let starting = $state(false);
	let checking = $state(false);

	async function load() {
		loadFailed = false;
		try {
			test = await getPunchoutTest(catalogId);
			loaded = true;
		} catch {
			loadFailed = true;
		}
	}
	onMount(load);

	async function start() {
		starting = true;
		try {
			test = await startPunchoutTest(catalogId);
			const url = supplierPageUrl(test.start_url);
			if (url) window.open(url, '_blank', 'noopener');
		} catch (err) {
			toast(errorMessage(err, m('catalogs.punchout.toast.startFailed')), 'error');
		} finally {
			starting = false;
		}
	}

	async function check() {
		checking = true;
		try {
			test = await getPunchoutTest(catalogId);
		} catch (err) {
			toast(errorMessage(err, m('catalogs.punchout.toast.refreshFailed')), 'error');
		} finally {
			checking = false;
		}
	}

	const headingId = $props.id();
</script>

<section aria-labelledby={headingId} data-testid="punchout-test">
	<h3 id={headingId}>{m('catalogs.punchout.test.heading')}</h3>
	<p class="muted">{m('catalogs.punchout.test.intro')}</p>
	{#if loadFailed}
		<LoadError
			message={m('catalogs.punchout.test.loadFailed')}
			onretry={load}
			testId="punchout-test-error"
		/>
	{:else if loaded}
		<PunchoutTestStatus {test} {starting} {checking} onstart={start} oncheck={check} />
	{/if}
</section>

<style>
	section {
		border-top: 1px solid var(--border);
		padding-top: 12px;
	}
	h3 {
		margin: 0 0 8px;
		font-size: 0.86rem;
		font-weight: 600;
	}
	.muted {
		margin: 0 0 12px;
		color: var(--text-muted);
		font-size: 0.86rem;
	}
</style>
