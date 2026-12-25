// The workspace owner (decisions §703): one membership per workspace that
// nothing removes. Only the owner transfers ownership, and in a workspace left
// with no active admin only the owner can restore their own admin access,
// confirmed through a link emailed to them. Both writes take the ACCOUNT
// step-up (`utils/accountStepUp.ts`), collected by `ui/AccountStepUpDialog`.
// Backend: the `/api/organization/owner/*` routes over
// `backend/app/services/workspace_owner.py`.
import { api } from '#lib/api.ts';
import type { StepUpProof } from '#lib/stores/auth.svelte.ts';

/** Hand ownership to another active member. The caller must be the owner
 *  (`403 workspace_owner_only`); `409 workspace_owner_already` when the target
 *  already owns it. Roles do not move: the new owner keeps theirs. */
export function transferOwnership(
	userId: string,
	stepUp: StepUpProof
): Promise<{ owner_user_id: string }> {
	return api.post<{ owner_user_id: string }>('/api/organization/owner/transfer', {
		user_id: userId,
		step_up: stepUp
	});
}

/** The owner of a workspace a partner named them owner of confirms it is
 *  theirs (decisions §703); from then they count as its own admin.
 *  `409 workspace_owner_confirmed` when already done,
 *  `409 owner_confirm_partner_held` for an owner whose access is the
 *  partner's. */
export function confirmOwnership(stepUp: StepUpProof): Promise<{ confirmed: boolean }> {
	return api.post<{ confirmed: boolean }>('/api/organization/owner/confirm', {
		step_up: stepUp
	});
}

/** Make someone a partner brought in, who no longer works for it, one of the
 *  workspace's own (decisions §949). The confirmed owner only
 *  (`403 rehome_owner_unconfirmed`); `409 rehome_partner_not_ended` while they
 *  still work for the partner that manages the workspace. */
export function rehomeMember(userId: string, stepUp: StepUpProof): Promise<{ user_id: string }> {
	return api.post<{ user_id: string }>('/api/organization/owner/rehome', {
		user_id: userId,
		step_up: stepUp
	});
}

/** Ask for an admin-recovery link: the owner of a workspace with no active
 *  admin is emailed a single-use confirmation link (`409 workspace_has_admin`
 *  when an admin exists). `expires_at` is when the link stops working. */
export function requestAdminRecovery(
	stepUp: StepUpProof
): Promise<{ email_sent: boolean; expires_at: string }> {
	return api.post<{ email_sent: boolean; expires_at: string }>(
		'/api/organization/owner/recover',
		{ step_up: stepUp }
	);
}

/** Redeem the emailed link: grants the owner the admin role. Any unusable
 *  link is `410 owner_recovery_invalid`; `409 workspace_has_admin` when an
 *  admin appeared since (the link is spent either way). */
export function confirmAdminRecovery(token: string): Promise<{ recovered: boolean }> {
	return api.post<{ recovered: boolean }>('/api/organization/owner/recover/confirm', { token });
}

/** One admin who co-signed a claim (decisions §709). */
export interface OwnerClaimBacker {
	user_id: string;
	name: string;
}

/** An admin's open claim on the workspace's ownership (decisions §703, §709). */
export interface OwnerClaim {
	claimant_user_id: string;
	claimant_name: string;
	started_at: string;
	completes_at: string;
	/** The owner was not one of the workspace's own admins: the short wait. */
	expedited: boolean;
	/** How the claim is backed: by proof of the owner's email domain, or by
	 *  a majority of the workspace's own admins. A backed claim cannot be
	 *  cancelled. */
	backing?: 'domain' | 'admins' | null;
	backed_at?: string | null;
	backing_domain?: string | null;
	cosigners?: OwnerClaimBacker[];
	/** An admin backing's count: `signed` of `eligible` admins other than
	 *  the owner (the claimant counts), `needed` to back it. */
	cosign_signed?: number;
	cosign_eligible?: number;
	cosign_needed?: number;
	/** The owner's company domain a domain backing would prove; null when
	 *  the owner signs in with a public mail address. */
	owner_domain?: string | null;
	/** The TXT record the claimant publishes (the claimant alone gets it). */
	domain_record_name?: string | null;
	domain_record_value?: string | null;
	/** The caller may co-sign now. */
	can_cosign?: boolean;
	/** The owner can still cancel it. */
	cancellable?: boolean;
	/** The workspace's identity provider deactivated the owner. */
	owner_departed?: boolean;
	/** The domain backing holds the owner's approval and payment roles. */
	owner_roles_held?: boolean;
}

