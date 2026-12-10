<script lang="ts">
	/**
	 * The sidebar's workspace switcher (#614 Phase 4, decisions §NEW-D-1,
	 * §NEW-D-2): the workspaces the signed-in account belongs to, each other
	 * one a link to that workspace's OWN sign-in page.
	 *
	 * There is no switch here, only a way to go. A session belongs to one
	 * workspace (decisions §698); entering another is a sign-in on its page,
	 * on its origin, to its sign-in rules. So every row is a real `<a href>`
	 * and following one is a full navigation away from this app. If the browser
	 * already holds a session there, that workspace's `/login` carries the
	 * person in (`utils/tenantHostRoute.ts`).
	 *
	 * Not the entity switcher below it. An ENTITY is a subsidiary inside this
	 * workspace and choosing one filters this workspace's data in place; a
	 * WORKSPACE is another company's books behind another sign-in. They differ
	 * on purpose: this one is a plain row with a "Workspace" caption that
	 * opens a list of links, that one a bordered picker with an "Entity"
	 * caption that opens a list of options.
	 *
	 * A disclosure (WAI-ARIA APG § Disclosure), not a menu: its contents are
	 * destinations, and `ui/MenuButton` is for actions. The trigger states
	 * `aria-expanded`; the panel follows it in the DOM, so Tab walks into it;
	 * Escape, a click outside, or focus leaving closes it.
	 *
	 * The sidebar mounts this only when the account has somewhere to switch to
	 * (`workspaces.several`), as a lazy chunk, and it draws nothing until its
	 * catalogue slice has landed — an account with one workspace downloads
	 * neither. Such an account still reaches "Email me my workspaces" from its
	 * profile (`profile/WorkspacesCard`).
	 */
	import { ensureSlices, m } from '#lib/i18n/store.svelte.ts';
	import { workspaces } from '#lib/stores/workspaces.svelte.ts';
	import { apexPage } from '#lib/tenant.ts';
	import Badge from '#lib/components/ui/Badge.svelte';

	let { collapsed = false }: { collapsed?: boolean } = $props();

	const uid = $props.id();
	const panelId = `${uid}-workspaces`;

	let ready = $state(false);
	void ensureSlices('workspaces').then(() => (ready = true));

	let open = $state(false);
	let trigger = $state<HTMLButtonElement | null>(null);

	const current = $derived(workspaces.current);
	const others = $derived(workspaces.others);
	// The apex's "email me my workspace address" form (decisions §518): the
	// one way to learn of a workspace this list was not told about. `null`
	// when the build declares no apex.
	const lookupUrl = apexPage('/find-workspace#email');

	function close(returnFocus: boolean) {
		if (!open) return;
		open = false;
		if (returnFocus) trigger?.focus();
	}

	function onWindowKeydown(e: KeyboardEvent) {
		if (e.key === 'Escape' && open) close(true);
	}

	// Focus leaving the trigger and its panel closes it, so it is never left
	// drawn over the navigation below while focus is somewhere under it
	// (WCAG 2.4.11), as the profile disclosure does.
	function onFocusOut(e: FocusEvent) {
		if (!open) return;
		const next = e.relatedTarget as Node | null;
		if (next && (e.currentTarget as HTMLElement).contains(next)) return;
		open = false;
	}
</script>

<svelte:window onkeydown={onWindowKeydown} />

