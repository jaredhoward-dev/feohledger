// Typed helpers for the partner / reseller multi-tenant admin surface. Routes
// through the shared `api` client (Bearer + X-Tenant-Slug + 401-bounce) — never
// raw fetch. Backend: `backend/app/api/partner.py` (admin + the partner
// capability, scoped to the caller's own child tenants — decisions §574, §679).
// The link-code mint is NOT a partner act and lives in Organization settings
// (`backend/app/api/organization_partner_link.py`), as does turning partner
// access on. See `docs/white-label.md`.
import { api } from '#lib/api.ts';
import { withSensitiveStepUp } from '#lib/stores/sensitiveStepUp.svelte.ts';
import type {
	ChildBranding,
	ChildMemberInvitation,
	ChildTenant,
	DetachPreview,
	LinkCode,
	PartnerAccess,
	PartnerInvitation,
	PartnerMember,
	PartnerOverview,
	ProvisionChildRequest,
	ProvisionedChild
} from '#lib/types/partner.ts';

/** The caller's partner overview — its identity + the child tenants it administers. */
export function getPartnerOverview(): Promise<PartnerOverview> {
	return api.get<PartnerOverview>('/api/partner');
}

/** One child tenant's white-label branding. */
export function getChildBranding(childId: string): Promise<ChildBranding> {
	return api.get<ChildBranding>(`/api/partner/children/${childId}/branding`);
}

/** Push branding onto a child tenant (full replace; preserves the child's
 *  custom-domain list server-side). Admin-only; audited into the child's trail. */
export function updateChildBranding(
	childId: string,
	branding: ChildBranding
): Promise<ChildBranding> {
	return api.put<ChildBranding>(`/api/partner/children/${childId}/branding`, branding);
}

/** Mint a single-use link code FOR the caller's own org, so it can be attached
 *  as a child by ONE partner — the one whose workspace address is given (the
 *  code names it; decisions §679). Handing the code to a partner is the consent step —
 *  the partner can do nothing with it until then. Any admin, partner or not
 *  (Organization settings, decisions §574); 503 if the feature is not
 *  configured (no signing key). */
export function mintLinkCode(partnerSlug: string): Promise<LinkCode> {
	return api.post<LinkCode>('/api/organization/partner-link-code', { partner_slug: partnerSlug });
}

/** Which partner manages the caller's workspace (`null` when none) — the
 *  "Managed by" line in Settings → Join a partner (decisions §679). Any
 *  signed-in user of the workspace. */
export function getManagingPartner(): Promise<{ managed_by: string | null }> {
	return api.get<{ managed_by: string | null }>('/api/organization/partner');
}

/** Turn partner access on for the caller's own workspace (Organization
 *  settings → Partner access, decisions §679). Admin-only; a grant of
 *  authority, so the server asks for a second factor and the root step-up
 *  prompt collects it (a cancel rejects with `StepUpCancelled`). Already on
 *  answers `changed: false` without asking. There is no self-service revoke. */
export function grantPartnerAccess(): Promise<PartnerAccess> {
	return withSensitiveStepUp('partner_access_grant', (stepUp) =>
		api.post<PartnerAccess>(
			'/api/organization/partner-access',
			stepUp ? { step_up: stepUp } : {}
		)
	);
}

/** Attach a consenting child to the caller's partner org by redeeming a code the
 *  child's admin minted. The signature is the consent proof — a partner can't
 *  adopt an org that didn't issue a code. Admin-only; 400 on a bad/expired code,
 *  409 on a replay or a child already linked elsewhere. */
export function attachChild(linkCode: string): Promise<ChildTenant> {
	return api.post<ChildTenant>('/api/partner/children', { link_code: linkCode });
}

/** Provision a brand-NEW child tenant already parented to the caller's partner
 *  org (the new-tenant counterpart of `attachChild`, which adopts an existing
 *  one). Admin-only; the new tenant is ALWAYS parented to the caller — no parent
 *  id is sent. Returns the child; its admin is emailed a set-password link.
 *  422 on an invalid slug/email, 409 on a slug already taken. */
