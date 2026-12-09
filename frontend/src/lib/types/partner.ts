// Types for the partner / reseller multi-tenant admin surface.
// Backend: `backend/app/api/partner.py`. See `docs/white-label.md` §
// Partner / reseller admin.

/** A single child tenant administered by the caller's partner org. */
export interface ChildTenant {
	id: string;
	name: string;
	slug: string;
	/** The plan code of the child's LIVE subscription (`free` when it has
	 *  none) — not the legacy `organizations.plan` label (decisions §482). */
	plan: string;
	/** The child's resolved white-label product name ("" = platform default). */
	product_name: string;
	/** How the partner holds it: "provision" (created it) or "attach" (link
	 *  code). Only a provisioned child may be offered money roles (§703). */
	partner_link_via?: string | null;
	/** The owner the partner named has not joined yet (a pending handover
	 *  invitation, or a new account that never set its password): the partner
	 *  can send them a new link (decisions §703). */
	owner_pending?: boolean;
	/** Nobody owns it and nobody has been named (a workspace the partner
	 *  created before owners existed): the partner names the client's owner
	 *  (`POST /api/partner/children/{id}/owner`, decisions §703). */
	can_name_owner?: boolean;
}

/** The partner overview — the caller's own identity + its child tenants.
 *  `is_partner` is the capability (always true here: the route requires it —
 *  decisions §574). `child_limit` is how many child workspaces it may create
 *  in all and `children_provisioned` how many it has (decisions §679;
 *  adopted children count toward neither). */
export interface PartnerOverview {
	organization_id: string;
	name: string;
	is_partner: boolean;
	children: ChildTenant[];
	child_limit: number;
	children_provisioned: number;
}

/** `POST /api/organization/partner-access` — the workspace's partner access
 *  after the call; `changed` false when it was already on. */
export interface PartnerAccess {
	is_partner: boolean;
	changed: boolean;
}

/** A single-use link code an org's admin mints so a partner can attach it.
 *  Two-sided consent: handing this to a partner IS the act of consenting. */
export interface LinkCode {
	link_code: string;
	expires_in_minutes: number;
}

/** Inputs to provision a brand-NEW child tenant under the partner. The
 *  client's owner (decisions §703) is named by address: an address with no
 *  account becomes the workspace's first admin and owner, emailed a
 *  set-password link; one that already has an account gets an admin invitation
 *  and becomes the owner when they accept (the provisioning staffer holds the
 *  workspace until then). */
export interface ProvisionChildRequest {
	name: string;
	slug: string;
	owner_email: string;
	owner_name?: string;
}

/** The newly provisioned child. No credential: its owner is emailed a
 *  single-use link (decisions §283, §703). `set_password_email_sent` is false
 *  when that email could not be sent after the tenant already existed.
 *  `admin_email` is the workspace's first admin, kept for older callers;
 *  `owner_email` is the client owner the form named. */
export interface ProvisionedChild extends ChildTenant {
	admin_email: string;
	owner_email?: string;
	set_password_email_sent: boolean;
	set_password_link_expires_at: string | null;
}

/** A child tenant's white-label branding (same shape as the org's own brand). */
export interface ChildBranding {
	product_name: string;
	logo_url: string;
	accent_color: string;
	accent_strong_color: string;
	support_url: string;
	legal_url: string;
}

/** One of the partner workspace's own active members (`GET /api/partner/members`). */
export interface PartnerMember {
	id: string;
	full_name: string;
	email: string;
}

/** `POST /api/partner/children/{id}/members` — an invitation sent to one of the
 *  partner's own members (#614 Phase 3, decisions §703). Nothing is granted
 *  until they accept it signed in; then they hold exactly `role_names` there. */
export interface ChildMemberInvitation {
	invitation_id: string;
	child_id: string;
	user_id: string;
	role_names: string[];
	expires_at: string;
}

/** One of the partner's pending invitations of its staff into a child
 *  (`GET /api/partner/invitations`, admin review U5). */
export interface PartnerInvitation {
	id: string;
	child_id: string;
	child_name: string;
	user_id: string | null;
	full_name: string;
	email: string;
	role_names: string[];
	created_at: string;
	expires_at: string;
	expired: boolean;
	is_active: boolean;
}

/** What a detach would end, stated before it is confirmed (admin review U4). */
export interface DetachPreview {
	members_ending: number;
	/** Who would lose access (the partner's own staff). */
	members: { full_name: string; email: string }[];
	child_name: string;
	invitations_pending: number;
	/** Information only: the detach still goes ahead, and the workspace's
	 *  owner can restore their own admin access afterwards (decisions §703). */
	leaves_no_admin: boolean;
	/** The child would have no owner either: it has none, or its interim
	 *  owner (a pending handover) is among those losing access (§703). */
	leaves_no_owner?: boolean;
	/** A named client owner is still to join. False when nobody was named. */
	owner_pending?: boolean;
}
