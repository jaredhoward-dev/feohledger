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

/** A refusal of the typed address, which belongs on its field. */
export function isAddressRefusal(code: string | null): boolean {
	return code === 'email_change_address_invalid' || code === 'email_change_same_address';
}

/**
 * What a failed `POST /api/auth/account/email/confirm` means for the page:
 *
 * - `changed`: the address WAS changed; only signing out elsewhere failed.
 * - `spent`: the link opens nothing (410). It may have been spent by an answer
 *   that never arrived, so the caller looks at the account first.
 * - `final`: refused for this account or session; pressing again cannot help.
 * - `retry`: too many tries, the server or the network. The link still stands.
 */
export function confirmFailure(err: unknown): 'changed' | 'spent' | 'final' | 'retry' {
	const { code, status } = (err ?? {}) as { code?: unknown; status?: unknown };
	if (code === 'email_changed_not_signed_out') return 'changed';
	if (code === 'email_change_invalid') return 'spent';
	return typeof status === 'number' && status >= 400 && status < 500 && status !== 429
		? 'final'
		: 'retry';
}
