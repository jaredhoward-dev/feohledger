<script lang="ts">
	/**
	 * The sign-in page's workspace picker (#614 Phase 4, decisions §718,
	 * §742): the workspaces a refused sign-in named, each a link to that
	 * workspace's own sign-in page, inside the page's error banner.
	 *
	 * It is rendered only from a 403 `wrong_workspace` refusal that followed a
	 * correct password — the page passes that refusal's vetted list
	 * (`utils/workspaces.ts::pickerWorkspaces`) and nothing else can fill it.
	 * The list can be partial (a workspace that requires a second factor or
	 * single sign-on is never named), so the lookup mail is offered under it.
	 * That one label is in the lazy `workspaces` catalogue slice, loaded here;
	 * the links are workspace names and wait for nothing.
	 */
	import { ensureSlices, m } from '#lib/i18n/store.svelte.ts';
	import { workspaceHost, type PickerWorkspace } from '#lib/utils/workspaces.ts';

	let {
		workspaces,
		lookupUrl
	}: {
		workspaces: PickerWorkspace[];
		/** The apex's "email me my workspaces" form, or `null` without an apex. */
		lookupUrl: string | null;
	} = $props();

	let ready = $state(false);
	void ensureSlices('workspaces').then(() => (ready = true));
</script>

<ul class="workspace-picker" data-testid="workspace-picker">
	{#each workspaces as w (w.sign_in_url)}
		{@const host = workspaceHost(w.sign_in_url)}
		<!-- The address beside the typed name says which workspace this is,
		     whatever the name claims (decisions §808). -->
		<li>
			<!-- <bdi> isolates the typed name's direction, so a right-to-left
			     name (or one stored with a direction character before the
			     rule) cannot reorder the address after it. -->
			<!-- The space is an expression: Svelte drops whitespace at the start of
			     an element, so a space inside the span would vanish and the link
			     would read "Acme Corp(host)". -->
			<a href={w.sign_in_url}
				><bdi>{w.name}</bdi>{#if host}{' '}<span class="host">({host})</span>{/if}</a
			>
		</li>
	{/each}
</ul>
{#if lookupUrl && ready}
	<a href={lookupUrl} data-testid="workspace-picker-lookup">{m('workspaces.picker.lookup')}</a>
{/if}

<style>
	/* One workspace per line, each link a comfortable target (WCAG 2.5.8),
	   names free to wrap. The banner sets the colour. */
	.workspace-picker {
		display: flex;
		flex-direction: column;
		gap: 2px;
		margin: 2px 0;
		padding: 0;
		list-style: none;
	}
	a {
		color: inherit;
		font-weight: 600;
		text-decoration: underline;
		text-underline-offset: 2px;
	}
	.workspace-picker a {
		display: inline-block;
		padding: 4px 0;
		/* A long name or host wraps anywhere rather than widening a 320px
		   viewport (WCAG 1.4.10). */
		overflow-wrap: anywhere;
	}
	.host {
		font-weight: 400;
	}
</style>
