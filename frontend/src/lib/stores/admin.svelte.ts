import type { AdminUser, PermissionCatalogEntry, Role } from '#lib/types/admin.ts';
import type { StepUpProof } from '#lib/stores/auth.svelte.ts';
import { api } from '#lib/api.ts';
import { withSensitiveStepUp } from '#lib/stores/sensitiveStepUp.svelte.ts';
import { appendUnique } from '#lib/utils/pagination.ts';
import { createRequestSequencer } from '#lib/utils/requestSequence.ts';

/** The most `GET /api/admin/users` serves at once (`MAX_PAGE_SIZE`). */
const ALL_USERS_PAGE_SIZE = 100;

interface AdminUserListResponse {
	items: AdminUser[];
	total: number;
}

/** The created user and when their emailed set-password link stops working.
 *  No credential: the link goes only to the user's inbox (decisions §283). */
interface CreateUserResponse extends AdminUser {
	set_password_link_expires_at: string;
}

/** Same shape as an invite — and whether the forced logout went through
 *  (`false` when the server could not revoke the user's sessions after the
 *  reset committed). */
interface ResetUserPasswordResponse extends CreateUserResponse {
	/** `null` when no session was involved (a fresh link for someone not yet joined). */
	sessions_revoked: boolean | null;
	/** `false`: a client owner's invitation went within the last hour and is
	 *  left to be used; nothing was mailed (decisions §986). */
	sent: boolean;
}

interface FetchUsersOptions {
	search?: string;
	page?: number;
	pageSize?: number;
	append?: boolean;
}

/**
 * The minimal projection of a user that the invoice approver picker needs.
 *
 * Deliberately NOT `AdminUser`: this list is readable by every role that may
 * submit an invoice or assign a reviewer, so it carries only the display name
 * that already appears on the invoice's `assigned_to` — no email, no roles, no
 * last-login. Served by `GET /api/invoices/assignable-reviewers`.
 */
export interface AssignableReviewer {
	id: string;
	full_name: string;
	is_active: boolean;
}

