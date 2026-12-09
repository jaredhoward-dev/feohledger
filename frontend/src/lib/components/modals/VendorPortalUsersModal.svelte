<script lang="ts">
	/**
	 * A vendor's supplier-portal logins, and the AP-side password reset
	 * (`POST /api/vendors/{id}/portal-users/{userId}/reset-password`).
	 *
	 * The reset had a route and no button, while the invite confirmation told
	 * AP to "use Reset password" when a set-password link never arrived or
	 * expired. Offered to admin / ap_manager (`auth.isManager`), the route's own
	 * `require_roles` — the plain-role gate the invite uses too. Nothing
	 * credential-bearing comes back: the link is emailed to the address on file,
	 * so success names that address and nothing else (decisions §283).
	 *
	 * A reset clears the password at once and ends every portal session, so it
	 * confirms first, inline on the row's own line, and says so.
	 */
	import {
		listVendorPortalUsers,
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
	let confirming = $state<VendorPortalUser | null>(null);
	let busy = $state(false);
	let resetError = $state<string | null>(null);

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
		if (!u.is_active) return m('vendors.portalUsers.status.inactive');
		// An older backend does not say; it then reads as in use.
		if (u.password_set === false) return m('vendors.portalUsers.status.pending');
		return u.last_login_at
			? m('vendors.portalUsers.status.lastLogin', { date: formatDate(u.last_login_at) })
			: m('vendors.portalUsers.status.neverSignedIn');
	}

	function askReset(u: VendorPortalUser) {
		confirming = u;
		resetError = null;
	}

	function cancelReset() {
		if (busy) return;
		confirming = null;
		resetError = null;
	}

	async function commitReset() {
		if (!confirming || busy) return;
		const target = confirming;
		busy = true;
		resetError = null;
		try {
			const result = await resetVendorPortalUserPassword(vendorId, target.id);
			toast(m('vendors.portalUsers.reset.sent', { email: result.user.email }), 'success');
			confirming = null;
			await load();
		} catch (err) {
			// In place, not a fading toast: a refused reset (no link base, mail
			// down) changed nothing, and the reader needs the reason to act.
			resetError = err instanceof Error ? err.message : m('vendors.portalUsers.reset.failed');
		} finally {
			busy = false;
		}
	}
</script>

<Modal
	open
	ariaLabel={m('vendors.portalUsers.aria')}
	title={m('vendors.portalUsers.title', { vendor: vendorName })}
	width="md"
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
						<td>
							<span class="name">{u.full_name}</span>
							<span class="email">{u.email}</span>
						</td>
						<td class="muted" data-testid="portal-user-status">{statusText(u)}</td>
						<td class="actions">
							<RowAction
								onclick={() => askReset(u)}
								ariaLabel={m('vendors.portalUsers.resetAria', { name: u.full_name })}
								disabled={busy}
							>
								{m('vendors.portalUsers.reset')}
							</RowAction>
						</td>
					</tr>
				{/each}
			{/snippet}
		</DataTable>
	{/if}

	{#if confirming}
		<div class="confirm" role="group" aria-labelledby="portal-reset-confirm-text">
			<p id="portal-reset-confirm-text" data-testid="portal-reset-confirm">
				{m('vendors.portalUsers.confirm.body', {
					name: confirming.full_name,
					email: confirming.email
				})}
			</p>
			{#if resetError}
				<p class="state error" role="alert" data-testid="portal-reset-error">{resetError}</p>
			{/if}
			<div class="modal-footer">
				<button type="button" class="btn-cancel" onclick={cancelReset} disabled={busy}>
					{m('common.cancel')}
				</button>
				<button
					type="button"
					class="btn-danger armed"
					data-testid="portal-reset-submit"
					disabled={busy}
					onclick={commitReset}
				>
					{busy ? m('vendors.portalUsers.confirm.busy') : m('vendors.portalUsers.confirm.cta')}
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
		border-radius: var(--radius-md, 6px);
	}
	.confirm p {
		margin: 0 0 8px;
	}
</style>
