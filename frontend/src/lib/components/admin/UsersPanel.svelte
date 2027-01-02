<script lang="ts">
	import { tick } from 'svelte';
	import HelpTip from '#lib/components/help/HelpTip.svelte';
	import LoadMoreFooter from '#lib/components/ui/LoadMoreFooter.svelte';
	import type { AdminUser } from '#lib/types/admin.ts';
	import { roleLabelKey } from '#lib/types/admin.ts';
	import { adminStore } from '#lib/stores/admin.svelte.ts';
	import { auth } from '#lib/stores/auth.svelte.ts';
	import BulkBar from '#lib/components/ui/BulkBar.svelte';
	import BulkDeleteButton from '#lib/components/ui/BulkDeleteButton.svelte';
	import RowAction from '#lib/components/ui/RowAction.svelte';
	import RowLink from '#lib/components/ui/RowLink.svelte';
	import Badge from '#lib/components/ui/Badge.svelte';
	import BadgeRow from '#lib/components/ui/BadgeRow.svelte';
	import { isRowOpenClick } from '#lib/utils/rowNav.ts';
	import { formatDate } from '#lib/utils/time.ts';
	import { formatList } from '#lib/utils/list.ts';
	import { pruneSelection } from '#lib/utils/selection.ts';
	import SearchBox from '#lib/components/ui/SearchBox.svelte';
	import DataTable from '#lib/components/ui/DataTable.svelte';
	import Modal from '#lib/components/ui/Modal.svelte';
	import LazyDialog from '#lib/components/ui/LazyDialog.svelte';
	import AccountStepUpDialog from '#lib/components/ui/AccountStepUpDialog.svelte';
	import {
		getOwnerClaim,
		startOwnerClaim,
		transferOwnership,
		type OwnerClaim
	} from '#lib/api/workspaceOwner.ts';
	import OwnerClaimPanel from '#lib/components/admin/OwnerClaimPanel.svelte';
	import OwnershipDisputePanel from '#lib/components/admin/OwnershipDisputePanel.svelte';
	import OverrideReasonModal from '#lib/components/admin/OverrideReasonModal.svelte';
	import { canOverrideDelete } from '#lib/utils/overrideReason.ts';
	import type { StepUpProof } from '#lib/stores/auth.svelte.ts';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { isStepUpCancelled } from '#lib/utils/sensitiveStepUp.ts';
	import { apiErrorMessage } from '#lib/utils/apiError.ts';
	import { ApiError } from '#lib/api.ts';
	import { openRecordLinks, openRecordParts } from '#lib/api/refusalRegistry.svelte.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import type { MessageKey } from '#lib/i18n/messages.ts';

	let showCreateModal = $state(false);
	let editingUser = $state<AdminUser | null>(null);
	// The confirmation after an invite or a password reset: both email the user
	// a single-use set-password link (decisions §283), so there is no credential
	// to show or copy — only where the link went and when it stops working.
	/** A pending row whose last link has stopped working. */
	function isExpired(user: { invite_expires_at?: string | null }): boolean {
		return !!user.invite_expires_at && new Date(user.invite_expires_at).getTime() < Date.now();
	}

	let linkSent = $state<{
		kind: 'created' | 'reset';
		email: string;
		expiresAt: string;
	} | null>(null);
	const LINK_EXPIRY_OPTS: Intl.DateTimeFormatOptions = {
		month: 'short',
		day: 'numeric',
		hour: 'numeric',
		minute: '2-digit'
	};
	let confirmDeleteId = $state<string | null>(null);
	// Same two-click arm as Delete: signing someone out everywhere is harmless to
	// the account but interrupts whatever they are doing, so a stray click must
	// not do it.
	let confirmRevokeId = $state<string | null>(null);
	let revokingId = $state<string | null>(null);
	// The user whose delete is in flight: its armed Confirm goes `busy`, so a
	// third click cannot send a second DELETE (which would 404 and toast a
	// failure over the success).
	let deletingId = $state<string | null>(null);

	// People a delete or a bulk delete left on the roster, each with why. The
	// way out for one open records still name is to deactivate (decisions
	// §754), so the dialog offers that beside the reason instead of leaving
	// it to a toast that is gone before it is read.
	// The reason is rendered from `failure` when the row is drawn, not stored
	// as text: the sentences live in a catalogue slice that may still be
	// arriving when the answer does. `message` is a refusal the API layer has
	// already put into words.
	type NotRemoved = {
		id: string;
		name: string;
		canDeactivate: boolean;
		/** An admin may remove them anyway, with a reason and a second
		    factor (decisions §864). */
		canOverride: boolean;
		failure: BulkFailure | null;
		message: string;
		/** `{kind: count}` of the open records that hold them, for the
		    "show these" links (decisions §819). */
		holds: unknown;
	};
	let notRemoved = $state<NotRemoved[]>([]);
	let deactivatingId = $state<string | null>(null);

	// ── Remove anyway (decisions §864) ─────────────────────
	// An admin deletes past the open records, with a reason and a second
	// factor; the server refuses work still waiting on the person and a run
	// that can still move money (`user_delete_override_blocked`), exactly as
	// it refuses the erasure override (§859).
	let overrideTarget = $state<NotRemoved | null>(null);
	let overrideReason = $state('');
	let overrideBusy = $state(false);

	function openDeleteOverride(row: NotRemoved) {
		overrideTarget = row;
		overrideReason = '';
	}

	async function handleDeleteOverride() {
		const row = overrideTarget;
		if (!row || overrideBusy) return;
		overrideBusy = true;
		try {
			await adminStore.deleteUserOverride(row.id, overrideReason.trim());
			toast(m('admin.users.deleteOverride.toast'), 'success');
			notRemoved = notRemoved.filter((r) => r.id !== row.id);
			overrideTarget = null;
		} catch (err) {
			if (!isStepUpCancelled(err)) {
				overrideTarget = null;
				toast(apiErrorMessage(err, m('admin.users.toast.deleteFailed')), 'error');
			}
		} finally {
			overrideBusy = false;
		}
	}

	async function deactivateInstead(row: NotRemoved) {
		if (deactivatingId) return;
		deactivatingId = row.id;
		try {
			await adminStore.updateUser(row.id, { is_active: false });
			toast(m('admin.users.toast.deactivated'), 'success');
			notRemoved = notRemoved.filter((r) => r.id !== row.id);
		} catch (err) {
			toast(err instanceof Error ? err.message : m('admin.users.toast.updateFailed'), 'error');
		} finally {
			deactivatingId = null;
		}
	}

	// Bulk-select state
	let selectedIds = $state<Set<string>>(new Set());
	let bulkDeleting = $state(false);

	// Create form
	let newName = $state('');
	let newEmail = $state('');
	let newRoles = $state<string[]>([]);

	// Edit form
	let editName = $state('');
	let editEmail = $state('');
	let editRoles = $state<string[]>([]);
	// Two-step confirm on "Reset password": the first click arms it, the second
	// performs it. A reset signs the user out everywhere and invalidates their
	// password, so a stray click must not do it.
	let confirmReset = $state(false);
	let resetting = $state(false);

	let saving = $state(false);

	let search = $state('');
	let searchTimer: ReturnType<typeof setTimeout> | null = null;
	// Guards the search-effect below against firing its own redundant
	// fetch on mount — see the comment there.
	let searchEffectRan = false;

	$effect(() => {
		// Fire-and-forget: the store loaders re-throw so an awaiting caller keeps
		// its own handling, but nothing awaits here — the store's `errored` flag is
		// what the UI renders. Swallow so a failed load isn't an unhandled rejection.
		adminStore.fetchUsers().catch(() => {});
		adminStore.fetchRoles().catch(() => {});
	});

	$effect(() => {
		// React to search changes; debounce to avoid hammering the API.
		const q = search;
		// A Svelte `$effect` runs once on mount regardless of whether its
		// tracked value actually changed, so without this guard this effect
		// ALSO schedules a fetch (with search='') ~250ms after mount — on
		// top of the unconditional, immediate fetch the effect above just
		// issued. That redundant fetch is a real race, not just a wasted
		// request: `adminStore.fetchUsers()` always *replaces* the list
		// (never merges), so if a user creates/deletes a row in that
		// ~250ms window, the delayed duplicate GET can resolve afterward
		// and silently overwrite the just-mutated list with a stale,
		// page-1-only snapshot — the "table shows N rows instead of M"
		// flake. The mount effect above already covers the initial
		// (unfiltered) load, so skip this effect's very first run and only
		// debounce-fetch on a genuine search-value change thereafter.
		if (!searchEffectRan) {
			searchEffectRan = true;
			return;
		}
		if (searchTimer) clearTimeout(searchTimer);
		searchTimer = setTimeout(() => {
			// See the mount effect: `adminStore.errored` is what the table reads.
			adminStore.fetchUsers({ search: q }).catch(() => {});
		}, 250);
		// Cancel a pending debounce on teardown: without it the timer fires
		// after the page is gone and lands a stale list into the shared store.
		return () => {
			if (searchTimer) clearTimeout(searchTimer);
		};
	});

	async function loadMore() {
		await adminStore.loadMoreUsers({ search });
	}

	// Drop selected ids that fell off the list when a search refetch narrows it,
	// so the bulk-bar count and the bulk-delete id set never include rows the
	// user can no longer see. `pruneSelection` is a no-op (same Set) when clean.
	$effect(() => {
		const pruned = pruneSelection(
			selectedIds,
			adminStore.users.map((u) => u.id)
		);
		if (pruned !== selectedIds) selectedIds = pruned;
	});

	// The workspace owner (decisions §703): nobody removes, deactivates or
	// demotes the owner, the owner included — the server refuses with
	// `workspace_owner_protected` — so the owner's row offers none of those
	// and says why. Only the owner sees "Transfer ownership", in another
	// active, joined member's edit dialog: a rare, step-up-confirmed act, so
	// it does not take a row action slot every row would have to make room for.
	const callerIsOwner = $derived(auth.user?.is_owner === true);
	// Who may confirm a partner-granted admin as the client's own (decisions
	// §703): the owner, or an admin who is independent themselves.
	// The owner counts only once they are the client's own (a partner-named
	// owner confirms first): the server's `independent` flag on their row.
	const callerCanConfirm = $derived(
		adminStore.users.some((u) => u.id === auth.user?.id && u.independent === true)
	);

	/** An active admin a partner's team made admin and nobody has confirmed. */
	function dependentAdmin(user: AdminUser): boolean {
		return (
			user.is_active &&
			!user.pending &&
			user.independent !== true &&
			user.roles.some((r) => r.name === 'admin')
		);
	}

	/** Money roles held because a partner's team member who added them left
	 *  (decisions §703): released by the same confirmation. */
	function heldRoles(user: AdminUser): string[] {
		return user.held_roles ?? [];
	}

	function needsConfirm(user: AdminUser): boolean {
		return dependentAdmin(user) || heldRoles(user).length > 0;
	}

	let confirmingId = $state<string | null>(null);
	async function handleConfirmIndependent(user: AdminUser) {
		if (confirmingId) return;
		confirmingId = user.id;
		try {
			await adminStore.confirmIndependent(user.id);
			toast(m('admin.users.toast.independenceConfirmed', { name: user.full_name }), 'success');
		} catch (err) {
			if (!isStepUpCancelled(err)) {
				toast(
					apiErrorMessage(err, m('admin.users.toast.independenceFailed')),
					'error'
				);
			}
		} finally {
			confirmingId = null;
		}
	}
	let transferTarget = $state<AdminUser | null>(null);

	// A partner's former team member the owner may make the workspace's own
	// (decisions §949): the server says who (`can_rehome`).
	let rehomeTarget = $state<AdminUser | null>(null);
	const rehomeDialog = () => import('#lib/components/admin/RehomeMemberDialog.svelte');
	async function rehomed() {
		const id = rehomeTarget?.id;
		rehomeTarget = null;
		// What the row now offers (confirming an admin) is the server's to say.
		try {
			await adminStore.fetchUsers({ search });
		} catch {
			return;
		}
		// The reread took away the button the closing dialog gave focus back to.
		// Unless the person has moved on, the row they acted on keeps their place.
		await tick();
		if (document.activeElement && document.activeElement !== document.body) return;
		(
			document.querySelector<HTMLElement>(`tr[data-user-id="${id}"] .row-link`) ??
			document.getElementById('main-content')
		)?.focus();
	}

	// Ownership claim (decisions §703, §709): an admin who is not the owner
	// claims ownership of a workspace whose owner has left; the owner is
	// emailed and can cancel until the claim is backed. Who may is the
	// server's verdict (`/api/auth/me` `can_claim_owner`, decisions §898).
	// Offered in the owner's edit dialog (with no owner, by
	// `layout/NoAdminNotice`); an open claim shows above the table to admins
	// and the owner (`OwnerClaimPanel`, with its backing and the dispute
	// fallback, `OwnershipDisputePanel`).
	let ownerClaim = $state<OwnerClaim | null>(null);
	let claimDialogOpen = $state(false);
	async function loadClaim() {
		try {
			ownerClaim = (await getOwnerClaim()).claim;
		} catch {
			// Only admins and the owner may read it; a user manager without
			// either simply sees no claim.
			ownerClaim = null;
		}
	}

	$effect(() => {
		void loadClaim();
	});

	function canClaimFrom(user: AdminUser): boolean {
		return (
			!!user.is_owner && auth.user?.can_claim_owner === true && ownerClaim === null && !isSelf(user.id)
		);
	}

	function openClaim() {
		editingUser = null;
		claimDialogOpen = true;
	}

	async function handleClaim(proof: StepUpProof) {
		ownerClaim = (await startOwnerClaim(proof)).claim;
		claimDialogOpen = false;
		toast(m('admin.users.toast.claimStarted'), 'success');
		void auth.fetchUser();
	}

	/** A claim ended or changed: `can_claim_owner` counts an open claim. */
	function claimChanged(next: OwnerClaim | null) {
		ownerClaim = next;
		void auth.fetchUser();
	}

	const ownerRow = $derived(adminStore.users.find((u) => u.is_owner) ?? null);
	function canTransferTo(user: AdminUser): boolean {
		return callerIsOwner && !isSelf(user.id) && user.is_active && !user.pending;
	}

	/** Leave the edit dialog for the transfer's step-up confirmation. */
	function startTransfer(user: AdminUser) {
		editingUser = null;
		transferTarget = user;
	}

	async function handleTransfer(proof: StepUpProof) {
		const target = transferTarget;
		if (!target) return;
		await transferOwnership(target.id, proof);
		transferTarget = null;
		toast(m('admin.users.toast.transferred', { name: target.full_name }), 'success');
		// Both rows' Owner badge moved, and this account is no longer the
		// owner: reread the roster and `/me` rather than patching either.
		await Promise.all([adminStore.fetchUsers({ search }).catch(() => {}), auth.fetchUser()]);
	}

	/** The owner's admin role, on the owner's row, viewed by someone else:
	 *  only the owner takes it away (decisions §703; the provisional 1(b)
	 *  that let an independent admin take it was reverted). */
	function adminRoleLocked(role: { name: string }): boolean {
		return (
			role.name === 'admin' &&
			!!editingUser?.is_owner &&
			!callerIsOwner &&
			editingUser.roles.some((r) => r.name === 'admin')
		);
	}

	/** The owner's own account fields, viewed by anyone but the owner. */
	const ownerAccountLocked = $derived(
		!!editingUser?.is_owner && editingUser.id !== auth.user?.id
	);

	/** Nobody changes their OWN address on this page: the profile's change is
	 *  confirmed from the new mailbox, and the server refuses this one
	 *  (`own_email_change_elsewhere`, decisions §973). */
	const ownEmailElsewhere = $derived(editingUser !== null && editingUser.id === auth.user?.id);

	/** A row the server refuses to deactivate, remove or re-address: the
	 *  owner's, or the waiting invitation of the owner a partner named, which
	 *  can only be sent again (decisions §1003). */
	function rowProtected(user: AdminUser): boolean {
		return !!user.is_owner || !!user.owner_invitation_held;
	}
	const invitationHeld = $derived(editingUser?.owner_invitation_held === true);

	// Bulk delete refuses the whole batch when it names a protected row, so
	// that row has no checkbox either.
	let selectableIds = $derived(
		adminStore.users.filter((u) => u.id !== auth.user?.id && !rowProtected(u)).map((u) => u.id)
	);
	let allSelected = $derived(
		selectableIds.length > 0 && selectableIds.every((id) => selectedIds.has(id))
	);

	function toggleSelect(id: string) {
		const next = new Set(selectedIds);
		if (next.has(id)) next.delete(id);
		else next.add(id);
		selectedIds = next;
	}

	function toggleSelectAll() {
		if (allSelected) {
			selectedIds = new Set();
		} else {
			selectedIds = new Set(selectableIds);
		}
	}

	async function handleBulkDelete() {
		if (selectedIds.size === 0) return;
		bulkDeleting = true;
		try {
			// A pending row (not joined yet) is an invitation withdrawn, not a
			// person removed (admin review U2): read before the rows go.
			const pendingIds = new Set(adminStore.users.filter((u) => u.pending).map((u) => u.id));
			// Read before the rows go: who each failure is about.
			const before = new Map(adminStore.users.map((u) => [u.id, u]));
			const result = await adminStore.bulkDeleteUsers([...selectedIds]);
			selectedIds = new Set();
			const withdrawn = result.deleted.filter((id) => pendingIds.has(id)).length;
			const removed = result.deleted.length - withdrawn;
			const done = [
				...(removed ? [m('admin.users.toast.deleted', { n: removed })] : []),
				...(withdrawn ? [m('admin.users.toast.invitationsWithdrawn', { n: withdrawn })] : []),
			].join('; ');
			if (done) toast(done, 'success');
			// Every row left behind, each with every cause the server gave.
			notRemoved = result.failed.map((f) => {
				const u = before.get(f.user_id);
				const canDeactivate = heldByOpenRecords(f) && !!u?.is_active && !u.is_owner;
				return {
					id: f.user_id,
					name: u?.full_name || u?.email || f.user_id,
					canDeactivate,
					canOverride:
						heldByOpenRecords(f) &&
						canOverrideDelete({
							isAdmin: auth.isAdmin,
							isOwner: !!u?.is_owner,
							holds: f.references?.open_records,
						}),
					failure: f,
					message: '',
					holds: f.references?.open_records,
				};
			});
		} catch (err) {
			toast(err instanceof Error ? err.message : m('admin.users.toast.bulkFailed'), 'error');
		} finally {
			bulkDeleting = false;
		}
	}

	type BulkFailure = Awaited<ReturnType<typeof adminStore.bulkDeleteUsers>>['failed'][number];

	function heldByOpenRecords(f: BulkFailure): boolean {
		return f.reason === 'blocked' && Object.keys(f.references?.open_records ?? {}).length > 0;
	}

	/** `offerDeactivate`: the advice to deactivate is given only where the
	    dialog offers it (not for someone already deactivated). */
	function describeBulkFailure(f: BulkFailure, offerDeactivate: boolean): string {
		if (f.reason === 'self') return m('admin.users.fail.self');
		if (f.reason === 'not_found') return m('admin.users.fail.notFound');
		if (f.reason === 'last_admin') return m('admin.users.fail.lastAdmin');
		if (f.reason === 'audit_unavailable') return m('admin.users.fail.auditUnavailable');
		if (f.reason === 'blocked' && f.references) {
			const parts: string[] = [];
			if (f.references.open_invoice_assignments) parts.push(m('admin.users.fail.openInvoices', { n: f.references.open_invoice_assignments }));
			if (f.references.pending_approval_steps) parts.push(m('admin.users.fail.pendingApprovals', { n: f.references.pending_approval_steps }));
			if (f.references.active_workflow_approver_in) parts.push(m('admin.users.fail.activeWorkflows', { n: f.references.active_workflow_approver_in }));
			// Open records that still name the person are listed beside the
			// assignments, not instead of them: clearing one cause must not
			// reveal another the first answer left out.
			const held = openRecordParts(f.references.open_records, m);
			if (held.length) {
				const all = [...parts, ...held].join('; ');
				return m(offerDeactivate ? 'admin.users.fail.openRecords' : 'admin.users.fail.referenced', {
					parts: all,
				});
			}
			if (parts.length) return m('admin.users.fail.referenced', { parts: formatList(parts) });
		}
		return m('admin.users.fail.blocked');
	}

	/** Open the Invite-User modal. Exposed so the tabbed host's PageHeader
	    action button can trigger it (the button lives outside this panel). */
	export function openCreate() {
		newName = '';
		newEmail = '';
		newRoles = [];
		showCreateModal = true;
	}

	function openEdit(user: AdminUser) {
		editingUser = user;
		editName = user.full_name;
		editEmail = user.email;
		editRoles = user.roles.map((r) => r.name);
		confirmReset = false;
	}

	async function handleCreate() {
		// A user with no role can sign in and do nothing: the invite needs one.
		if (!newName.trim() || !newEmail.trim() || newRoles.length === 0) return;
		saving = true;
		try {
			const result = await adminStore.createUser({
				full_name: newName.trim(),
				email: newEmail.trim(),
				role_names: newRoles,
			});
			showCreateModal = false;
			linkSent = {
				kind: 'created',
				email: result.email,
				expiresAt: result.set_password_link_expires_at,
			};
		} catch (err) {
			toast(err instanceof Error ? err.message : m('admin.users.toast.createFailed'), 'error');
		} finally {
			saving = false;
		}
	}

	async function handleUpdate() {
		if (!editingUser) return;
		saving = true;
		try {
			// Send only what the admin actually changed. The server also ignores
			// a field resent at its current value (#566), but a body that names
			// only real edits keeps the request honest about intent.
			const original = editingUser;
			const changes: Parameters<typeof adminStore.updateUser>[1] = {};
			if (editName.trim() !== original.full_name) changes.full_name = editName.trim();
			if (editEmail.trim().toLowerCase() !== original.email.toLowerCase()) {
				changes.email = editEmail.trim();
			}
			const before = original.roles.map((r) => r.name).sort();
			const after = [...editRoles].sort();
			if (before.length !== after.length || before.some((r, i) => r !== after[i])) {
				changes.role_names = editRoles;
			}
			if (Object.keys(changes).length > 0) {
				await adminStore.updateUser(original.id, changes);
			}
			toast(m('admin.users.toast.updated'), 'success');
			editingUser = null;
		} catch (err) {
			toast(err instanceof Error ? err.message : m('admin.users.toast.updateFailed'), 'error');
		} finally {
			saving = false;
		}
	}

	async function handleResetPassword() {
		if (!editingUser) return;
		if (!confirmReset) {
			confirmReset = true;
			return;
		}
		resetting = true;
		try {
			const result = await adminStore.resetUserPassword(editingUser.id);
			editingUser = null;
			confirmReset = false;
			if (!result.sent) {
				toast(
					m('admin.users.toast.resendHeld', {
						email: result.email,
						date: formatDate(result.set_password_link_expires_at, '—', {
							month: 'short',
							day: 'numeric',
							hour: 'numeric',
							minute: '2-digit'
						})
					}),
					'info'
				);
				return;
			}
			linkSent = {
				// A fresh link for someone not yet joined says so, not "password reset".
				kind: result.pending ? 'created' : 'reset',
				email: result.email,
				expiresAt: result.set_password_link_expires_at,
			};
			if (result.sessions_revoked === false) {
				toast(m('admin.users.toast.resetSessionsNotRevoked'), 'error');
			}
		} catch (err) {
			toast(err instanceof Error ? err.message : m('admin.users.toast.resetFailed'), 'error');
		} finally {
			resetting = false;
		}
	}

	async function toggleActive(user: AdminUser) {
		try {
			await adminStore.updateUser(user.id, { is_active: !user.is_active });
			toast(user.is_active ? m('admin.users.toast.deactivated') : m('admin.users.toast.activated'), 'success');
		} catch (err) {
			toast(err instanceof Error ? err.message : m('admin.users.toast.updateFailed'), 'error');
		}
	}

	async function handleDelete(id: string) {
		if (deletingId) return;
		deletingId = id;
		try {
			const wasPending = adminStore.users.some((u) => u.id === id && u.pending);
			await adminStore.deleteUser(id);
			toast(m(wasPending ? 'admin.users.toast.singleWithdrawn' : 'admin.users.toast.singleDeleted'), 'success');
			confirmDeleteId = null;
		} catch (err) {
			if (err instanceof ApiError && err.code === 'user_delete_open_records') {
				// Refused while open records still name them: say why where it
				// stays on screen, with the way out one click away.
				const u = adminStore.users.find((x) => x.id === id);
				const canDeactivate = !!u?.is_active && !u.is_owner;
				// The refusal's sentence advises deactivating. For someone
				// already deactivated the causes are listed without it, from
				// the counts the refusal carries.
				const detail = err.detail as {
					references?: BulkFailure['references'];
					params?: { holds?: unknown };
				} | null;
				const references = detail?.references;
				const holds = detail?.params?.holds ?? references?.open_records;
				confirmDeleteId = null;
				notRemoved = [
					{
						id,
						name: u?.full_name || u?.email || id,
						canDeactivate,
						canOverride: canOverrideDelete({
							isAdmin: auth.isAdmin,
							isOwner: !!u?.is_owner,
							holds,
						}),
						failure:
							!canDeactivate && references
								? { user_id: id, reason: 'blocked', references }
								: null,
						message: err.message,
						holds,
					},
				];
			} else {
				toast(err instanceof Error ? err.message : m('admin.users.toast.deleteFailed'), 'error');
			}
		} finally {
			deletingId = null;
		}
	}

	async function handleRevokeSessions(user: AdminUser) {
		if (revokingId) return;
		revokingId = user.id;
		try {
			const { revoked } = await adminStore.revokeUserSessions(user.id);
			toast(m('admin.users.toast.sessionsRevoked', { n: revoked, name: user.full_name }), 'success');
			confirmRevokeId = null;
		} catch (err) {
			toast(err instanceof Error ? err.message : m('admin.users.toast.revokeFailed'), 'error');
		} finally {
			revokingId = null;
		}
	}

	// A role the server lets only an admin grant (`admin_only`, from the role
	// list). A non-admin user-manager sees it, but cannot tick it.
	function roleLocked(role: { admin_only?: boolean }): boolean {
		return !!role.admin_only && !auth.isAdmin;
	}
	const anyRoleLocked = $derived(adminStore.roles.some(roleLocked));
	/** Saving would leave the user with no role: the roles were changed to an
	 *  empty set. An account that already has none (the API allowed it once)
	 *  can still have its name or address saved; the server refuses only an
	 *  edit that empties the roles (`user_roles_required`). */
	const editEmptiesRoles = $derived(
		editingUser !== null && editRoles.length === 0 && editingUser.roles.length > 0
	);

	function toggleRole(role: string, list: string[]): string[] {
		return list.includes(role) ? list.filter((r) => r !== role) : [...list, role];
	}

	/**
	 * A role's display name: the translated label for one of the four built-in
	 * roles, the stored name verbatim for a tenant's own custom role.
	 *
	 * The resolution rule lives in `types/admin.ts::roleLabelKey` so this panel,
	 * `RolesPanel` and `/profile` cannot each invent their own — printing the
	 * raw `ap_manager` on one of them is how this started.
	 */
	function roleLabel(name: string): string {
		const key = roleLabelKey(name);
		return key ? m(key) : name;
	}

	/** One line on what a SYSTEM role may do; a custom role (its name is the
	 *  admin's own text) carries its own description, or none. */
	const ROLE_DESC_KEYS: Record<string, MessageKey> = {
		admin: 'admin.users.roleDesc.admin',
		ap_manager: 'admin.users.roleDesc.apManager',
		ap_clerk: 'admin.users.roleDesc.apClerk',
		cfo: 'admin.users.roleDesc.cfo'
	};
	function roleDescription(role: { name: string; description?: string | null }): string {
		const key = ROLE_DESC_KEYS[role.name];
		return key ? m(key) : (role.description ?? '');
	}

	function handleWindowClick(e: MouseEvent) {
		if (!(e.target as HTMLElement).closest('.row-action')) {
			confirmDeleteId = null;
			confirmRevokeId = null;
		}
	}

	let isSelf = (id: string) => id === auth.user?.id;