export function provisionChild(body: ProvisionChildRequest): Promise<ProvisionedChild> {
	// A partner's FIRST client workspace asks for a second factor (decisions
	// §679): the root step-up prompt collects it and the call is resent. Later
	// ones are answered without asking; a cancel rejects with `StepUpCancelled`.
	return withSensitiveStepUp('partner_child_provision', (stepUp) =>
		api.post<ProvisionedChild>(
			'/api/partner/children/provision',
			stepUp ? { ...body, step_up: stepUp } : body
		)
	);
}

/** Detach a child tenant from the caller's partner org (back to standalone).
 *  Admin-only; scoped to the caller's own children (opaque 404 otherwise). */
/** Detach a child. Ends the access the partner's own staff held there and
 *  withdraws its pending invitations; the answer says how many (§703). */
export function detachChild(
	childId: string
): Promise<{ members_ended: number; invitations_withdrawn: number }> {
	return api.delete<{ members_ended: number; invitations_withdrawn: number }>(
		`/api/partner/children/${childId}`
	);
}

/** The partner workspace's own active members — who can be invited into a
 *  child (#614 Phase 3, decisions §703). */
export function listPartnerMembers(): Promise<PartnerMember[]> {
	return api.get<PartnerMember[]>('/api/partner/members');
}

/** Invite one of the partner's own members into a child workspace with the
 *  given system roles. The member accepts while signed in; nothing is granted
 *  before. Granting `admin`, `ap_manager` or `cfo` asks for a second factor
 *  (decisions §678), collected by the root step-up prompt. */
export function inviteChildMember(
	childId: string,
	userId: string,
	roleNames: string[]
): Promise<ChildMemberInvitation> {
	return withSensitiveStepUp('admin_role_grant', (stepUp) =>
		api.post<ChildMemberInvitation>(`/api/partner/children/${childId}/members`, {
			user_id: userId,
			role_names: roleNames,
			...(stepUp ? { step_up: stepUp } : {})
		})
	);
}

/** What detaching a child would end, for the confirmation (admin review U4). */
export function getDetachPreview(childId: string): Promise<DetachPreview> {
	return api.get<DetachPreview>(`/api/partner/children/${childId}/detach-preview`);
}

/** The partner's invitations of its staff that nobody has accepted or
 *  withdrawn yet, expired ones marked (admin review U5). */
export function listPartnerInvitations(): Promise<PartnerInvitation[]> {
	return api.get<PartnerInvitation[]>('/api/partner/invitations');
}

/** A fresh link and expiry for one pending invitation; the old link stops working. */
export function resendPartnerInvitation(id: string): Promise<PartnerInvitation> {
	return api.post<PartnerInvitation>(`/api/partner/invitations/${id}/resend`, {});
}

/** A new link for a child's named owner who has not joined yet, whatever
 *  state the first one is in (re-sent, or issued afresh). `sent: false`: a
 *  link went within the last hour and is left to be used; nothing was mailed
 *  and `expires_at` is that link's (decisions §897). */
export function resendChildOwnerInvitation(
	childId: string
): Promise<{ child_id: string; expires_at: string; sent: boolean }> {
	return api.post<{ child_id: string; expires_at: string; sent: boolean }>(
		`/api/partner/children/${childId}/owner-invitation/resend`,
		{}
	);
}

/** Name the client's owner of a child the partner created that has none
 *  (decisions §703): a new address becomes its owner with a set-password
 *  link; an existing account gets the owner invitation. Always asks for the
 *  second factor, collected by the root step-up prompt. */
export function nameChildOwner(
	childId: string,
	body: { owner_email: string; owner_name?: string }
): Promise<{ child_id: string; owner_email: string; expires_at: string }> {
	return withSensitiveStepUp('partner_child_provision', (stepUp) =>
		api.post<{ child_id: string; owner_email: string; expires_at: string }>(
			`/api/partner/children/${childId}/owner`,
			stepUp ? { ...body, step_up: stepUp } : body
		)
	);
}

/** Withdraw one pending invitation: its link stops working, nothing is granted. */
export function withdrawPartnerInvitation(id: string): Promise<void> {
	return api.delete<void>(`/api/partner/invitations/${id}`);
}
