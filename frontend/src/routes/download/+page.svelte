<script lang="ts">
	import { onMount } from 'svelte';
	import AuthShell from '#lib/components/auth/AuthShell.svelte';
	import AuthBrandMark from '#lib/components/auth/AuthBrandMark.svelte';
	import LoadError from '#lib/components/ui/LoadError.svelte';
	import LoadingState from '#lib/components/ui/LoadingState.svelte';
	import { DEFAULT_PRODUCT_NAME } from '#lib/stores/brandTheme.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { getApiBase } from '#lib/tenant.ts';
	import {
		androidReleaseUrl,
		fetchAndroidRelease,
		type AndroidReleaseRead
	} from '#lib/utils/androidRelease.ts';

	/**
	 * The Android app as a download from the website (decisions §707): the
	 * bridge while Google Play's closed test runs, and the page the website
	 * build's "new version" prompt opens. Public on every host, signed in or
	 * not; the root layout renders it standalone, like the legal pages.
	 *
	 * The version, link and SHA-256 come from the release manifest the mobile
	 * release workflow publishes, which OUR API reads from GitHub and serves
	 * (`#lib/utils/androidRelease.ts`, decisions §708): loading this page never
	 * contacts GitHub, so a new release shows without a website deploy and
	 * without sharing the visitor's IP. Only clicking the download link goes to
	 * GitHub, and the note beside it says so. Nothing is guessed while it loads
	 * or when it fails.
	 */

	const product = DEFAULT_PRODUCT_NAME;

	let read = $state<AndroidReleaseRead | null>(null);

	async function load() {
		read = null;
		read = await fetchAndroidRelease(androidReleaseUrl(getApiBase()));
	}

	onMount(() => {
		void load();
	});
</script>

<svelte:head>
	<title>{m('marketing.download.pageTitle', { product })}</title>
</svelte:head>

<AuthShell>
	<div class="download" data-testid="android-download">
		<div class="head">
			<AuthBrandMark />
			<h1>{m('marketing.download.heading', { product })}</h1>
		</div>

		<p>{m('marketing.download.lede', { product })}</p>

		{#if read?.kind === 'ready'}
			<section class="release" aria-labelledby="download-release-heading">
				<h2 id="download-release-heading" data-testid="android-download-version">
					{m('marketing.download.version', { version: read.release.version })}
				</h2>
				<a
					class="btn-primary"
					href={read.release.apkUrl}
					rel="noreferrer"
					aria-describedby="download-github-note"
					data-testid="android-download-link"
				>
					{m('marketing.download.button')}
				</a>
				<p class="hint" id="download-github-note" data-testid="android-download-github-note">
					{m('marketing.download.privacy')}
				</p>
				<div class="checksum">
					<span class="checksum-label" id="download-sha-label">
						{m('marketing.download.shaLabel')}
					</span>
					<code aria-labelledby="download-sha-label" data-testid="android-download-sha256"
						>{read.release.sha256}</code
					>
					<p class="hint">{m('marketing.download.shaHint')}</p>
				</div>
			</section>
		{:else if read?.kind === 'none'}
			<p class="notice" data-testid="android-download-none">{m('marketing.download.none')}</p>
		{:else if read?.kind === 'error'}
			<LoadError
				message={m('marketing.download.loadFailed')}
				onretry={load}
				testId="android-download-error"
			/>
		{:else}
			<LoadingState label={m('marketing.download.loading')} testId="android-download-loading" />
		{/if}

		<h2>{m('marketing.download.installHeading')}</h2>
		<ol class="steps">
			<li>{m('marketing.download.step.open')}</li>
			<li>{m('marketing.download.step.allow')}</li>
			<li>{m('marketing.download.step.warning', { product })}</li>
			<li>{m('marketing.download.step.signIn', { product })}</li>
		</ol>

		<h2>{m('marketing.download.updatesHeading')}</h2>
		<p>{m('marketing.download.updates', { product })}</p>

		<h2>{m('marketing.download.iphoneHeading')}</h2>
		<p data-testid="android-download-iphone">{m('marketing.download.iphone', { product })}</p>

		<div class="actions">
			<a class="btn-secondary" href="/">{m('marketing.download.home', { product })}</a>
		</div>
	</div>
</AuthShell>

<style>
	.download {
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
	p,
	li {
		margin: 0;
		color: var(--text);
		line-height: 1.55;
	}
	.release {
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		gap: 0.75rem;
	}
	.release h2 {
		margin: 0;
	}
	.checksum {
		display: flex;
		flex-direction: column;
		gap: 0.25rem;
		max-width: 100%;
	}
	.checksum-label {
		font-size: 0.875rem;
		font-weight: 600;
	}
	.checksum code {
		/* 64 hex characters: break anywhere, so a 320px screen never scrolls. */
		overflow-wrap: anywhere;
		word-break: break-all;
		font-size: 0.8125rem;
	}
	.hint {
		font-size: 0.875rem;
		color: var(--text-muted);
	}
	.steps {
		display: flex;
		flex-direction: column;
		gap: 0.5rem;
		margin: 0;
		padding-left: 1.25rem;
	}
	.actions {
		display: flex;
		flex-wrap: wrap;
		gap: 0.75rem;
		margin-top: 0.25rem;
	}
</style>
