<script lang="ts">
	/**
	 * Profile → Account → Your workspaces (#614 Phase 4, decisions §NEW-D-1,
	 * §NEW-D-2): the workspaces this account belongs to, from the same store
	 * as the sidebar's switcher (`stores/workspaces`), read once per sign-in.
	 *
	 * The current workspace states the person's roles HERE and whether they own
	 * it; every other one is a name, an owner badge and an "Open" link to that
	 * workspace's own sign-in page. Roles elsewhere are not shown, because the
	 * server does not tell them to a session acting in this workspace.
	 *
	 * The list can be short of the truth without anyone being told so: a
	 * session established by a workspace's identity provider learns only that
	 * workspace, in the same shape (decisions §NEW-A-1). The page cannot know
	 * which kind it holds and must not guess, so the offer under the list —
	 * every workspace of the address, by email — is made to everyone, in the
	 * same words. It is the existing public lookup (decisions §518): the same
	 * answer for every address, sent to the mailbox.
	 *
	 * The page owns the layout; `LeaveWorkspacePanel` follows this card for the
	 * current workspace.
	 *
	 * States: loading; a failed read, or a list with nothing in it (the server
	 * always lists the current workspace, so an empty one is a broken answer,
	 * not "no workspaces"), with Retry; the list.
	 */
	import { onMount } from 'svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { workspaces } from '#lib/stores/workspaces.svelte.ts';
	import { apexPage } from '#lib/tenant.ts';
	import { roleLabelKey } from '#lib/types/admin.ts';
	import { formatList } from '#lib/utils/list.ts';
	import Badge from '#lib/components/ui/Badge.svelte';
	import LoadError from '#lib/components/ui/LoadError.svelte';
	import LoadingState from '#lib/components/ui/LoadingState.svelte';
	import ProfileCard from '#lib/components/profile/ProfileCard.svelte';

	const lookupUrl = apexPage('/find-workspace#email');

	onMount(() => void workspaces.ensureLoaded());

	/** Role names as the rest of the app labels them; a custom role keeps its
	 *  stored name (`types/admin.ts::roleLabelKey`). */
	function roleLabels(roles: string[]): string {
		return formatList(
			roles.map((role) => {
				const key = roleLabelKey(role);
				return key ? m(key) : role;
			})
		);
	}
</script>

<ProfileCard
	heading={m('workspaces.heading')}
	headingId="workspaces-card-heading"
	hint={m('workspaces.card.hint')}
	testId="workspaces-card"
>
	{#if workspaces.status === 'error' || (workspaces.status === 'ready' && workspaces.all.length === 0)}
		<LoadError
			message={m('workspaces.card.loadFailed')}
			onretry={() => workspaces.reload()}
			testId="workspaces-card-load-failed"
		/>
	{:else if workspaces.status !== 'ready'}
		<LoadingState />
	{:else}
		<ul class="workspace-list">
			{#each workspaces.all as w (w.slug)}
				<li data-testid={w.current ? 'workspaces-card-current' : 'workspaces-card-other'}>
					<div class="meta">
						<span class="name">
							<span class="name-text">{w.name}</span>
							<!-- `muted`, not `neutral`: the row is on `--bg`, which is the
							     neutral badge's own fill. -->
							{#if w.current}<Badge tone="muted">{m('workspaces.current')}</Badge>{/if}
							{#if w.is_owner}<Badge tone="accent">{m('workspaces.owner')}</Badge>{/if}
						</span>
						{#if w.current && w.role_names.length > 0}
							<span class="sub" data-testid="workspaces-card-roles">
								{m('workspaces.card.roles', { roles: roleLabels(w.role_names) })}
							</span>
						{/if}
					</div>
					{#if !w.current}
						{#if w.sign_in_url}
							<a
								class="btn-secondary"
								href={w.sign_in_url}
								aria-label={m('workspaces.card.openNamed', { name: w.name })}
								data-testid="workspaces-card-open"
							>
								{m('workspaces.card.open')}
							</a>
						{:else}
							<span class="sub">{m('workspaces.noLink')}</span>
						{/if}
					{/if}
				</li>
			{/each}
		</ul>
	{/if}

	<!-- Offered only where there is a form to send it from (a build that
	     declares the platform's apex). -->
	{#if lookupUrl}
		<p class="hint">
			{m('workspaces.card.lookupHint')}
			<a class="lookup" href={lookupUrl} data-testid="workspaces-card-lookup">
				{m('workspaces.lookup')}
			</a>
		</p>
	{/if}
</ProfileCard>

<style>
	.lookup {
		color: var(--text);
		font-weight: 600;
		text-decoration: underline;
		text-underline-offset: 2px;
	}

	.workspace-list {
		display: flex;
		flex-direction: column;
		gap: 8px;
		margin: 0 0 16px;
		padding: 0;
		list-style: none;
	}
	/* Wraps, so a long workspace name and its Open link stack at 320px rather
	   than pushing the page sideways (WCAG 1.4.10). */
	.workspace-list li {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		justify-content: space-between;
		gap: 8px 12px;
		padding: 10px 14px;
		border: 1px solid var(--border);
		border-radius: 6px;
		background: var(--bg);
	}
	.meta {
		display: flex;
		flex-direction: column;
		gap: 4px;
		min-width: 0;
	}
	.name {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 6px 8px;
		font-weight: 600;
		color: var(--text);
	}
	.name-text {
		min-width: 0;
		overflow-wrap: anywhere;
	}
	.sub {
		font-size: 0.78rem;
		color: var(--text-muted);
	}
</style>
