/**
 * Whether the profile page may offer the account's name for editing
 * (decisions §757, §764).
 *
 * The name belongs to the account, which several workspaces may share, so
 * `PATCH /api/auth/me` changes it only from a session the person opened with
 * their own password; a session a workspace's sign-in provider opened is
 * refused. `/api/auth/me` says which this session is
 * (`account_profile_editable`, the PATCH's own predicate), and the form shows
 * a sentence in place of a Save that would be refused.
 *
 * Pure (no runes, no `#lib/api.ts`), so vitest's node config reaches it.
 */

/** The slice of `/api/auth/me` the verdict reads. */
export interface AccountProfileFacts {
	account_profile_editable?: boolean;
	has_password: boolean;
	password_sign_in_closed: boolean;
}

export type ProfileNameLock = null | 'managed' | 'closedHere' | 'proof';

/**
 * `null`: editable. `'managed'`: the person has no password at all, so the
 * name is the workspace's to change (its admin, or its directory).
 * `'closedHere'`: they have one, but this workspace does not take it; where
 * another workspace does, signing in there is the way. `'proof'`: they have
 * one that signs in here, and signing in with it is the way.
 * A response from an older server omits the flag and reads as editable: the
 * server still refuses what it must.
 */
export function profileNameLock(user: AccountProfileFacts | null): ProfileNameLock {
	if (!user || user.account_profile_editable !== false) return null;
	if (!user.has_password) return 'managed';
	return user.password_sign_in_closed ? 'closedHere' : 'proof';
}

/** The sentence shown in the Save button's place (workspaces slice). */
export const PROFILE_NAME_LOCK_KEYS = {
	managed: 'workspaces.profile.nameManaged',
	closedHere: 'workspaces.profile.nameClosedHere',
	proof: 'workspaces.profile.nameNeedsProof'
} as const;
