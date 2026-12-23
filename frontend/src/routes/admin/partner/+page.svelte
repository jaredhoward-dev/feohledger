<script lang="ts">
	import HelpTip from '#lib/components/help/HelpTip.svelte';
	import { goto } from '$app/navigation';
	import { auth } from '#lib/stores/auth.svelte.ts';
	import PageHeader from '#lib/components/ui/PageHeader.svelte';
	import DataTable from '#lib/components/ui/DataTable.svelte';
	import Modal from '#lib/components/ui/Modal.svelte';
	import Badge from '#lib/components/ui/Badge.svelte';
	import RowLink from '#lib/components/ui/RowLink.svelte';
	import RowAction from '#lib/components/ui/RowAction.svelte';
	import FieldWarning from '#lib/components/ui/FieldWarning.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import LoadError from '#lib/components/ui/LoadError.svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { tick } from 'svelte';
	import { ApiError } from '#lib/api.ts';
	import { WORKSPACE_NAME_INVALID } from '#lib/api/refusalCodes.ts';
	import { planCodeLabel } from '#lib/types/planFeatures.ts';
	import { ROLE_LABEL_KEYS, roleLabelKey } from '#lib/types/admin.ts';
	import LoadingState from '#lib/components/ui/LoadingState.svelte';
	import { isRowOpenClick } from '#lib/utils/rowNav.ts';
	import { formatDate } from '#lib/utils/time.ts';
	import { formatList } from '#lib/utils/list.ts';
	import { isStepUpCancelled } from '#lib/utils/sensitiveStepUp.ts';
	import { accentStrongContrast } from '#lib/stores/brandTheme.ts';
	import { formatRatio, WCAG_AA_NORMAL } from '#lib/a11y/contrast.ts';
	import {
		getPartnerOverview,
		getChildBranding,
		updateChildBranding,
		attachChild,
		provisionChild,
		detachChild,
		getDetachPreview,
		listPartnerMembers,
		inviteChildMember,
		listPartnerInvitations,
		resendPartnerInvitation,
		resendChildOwnerInvitation,
		nameChildOwner,
		withdrawPartnerInvitation
	} from '#lib/api/partner.ts';
	import type {
		ChildBranding,
		ChildTenant,
		DetachPreview,
		PartnerInvitation,
		PartnerMember,
		PartnerOverview,
		ProvisionedChild
	} from '#lib/types/partner.ts';

	// The backend gates every /api/partner endpoint on the admin role AND the
	// operator-granted partner capability (`require_partner_capability`,
	// decisions §574), and so do this page and its nav row (`#lib/nav.ts`).
	// `auth.user` is set only by `/api/auth/me`, whose answer carries the
	// capability (`is_partner`), so neither check runs before /me lands. A
	// non-admin is sent home like on the other admin pages. An admin of a
	// workspace without the capability is told what the page is and that the
	// access is not enabled (issue #804), instead of being dropped on the
	// dashboard with no word. Consenting to BE adopted is in Organization
	// settings, open to any admin.
	const userLoaded = $derived(auth.user !== null);
	const allowed = $derived(auth.isAdmin && auth.hasCapability('partner'));
	const noAccess = $derived(userLoaded && auth.isAdmin && !auth.hasCapability('partner'));

	$effect(() => {
		if (userLoaded && !auth.isAdmin) goto('/');
	});

	let overview = $state<PartnerOverview | null>(null);
	let loading = $state(true);
	let error = $state<string | null>(null);

	// Narrowed away from null so the DataTable `body` snippet (a closure, which
	// loses the `{:else if overview}` narrowing) can read the children.
	const children = $derived(overview ? overview.children : []);

	// $derived so the column headers re-render when the locale changes.
	let COLUMNS = $derived([
		{ label: m('admin.partner.col.tenant') },
		{ label: m('admin.partner.col.slug'), class: 'col-slug' },
		{ label: m('admin.partner.col.plan'), class: 'col-plan' },
		{ label: m('admin.partner.col.brandName') },
		{ label: '', class: 'actions-col' }
	]);

	async function load() {
		loading = true;
		error = null;
		try {
			overview = await getPartnerOverview();
			void loadInvitations();
		} catch (e) {
			error = e instanceof Error ? e.message : m('admin.partner.loadFailed');
		} finally {
			loading = false;
		}
	}

	$effect(() => {
		// Only fetch once the role is allowed (avoids a guaranteed 403 before the
		// redirect fires).
		if (userLoaded && allowed) load();
	});

	// Brand-edit modal state.
	let editingChild = $state<ChildTenant | null>(null);
	let brand = $state<ChildBranding | null>(null);
	let brandLoading = $state(false);
	let brandError = $state<string | null>(null);
	let saving = $state(false);

	// A partner pushes this brand into the CHILD tenant's `--accent-strong`,
	// whose one contract is that white text sits on it — so an unreadable
	// choice here lands on someone else's users. Same advisory as the org
	// Branding panel, from the same helper.
	const childAccentStrongRatio = $derived(accentStrongContrast(brand?.accent_strong_color));
	const childAccentStrongFails = $derived(
		childAccentStrongRatio !== null && childAccentStrongRatio < WCAG_AA_NORMAL
	);

	const HEX_RE = /^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/;
	const URL_RE = /^https?:\/\//i;

	async function openEdit(child: ChildTenant) {
		editingChild = child;
		brand = null;
		brandError = null;
		brandLoading = true;
		try {
			const loaded = await getChildBranding(child.id);
			// Request-identity guard, the same rule `goods-receipts` states: open
			// one child, close it, open another, and the FIRST response must not
			// land in the dialog now showing the second. Here it is not cosmetic —
			// `saveBrand` PUTs these fields to `editingChild.id`, so a late
			// response would push one tenant's white-label brand onto ANOTHER
			// tenant's users, under a heading naming the second.
			if (editingChild?.id !== child.id) return;
			brand = loaded;
		} catch (e) {
			if (editingChild?.id !== child.id) return;
			brandError = e instanceof Error ? e.message : m('admin.partner.branding.loadFailed');
		} finally {
			if (editingChild?.id === child.id) brandLoading = false;
		}
	}

	function closeEdit() {
		editingChild = null;
		brand = null;
	}

	async function saveBrand() {
		if (!editingChild || !brand) return;
		// Client-side validation mirrors the backend BrandConfig guards so a typo
		// surfaces inline instead of as a 422. The backend still validates.
		const b = brand;
		if (b.accent_color.trim() && !HEX_RE.test(b.accent_color.trim())) {
			toast(m('admin.partner.toast.accentInvalid'), 'error');
			return;
		}
		if (b.accent_strong_color.trim() && !HEX_RE.test(b.accent_strong_color.trim())) {
			toast(m('admin.partner.toast.accentStrongInvalid'), 'error');
			return;
		}
		for (const [val, label] of [
			[b.logo_url, m('admin.partner.label.logoUrl')],
			[b.support_url, m('admin.partner.label.supportUrl')],
			[b.legal_url, m('admin.partner.label.legalUrl')]
		] as const) {
			if (val.trim() && !URL_RE.test(val.trim())) {
				toast(m('admin.partner.toast.urlInvalid', { label }), 'error');
				return;
			}
		}
		saving = true;
		try {
			await updateChildBranding(editingChild.id, {
				product_name: b.product_name.trim(),
				logo_url: b.logo_url.trim(),
				accent_color: b.accent_color.trim(),
				accent_strong_color: b.accent_strong_color.trim(),
				support_url: b.support_url.trim(),
				legal_url: b.legal_url.trim()
			});
			toast(m('admin.partner.toast.brandingSaved', { name: editingChild.name }), 'success');
			closeEdit();
			// Refresh the list so the brand-name column reflects the change.
			await load();
		} catch (e) {
			toast(e instanceof Error ? e.message : m('admin.partner.toast.brandingSaveFailed'), 'error');
		} finally {
			saving = false;
		}
	}

	// ── Attach a consenting child (redeem a code its admin minted) ─────────────
	let showAttach = $state(false);
	let attachCodeInput = $state('');
	let attaching = $state(false);

	function openAttach() {
		attachCodeInput = '';
		showAttach = true;
	}

	async function submitAttach() {
		const code = attachCodeInput.trim();
		if (!code) {
			toast(m('admin.partner.toast.pasteCode'), 'error');
			return;
		}
		attaching = true;
		try {
			const child = await attachChild(code);
			toast(m('admin.partner.toast.attached', { name: child.name }), 'success');
			showAttach = false;
			await load();
		} catch (e) {
			toast(e instanceof Error ? e.message : m('admin.partner.toast.attachFailed'), 'error');
		} finally {
			attaching = false;
		}
	}

	// ── Provision a brand-NEW child tenant under this partner ───────────────────
	let showProvision = $state(false);
	let provName = $state('');
	/** The server's refusal of the name (decisions §809), shown under the field. */
	let provNameError = $state('');
	let provSlug = $state('');
	let provEmail = $state('');
	let provOwnerName = $state('');
	let provisioning = $state(false);
	// The new child, and whether its admin was emailed their set-password link.
	// No credential ever reaches the partner (decisions §283).
	let provisioned = $state<ProvisionedChild | null>(null);

	const SLUG_RE = /^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$/;
	const EMAIL_RE = /^[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+$/;

	function openProvision() {
		provName = '';
		provNameError = '';
		provSlug = '';
		provEmail = '';
		provOwnerName = '';
		provisioned = null;
		showProvision = true;
	}

	async function submitProvision() {
		const name = provName.trim();
		const slug = provSlug.trim().toLowerCase();
		const email = provEmail.trim();
		if (!name) {
			toast(m('admin.partner.toast.enterName'), 'error');
			return;
		}
		if (!SLUG_RE.test(slug)) {
			toast(m('admin.partner.toast.invalidSlug'), 'error');
			return;
		}
		if (!EMAIL_RE.test(email)) {
			toast(m('admin.partner.toast.invalidEmail'), 'error');
			return;
		}
		provisioning = true;
		try {
			const ownerName = provOwnerName.trim();
			const child = await provisionChild({
				name,
				slug,
				owner_email: email,
				...(ownerName ? { owner_name: ownerName } : {})
			});
			provisioned = child;
			toast(m('admin.partner.toast.provisioned', { name: child.name }), 'success');
			// Refresh the children list so the new tenant appears immediately.
			await load();
		} catch (e) {
			if (e instanceof ApiError && e.code === WORKSPACE_NAME_INVALID) {
				// On the field it is about, announced by focusing it (WCAG 3.3.1).
				provNameError = e.message;
				await tick();
				document.getElementById('provision-name-input')?.focus();
				return;
			}
			toast(e instanceof Error ? e.message : m('admin.partner.toast.provisionFailed'), 'error');
		} finally {
			provisioning = false;
		}
	}

	function closeProvision() {
		showProvision = false;
		provisioned = null;
	}

	// ── Invite one of this workspace's members into a child (#614 Phase 3) ────
	// The same invitation the child's own admin would send (decisions §703):
	// nothing is granted until the member accepts it signed in, and then they
	// hold only the role chosen here, in that child only.
	const MEMBER_ROLES = ['ap_clerk', 'ap_manager', 'cfo', 'admin'] as const;
	// A child held by link code is offered the clerk role only (§703).
	const CLERK_ONLY = ['ap_clerk'] as const;
	let memberChild = $state<ChildTenant | null>(null);
	let members = $state<PartnerMember[]>([]);
	let memberId = $state('');
	let memberRole = $state<string>('ap_clerk');
	let inviting = $state(false);

	async function openMember(child: ChildTenant) {
		memberChild = child;
		memberId = '';
		memberRole = 'ap_clerk';
		try {
			members = await listPartnerMembers();
		} catch (e) {
			memberChild = null;
			toast(e instanceof Error ? e.message : m('admin.partner.toast.memberInviteFailed'), 'error');
		}
	}

	async function submitMember() {
		if (!memberChild || !memberId) return;
		const person = members.find((x) => x.id === memberId);
		inviting = true;
		try {
			await inviteChildMember(memberChild.id, memberId, [memberRole]);
			toast(m('admin.partner.toast.memberInvited', { email: person?.email ?? '' }), 'success');
			memberChild = null;
		} catch (e) {
			toast(e instanceof Error ? e.message : m('admin.partner.toast.memberInviteFailed'), 'error');
		} finally {
			inviting = false;
		}
	}

	// ── Detach a child: a confirmation that says what ends (admin review U4) ──
	let detachTarget = $state<ChildTenant | null>(null);
	let detachPreview = $state<DetachPreview | null>(null);
	let detachPreviewError = $state<string | null>(null);
	let detaching = $state(false);

	async function openDetach(child: ChildTenant) {
		detachTarget = child;
		detachPreview = null;
		detachPreviewError = null;
		try {
			const preview = await getDetachPreview(child.id);
			if (detachTarget?.id === child.id) detachPreview = preview;
		} catch (e) {
			if (detachTarget?.id === child.id) {
				detachPreviewError = e instanceof Error ? e.message : m('admin.partner.detach.previewFailed');
			}
		}
	}

	async function confirmDetach() {
		const child = detachTarget;
		if (!child || detaching) return;
		detaching = true;
		try {
			const result = await detachChild(child.id);
			toast(
				m('admin.partner.toast.detachedCount', { name: child.name, n: result.members_ended }),
				'success'
			);
			detachTarget = null;
			await load();
		} catch (e) {
			toast(e instanceof Error ? e.message : m('admin.partner.toast.detachFailed'), 'error');
		} finally {
			detaching = false;
		}
	}

	// ── Sent invitations (admin review U5) ─────────────────────────────────────
	let invitations = $state<PartnerInvitation[]>([]);
	let invitationsLoading = $state(true);
	let invitationsError = $state<string | null>(null);
	let invitationBusyId = $state<string | null>(null);

	function roleLabel(role: string): string {
		const key = roleLabelKey(role);
		return key ? m(key) : role;
	}

	async function loadInvitations() {
		invitationsLoading = true;
		invitationsError = null;
		try {
			invitations = await listPartnerInvitations();
		} catch (e) {
			invitationsError = e instanceof Error ? e.message : m('admin.partner.invitations.loadFailed');
		} finally {
			invitationsLoading = false;
		}
	}

	async function resendInvitation(inv: PartnerInvitation) {
		if (invitationBusyId) return;
		invitationBusyId = inv.id;
		try {
			const fresh = await resendPartnerInvitation(inv.id);
			invitations = invitations.map((i) => (i.id === inv.id ? fresh : i));
			toast(m('admin.partner.invitations.toast.resent', { email: inv.email }), 'success');
		} catch (e) {
			toast(e instanceof Error ? e.message : m('admin.partner.invitations.toast.failed'), 'error');
		} finally {
			invitationBusyId = null;
		}
	}

	// A child whose named owner has not joined: the partner sends them a new
	// link itself, whatever state the first one is in (decisions §703).
	let ownerResendId = $state<string | null>(null);
	async function resendOwner(child: ChildTenant) {
		if (ownerResendId) return;
		ownerResendId = child.id;
		try {
			const sent = await resendChildOwnerInvitation(child.id);
			toast(
				m(sent.sent ? 'admin.partner.resendOwner.sent' : 'admin.partner.resendOwner.held', {
					name: child.name,
					date: formatDate(sent.expires_at, '—', {
						month: 'short',
						day: 'numeric',
						hour: 'numeric',
						minute: '2-digit'
					})
				}),
				sent.sent ? 'success' : 'info'
			);
		} catch (e) {
			toast(e instanceof Error ? e.message : m('admin.partner.resendOwner.failed'), 'error');
			// It may have joined meanwhile: re-read the list.
			void load();
		} finally {
			ownerResendId = null;
		}
	}

	// A child this partner created that has no owner and nobody named (one
	// from before owners existed): the partner names the client's owner,
	// through the same invitation and rules as provisioning (decisions §703).
	let nameOwnerChild = $state<ChildTenant | null>(null);
	let nameOwnerEmail = $state('');
	let nameOwnerName = $state('');
	let namingOwner = $state(false);

	function openNameOwner(child: ChildTenant) {
		nameOwnerEmail = '';
		nameOwnerName = '';
		nameOwnerChild = child;
	}

	async function submitNameOwner() {
		const child = nameOwnerChild;
		const email = nameOwnerEmail.trim();
		if (!child || namingOwner) return;
		if (!EMAIL_RE.test(email)) {
			toast(m('admin.partner.toast.invalidEmail'), 'error');
			return;
		}
		namingOwner = true;
		try {
			const name = nameOwnerName.trim();
			const sent = await nameChildOwner(child.id, {
				owner_email: email,
				...(name ? { owner_name: name } : {})
			});
			nameOwnerChild = null;
			toast(
				m('admin.partner.nameOwner.sent', {
					email: sent.owner_email,
					date: formatDate(sent.expires_at, '—', {
						month: 'short',
						day: 'numeric',
						hour: 'numeric',
						minute: '2-digit'
					})
				}),
				'success'
			);
			await load();
		} catch (e) {
			if (!isStepUpCancelled(e)) {
				toast(e instanceof Error ? e.message : m('admin.partner.nameOwner.failed'), 'error');
			}
		} finally {
			namingOwner = false;
		}
	}

	async function withdrawInvitation(inv: PartnerInvitation) {
		if (invitationBusyId) return;
		invitationBusyId = inv.id;
		try {
			await withdrawPartnerInvitation(inv.id);
			invitations = invitations.filter((i) => i.id !== inv.id);
			toast(m('admin.partner.invitations.toast.withdrawn', { email: inv.email }), 'success');
		} catch (e) {
			toast(e instanceof Error ? e.message : m('admin.partner.invitations.toast.failed'), 'error');
		} finally {
			invitationBusyId = null;
		}
	}

	const INVITATION_COLUMNS = $derived([
		{ label: m('admin.partner.invitations.col.workspace') },
		{ label: m('admin.partner.invitations.col.person') },
		{ label: m('admin.partner.invitations.col.roles') },
		{ label: m('admin.partner.invitations.col.expires') },
		{ label: m('admin.partner.invitations.col.actions') }
	]);
</script>

{#if noAccess}
	<PageHeader title={m('admin.partner.title')}>
		<!-- One key for the whole explanation, so the self-service control that
		     will grant the capability can be pointed at from this copy alone. -->
		<p class="page-hint" data-testid="partner-no-access">{m('admin.partner.noAccess')}</p>
	</PageHeader>
{:else}
<PageHeader title={m('admin.partner.title')}>
	{#snippet actions()}
		<button
			type="button"
			class="btn-cancel"
			onclick={openProvision}
			data-testid="provision-child-btn"
		>
			{m('admin.partner.createChild')}
		</button>
		<button type="button" class="btn-primary" onclick={openAttach} data-testid="attach-child-btn">
			{m('admin.partner.attachChild')}
		</button>
	{/snippet}

	<p class="page-hint">
		{m('admin.partner.hint')}
		<HelpTip term="partner" />
		<HelpTip term="organization" />
	</p>

	<!-- The table is mounted from first paint with DataTable's own "Loading…"
	     row: a loading block swapped for the table (or for a separate
	     "not a partner" note) moved the page when the overview landed. A
	     partner with no children yet sees the table's empty row (a workspace
	     that is not a partner gets the `noAccess` explanation above instead of
	     the table — decisions §501, §574).
	     `fixed` plus the
	     header widths below keep the columns from re-sizing against the real
	     rows (frontend/docs/ui-patterns.md § Data tables;
	     tests-e2e/reactivity/layout-stability.spec.ts). -->
	{#if error}
		<LoadError message={error} onretry={load} testId="partner-error" />
	{:else}
		<!-- `wide` (the 1180px floor below) only while rows are on the way or
		     present: the settled empty row is a sentence, and a sentence
		     centred in a 1180px table runs off a phone screen (WCAG 1.4.10;
		     tests-e2e/a11y/reflow.spec.ts). Loading keeps the floor so the
		     header does not move when rows land. -->
		<div class="partner-table" class:wide={loading || children.length > 0}>
		<DataTable
			columns={COLUMNS}
			fixed
			{loading}
			isEmpty={children.length === 0}
			empty={m('admin.partner.empty')}
		>
			{#snippet body()}
				{#each children as child (child.id)}
					<tr
						class="clickable"
						onclick={(e) => {
							if (isRowOpenClick(e)) openEdit(child);
						}}
					>
						<td>
							<RowLink
								onclick={() => openEdit(child)}
								ariaLabel={m('admin.partner.editBrandingAria', { name: child.name })}
							>
								{child.name}
							</RowLink>
							{#if child.owner_pending}
								<span class="owner-pending" data-testid="child-owner-pending"
									><Badge tone="warning">{m('admin.partner.ownerPending')}</Badge></span
								>
							{:else if child.can_name_owner}
								<span class="owner-pending" data-testid="child-owner-missing"
									><Badge tone="warning">{m('admin.partner.ownerMissing')}</Badge></span
								>
							{/if}
						</td>
						<td class="mono">{child.slug}</td>
						<!-- The child's live subscription plan (decisions §482). -->
						<td>{planCodeLabel(child.plan, m)}</td>
						<td>{child.product_name || '—'}</td>
						<td class="actions">
							{#if child.owner_pending}
								<RowAction
									busy={ownerResendId === child.id}
									disabled={ownerResendId !== null && ownerResendId !== child.id}
									onclick={() => resendOwner(child)}
									ariaLabel={m('common.rowActionAria', {
										action: m('admin.partner.row.resendOwner'),
										name: child.name
									})}
								>
									{m('admin.partner.row.resendOwner')}
								</RowAction>
							{:else if child.can_name_owner}
								<RowAction
									onclick={() => openNameOwner(child)}
									ariaLabel={m('common.rowActionAria', {
										action: m('admin.partner.row.nameOwner'),
										name: child.name
									})}
								>
									{m('admin.partner.row.nameOwner')}
								</RowAction>
							{/if}
							<RowAction
								onclick={() => openMember(child)}
								ariaLabel={m('common.rowActionAria', {
									action: m('admin.partner.row.addMember'),
									name: child.name
								})}
							>
								{m('admin.partner.row.addMember')}
							</RowAction>
							<RowAction
								variant="danger"
								onclick={() => openDetach(child)}
								ariaLabel={m('common.rowActionAria', {
									action: m('admin.partner.row.detach'),
									name: child.name
								})}
							>
								{m('admin.partner.row.detach')}
							</RowAction>
						</td>
					</tr>
				{/each}
			{/snippet}
		</DataTable>
		</div>
	{/if}

	<section class="partner-invitations" aria-labelledby="partner-invitations-heading">
		<h2 id="partner-invitations-heading">{m('admin.partner.invitations.title')}</h2>
		<p class="page-hint">{m('admin.partner.invitations.hint')}</p>
		{#if invitationsError}
			<LoadError message={invitationsError} onretry={loadInvitations} testId="partner-invitations-error" />
		{:else}
			<div class="table-scroll" tabindex="0" role="region" aria-labelledby="partner-invitations-heading">
				<DataTable
					columns={INVITATION_COLUMNS}
					loading={invitationsLoading}
					isEmpty={invitations.length === 0}
					empty={m('admin.partner.invitations.empty')}
				>
					{#snippet body()}
						{#each invitations as inv (inv.id)}
							<tr data-testid="partner-invitation-row">
								<td>{inv.child_name}</td>
								<td>{inv.full_name}<br /><span class="muted">{inv.email}</span></td>
								<td>{formatList(inv.role_names.map(roleLabel))}</td>
								<td>
									{#if inv.expired}
										<span data-testid="partner-invitation-expired"
											><Badge tone="warning">{m('admin.partner.invitations.expired')}</Badge></span
										>
									{:else}
										{m('admin.partner.invitations.expiresOn', {
											date: formatDate(inv.expires_at, '—', {
												month: 'short',
												day: 'numeric',
												hour: 'numeric',
												minute: '2-digit'
											})
										})}
									{/if}
								</td>
								<td class="actions">
									<RowAction
										busy={invitationBusyId === inv.id}
										disabled={invitationBusyId !== null && invitationBusyId !== inv.id}
										onclick={() => resendInvitation(inv)}
										ariaLabel={m('common.rowActionAria', {
											action: m('admin.partner.invitations.resend'),
											name: inv.email
										})}
									>
										{m('admin.partner.invitations.resend')}
									</RowAction>
									<RowAction
										variant="danger"
										disabled={invitationBusyId !== null}
										onclick={() => withdrawInvitation(inv)}
										ariaLabel={m('common.rowActionAria', {
											action: m('admin.partner.invitations.withdraw'),
											name: inv.email
										})}
									>
										{m('admin.partner.invitations.withdraw')}
									</RowAction>
								</td>
							</tr>
						{/each}
					{/snippet}
				</DataTable>
			</div>
		{/if}
	</section>
</PageHeader>
{/if}

<!-- Detach confirmation: what ends, before the click (admin review U4) -->
<Modal
	open={detachTarget !== null}
	ariaLabel={m('admin.partner.detach.aria')}
	title={detachTarget ? m('admin.partner.detach.title', { name: detachTarget.name }) : ''}
	width="sm"
	onclose={() => (detachTarget = null)}
>
	<div data-testid="detach-confirm">
		{#if detachPreviewError}
			<p class="modal-hint" role="alert">{detachPreviewError}</p>
		{:else if !detachPreview}
			<LoadingState />
		{:else}
			<!-- Leaving no admin no longer blocks a detach: the workspace's owner
			     restores their own admin access (decisions §703), unless it would
			     have no owner either (an interim owner yields to the client). -->
			{#if detachPreview.leaves_no_admin}
				<p class="modal-hint" data-testid="detach-no-admin">
					{!detachPreview.leaves_no_owner
						? m('admin.partner.detach.noAdmin', { name: detachTarget?.name ?? '' })
						: detachPreview.owner_pending
							? m('admin.partner.detach.noAdminNoOwner', { name: detachTarget?.name ?? '' })
							: m('admin.partner.detach.noAdminNoOwnerNamed', { name: detachTarget?.name ?? '' })}
				</p>
			{/if}
			<ul class="detach-consequences" data-testid="detach-consequences">
				<li>
					{m('admin.partner.detach.members', { n: detachPreview.members_ending })}
					{#if detachPreview.members.length > 0}
						<span class="visually-hidden">{m('admin.partner.detach.membersList')}</span>
						<ul class="detach-people" data-testid="detach-people">
							{#each detachPreview.members as person (person.email)}
								<li>{person.full_name} ({person.email})</li>
							{/each}
						</ul>
					{/if}
				</li>
				<li>{m('admin.partner.detach.invitations', { n: detachPreview.invitations_pending })}</li>
				<li>{m('admin.partner.detach.standalone')}</li>
			</ul>
		{/if}
		<div class="modal-footer">
			<button type="button" class="btn-cancel" onclick={() => (detachTarget = null)}>{m('common.cancel')}</button>
			<button
				type="button"
				class="btn-danger"
				disabled={detaching || !detachPreview}
				onclick={confirmDetach}
			>
				{m('admin.partner.row.confirmDetach')}
			</button>
		</div>
	</div>
</Modal>

<!-- Edit child branding modal -->
<Modal
	open={editingChild !== null}
	ariaLabel={m('admin.partner.branding.aria')}
	width="md"
	onclose={closeEdit}
>
	{#if editingChild}
		<h2>{m('admin.partner.branding.heading', { name: editingChild.name })}</h2>
		{#if brandLoading}
			<LoadingState label={m('admin.partner.branding.loading')} testId="brand-loading" />
		{:else if brandError}
			<LoadError
				message={brandError}
				onretry={() => openEdit(editingChild!)}
				testId="partner-brand-error"
			/>
		{:else if brand}
			<form
				onsubmit={(e) => {
					e.preventDefault();
					saveBrand();
				}}
			>
				<label>
					<span>{m('admin.partner.field.productName')}</span>
					<input
						type="text"
						bind:value={brand.product_name}
						maxlength="120"
						placeholder={m('admin.partner.field.productNamePlaceholder')}
					/>
				</label>
				<label>
					<span>{m('admin.partner.field.logoUrl')}</span>
					<input type="url" bind:value={brand.logo_url} placeholder={m('admin.partner.field.logoUrlPlaceholder')} />
				</label>
				<div class="color-row">
					<label>
						<span>{m('admin.partner.field.accentColor')}</span>
						<input type="text" bind:value={brand.accent_color} placeholder={m('admin.partner.field.accentColorPlaceholder')} />
					</label>
					<label>
						<span>{m('admin.partner.field.strongAccent')}</span>
						<input type="text" bind:value={brand.accent_strong_color} placeholder={m('admin.partner.field.strongAccentPlaceholder')} />
						<FieldWarning
							show={childAccentStrongFails}
							testId="child-accent-strong-contrast-warning"
							message={m('common.contrastWarning', {
								ratio: childAccentStrongRatio === null ? '' : formatRatio(childAccentStrongRatio)
							})}
						/>
					</label>
				</div>
				<label>
					<span>{m('admin.partner.field.supportUrl')}</span>
					<input type="url" bind:value={brand.support_url} placeholder={m('admin.partner.field.supportUrlPlaceholder')} />
				</label>
				<label>
					<span>{m('admin.partner.field.legalUrl')}</span>
					<input type="url" bind:value={brand.legal_url} placeholder={m('admin.partner.field.legalUrlPlaceholder')} />
				</label>
				<div class="modal-footer">
					<button type="button" class="btn-cancel" onclick={closeEdit}>{m('common.cancel')}</button>
					<button type="submit" class="btn-primary" disabled={saving}>
						{saving ? m('admin.partner.branding.saving') : m('admin.partner.branding.save')}
					</button>
				</div>
			</form>
		{/if}
	{/if}
</Modal>

<!-- Attach a consenting child by redeeming the code its admin minted -->
<Modal
	open={showAttach}
	ariaLabel={m('admin.partner.attach.aria')}
	title={m('admin.partner.attach.title')}
	width="sm"
	onclose={() => (showAttach = false)}
>
	<form
		onsubmit={(e) => {
			e.preventDefault();
			submitAttach();
		}}
	>
		<p class="modal-hint">
			{m('admin.partner.attach.hint', { panel: m('org.partnerLink.heading') })}
		</p>
		<label>
			<span>{m('admin.partner.attach.linkCode')} <em class="required">*</em></span>
			<input
				type="text"
				bind:value={attachCodeInput}
				placeholder={m('admin.partner.attach.linkCodePlaceholder')}
				data-testid="attach-code-input"
			/>
		</label>
		<div class="modal-footer">
			<button type="button" class="btn-cancel" onclick={() => (showAttach = false)}>{m('common.cancel')}</button>
			<button type="submit" class="btn-primary" disabled={attaching}>
				{attaching ? m('admin.partner.attach.attaching') : m('admin.partner.attach.attach')}
			</button>
		</div>
	</form>
</Modal>

<!-- Name the client's owner of a child with none (decisions §703) -->
<Modal
	open={nameOwnerChild !== null}
	ariaLabel={nameOwnerChild ? m('admin.partner.nameOwner.title', { name: nameOwnerChild.name }) : ''}
	title={nameOwnerChild ? m('admin.partner.nameOwner.title', { name: nameOwnerChild.name }) : ''}
	width="sm"
	onclose={() => (nameOwnerChild = null)}
>
	<form
		onsubmit={(e) => {
			e.preventDefault();
			submitNameOwner();
		}}
	>
		<p class="modal-hint">{m('admin.partner.nameOwner.hint', { name: nameOwnerChild?.name ?? '' })}</p>
		<label>
			<span>{m('admin.partner.field.ownerEmail')} <em class="required">*</em></span>
			<input
				type="email"
				bind:value={nameOwnerEmail}
				required
				placeholder={m('admin.partner.field.ownerEmailPlaceholder')}
				aria-describedby="name-owner-help"
				data-testid="name-owner-email"
			/>
		</label>
		<small id="name-owner-help" class="field-help">{m('admin.partner.field.ownerEmailHelp')}</small>
		<label>
			<span>{m('admin.partner.field.ownerName')}</span>
			<input type="text" bind:value={nameOwnerName} maxlength="200" data-testid="name-owner-name" />
		</label>
		<div class="modal-footer">
			<button type="button" class="btn-cancel" onclick={() => (nameOwnerChild = null)}>{m('common.cancel')}</button>
			<button type="submit" class="btn-primary" disabled={namingOwner}>
				{namingOwner ? m('admin.partner.member.sending') : m('admin.partner.nameOwner.send')}
			</button>
		</div>
	</form>
</Modal>

<!-- Invite one of this workspace's members into a child (#614 Phase 3) -->
<Modal
	open={memberChild !== null}
	ariaLabel={m('admin.partner.member.aria')}
	title={memberChild ? m('admin.partner.member.title', { name: memberChild.name }) : ''}
	width="sm"
	onclose={() => (memberChild = null)}
>
	<form
		onsubmit={(e) => {
			e.preventDefault();
			submitMember();
		}}
	>
		<p class="modal-hint">{m('admin.partner.member.hint')}</p>
		<label>
			<span>{m('admin.partner.member.person')} <em class="required">*</em></span>
			<select bind:value={memberId} required data-testid="member-person-select">
				<option value="" disabled>{m('admin.partner.member.choose')}</option>
				{#each members as person (person.id)}
					<option value={person.id}>{person.full_name} ({person.email})</option>
				{/each}
			</select>
		</label>
		<label>
			<span>{m('admin.partner.member.role', { name: memberChild?.name ?? '' })}</span>
			<select bind:value={memberRole} data-testid="member-role-select">
				{#each memberChild?.partner_link_via === 'provision' ? MEMBER_ROLES : CLERK_ONLY as role (role)}
					<option value={role}>{m(ROLE_LABEL_KEYS[role])}</option>
				{/each}
			</select>
		</label>
		{#if memberChild && memberChild.partner_link_via !== 'provision'}
			<p class="modal-hint" data-testid="member-clerk-only">{m('admin.partner.member.roleClerkOnly')}</p>
		{/if}
		<div class="modal-footer">
			<button type="button" class="btn-cancel" onclick={() => (memberChild = null)}>{m('common.cancel')}</button>
			<button type="submit" class="btn-primary" disabled={inviting || !memberId}>
				{inviting ? m('admin.partner.member.sending') : m('admin.partner.member.send')}
			</button>
		</div>
	</form>
</Modal>

<!-- Provision a brand-new child tenant already parented to this partner -->
<Modal
	open={showProvision}
	ariaLabel={m('admin.partner.provision.aria')}
	title={m('admin.partner.provision.title')}
	width="sm"
	onclose={closeProvision}
>
	{#if provisioned}
		<!-- Result: the new tenant, and where its admin's set-password link went.
		     Never a credential — the link reaches only the admin's inbox. -->
		<div class="provisioned-result" data-testid="provisioned-result">
			<p class="modal-hint">
				{provisioned.set_password_email_sent && provisioned.set_password_link_expires_at
					? m('admin.partner.provision.resultSent', {
							name: provisioned.name,
							slug: provisioned.slug,
							expires: formatDate(provisioned.set_password_link_expires_at, '—', {
								month: 'short',
								day: 'numeric',
								hour: 'numeric',
								minute: '2-digit'
							})
						})
					: m('admin.partner.provision.resultNotSent', {
							name: provisioned.name,
							slug: provisioned.slug
						})}
			</p>
			<dl class="cred">
				<dt>{m('admin.partner.provision.ownerEmail')}</dt>
				<dd class="mono">{provisioned.owner_email ?? provisioned.admin_email}</dd>
			</dl>
			<div class="modal-footer">
				<button type="button" class="btn-primary" onclick={closeProvision}>{m('admin.partner.provision.done')}</button>
			</div>
		</div>
	{:else}
		<form
			onsubmit={(e) => {
				e.preventDefault();
				submitProvision();
			}}
		>
			<p class="modal-hint">
				{m('admin.partner.provision.formHint')}
			</p>
			<label>
				<span>{m('admin.partner.field.companyName')} <em class="required">*</em></span>
				<!-- The workspace-name rule's bound (decisions §809). -->
				<input
					id="provision-name-input"
					type="text"
					bind:value={provName}
					maxlength="80"
					oninput={() => (provNameError = '')}
					aria-invalid={provNameError ? 'true' : undefined}
					aria-describedby={provNameError ? 'provision-name-error' : undefined}
					placeholder={m('admin.partner.field.companyNamePlaceholder')}
					data-testid="provision-name-input"
				/>
				{#if provNameError}
					<small id="provision-name-error" class="field-error">{provNameError}</small>
				{/if}
			</label>
			<label>
				<span>{m('admin.partner.field.slug')} <em class="required">*</em></span>
				<input
					type="text"
					bind:value={provSlug}
					maxlength="63"
					placeholder={m('admin.partner.field.slugPlaceholder')}
					data-testid="provision-slug-input"
				/>
			</label>
			<label>
				<span>{m('admin.partner.field.ownerEmail')} <em class="required">*</em></span>
				<input
					type="email"
					bind:value={provEmail}
					required
					placeholder={m('admin.partner.field.ownerEmailPlaceholder')}
					aria-describedby="provision-owner-help"
					data-testid="provision-email-input"
				/>
			</label>
			<!-- Outside the label so it is the field's description, not its name. -->
			<small id="provision-owner-help" class="field-help">{m('admin.partner.field.ownerEmailHelp')}</small>
			<label>
				<span>{m('admin.partner.field.ownerName')}</span>
				<input
					type="text"
					bind:value={provOwnerName}
					maxlength="200"
					autocomplete="off"
					data-testid="provision-owner-name-input"
				/>
			</label>
			<div class="modal-footer">
				<button type="button" class="btn-cancel" onclick={closeProvision}>{m('common.cancel')}</button>
				<button type="submit" class="btn-primary" disabled={provisioning}>
					{provisioning ? m('admin.partner.provision.creating') : m('admin.partner.provision.create')}
				</button>
			</div>
		</form>
	{/if}
</Modal>

<style>
	.field-error {
		color: var(--danger);
	}
	.page-hint {
		margin: 0;
		color: var(--text-muted);
		font-size: 0.85rem;
		max-width: 720px;
	}

	/* Column widths for the `fixed` children table, each sized to its widest
	   content in any locale ×1.25 (×1.1 for ja), rounded up to 10px: Slug
	   holds a slug of up to 63 characters, which breaks anywhere rather than
	   overprint Plan; Plan fits fr "Forfait"; the actions column fits the
	   ARMED label, fr "Confirmer le détachement" (≈214px as drawn), so arming
	   Detach does not overprint the cell — the unarmed es "Desvincular" needs
	   only ≈126px. Tenant and Brand name share the rest, and the `min-width`
	   keeps them readable (past it the table scrolls inside its region) —
	   applied under `.wide` only, with the column widths (a fixed table is
	   at least as wide as its columns), so the settled empty row's sentence
	   reflows to the viewport instead.
	   DataTable renders these `<th>` from `columns`, so the selectors go
	   through `:global` under this page-owned wrapper (the /gl-accounts
	   pattern). */
	.partner-table {
		min-width: 0;
	}
	.partner-table.wide :global(table) { min-width: 1180px; }
	.partner-table.wide :global(th.col-slug) { width: 200px; }
	.partner-table.wide :global(th.col-plan) { width: 110px; }
	.owner-pending {
		display: block;
		margin-top: 0.25rem;
	}

	.partner-table.wide :global(th.actions-col) { width: 560px; }

	/* Help under a provisioning field, read with it (aria-describedby). */
	.field-help {
		display: block;
		margin-top: -4px;
		font-size: 0.78rem;
		color: var(--text-muted);
	}

	.mono {
		font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
		font-size: 0.85rem;
	}
	td.mono {
		overflow-wrap: anywhere;
	}

	.color-row {
		display: grid;
		grid-template-columns: 1fr 1fr;
		gap: 0.75rem;
	}








	.modal-hint {
		margin: 0 0 0.75rem;
		color: var(--text-muted);
		font-size: 0.82rem;
	}

	.cred {
		display: grid;
		grid-template-columns: max-content 1fr;
		gap: 0.4rem 0.9rem;
		align-items: center;
		margin: 0 0 0.5rem;
	}

	.cred dt {
		color: var(--text-muted);
		font-size: 0.82rem;
	}

	.cred dd {
		margin: 0;
		font-size: 0.85rem;
	}

	.partner-invitations {
		margin-top: 2rem;
	}
	.partner-invitations h2 {
		font-size: 1.1rem;
		margin: 0 0 0.25rem;
	}
	.detach-consequences {
		margin: 0 0 1rem;
		padding-left: 1.25rem;
	}
</style>
