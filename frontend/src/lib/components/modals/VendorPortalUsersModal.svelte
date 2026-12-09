<script lang="ts">
	/**
	 * A vendor's supplier-portal logins, with the three things AP does to one:
	 * reset its password, deactivate it and reactivate it
	 * (`POST /api/vendors/{id}/portal-users/{userId}/reset-password`,
	 * `.../deactivate`, `.../reactivate`).
	 *
	 * Offered to admin / ap_manager (`auth.isManager`), the routes' own
	 * `require_roles` — the plain-role gate the invite uses too. Nothing
	 * credential-bearing comes back from a reset: the link is emailed to the
	 * address on file, so success names that address and nothing else
	 * (decisions §283).
	 *
	 * Deactivating is how a login is removed: the person is signed out and can
	 * no longer sign in, and the row stays so its history still names someone
	 * (decisions §715). A login a privacy erasure redacted is offered nothing:
	 * it cannot come back.
	 *
	 * Each action changes someone's access, so it confirms first, inline under
	 * the list, and says what it does. A refusal is stated there too.
	 */
	import {
		deactivateVendorPortalUser,
		listVendorPortalUsers,
		reactivateVendorPortalUser,
		resetVendorPortalUserPassword,
		type VendorPortalUser
	} from '#lib/api/vendors.ts';
	import DataTable from '#lib/components/ui/DataTable.svelte';
	import LoadError from '#lib/components/ui/LoadError.svelte';
	import Modal from '#lib/components/ui/Modal.svelte';
	import RowAction from '#lib/components/ui/RowAction.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { formatDate } from '#lib/utils/time.ts';

	type Action = 'reset' | 'deactivate' | 'reactivate';

	let {
		vendorId,
		vendorName,
		onclose
	}: {
		vendorId: string;
		vendorName: string;
		onclose: () => void;
	} = $props();

	let users = $state<VendorPortalUser[]>([]);
	let loading = $state(true);
	let errored = $state(false);
	let confirming = $state<{ user: VendorPortalUser; action: Action } | null>(null);
	let busy = $state(false);
	let actionError = $state<string | null>(null);

	const COLUMNS = $derived([
		{ label: m('vendors.portalUsers.col.name') },
		{ label: m('vendors.portalUsers.col.status') },
		{ class: 'actions-col' }
	]);

	async function load() {
		loading = true;
		errored = false;
		try {
			users = await listVendorPortalUsers(vendorId);
		} catch {
			errored = true;
		} finally {
			loading = false;
		}
	}

	$effect(() => {
		void vendorId;
		load();
	});

	function statusText(u: VendorPortalUser): string {
		if (u.erased) return m('vendors.portalUsers.status.erased');
		if (!u.is_active) return m('vendors.portalUsers.status.inactive');
		// An older backend does not say; it then reads as in use.
		if (u.password_set === false) return m('vendors.portalUsers.status.pending');
		return u.last_login_at
			? m('vendors.portalUsers.status.lastLogin', { date: formatDate(u.last_login_at) })
			: m('vendors.portalUsers.status.neverSignedIn');
	}

	function ask(user: VendorPortalUser, action: Action) {
		confirming = { user, action };
		actionError = null;
	}

	function cancel() {
		if (busy) return;
		confirming = null;
		actionError = null;
	}

	const confirmBody = $derived.by(() => {
		if (!confirming) return '';
		const { user, action } = confirming;
		if (action === 'reset') {
			return m('vendors.portalUsers.confirm.body', { name: user.full_name, email: user.email });
		}
		return m(
			action === 'deactivate'
				? 'vendors.portalUsers.deactivate.body'
				: 'vendors.portalUsers.reactivate.body',
			{ name: user.full_name }
		);
	});

	const confirmCta = $derived.by(() => {
		if (!confirming) return '';
		if (confirming.action === 'reset') {
			return busy ? m('vendors.portalUsers.confirm.busy') : m('vendors.portalUsers.confirm.cta');
		}
		// One word, and the button is disabled while it runs.
		return m(
			confirming.action === 'deactivate'
				? 'vendors.portalUsers.deactivate'
				: 'vendors.portalUsers.reactivate'
		);
	});

	async function commit() {
		if (!confirming || busy) return;
		const { user, action } = confirming;
		busy = true;
		actionError = null;
		try {
			if (action === 'reset') {
				const result = await resetVendorPortalUserPassword(vendorId, user.id);
				toast(m('vendors.portalUsers.reset.sent', { email: result.user.email }), 'success');
			} else if (action === 'deactivate') {
				await deactivateVendorPortalUser(vendorId, user.id);
				toast(m('vendors.portalUsers.deactivate.done', { name: user.full_name }), 'success');
			} else {
				await reactivateVendorPortalUser(vendorId, user.id);
				toast(m('vendors.portalUsers.reactivate.done', { name: user.full_name }), 'success');
			}
			confirming = null;
			await load();
		} catch (err) {
			// In place, not a fading toast: a refused action (no link base, mail
			// down, an erased login) changed nothing, and the reader needs the
			// reason to act.
			actionError =
				err instanceof Error
					? err.message
					: m(
							action === 'reset'
								? 'vendors.portalUsers.reset.failed'
								: 'vendors.screening.queue.toast.actionFailed'
						);
		} finally {
			busy = false;
		}
	}