{#if ready && current}
	<div class="workspace-switcher" data-testid="workspace-switcher" onfocusout={onFocusOut}>
		{#if open}
			<!-- svelte-ignore a11y_no_static_element_interactions -->
			<div class="workspace-backdrop" onclick={() => close(false)} onkeydown={() => {}}></div>
		{/if}
		<button
			bind:this={trigger}
			type="button"
			class="workspace-btn"
			class:collapsed
			title={collapsed ? m('workspaces.trigger', { name: current.name }) : ''}
			aria-label={collapsed ? m('workspaces.trigger', { name: current.name }) : undefined}
			aria-expanded={open}
			aria-controls={open ? panelId : undefined}
			data-popup-trigger
			data-testid="workspace-switcher-trigger"
			onclick={() => (open = !open)}
		>
			<span class="workspace-icon" aria-hidden="true">
				<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"
					><rect x="3" y="7" width="18" height="13" rx="2" /><path d="M9 7V5a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2v2" /><path d="M3 13h18" /></svg
				>
			</span>
			{#if !collapsed}
				<span class="workspace-text">
					<span class="workspace-name">{current.name}</span>
					<span class="workspace-hint">{m('workspaces.hint')}</span>
				</span>
				<svg class="workspace-caret" class:flipped={open} width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"
					><polyline points="6 9 12 15 18 9" /></svg
				>
			{/if}
		</button>
		{#if open}
			<!-- `tabindex="-1"`: a click on the panel's own text keeps focus
			     inside the wrapper, so `onFocusOut` does not close it under the
			     pointer. It is not a tab stop. -->
			<div
				class="workspace-panel"
				id={panelId}
				tabindex="-1"
				data-testid="workspace-switcher-panel"
			>
				<p class="workspace-heading" id="{panelId}-heading">{m('workspaces.heading')}</p>
				<ul class="workspace-list" aria-labelledby="{panelId}-heading">
					<li class="workspace-row current" aria-current="true" data-testid="workspace-current">
						<span class="row-name">{current.name}</span>
						<span class="row-badges">
							<Badge tone="neutral">{m('workspaces.current')}</Badge>
							{#if current.is_owner}<Badge tone="accent">{m('workspaces.owner')}</Badge>{/if}
						</span>
					</li>
					{#each others as w (w.slug)}
						<li>
							{#if w.sign_in_url}
								<a class="workspace-row link" href={w.sign_in_url} data-testid="workspace-link">
									<span class="row-name">{w.name}</span>
									{#if w.is_owner}
										<span class="row-badges"><Badge tone="accent">{m('workspaces.owner')}</Badge></span>
									{/if}
								</a>
							{:else}
								<span class="workspace-row" data-testid="workspace-no-link">
									<span class="row-name">{w.name}</span>
									<span class="row-badges">
										{#if w.is_owner}<Badge tone="accent">{m('workspaces.owner')}</Badge>{/if}
										<span class="row-note">{m('workspaces.noLink')}</span>
									</span>
								</span>
							{/if}
						</li>
					{/each}
				</ul>
				<p class="workspace-note">{m('workspaces.note')}</p>
				{#if lookupUrl}
					<a class="workspace-lookup" href={lookupUrl} data-testid="workspace-lookup">
						{m('workspaces.lookup')}
					</a>
				{/if}
			</div>
		{/if}
	</div>
{/if}

<style>
	.workspace-switcher {
		position: relative;
		margin: 0 0 8px;
	}

	/* A plain row, not the entity picker's bordered box: this names where you
	   are and leads elsewhere; that one changes what this workspace shows. */
	.workspace-btn {
		display: flex;
		align-items: center;
		gap: 10px;
		width: 100%;
		min-height: 40px;
		padding: 6px 10px;
		border: none;
		border-radius: 6px;
		background: none;
		color: var(--text);
		cursor: pointer;
		font-family: inherit;
		text-align: start;
		transition: background-color 0.12s;
	}

	.workspace-btn:hover,
	.workspace-btn[aria-expanded='true'] {
		background: color-mix(in srgb, var(--text) 5%, transparent);
	}

	.workspace-btn.collapsed {
		justify-content: center;
		padding: 6px 0;
	}

	.workspace-icon {
		display: grid;
		place-items: center;
		flex-shrink: 0;
		width: 18px;
		height: 18px;
		color: var(--text-muted);
	}

	.workspace-text {
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		flex: 1;
		min-width: 0;
	}

	.workspace-name {
		max-width: 100%;
		overflow: hidden;
		font-size: 0.85rem;
		font-weight: 600;
		text-overflow: ellipsis;
		white-space: nowrap;
	}

	.workspace-hint {
		font-size: 0.65rem;
		letter-spacing: 0.06em;
		text-transform: uppercase;
		color: var(--text-muted);
	}

	.workspace-caret {
		flex-shrink: 0;
		color: var(--text-muted);
		transition: transform 0.2s ease;
	}

	.workspace-caret.flipped {
		transform: rotate(180deg);
	}

	.workspace-backdrop {
		position: fixed;
		inset: 0;
		z-index: 60;
	}

	/* Wider than the rail when it has to be: in the 60px icon rail (and so on
	   every narrow screen) the panel opens beside the trigger's edge and is
	   held inside the viewport, 320px included. */
	.workspace-panel {
		position: absolute;
		top: 100%;
		left: 0;
		z-index: 61;
		box-sizing: border-box;
		width: max(100%, 248px);
		max-width: calc(100vw - 24px);
		max-height: min(420px, calc(100vh - 96px));
		margin-top: 6px;
		padding: 10px;
		overflow-y: auto;
		background: var(--surface);
		border: 1px solid var(--border);
		border-radius: var(--radius);
		box-shadow: var(--shadow-float);
	}

	.workspace-panel:focus {
		outline: none;
	}

	.workspace-heading {
		margin: 0 0 6px;
		padding: 0 6px;
		font-size: 0.7rem;
		font-weight: 600;
		letter-spacing: 0.06em;
		text-transform: uppercase;
		color: var(--text-muted);
	}

	.workspace-list {
		display: flex;
		flex-direction: column;
		gap: 2px;
		margin: 0;
		padding: 0;
		list-style: none;
	}

	.workspace-row {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 8px;
		min-height: 36px;
		padding: 6px;
		border-radius: 6px;
		color: var(--text);
		font-size: 0.85rem;
		font-weight: 500;
		text-decoration: none;
	}

	.workspace-row.link:hover {
		background: var(--surface-2);
	}

	.row-name {
		min-width: 0;
		overflow-wrap: anywhere;
	}

	.row-badges {
		display: flex;
		flex-shrink: 0;
		align-items: center;
		gap: 4px;
	}

	.row-note {
		font-size: 0.72rem;
		color: var(--text-muted);
	}

	.workspace-note {
		margin: 8px 6px 0;
		padding-top: 8px;
		border-top: 1px solid var(--border);
		font-size: 0.75rem;
		line-height: 1.4;
		color: var(--text-muted);
	}

	.workspace-lookup {
		display: inline-block;
		margin: 6px 6px 2px;
		padding: 4px 0;
		font-size: 0.8rem;
		font-weight: 600;
		color: var(--text);
		text-decoration: underline;
		text-underline-offset: 2px;
	}

	@media (prefers-reduced-motion: reduce) {
		.workspace-caret {
			transition: none;
		}
	}
</style>
