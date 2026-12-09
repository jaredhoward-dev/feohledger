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

/** An admin's open claim on the workspace's ownership (decisions §703). */
export interface OwnerClaim {
	claimant_user_id: string;
	claimant_name: string;
	started_at: string;
	completes_at: string;
	/** The owner was not one of the workspace's own admins: the short wait. */
	expedited: boolean;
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
 *  step-up. `409 owner_claim_cancel_limit` for an owner who is not an admin
 *  and has cancelled too many (decisions §703). */
export function cancelOwnerClaim(stepUp: StepUpProof): Promise<void> {
	return api.post<void>('/api/organization/owner/claim/cancel', { step_up: stepUp });
}

/** The claimant withdraws their own open claim (one click). */
export function withdrawOwnerClaim(): Promise<void> {
	return api.post<void>('/api/organization/owner/claim/withdraw', {});
}