</script>

<svelte:window onclick={handleWindowClick} />

<div class="filter-row">
	<SearchBox
		bind:value={search}
		placeholder={m('admin.users.search.placeholder')}
		ariaLabel={m('admin.users.search.aria')}
	/>
</div>

<BulkBar count={selectedIds.size} onclear={() => (selectedIds = new Set())}>
	{#snippet actions()}
		<BulkDeleteButton
			onconfirm={handleBulkDelete}
			disabled={bulkDeleting}
			label={m('admin.users.bulk.delete', { n: selectedIds.size })}
		/>
	{/snippet}
</BulkBar>

<!-- Three states, not one. The mount effect swallows the load rejection (the
     store's `errored` flag is what the UI renders — a flag the store did NOT
     have until now), so a 500 or an offline backend used to leave the user
     directory asserting "No users found." with no toast, no banner and no
     retry, on the page an admin opens precisely when access is misbehaving. -->
{#if ownerClaim}
	<!-- An open ownership claim (decisions §703, §709). -->
	<OwnerClaimPanel claim={ownerClaim} {callerIsOwner} onchange={claimChanged} />
{/if}
<OwnershipDisputePanel claim={ownerClaim} />

<div class="users-table">
<DataTable
	isEmpty={adminStore.users.length === 0}
	loading={adminStore.loading}
	errored={adminStore.errored}
	empty={m('admin.users.empty')}
	colspan={7}
	fixed
>
	{#snippet header()}
		<tr>
			<th class="checkbox-col">
				<input
					type="checkbox"
					checked={allSelected}
					onchange={toggleSelectAll}
					aria-label={m('admin.users.selectAllAria')}
				/>
			</th>
			<th>{m('admin.users.col.name')}</th>
			<th>{m('admin.users.col.email')}</th>
			<th class="col-roles">{m('admin.users.col.roles')} <HelpTip term="role" /></th>
			<th class="col-status">{m('admin.users.col.status')}</th>
			<th class="col-created">{m('admin.users.col.created')}</th>
			<th class="col-actions"></th>
		</tr>
	{/snippet}
	{#snippet body()}
		{#each adminStore.users as user (user.id)}
			<tr
				class="clickable"
				data-user-id={user.id}
				class:row-muted={!user.is_active}
				class:inactive={!user.is_active}
				class:row-selected={selectedIds.has(user.id)}
				onclick={(e) => {
					if (isRowOpenClick(e)) openEdit(user);
				}}
			>
				<td class="checkbox-col">
					{#if !isSelf(user.id) && !rowProtected(user)}
						<input
							type="checkbox"
							checked={selectedIds.has(user.id)}
							onchange={() => toggleSelect(user.id)}
							aria-label={m('admin.users.selectAria', { name: user.full_name })}
						/>
					{/if}
				</td>
				<td class="name-cell">
					<RowLink onclick={() => openEdit(user)} ariaLabel={m('admin.users.editAria', { name: user.full_name })}>
						{user.full_name}
					</RowLink>
					{#if isSelf(user.id) || user.is_owner}
						<span class="name-marks">
							<BadgeRow>
								{#if isSelf(user.id)}
									<span class="you-badge">{m('admin.users.you')}</span>
								{/if}
								{#if user.is_owner}
									<!-- The e2e hook rides a wrapper, as Badge takes no test id. -->
									<span data-testid="owner-badge"
										><Badge tone="accent" title={m('admin.users.ownerTitle')}>{m('admin.users.owner')}</Badge></span
									>
								{/if}
							</BadgeRow>
						</span>
					{/if}
					{#if user.is_owner && user.owner_named_by}
						<span class="owner-named-by" data-testid="owner-named-by">
							{m('admin.users.ownerNamedBy', { partner: user.owner_named_by })}
						</span>
					{/if}
				</td>
				<td class="email-cell" title={user.email}>{user.email}</td>
				<td>
					<BadgeRow>
						{#each user.roles as role}
							<span class="role-badge">{roleLabel(role.name)}</span>
						{:else}
							<span class="no-roles">{m('admin.users.noRoles')}</span>
						{/each}
					</BadgeRow>
				</td>
				<td>
					<!-- Added but not yet joined reads the same for a new account and an
					     invitation (decisions §703); with the link's expiry, or Expired. -->
					{#if user.pending && user.is_active}
						<span
							class="status-dot pending"
							data-testid="user-pending"
							title={isExpired(user) ? m('admin.users.expiredHint') : undefined}
						>
							{isExpired(user) ? m('admin.users.statusExpired') : m('admin.users.statusInvited')}
						</span>
						{#if user.invite_expires_at && !isExpired(user)}
							<span class="sub-note">{m('admin.users.inviteExpires', { expires: formatDate(user.invite_expires_at) })}</span>
						{/if}
					{:else}
						<span class="status-dot" class:active={user.is_active} class:deactivated={!user.is_active}>
							{user.is_active ? m('admin.users.statusActive') : m('admin.users.statusInactive')}
						</span>
					{/if}
					{#if user.via_partner}
						<span class="sub-note" data-testid="user-via-partner">{m('admin.users.viaPartner', { partner: user.via_partner })}</span>
					{/if}
					{#if user.can_rehome}
						<span class="sub-note" data-testid="user-can-rehome">{m('admin.users.rehome.note')}</span>
					{/if}
					{#if dependentAdmin(user) && user.independence_unrecorded}
						<!-- Nothing records who made them admin (a grant from before
						     that was recorded): never "added by a partner" (§703). -->
						<span class="sub-note" data-testid="user-unconfirmed-admin"
							>{m('admin.users.unconfirmedAdmin')}</span
						>
						<span class="sub-note" data-testid="user-unconfirmed-admin-hint"
							>{m('admin.users.unconfirmedAdminHint')}</span
						>
					{:else if dependentAdmin(user)}
						<span class="sub-note" data-testid="user-dependent-admin" title={m('admin.users.dependentAdminTitle')}
							>{m('admin.users.dependentAdmin')}</span
						>
					{/if}
					{#if heldRoles(user).length > 0}
						<span class="sub-note" data-testid="user-held-roles" title={m('admin.users.heldRolesTitle')}
							>{m('admin.users.heldRoles', { roles: formatList(heldRoles(user).map(roleLabel)) })}</span
						>
					{/if}
				</td>
				<td
					class="date-cell"
					title={user.pending ? m('admin.users.invitedOn', { date: formatDate(user.created_at) }) : undefined}
					>{formatDate(user.created_at)}</td
				>
				<td class="actions">
					{#if user.can_rehome}
						<!-- Before "Confirm": nobody a partner brought in can be
						     confirmed until this is done. -->
						<RowAction
							onclick={(e) => {
								e.stopPropagation();
								rehomeTarget = user;
							}}
							ariaLabel={m('common.rowActionAria', { action: m('admin.users.rehome.action'), name: user.full_name || user.email })}
						>
							{m('admin.users.rehome.action')}
						</RowAction>
					{:else if callerCanConfirm && needsConfirm(user)}
						<RowAction
							busy={confirmingId === user.id}
							disabled={confirmingId !== null && confirmingId !== user.id}
							onclick={(e) => {
								e.stopPropagation();
								handleConfirmIndependent(user);
							}}
						>
							{dependentAdmin(user)
								? m('admin.users.row.confirmIndependent')
								: m('admin.users.row.confirmHeld')}
						</RowAction>
					{/if}
					<!-- An owner's invitation deactivated earlier can still be
					     activated: that is the way back. -->
					{#if !rowProtected(user) || (user.owner_invitation_held && !user.is_active)}
						<RowAction onclick={() => toggleActive(user)}>
							{user.is_active ? m('admin.users.row.deactivate') : m('admin.users.row.activate')}
						</RowAction>
					{/if}
					<!-- Not on yourself (that is Sign out) nor on an inactive account
					     (deactivating already ended its sessions). The panel only
					     mounts for `user.manage`, the route's own permission. -->
					{#if !isSelf(user.id) && user.is_active && !rowProtected(user)}
						<RowAction
							variant="danger"
							armed={confirmRevokeId === user.id}
							busy={revokingId === user.id}
							disabled={revokingId !== null && revokingId !== user.id}
							onclick={(e) => {
								e.stopPropagation();
								if (confirmRevokeId === user.id) {
									handleRevokeSessions(user);
								} else {
									confirmDeleteId = null;
									confirmRevokeId = user.id;
								}
							}}
							ariaLabel={m('common.rowActionAria', { action: confirmRevokeId === user.id ? m('admin.users.row.confirm') : m('admin.users.row.revokeSessions'), name: user.full_name || user.email })}
						>
							{confirmRevokeId === user.id ? m('admin.users.row.confirm') : m('admin.users.row.revokeSessions')}
						</RowAction>
					{/if}
					{#if user.is_owner}
						<span class="sub-note" data-testid="owner-protected">{m('admin.users.ownerProtected')}</span>
						{#if isSelf(user.id)}
							<!-- Transfer lives in the other member's edit dialog. -->
							<span class="sub-note" data-testid="owner-transfer-where"
								>{m('admin.users.ownerSelfTransferHint')}</span
							>
						{/if}
					{:else if user.owner_invitation_held}
						<span class="sub-note" data-testid="owner-invitation-held"
							>{m('admin.users.ownerInvitationHeld')}</span
						>
					{:else if !isSelf(user.id)}
						<RowAction
							variant="danger"
							armed={confirmDeleteId === user.id}
							busy={deletingId === user.id}
							disabled={deletingId !== null && deletingId !== user.id}
							onclick={(e) => {
								e.stopPropagation();
								if (confirmDeleteId === user.id) {
									handleDelete(user.id);
								} else {
									confirmRevokeId = null;
									confirmDeleteId = user.id;
								}
							}}
							ariaLabel={m('common.rowActionAria', { action: confirmDeleteId === user.id ? m('admin.users.row.confirm') : m('admin.users.row.remove'), name: user.full_name || user.email })}
							trash
						>
							{confirmDeleteId === user.id ? m('admin.users.row.confirm') : m('admin.users.row.remove')}
						</RowAction>
						{#if confirmDeleteId === user.id}
							<!-- True whatever the row is (a member, an account other
							     workspaces share, an invitation): §703. -->
							<span class="sub-note remove-consequence" role="status" data-testid="remove-consequence"
								>{m('admin.users.removeConsequence')}{#if auth.user?.is_partner && !user.pending}
									{' '}{m('admin.users.removeConsequencePartner')}{/if}</span
							>
						{/if}
					{/if}
				</td>
			</tr>
		{/each}
	{/snippet}
</DataTable>
</div>

<LoadMoreFooter
	shown={adminStore.users.length}
	total={adminStore.total}
	hasMore={adminStore.hasMore}
	loading={adminStore.loading}
	onloadmore={loadMore}
	moreKey="admin.users.loadMore"
	allKey="admin.users.showingAll"
/>

<!-- Invite User Modal -->
<Modal open={showCreateModal} ariaLabel={m('admin.users.modal.invite.aria')} width="sm" onclose={() => (showCreateModal = false)}>
	<h2>{m('admin.users.modal.invite.heading')}</h2>
	<p class="modal-hint">{m('admin.users.modal.invite.hint')}</p>
	<form onsubmit={(e) => { e.preventDefault(); handleCreate(); }}>
		<label>
			<span>{m('admin.users.field.fullName')} <em class="required">*</em></span>
			<input type="text" bind:value={newName} required />
		</label>
		<label>
			<span>{m('admin.users.field.email')} <em class="required">*</em></span>
			<input type="email" bind:value={newEmail} required />
		</label>
		<fieldset>
			<legend>{m('admin.users.roles.legend')}</legend>
			<p class="modal-hint">{m('admin.users.roles.hint')}</p>
			{#if anyRoleLocked}<p class="modal-hint">{m('admin.users.roles.adminOnlyHint')}</p>{/if}
			<div class="role-checks">
				{#each adminStore.roles as role}
					{@const desc = roleDescription(role)}
					<label class="check-label">
						<input
							type="checkbox"
							checked={newRoles.includes(role.name)}
							disabled={roleLocked(role)}
							onchange={() => (newRoles = toggleRole(role.name, newRoles))}
						/>
						<span>
							{roleLabel(role.name)}
							{#if desc}<span class="role-desc">{desc}</span>{/if}
						</span>
					</label>
				{/each}
			</div>
			{#if newRoles.length === 0}
				<p class="modal-hint" id="invite-roles-required" data-testid="invite-roles-required">
					{m('admin.users.roles.required')}
				</p>
			{/if}
		</fieldset>
		<div class="modal-footer">
			<button type="button" class="btn-cancel" onclick={() => (showCreateModal = false)}>{m('common.cancel')}</button>
			<button
				type="submit"
				class="btn-primary"
				disabled={saving || newRoles.length === 0}
				aria-describedby={newRoles.length === 0 ? 'invite-roles-required' : undefined}
			>
				{saving ? m('admin.users.modal.invite.creating') : m('admin.users.modal.invite.create')}
			</button>
		</div>
	</form>
</Modal>

<!-- Set-password link sent (invite or reset) — never a credential -->
<Modal open={linkSent !== null} ariaLabel={linkSent?.kind === 'reset' ? m('admin.users.modal.reset.aria') : m('admin.users.modal.created.aria')} width="sm" onclose={() => (linkSent = null)}>
	{#if linkSent}
		<h2>{linkSent.kind === 'reset' ? m('admin.users.modal.reset.heading') : m('admin.users.modal.created.heading')}</h2>
		<p class="modal-hint">
			{m(linkSent.kind === 'reset' ? 'admin.users.modal.reset.hint' : 'admin.users.modal.created.hint', {
				email: linkSent.email,
				expires: formatDate(linkSent.expiresAt, '—', LINK_EXPIRY_OPTS)
			})}
		</p>
		<div class="modal-footer">
			<button class="btn-primary" onclick={() => (linkSent = null)}>{m('admin.users.modal.created.done')}</button>
		</div>
	{/if}
</Modal>

<!-- Edit User Modal -->
<Modal open={editingUser !== null} ariaLabel={m('admin.users.modal.edit.aria')} width="sm" onclose={() => (editingUser = null)}>
	{#if editingUser}
		<h2>{m('admin.users.modal.edit.heading')}</h2>
		<form onsubmit={(e) => { e.preventDefault(); handleUpdate(); }}>
			<label>
				<span>{m('admin.users.field.fullName')}</span>
				<input type="text" bind:value={editName} required />
			</label>
			<label>
				<span>{m('admin.users.field.email')}</span>
				<input
					type="email"
					bind:value={editEmail}
					required
					readonly={ownerAccountLocked || ownEmailElsewhere || invitationHeld}
					aria-describedby={ownerAccountLocked
						? 'owner-account-locked'
						: ownEmailElsewhere
							? 'own-email-elsewhere'
							: invitationHeld
								? 'owner-invitation-locked'
								: undefined}
				/>
			</label>
			{#if ownEmailElsewhere}
				<p class="modal-hint" id="own-email-elsewhere" data-testid="own-email-elsewhere">
					{m('admin.users.ownEmailElsewhere')}
					<a href="/profile">{m('admin.users.ownEmailElsewhere.link')}</a>
				</p>
			{/if}
			{#if invitationHeld}
				<p class="modal-hint" id="owner-invitation-locked" data-testid="owner-invitation-locked">
					{m('admin.users.ownerInvitationHeld')}
				</p>
			{/if}
			{#if ownerAccountLocked}
				<p class="modal-hint" id="owner-account-locked" data-testid="owner-account-locked">
					{m('admin.users.ownerAccountLocked')}
				</p>
			{/if}
			<!-- No password input here, deliberately (#566). A typed password was
			     one the admin kept knowing, and a password field in this form got
			     the ADMIN's own saved password autofilled into it, so saving a
			     rename silently reset the user's credential. The reset clears the
			     password and emails the user a set-password link. Not offered
			     on your own account — that is /profile's change-password. -->
			{#if !isSelf(editingUser.id) && !editingUser.is_owner}
				<fieldset class="action-fieldset">
					<legend>{editingUser.pending ? m('admin.users.field.signInLink') : m('admin.users.field.password')}</legend>
					<p class="modal-hint">{editingUser.pending ? m('admin.users.resend.hint') : m('admin.users.reset.hint')}</p>
					<RowAction
						variant="danger"
						armed={confirmReset}
						disabled={resetting}
						onclick={handleResetPassword}
					>
						{resetting
							? m('admin.users.reset.resetting')
							: confirmReset
								? m('admin.users.reset.confirm')
								: editingUser.pending
									? m('admin.users.resend.action')
									: m('admin.users.reset.action')}
					</RowAction>
				</fieldset>
			{/if}
			<fieldset>
				<legend>{m('admin.users.roles.legend')}</legend>
				<p class="modal-hint">{m('admin.users.roles.hint')}</p>
				{#if anyRoleLocked}<p class="modal-hint">{m('admin.users.roles.adminOnlyHint')}</p>{/if}
				{#if adminStore.roles.some(adminRoleLocked)}
					<p class="modal-hint" data-testid="owner-admin-locked">{m('admin.users.ownerAdminLocked')}</p>
				{/if}
				<div class="role-checks">
					{#each adminStore.roles as role}
						<label class="check-label">
							<input
								type="checkbox"
								checked={editRoles.includes(role.name)}
								disabled={roleLocked(role) || adminRoleLocked(role) || invitationHeld}
								onchange={() => (editRoles = toggleRole(role.name, editRoles))}
							/>
							{roleLabel(role.name)}
						</label>
					{/each}
				</div>
				{#if editEmptiesRoles}
					<p class="modal-hint" id="edit-roles-required" data-testid="edit-roles-required">
						{m('admin.users.roles.required')}
					</p>
				{/if}
			</fieldset>
			{#if editingUser.is_owner}
				<!-- What Owner means, visible on touch (not only the badge's title). -->
				<p class="modal-hint"><span data-testid="owner-help">{m('admin.users.ownerHelp')}</span> <HelpTip term="workspace-owner" /></p>
			{/if}
			{#if canClaimFrom(editingUser)}
				{@const owner = editingUser}
				<fieldset class="action-fieldset" data-testid="claim-ownership">
					<legend>{m('admin.users.ownership.legend')}</legend>
					<p class="modal-hint">{m('admin.users.claim.hint', { name: owner.full_name })} <HelpTip term="ownership-claim" /></p>
					<RowAction onclick={openClaim}>{m('admin.users.claim.action')}</RowAction>
				</fieldset>
			{/if}
			{#if canTransferTo(editingUser)}
				{@const target = editingUser}
				<fieldset class="action-fieldset" data-testid="transfer-ownership">
					<legend>{m('admin.users.ownership.legend')}</legend>
					<p class="modal-hint">{m('admin.users.ownership.hint', { name: target.full_name })}</p>
					<RowAction onclick={() => startTransfer(target)}>
						{m('admin.users.ownership.transfer')}
					</RowAction>
				</fieldset>
			{/if}
			<div class="modal-footer">
				<button type="button" class="btn-cancel" onclick={() => (editingUser = null)}>{m('common.cancel')}</button>
				<button
					type="submit"
					class="btn-primary"
					disabled={saving || editEmptiesRoles}
					aria-describedby={editEmptiesRoles ? 'edit-roles-required' : undefined}
				>
					{saving ? m('admin.users.modal.edit.saving') : m('admin.users.modal.edit.save')}
				</button>
			</div>
		</form>
	{/if}
</Modal>

<!-- Claim ownership: the claimant confirms with their account step-up -->
<AccountStepUpDialog
	open={claimDialogOpen}
	operation="workspace_owner_claim"
	title={m('admin.users.claim.title')}
	confirmLabel={m('admin.users.claim.action')}
	busyLabel={m('admin.users.claim.busy')}
	danger
	testId="claim-ownership-dialog"
	submit={handleClaim}
	oncancel={() => (claimDialogOpen = false)}
>
	<p class="modal-hint">
		{m('admin.users.claim.body', { name: ownerRow?.full_name ?? '' })}
	</p>
</AccountStepUpDialog>

<!-- Not removed: why, and "Deactivate instead" where that is the way out -->
<Modal
	open={notRemoved.length > 0 && overrideTarget === null}
	ariaLabel={m('admin.users.notRemoved.title')}
	title={m('admin.users.notRemoved.title')}
	width="sm"
	onclose={() => (notRemoved = [])}
>
	<ul class="not-removed" data-testid="users-not-removed">
		{#each notRemoved as row (row.id)}
			<li>
				<p>
					<strong>{row.name}</strong>: {row.failure
						? describeBulkFailure(row.failure, row.canDeactivate)
						: row.message}
				</p>
				<!-- Which records: each kind a list page can show, filtered to this
				     person's records in this workspace (decisions §819). -->
				{#each openRecordLinks(row.holds, row.id, m) as link (link.kind)}
					<a href={link.href} data-testid="not-removed-show-{link.kind}">{link.label}</a>
				{/each}
				{#if row.canDeactivate}
					<RowAction
						busy={deactivatingId === row.id}
						disabled={deactivatingId !== null && deactivatingId !== row.id}
						ariaLabel={m('common.rowActionAria', {
							action: m('admin.users.notRemoved.deactivate'),
							name: row.name,
						})}
						onclick={() => deactivateInstead(row)}
					>
						{m('admin.users.notRemoved.deactivate')}
					</RowAction>
				{/if}
				{#if row.canOverride}
					<RowAction
						variant="danger"
						disabled={deactivatingId !== null}
						ariaLabel={m('common.rowActionAria', {
							action: m('admin.users.deleteOverride.action'),
							name: row.name,
						})}
						onclick={() => openDeleteOverride(row)}
					>
						{m('admin.users.deleteOverride.action')}
					</RowAction>
				{/if}
			</li>
		{/each}
	</ul>
	<div class="modal-footer">
		<!-- The safe default takes focus, not the first row's action. -->
		<button type="button" class="btn-cancel" data-autofocus onclick={() => (notRemoved = [])}>{m('admin.apiKeys.usage.close')}</button>
	</div>
</Modal>

<!-- Remove anyway: reason + second factor (decisions §864) -->
<OverrideReasonModal
	open={overrideTarget !== null}
	title={m('admin.users.deleteOverride.title')}
	body={m('admin.users.deleteOverride.body')}
	reasonLabel={m('admin.users.deleteOverride.reason')}
	confirmLabel={m('admin.users.deleteOverride.confirm')}
	subjectName={overrideTarget?.name ?? ''}
	busy={overrideBusy}
	bind:reason={overrideReason}
	reasonTestId="user-delete-override-reason"
	onconfirm={handleDeleteOverride}
	onclose={() => (overrideTarget = null)}
/>

{#if rehomeTarget}
	<LazyDialog
		load={rehomeDialog}
		title={m('admin.users.rehome.title', { name: rehomeTarget.full_name })}
		onclose={() => (rehomeTarget = null)}
	>
		{#snippet children(RehomeMemberDialog)}
			{#if rehomeTarget}
				<RehomeMemberDialog
					member={rehomeTarget}
					ondone={rehomed}
					oncancel={() => (rehomeTarget = null)}
				/>
			{/if}
		{/snippet}
	</LazyDialog>
{/if}

<!-- Transfer ownership: the owner confirms with their account step-up -->
<AccountStepUpDialog
	open={transferTarget !== null}
	operation="workspace_owner_transfer"
	title={transferTarget ? m('admin.users.transfer.title', { name: transferTarget.full_name }) : ''}
	confirmLabel={m('admin.users.transfer.confirm')}
	busyLabel={m('admin.users.transfer.busy')}
	danger
	testId="transfer-ownership-dialog"
	submit={handleTransfer}
	oncancel={() => (transferTarget = null)}
>
	{#if transferTarget}
		<p class="modal-hint">
			{m('admin.users.transfer.body', { name: transferTarget.full_name, email: transferTarget.email })}
		</p>
	{/if}
</AccountStepUpDialog>

<style>
	.not-removed {
		list-style: none;
		margin: 0 0 1rem;
		padding: 0;
		display: flex;
		flex-direction: column;
		gap: 0.75rem;
	}

	.not-removed p {
		margin: 0 0 0.35rem;
		font-size: 0.9rem;
		overflow-wrap: anywhere;
	}

	/* Panel-specific styling; shared design-system CSS lives in app.css. */

	/* --- Bulk-row checkbox column (BulkBar / BulkDeleteButton come from #lib/components) --- */

	.checkbox-col {
		width: 36px;
		text-align: center;
		padding-left: 10px;
		padding-right: 4px;
	}

	.checkbox-col input[type='checkbox'] {
		cursor: pointer;
		accent-color: var(--accent);
	}

	/* --- Column widths ---
	   The directory is `table-layout: fixed` (DataTable's `fixed`): under
	   `auto` the columns were sized against the "Loading…" row and re-sized
	   against the real rows, sliding every column sideways as the users
	   landed. The predictable columns get widths sized to their widest
	   content in the longest locale (Roles to two badges, actions to es
	   "Desactivar" + "Cerrar todas las sesiones" + "Quitar del espacio" on
	   one line). Transfer ownership lives in the edit dialog, not here: a
	   fourth row action pushed the table past a 1666px window's region;
	   Name and Email share the rest, and the table's
	   `min-width` keeps them readable — past it the table scrolls inside its
	   region (frontend/docs/ui-patterns.md § Data tables). */
	.users-table {
		min-width: 0;
	}
	.users-table :global(table) { min-width: 1300px; }
	.col-roles { width: 220px; }
	.col-status { width: 130px; } /* de "Eingeladen" with its dot, ≈98px in CI's font */
	.col-created { width: 130px; }
	.col-actions { width: 420px; }

	.email-cell {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}

	/* --- Table cells --- */

	/* A deactivated user's row is de-emphasised by the shared `.row-muted`
	 * recipe in app.css (a muted colour token), not by an `opacity` fade —
	 * the fade put this row's email cell at 2.33:1 and its role badges at
	 * 2.32–2.43:1 against --surface.
	 *
	 * `.inactive` rides alongside it as a SELECTOR HOOK ONLY — it sets no
	 * colour here and no rule matches it. Two e2e specs assert on it
	 * (`admin/users.spec.ts`, `scim/provisioning.spec.ts`), which is exactly
	 * the "keep the semantic class if something reads it" carve-out app.css
	 * describes. Same split decisions §47 made for Badge: the semantic class
	 * is an identity for tests to select on, never the thing that paints. */

	/* Not `display: flex` — that makes the <td> stop being a table cell, and its
	   bottom border drifted out of line with the row's. */
	.name-cell {
		font-weight: 500;
	}

	/* Not `<Badge>`: a tiny "this row is you" marker tucked beside the name in
	   a tight cell — a status pill's metrics would push the name around. (Also
	   the class itself is an e2e hook: three specs locate the current user's
	   row by it.) Only the colour literals are retired to the palette pair. */
	.you-badge {
		font-size: 0.68rem;
		font-weight: 600;
		padding: 1px 6px;
		border-radius: 8px;
		background: var(--accent-tint);
		color: var(--accent-on-tint);
	}

	/* The markers after the name: "You", then the owner's `Badge`. */
	.name-marks {
		margin-left: 4px;
	}

	.owner-named-by {
		display: block;
		font-size: 0.8rem;
		color: var(--text-muted);
	}

	.email-cell {
		color: var(--text-muted);
	}

	.date-cell {
		color: var(--text-muted);
		font-size: 0.82rem;
		white-space: nowrap;
	}

	/* --- Roles --- */

	/* Not `<Badge>`: a role NAME, not a status — sentence-cased at whatever
	   capitalisation the role carries, several to a cell. Same call as the
	   matching chip in `RolesPanel`; only the colour literals are retired. */
	.role-badge {
		display: inline-block;
		padding: 2px 8px;
		border-radius: 10px;
		background: var(--accent-tint);
		color: var(--accent-on-tint);
		font-size: 0.75rem;
		font-weight: 500;
		white-space: nowrap;
	}

	.no-roles {
		font-size: 0.78rem;
		color: var(--text-muted);
		font-style: italic;
	}

	/* --- Status --- */

	.status-dot {
		display: inline-flex;
		align-items: center;
		gap: 6px;
		font-size: 0.82rem;
		font-weight: 500;
	}

	.status-dot::before {
		content: '';
		width: 7px;
		height: 7px;
		border-radius: 50%;
	}

	.status-dot.active::before {
		background: var(--success);
	}

	.status-dot.deactivated::before {
		background: var(--danger);
	}

	.status-dot.pending::before {
		background: var(--warning);
	}

	.sub-note {
		display: block;
		font-size: 0.78rem;
		color: var(--text-muted);
	}

	/* --- Modal extras --- */

	.modal input:focus {
		outline: none;
		border-color: var(--accent);
		box-shadow: 0 0 0 2px color-mix(in srgb, var(--accent) 15%, transparent);
	}

	fieldset {
		border: 1px solid var(--border);
		border-radius: 6px;
		padding: 10px 12px;
		margin: 0;
	}

	legend {
		font-size: 0.78rem;
		font-weight: 500;
		color: var(--text-muted);
		text-transform: uppercase;
		letter-spacing: 0.03em;
		padding: 0 4px;
	}

	.role-checks {
		display: flex;
		flex-wrap: wrap;
		gap: 10px;
	}

	.role-desc {
		display: block;
		font-size: 0.78rem;
		color: var(--text-muted);
	}

	.check-label {
		display: flex;
		flex-direction: row;
		align-items: baseline;
		gap: 6px;
		font-size: 0.85rem;
		color: var(--text);
		cursor: pointer;
	}

	.check-label input[type='checkbox'] {
		accent-color: var(--accent);
		cursor: pointer;
	}

	/* A dialog section holding one action button under its hint. */
	.action-fieldset {
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		gap: 8px;
	}
</style>
