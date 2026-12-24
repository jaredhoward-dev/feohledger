/** `GET /api/auth/account/email` (`backend/app/api/account_email.py`,
 *  decisions §952). */
export interface EmailChangeStatus {
	can_change: boolean;
	reason: string | null;
	pending: { new_email: string; expires_at: string } | null;
}

/** The sentence for a session or account that may not change its address. A
 *  reason this build does not know reads as the one that is always true: a
 *  workspace has to be asked. */
export function lockedAddressKey(reason: string | null) {
	if (reason === 'account_proof_required') return 'workspaces.address.needsProof' as const;
	if (reason === 'email_change_ownership_open') return 'workspaces.address.ownershipOpen' as const;
	return 'workspaces.address.managed' as const;
}