</script>

<Modal
	open
	ariaLabel={m('vendors.portalUsers.aria')}
	title={m('vendors.portalUsers.title', { vendor: vendorName })}
	width="lg"
	{onclose}
>
	<p class="hint">{m('vendors.portalUsers.hint')}</p>

	{#if errored}
		<LoadError message={m('vendors.portalUsers.loadFailed')} onretry={load} testId="portal-users-error" />
	{:else}
		<DataTable
			columns={COLUMNS}
			isEmpty={users.length === 0}
			{loading}
			empty={m('vendors.portalUsers.empty')}
			colspan={3}
			ariaLabel={m('vendors.portalUsers.aria')}
		>
			{#snippet body()}
				{#each users as u (u.id)}
					<tr data-testid="portal-user-row">
						<td class="person">
							<span class="name">{u.full_name}</span>
							<span class="email">{u.email}</span>
						</td>
						<td class="muted" data-testid="portal-user-status">{statusText(u)}</td>
						<td class="actions">
							{#if u.erased}
								<!-- Erased under a privacy request: it cannot come back. -->
							{:else if u.is_active}
								<RowAction
									onclick={() => ask(u, 'reset')}
									ariaLabel={m('vendors.portalUsers.resetAria', { name: u.full_name })}
									disabled={busy}
								>
									{m('vendors.portalUsers.reset')}
								</RowAction>
								<RowAction
									onclick={() => ask(u, 'deactivate')}
									ariaLabel={m('vendors.portalUsers.deactivateAria', { name: u.full_name })}
									disabled={busy}
								>
									{m('vendors.portalUsers.deactivate')}
								</RowAction>
							{:else}
								<RowAction
									onclick={() => ask(u, 'reactivate')}
									ariaLabel={m('vendors.portalUsers.reactivateAria', { name: u.full_name })}
									disabled={busy}
								>
									{m('vendors.portalUsers.reactivate')}
								</RowAction>
							{/if}
						</td>
					</tr>
				{/each}
			{/snippet}
		</DataTable>
	{/if}

	{#if confirming}
		<div class="confirm" role="group" aria-labelledby="portal-user-confirm-text">
			<p id="portal-user-confirm-text" data-testid="portal-{confirming.action}-confirm">
				{confirmBody}
			</p>
			{#if actionError}
				<p class="state error" role="alert" data-testid="portal-{confirming.action}-error">
					{actionError}
				</p>
			{/if}
			<div class="modal-footer">
				<button type="button" class="btn-cancel" onclick={cancel} disabled={busy}>
					{m('common.cancel')}
				</button>
				<button
					type="button"
					class={confirming.action === 'reactivate' ? 'btn-primary' : 'btn-danger armed'}
					data-testid="portal-{confirming.action}-submit"
					disabled={busy}
					onclick={commit}
				>
					{confirmCta}
				</button>
			</div>
		</div>
	{:else}
		<div class="modal-footer">
			<button type="button" class="btn-cancel" onclick={onclose}>{m('vendors.portalUsers.close')}</button>
		</div>
	{/if}
</Modal>

<style>
	.hint {
		margin: 0 0 12px;
		font-size: 12px;
		color: var(--text-muted);
	}
	/* Two actions sit beside it, so the column keeps room for a name and an
	   address; on a narrow screen the table scrolls instead of crushing it. */
	.person {
		min-width: 12rem;
	}
	.name {
		display: block;
		font-weight: 500;
	}
	.email {
		display: block;
		font-size: 12px;
		color: var(--text-muted);
		overflow-wrap: anywhere;
	}
	.confirm {
		margin-top: 12px;
		padding: 12px;
		border: 1px solid var(--border);
		border-radius: var(--radius-sm);
	}
	.confirm p {
		margin: 0 0 8px;
	}
</style>
