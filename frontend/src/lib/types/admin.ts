import type { MessageKey } from '#lib/i18n/messages.ts';

export interface Role {
	id: string;
	name: string;
	description: string | null;
	is_system: boolean;
	// A system role only an admin may grant, or change on an account holding
	// it. Optional for back-compat with older responses.
	admin_only?: boolean;
	// Effective granular permissions the role confers (catalog strings). For a
	// system role this is its static default set; for a custom role it's the
	// stored list. Optional for back-compat with older responses.
	permissions?: string[];
}

/** One row of the backend granular-permission catalog (GET /api/admin/permissions). */
export interface PermissionCatalogEntry {
	key: string;
	label: string;
}

// Permission keys — mirror `backend/app/api/permissions.py::ALL_PERMISSIONS`.
// Referenced by `auth.can(PERM_*)` at the gated controls so a typo is caught.
export const PERM_INVOICE_APPROVE = 'invoice.approve';
export const PERM_PAYMENT_RUN_APPROVE = 'payment_run.approve';
export const PERM_PAYMENT_EXECUTE = 'payment.execute';
export const PERM_PAYMENT_VOID = 'payment.void';
/** Record a payment the customer made OUTSIDE FeohLedger (its own bank / ERP) —
 *  the no-rail pilot's path to `paid`. Moves no money, so it is split from
 *  `payment.execute` (issue #517). */
export const PERM_PAYMENT_RECORD_EXTERNAL = 'payment.record_external';
export const PERM_VENDOR_BANK_CHANGE_APPROVE = 'vendor.bank_change.approve';
export const PERM_VENDOR_BLOCK = 'vendor.block';
export const PERM_VENDOR_MANAGE = 'vendor.manage';
/** Record a sanctions screen result as a false positive (decisions §477). */
export const PERM_VENDOR_SANCTIONS_ADJUDICATE = 'vendor.sanctions.adjudicate';
export const PERM_USER_MANAGE = 'user.manage';

export interface AdminUser {
	id: string;
	email: string;
	full_name: string;
	is_active: boolean;
	roles: Role[];
	created_at: string;
	/** Added but not yet joined (a new account that never signed in, or an
	 *  invitation not yet accepted; the same for both, decisions §703). */
	pending?: boolean;
	/** While pending: when the last link sent stops working. */
	invite_expires_at?: string | null;
	/** The partner whose invitation brought this person in, when one did. */
	via_partner?: string | null;
	/** This member owns the workspace (decisions §703). Nobody else can
	 *  remove, deactivate or demote them; the owner transfers ownership first. */
	is_owner?: boolean;
	/** On the owner's row: the partner that named them owner, until they
	 *  confirm the workspace is theirs. */
	owner_named_by?: string | null;
	/** An active admin who counts as the workspace's own: its owner, confirmed
	 *  as the client's own, or not made admin by a partner's team (decisions
	 *  §703). False for every other row. */
	independent?: boolean;
	/** Not independent only because nothing records who made them admin (a
	 *  grant from before that was recorded): "not yet confirmed", never
	 *  "added by a partner" (decisions §703). */
	independence_unrecorded?: boolean;
	/** Money roles held until the owner or an independent admin confirms this
	 *  person: a partner's team member who added them left (decisions §703). */
	held_roles?: string[];
	/** The signed-in owner may make this person the workspace's own: a
	 *  partner brought them in and they no longer work for it (decisions
	 *  §949). */
	can_rehome?: boolean;
	/** The waiting invitation of the owner a partner named, which this caller
	 *  may only send again (decisions §1003). */
	owner_invitation_held?: boolean;
}

/**
 * The four built-in roles, in the backend's own declaration order
 * (`api/deps.py::ALL_ROLES`). `Role.name` is a plain string on the wire — a
 * tenant's own custom roles come back through the same field — so this tuple
 * is the set that has a translatable name, not the set of names that exist.
 */
export const SYSTEM_ROLES = ['admin', 'ap_manager', 'ap_clerk', 'cfo'] as const;

export type SystemRole = (typeof SYSTEM_ROLES)[number];

/**
 * The i18n key carrying each system role's label — never the English string
 * itself.
 *
 * This was `ROLE_LABELS`, a hardcoded English map, and it was the last one
 * left: `/admin`'s user rows read it while `/profile`'s Account card printed
 * the raw slugs (`admin, ap_manager`) and `/admin`'s own system-roles table
 * printed them too — three surfaces, two vocabularies, one role.
 *
 * The English values are byte-identical to what `ROLE_LABELS` held, because
 * `admin/users.spec.ts` selects the "AP Manager" checkbox by its label text.
 */
export const ROLE_LABEL_KEYS: Record<SystemRole, MessageKey> = {
	admin: 'admin.roles.name.admin',
	ap_manager: 'admin.roles.name.apManager',
	ap_clerk: 'admin.roles.name.apClerk',
	cfo: 'admin.roles.name.cfo'
};

/**
 * The message key for a role name, or `null` for one this build has no wording
 * for — which is every **custom** role, by design.
 *
 * A custom role's name is text an admin typed into their own tenant. It is
 * data, not copy: translating it would rename someone's `Approver` role
 * according to the locale each viewer happens to be in. So the caller falls
 * back to the stored name, verbatim.
 *
 * That fallback can never collide with a real system role, and the guarantee is
 * the backend's rather than a convention here: `POST /api/admin/roles` 400s any
 * name in `ALL_ROLES` as reserved (`api/admin.py`), so no tenant can own a role
 * called `cfo` and have this map speak for it.
 */
export function roleLabelKey(role: string): MessageKey | null {
	return ROLE_LABEL_KEYS[role as SystemRole] ?? null;
}