/** The open claim, for admins and the owner. */
export function getOwnerClaim(): Promise<{ claim: OwnerClaim | null }> {
	return api.get<{ claim: OwnerClaim | null }>('/api/organization/owner/claim');
}

/** An independent admin who is not the owner claims ownership (account
 *  step-up). `409 owner_claim_open` when one is open already;
 *  `403 owner_claim_not_allowed` for anyone but an independent admin. */
export function startOwnerClaim(stepUp: StepUpProof): Promise<{ claim: OwnerClaim | null }> {
	return api.post<{ claim: OwnerClaim | null }>('/api/organization/owner/claim', {
		step_up: stepUp
	});
}

/** The owner cancels the open claim: one action, with the owner's account
 *  step-up. `409 owner_claim_backed` once it is backed, and
 *  `409 owner_claim_owner_departed` after the workspace's identity provider
 *  deactivated the owner (decisions §709). */
export function cancelOwnerClaim(stepUp: StepUpProof): Promise<void> {
	return api.post<void>('/api/organization/owner/claim/cancel', { step_up: stepUp });
}

/** The claimant withdraws their own open claim (one click). */
export function withdrawOwnerClaim(): Promise<void> {
	return api.post<void>('/api/organization/owner/claim/withdraw', {});
}

/** The claimant backs their claim with the TXT record they published on the
 *  owner's email domain (account step-up). `409 owner_claim_domain_not_found`
 *  until DNS shows it; `503 owner_claim_dns_unavailable` when DNS cannot
 *  answer (decisions §709). */
export function backOwnerClaimWithDomain(
	stepUp: StepUpProof
): Promise<{ claim: OwnerClaim | null }> {
	return api.post<{ claim: OwnerClaim | null }>('/api/organization/owner/claim/back-domain', {
		step_up: stepUp
	});
}

/** One of the workspace's own admins co-signs the claim (account step-up). */
export function cosignOwnerClaim(stepUp: StepUpProof): Promise<{ claim: OwnerClaim | null }> {
	return api.post<{ claim: OwnerClaim | null }>('/api/organization/owner/claim/cosign', {
		step_up: stepUp
	});
}

/** A document attached to an ownership dispute. */
export interface OwnershipDisputeDocument {
	id: string;
	filename: string;
	content_type: string;
	size_bytes: number;
	uploaded_at: string;
}

export type OwnershipDisputeStatus = 'open' | 'granted' | 'denied' | 'withdrawn' | 'closed';

/** An ownership dispute put to platform support (decisions §709). The
 *  statement and documents are the requester's; others get null / []. */
export interface OwnershipDispute {
	id: string;
	requester_user_id: string;
	requester_name: string;
	status: OwnershipDisputeStatus;
	statement: string | null;
	filed_at: string;
	respond_by: string;
	decided_at: string | null;
	decision_note: string | null;
	documents: OwnershipDisputeDocument[];
}

export interface OwnershipDisputeState {
	/** Support decides disputes on this installation. */
	available: boolean;
	/** The caller may file one now. */
	can_file: boolean;
	dispute: OwnershipDispute | null;
	response_business_days: number;
}

const DISPUTE_URL = '/api/organization/owner/dispute';

export function getOwnershipDispute(): Promise<OwnershipDisputeState> {
	return api.get<OwnershipDisputeState>(DISPUTE_URL);
}

/** Ask platform support to decide who owns the workspace (account step-up). */
export function fileOwnershipDispute(
	statement: string,
	stepUp: StepUpProof
): Promise<OwnershipDisputeState> {
	return api.post<OwnershipDisputeState>(DISPUTE_URL, { statement, step_up: stepUp });
}

/** Attach a PDF, PNG or JPEG (10 MB at most, five at most). */
export function addOwnershipDisputeDocument(file: File): Promise<OwnershipDisputeState> {
	return api.upload<OwnershipDisputeState>(`${DISPUTE_URL}/documents`, file);
}

export function withdrawOwnershipDispute(): Promise<OwnershipDisputeState> {
	return api.post<OwnershipDisputeState>(`${DISPUTE_URL}/withdraw`, {});
}
