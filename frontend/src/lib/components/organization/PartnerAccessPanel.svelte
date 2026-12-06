<script lang="ts">
	/**
	 * Organization → Partner access (`docs/decisions.md` §679).
	 *
	 * An admin turns partner access on for this workspace: the Partner Admin
	 * page, where an accounting or bookkeeping firm creates client workspaces,
	 * adopts existing ones (with that workspace's own link code), and brands
	 * them. Signup offers the same choice; this is the door for a workspace
	 * that did not take it then.
	 *
	 * The confirm says what turning it on allows before anything is sent; the
	 * request (`POST /api/organization/partner-access`) asks for a second
	 * factor through the root step-up prompt, as every grant of authority
	 * does (§678). On success `/me` is re-read, so the Partner Admin row and
	 * page (`auth.hasCapability('partner')`) appear without a reload.
	 *
	 * Once on, the panel says so and links to Partner Admin. There is no
	 * switch-off here: support turns it off (and only while no client
	 * workspace is linked), which the panel states.
	 *
	 * Admin-only end to end: `readOnly` renders the notice and makes no call.
	 */
	import Modal from '#lib/components/ui/Modal.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { grantPartnerAccess } from '#lib/api/partner.ts';
	import { auth } from '#lib/stores/auth.svelte.ts';
	import { m } from '#lib/i18n/store.svelte.ts';

	let {
		readOnly
	}: {
		/** The caller is not an admin: render the notice, call nothing. */
		readOnly: boolean;
	} = $props();

	const isOn = $derived(auth.hasCapability('partner'));

	let confirming = $state(false);
	let granting = $state(false);
	let failure = $state<string | null>(null);

	async function grant() {
		if (granting) return;
		granting = true;
		failure = null;
		try {
			await grantPartnerAccess();
			confirming = false;
			// The capability lives on `/me`: re-read it so the nav row and the
			// Partner Admin page open now, not on the next page load.
			await auth.fetchUser();
			toast(m('org.partnerAccess.granted'), 'success');
		} catch (e) {
			// A refused or cancelled step-up, or the audit row could not be
			// written (503): the message is already the reader's language.
			failure = e instanceof Error && e.message ? e.message : m('org.partnerAccess.failed');
		} finally {
			granting = false;
		}
	}

	function openConfirm() {
		failure = null;
		confirming = true;
	}
</script>

<section class="card" aria-labelledby="partner-access-title" data-testid="partner-access-panel">
	<h2 id="partner-access-title">{m('org.partnerAccess.heading')}</h2>
	<p class="card-hint">{m('org.partnerAccess.hint')}</p>

	{#if readOnly}
		<p class="card-hint" data-testid="partner-access-admin-only">
			{m('org.readOnly.sectionAdminOnly')}
		</p>
	{:else if isOn}
		<p class="state-on" data-testid="partner-access-on">{m('org.partnerAccess.on')}</p>
		<div class="actions">
			<a class="btn-cancel" href="/admin/partner" data-testid="partner-access-open">
				{m('org.partnerAccess.open')}
			</a>
		</div>
		<p class="card-hint">{m('org.partnerAccess.turnOffNote')}</p>
	{:else}
		<div class="actions">
			<button
				type="button"
				class="btn-cancel"
				data-testid="partner-access-turn-on"
				onclick={openConfirm}
			>
				{m('org.partnerAccess.turnOn')}
			</button>
		</div>
	{/if}
</section>

<Modal
	open={confirming}
	ariaLabel={m('org.partnerAccess.confirmTitle')}
	title={m('org.partnerAccess.confirmTitle')}
	width="sm"
	onclose={() => (confirming = false)}
>
	<p class="confirm-body">{m('org.partnerAccess.confirmLead')}</p>
	<ul class="confirm-list">
		<li>{m('org.partnerAccess.confirmCreate')}</li>
		<li>{m('org.partnerAccess.confirmAdopt')}</li>
		<li>{m('org.partnerAccess.confirmBrand')}</li>
	</ul>
	<p class="confirm-body">{m('org.partnerAccess.confirmOff')}</p>
	{#if failure}
		<p class="grant-failure" id="partner-access-failure" role="alert" data-testid="partner-access-failure">
			{failure}
		</p>
	{/if}
	<div class="modal-footer">
		<button type="button" class="btn-cancel" onclick={() => (confirming = false)}>
			{m('common.cancel')}
		</button>
		<button
			type="button"
			class="btn-primary"
			data-testid="partner-access-confirm"
			aria-disabled={granting}
			aria-describedby={failure ? 'partner-access-failure' : undefined}
			onclick={grant}
		>
			{granting ? m('org.partnerAccess.turningOn') : m('org.partnerAccess.confirm')}
		</button>
	</div>
</Modal>

<style>
	.actions {
		display: flex;
		gap: 0.5rem;
		margin-bottom: 0.5rem;
	}

	.state-on {
		margin: 0 0 0.75rem;
		font-size: 0.9rem;
		color: var(--text);
	}

	.confirm-body {
		margin: 0 0 12px;
		font-size: 0.9rem;
	}

	.confirm-list {
		margin: 0 0 12px;
		padding-left: 1.2rem;
		font-size: 0.9rem;
		line-height: 1.5;
	}

	.grant-failure {
		color: var(--danger);
		font-size: 0.85rem;
		margin: 0 0 12px;
	}
</style>