function createAdminStore() {
	let users = $state<AdminUser[]>([]);
	let roles = $state<Role[]>([]);
	let permissionCatalog = $state<PermissionCatalogEntry[]>([]);
	let loading = $state(false);
	let total = $state(0);
	let page = $state(1);
	let pageSize = $state(20);

	// Did the most recent (non-append) users load fail? The table's empty state
	// reads it: without it a 500 / offline backend leaves `users` empty and the
	// user directory renders "No users." — an outage indistinguishable from a
	// tenant with nobody in it, on the page an admin goes to when access is
	// already misbehaving. Both call sites already carried a comment claiming
	// this flag existed; it did not, and the `.catch(() => {})` beside them ate
	// the only signal there was. Set only while this is still the newest request
	// (`isCurrentRequest`, the same rule `loading` uses), and the error is
	// re-thrown so an awaiting caller keeps its own handling. Mirrors
	// `stores/invoices.svelte.ts`.
	let errored = $state(false);
	// Is `users` every member (`fetchAllUsers`), not a page or a search result?
	let allUsersLoaded = $state(false);
	// The same, for the independent roles request.
	let rolesErrored = $state(false);
	// Whether a roles load has settled (either way) — until then the Roles tab
	// shows DataTable's loading row rather than claiming there are no roles.
	let rolesLoaded = $state(false);

	// Users and roles are two independent lists loaded by two independent
	// requests, so they get a sequencer each — a roles refresh must not mark an
	// in-flight users fetch un-committable, or vice versa. Within each, the
	// create/update/delete helpers below mutate the list in place with no fetch
	// of their own, so they retire whatever is in flight before they write.
	// See `frontend/CLAUDE.md` § Sequencing list fetches.
	const usersSequence = createRequestSequencer();
	const rolesSequence = createRequestSequencer();

	async function fetchUsers(opts: FetchUsersOptions = {}) {
		const token = usersSequence.start();
		loading = true;
		try {
			const params = new URLSearchParams();
			if (opts.search) params.set('search', opts.search);
			const nextPage = opts.page ?? 1;
			params.set('page', String(nextPage));
			params.set('page_size', String(opts.pageSize ?? pageSize));
			const res = await api.get<AdminUserListResponse>(`/api/admin/users?${params}`);
			// Superseded by a newer search/page fetch, or by a local edit.
			if (!usersSequence.canCommit(token)) return;
			users = opts.append ? appendUnique(users, res.items) : res.items;
			allUsersLoaded = false;
			total = res.total;
			page = nextPage;
			if (opts.pageSize) pageSize = opts.pageSize;
			errored = false;
		} catch (err) {
			if (usersSequence.isCurrentRequest(token)) errored = true;
			throw err;
		} finally {
			if (usersSequence.isCurrentRequest(token)) loading = false;
		}
	}

	/**
	 * Every member, for a page that judges whether someone is one: with only
	 * the first page loaded, an active member further down reads as gone
	 * (decisions §873). `users` is replaced once, when the whole list is in,
	 * and until then it may still be the page or search another screen left:
	 * judge nothing before `allUsersLoaded`. A page that fails leaves both as
	 * they were and sets `errored`.
	 */
	async function fetchAllUsers() {
		const token = usersSequence.start();
		loading = true;
		try {
			let all: AdminUser[] = [];
			for (let next = 1; ; next++) {
				const res = await api.get<AdminUserListResponse>(
					`/api/admin/users?page=${next}&page_size=${ALL_USERS_PAGE_SIZE}`
				);
				if (!usersSequence.canCommit(token)) return;
				all = appendUnique(all, res.items);
				if (res.items.length < ALL_USERS_PAGE_SIZE) break;
			}
			users = all;
			allUsersLoaded = true;
			total = all.length;
			page = 1;
			errored = false;
		} catch (err) {
			if (usersSequence.isCurrentRequest(token)) errored = true;
			throw err;
		} finally {
			if (usersSequence.isCurrentRequest(token)) loading = false;
		}
	}

	async function loadMoreUsers(opts: { search?: string } = {}) {
		await fetchUsers({ ...opts, page: page + 1, append: true });
	}

	// --- Assignable reviewers (non-admin-readable) ---
	//
	// `GET /api/admin/users` is gated `user.manage` (admin by default), so
	// every ap_manager/cfo/ap_clerk that opened the invoice approver picker
	// got a 403, an empty `<select>`, and a Submit button disabled forever —
	// even though the backend explicitly allows them to submit and assign.
	// This is the narrow list they can read. It lives beside the user
	// directory (same subject, one owner) rather than in a second store, and
	// it never widens the admin endpoint.
	let assignableReviewers = $state<AssignableReviewer[]>([]);
	// Settled-with-nothing vs not-settled-yet: the picker must not flash a
	// "no reviewers" note while the request is still in flight, and the caller
	// falls back only on a real failure.
	let reviewersLoaded = $state(false);
	let reviewersErrored = $state(false);
	const reviewersSequence = createRequestSequencer();

	/** Load the assignable-reviewer list. Never throws — the picker degrades to
	 *  "submit unassigned" rather than dead-ending, so a failure is a state the
	 *  UI renders, not an exception the caller has to remember to catch.
	 *  Resolves `true` when the list is usable. */
	async function fetchAssignableReviewers(): Promise<boolean> {
		const token = reviewersSequence.start();
		try {
			// A bare array (the `/api/gl-accounts` shape) is the contract; the
			// `{items}` unwrap is one line of tolerance so a paginated backend
			// answer can't silently render an empty picker.
			const res = await api.get<AssignableReviewer[] | { items: AssignableReviewer[] }>(
				'/api/invoices/assignable-reviewers'
			);
			if (!reviewersSequence.canCommit(token)) return true;
			assignableReviewers = Array.isArray(res) ? res : (res?.items ?? []);
			reviewersErrored = false;
			return true;
		} catch {
			if (!reviewersSequence.isCurrentRequest(token)) return false;
			assignableReviewers = [];
			reviewersErrored = true;
			return false;
		} finally {
			if (reviewersSequence.isCurrentRequest(token)) reviewersLoaded = true;
		}
	}

	async function fetchRoles() {
		const token = rolesSequence.start();
		try {
			const fetched = await api.get<Role[]>('/api/admin/roles');
			if (!rolesSequence.canCommit(token)) return;
			roles = fetched;
			rolesErrored = false;
		} catch {
			// Swallowed rather than re-thrown (this is the fire-and-forget
			// companion of the users load), but no longer silent: the panel reads
			// `rolesErrored` so a failed load says so instead of asserting "No
			// system roles." on the page that decides who can do what.
			if (rolesSequence.isCurrentRequest(token)) rolesErrored = true;
		} finally {
			if (rolesSequence.isCurrentRequest(token)) rolesLoaded = true;
		}
	}

	async function fetchPermissionCatalog() {
		// Cache for the session — the catalog is static. Refetch only if empty.
		if (permissionCatalog.length > 0) return;
		try {
			permissionCatalog = await api.get<PermissionCatalogEntry[]>('/api/admin/permissions');
		} catch {
			// non-critical — the role editor degrades to no checkboxes
		}
	}

	async function createUser(data: {
		email: string;
		full_name: string;
		role_names: string[];
	}): Promise<CreateUserResponse> {
		// Granting admin / ap_manager / cfo, or a custom role holding catalog
		// permissions, asks for a second factor (decisions §678); the root
		// step-up prompt collects it and the call is resent.
		const created = await withSensitiveStepUp('admin_role_grant', (stepUp) =>
			api.post<CreateUserResponse>(
				'/api/admin/users',
				stepUp ? { ...data, step_up: stepUp } : data
			)
		);
		// A users fetch already in flight read the list BEFORE this user existed,
		// so its response would drop the new row. An invite needs no pre-existing
		// row, so it races even the page's very first load.
		usersSequence.supersedeInFlight();
		users = [created, ...users];
		total += 1;
		return created;
	}

	async function updateUser(
		id: string,
		changes: Partial<{
			full_name: string;
			email: string;
			is_active: boolean;
			role_names: string[];
		}>,
		accountStepUp?: StepUpProof
	): Promise<AdminUser> {
		// Adding admin / ap_manager / cfo, or a custom role holding catalog
		// permissions, asks for a second factor (decisions §678). The owner
		// changing their own address brings the ACCOUNT step-up instead
		// (`ui/AccountStepUpDialog`, decisions §703).
		const updated = accountStepUp
			? await api.patch<AdminUser>(`/api/admin/users/${id}`, {
					...changes,
					step_up: accountStepUp
				})
			: await withSensitiveStepUp('admin_role_grant', (stepUp) =>
					api.patch<AdminUser>(
						`/api/admin/users/${id}`,
						stepUp ? { ...changes, step_up: stepUp } : changes
					)
				);
		usersSequence.supersedeInFlight();
		users = users.map((u) => (u.id === id ? updated : u));
		return updated;
	}

	/**
	 * Reset a user's password (`POST /api/admin/users/{id}/reset-password`):
	 * the server clears it, signs them out and emails them a single-use link to
	 * choose a new one.
	 *
	 * There is deliberately no way to SET a password from here: an admin-typed
	 * value is one the admin keeps knowing, and a password input in the edit
	 * form is one a browser autofills with the admin's own credential (#566).
	 * Nor does any credential come back: the link reaches only the user.
	 */
	async function resetUserPassword(id: string): Promise<ResetUserPasswordResponse> {
		const res = await api.post<ResetUserPasswordResponse>(
			`/api/admin/users/${id}/reset-password`,
			{}
		);
		usersSequence.supersedeInFlight();
		users = users.map((u) => (u.id === id ? res : u));
		return res;
	}

	/**
	 * Sign a user out everywhere without touching their account
	 * (`POST /api/admin/users/{id}/revoke-sessions`, `user.manage`): for a lost
	 * laptop or a credential just rotated, where deactivating would lock them out
	 * and record a suspension that never happened. Returns how many sessions
	 * ended; nothing on the row changes, so the list is left alone.
	 */
	async function revokeUserSessions(id: string): Promise<{ revoked: number }> {
		return api.post<{ revoked: number }>(`/api/admin/users/${id}/revoke-sessions`, {});
	}

	/**
	 * Confirm a member as the client's own person (decisions §703): an admin a
	 * partner's team onboarded then counts as independent. Only the owner or an
	 * independent admin may (`403 independent_admin_required`); the second
	 * factor is collected by the root step-up prompt. The row is replaced.
	 */
	async function confirmIndependent(id: string): Promise<AdminUser> {
		const row = await withSensitiveStepUp('admin_independence_confirm', (stepUp) =>
			api.post<AdminUser>(
				`/api/admin/users/${id}/confirm-independent`,
				stepUp ? { step_up: stepUp } : {}
			)
		);
		users = users.map((u) => (u.id === id ? row : u));
		return row;
	}

	async function deleteUser(id: string): Promise<void> {
		await api.delete(`/api/admin/users/${id}`);
		dropDeleted(id);
	}

	/** An admin's delete past the open records that refused `deleteUser`
	 *  (decisions §864): a reason, and the second factor the app-wide
	 *  prompt collects (operation `user_delete_override`). */
	async function deleteUserOverride(id: string, reason: string): Promise<void> {
		await withSensitiveStepUp('user_delete_override', (stepUp) =>
			api.post(`/api/admin/users/${encodeURIComponent(id)}/delete-override`, {
				reason,
				...(stepUp ? { step_up: stepUp } : {})
			})
		);
		dropDeleted(id);
	}

	function dropDeleted(id: string) {
		usersSequence.supersedeInFlight();
		users = users.filter((u) => u.id !== id);
		total = Math.max(0, total - 1);
	}

	interface BulkDeleteFailure {
		user_id: string;
		reason:
			| 'not_found'
			| 'self'
			| 'forbidden'
			| 'blocked'
			| 'last_admin'
			| 'audit_unavailable';
		references: {
			open_invoice_assignments: number;
			pending_approval_steps: number;
			active_workflow_approver_in: number;
			/** Open records that still name the person, `{kind: count}` (decisions §754). */
			open_records?: Record<string, number>;
		} | null;
	}
	interface BulkDeleteResult {
		deleted: string[];
		failed: BulkDeleteFailure[];
	}

	async function bulkDeleteUsers(ids: string[]): Promise<BulkDeleteResult> {
		const result = await api.post<BulkDeleteResult>('/api/admin/users/bulk-delete', {
			user_ids: ids
		});
		const deletedSet = new Set(result.deleted);
		usersSequence.supersedeInFlight();
		users = users.filter((u) => !deletedSet.has(u.id));
		total = Math.max(0, total - result.deleted.length);
		return result;
	}

	async function createRole(data: {
		name: string;
		description?: string;
		permissions?: string[];
	}): Promise<Role> {
		// A role born with catalog permissions asks for a second factor
		// (decisions §678); the root step-up prompt collects it and resends.
		const created = await withSensitiveStepUp('role_permissions_update', (stepUp) =>
			api.post<Role>('/api/admin/roles', stepUp ? { ...data, step_up: stepUp } : data)
		);
		rolesSequence.supersedeInFlight();
		roles = [...roles, created];
		return created;
	}

	async function updateRole(
		id: string,
		changes: { description?: string; permissions?: string[] }
	): Promise<Role> {
		// Adding a catalog permission asks for a second factor (decisions §678).
		const updated = await withSensitiveStepUp('role_permissions_update', (stepUp) =>
			api.patch<Role>(
				`/api/admin/roles/${id}`,
				stepUp ? { ...changes, step_up: stepUp } : changes
			)
		);
		rolesSequence.supersedeInFlight();
		roles = roles.map((r) => (r.id === id ? updated : r));
		return updated;
	}

	async function deleteRole(id: string): Promise<void> {
		await api.delete(`/api/admin/roles/${id}`);
		rolesSequence.supersedeInFlight();
		roles = roles.filter((r) => r.id !== id);
	}

	return {
		get users() { return users; },
		get roles() { return roles; },
		get permissionCatalog() { return permissionCatalog; },
		get loading() { return loading; },
		get errored() { return errored; },
		get rolesErrored() { return rolesErrored; },
		get rolesLoaded() { return rolesLoaded; },
		get allUsersLoaded() { return allUsersLoaded; },
		get total() { return total; },
		get page() { return page; },
		get pageSize() { return pageSize; },
		get hasMore() { return users.length < total; },
		get assignableReviewers() { return assignableReviewers; },
		get reviewersLoaded() { return reviewersLoaded; },
		get reviewersErrored() { return reviewersErrored; },
		fetchUsers,
		fetchAllUsers,
		loadMoreUsers,
		fetchAssignableReviewers,
		fetchRoles,
		fetchPermissionCatalog,
		createUser,
		updateUser,
		resetUserPassword,
		revokeUserSessions,
		confirmIndependent,
		deleteUser,
		deleteUserOverride,
		bulkDeleteUsers,
		createRole,
		updateRole,
		deleteRole,
	};
}

export const adminStore = createAdminStore();
