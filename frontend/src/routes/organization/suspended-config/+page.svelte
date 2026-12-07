<script lang="ts">
	// Settings suspended because a partner's team member who last wrote them
	// left the partner, or the partner stopped managing this workspace
	// (decisions §703). Each works as if it were not configured until the
	// workspace's owner or one of its own admins confirms it again here
	// (`POST /api/organization/suspended-config/{id}/confirm`, second factor
	// through the root step-up prompt). `/me` is reread after each so the
	// banner's count follows.
	import PageHeader from '#lib/components/ui/PageHeader.svelte';
	import LoadingState from '#lib/components/ui/LoadingState.svelte';
	import LoadError from '#lib/components/ui/LoadError.svelte';
	import EmptyState from '#lib/components/ui/EmptyState.svelte';
	import RowAction from '#lib/components/ui/RowAction.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import {
		listSuspendedConfig,
		reconfirmSuspendedConfig,
		type SuspendedConfigItem,
		type SuspendedConfigKind,
		type SuspendedConfigList
	} from '#lib/api/suspendedConfig.ts';
	import { auth } from '#lib/stores/auth.svelte.ts';
	import { isStepUpCancelled } from '#lib/utils/sensitiveStepUp.ts';
	import { apiErrorMessage } from '#lib/utils/apiError.ts';
	import { formatDate } from '#lib/utils/time.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import type { MessageKey } from '#lib/i18n/messages.ts';
	import { onMount } from 'svelte';

	const KIND_LABEL: Record<SuspendedConfigKind, MessageKey> = {
		sso: 'org.suspendedConfig.kind.sso',
		credential: 'org.suspendedConfig.kind.credential',
		webhook: 'org.suspendedConfig.kind.webhook',
		custom_domain: 'org.suspendedConfig.kind.customDomain',
		email_intake: 'org.suspendedConfig.kind.emailIntake'
	};

	let data = $state<SuspendedConfigList | null>(null);
	let loadError = $state('');
	let busyId = $state<string | null>(null);

	async function load() {
		loadError = '';
		try {
			data = await listSuspendedConfig();
		} catch (err) {
			loadError = apiErrorMessage(err, m('org.suspendedConfig.loadFailed'));
		}
	}

	async function reconfirm(item: SuspendedConfigItem) {
		if (busyId) return;
		busyId = item.id;
		try {
			data = await reconfirmSuspendedConfig(item.id);
			toast(m('org.suspendedConfig.confirmed'), 'success');
			await auth.fetchUser();
		} catch (err) {
			if (!isStepUpCancelled(err)) {
				toast(apiErrorMessage(err, m('org.suspendedConfig.confirmFailed')), 'error');
			}
		} finally {
			busyId = null;
		}
	}

	onMount(load);
</script>

<PageHeader title={m('org.suspendedConfig.heading')}>
	<section class="suspended-config" data-testid="suspended-config">
		<p class="intro">{m('org.suspendedConfig.intro')}</p>
		{#if loadError}
			<LoadError message={loadError} onretry={load} />
		{:else if !data}
			<LoadingState label={m('org.suspendedConfig.loading')} />
		{:else if data.items.length === 0}
			<EmptyState
				heading={m('org.suspendedConfig.emptyHeading')}
				description={m('org.suspendedConfig.emptyBody')}
				testId="suspended-config-empty"
			/>
		{:else}
			{#if !data.can_confirm}
				<p class="hint" data-testid="suspended-config-cannot-confirm">
					{m('org.suspendedConfig.cannotConfirm')}
				</p>
			{/if}
			<ul class="items">
				{#each data.items as item (item.id)}
					<li data-testid="suspended-config-item" data-kind={item.kind}>
						<div>
							<strong>{m(KIND_LABEL[item.kind])}</strong>
							{#if item.label}<span class="label">{item.label}</span>{/if}
							<div class="sub">
								{m('org.suspendedConfig.since', { date: formatDate(item.suspended_at) })}
							</div>
						</div>
						{#if data.can_confirm}
							<RowAction busy={busyId === item.id} onclick={() => reconfirm(item)}>
								{m('org.suspendedConfig.reconfirm')}
							</RowAction>
						{/if}
					</li>
				{/each}
			</ul>
		{/if}
	</section>
</PageHeader>

<style>
	.intro,
	.hint {
		margin: 0 0 1rem;
		color: var(--text-muted);
	}

	.items {
		list-style: none;
		margin: 0;
		padding: 0;
		display: flex;
		flex-direction: column;
		gap: 0.5rem;
	}

	.items li {
		display: flex;
		justify-content: space-between;
		align-items: center;
		gap: 1rem;
		padding: 0.75rem 1rem;
		border: 1px solid var(--border);
		border-radius: 6px;
		background: var(--surface);
	}

	.label {
		margin-left: 0.5rem;
		overflow-wrap: anywhere;
	}

	.sub {
		font-size: 0.85rem;
		color: var(--text-muted);
	}
</style>
