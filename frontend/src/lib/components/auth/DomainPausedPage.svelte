<script lang="ts">
	// A workspace's custom domain that is paused (decisions §703): the
	// partner team member who added it left, and nobody the workspace trusts
	// has confirmed it again, so it signs nobody in. Instead of a sign-in form
	// that cannot work, the page names the workspace's platform address, which
	// the backend gives for this host only (`GET /api/custom-domain-status`).
	import AuthShell from '#lib/components/auth/AuthShell.svelte';
	import { m } from '#lib/i18n/store.svelte.ts';

	let { platformUrl }: { platformUrl: string | null } = $props();
	const loginUrl = $derived(platformUrl ? `${platformUrl}/login` : null);
</script>

<AuthShell>
	<section class="paused" data-testid="domain-paused">
		<h1>{m('domainPaused.heading')}</h1>
		<p>{m('domainPaused.body')}</p>
		{#if loginUrl}
			<p>
				<a class="btn-primary" href={loginUrl} data-testid="domain-paused-platform-link"
					>{m('domainPaused.go', { url: platformUrl ?? '' })}</a
				>
			</p>
		{:else}
			<p>{m('domainPaused.noAddress')}</p>
		{/if}
	</section>
</AuthShell>

<style>
	.paused h1 {
		margin: 0 0 1rem;
	}

	.paused p {
		margin: 0 0 1rem;
		overflow-wrap: anywhere;
	}
</style>
