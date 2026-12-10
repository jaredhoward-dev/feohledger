/**
 * What still holds an account, from a 409 `account_erasure_blocked` refusal's
 * `params.blockers` (`POST /api/auth/account/erasure`, #614 Phase 5): a
 * workspace the person is still a member of, owns, or is the last admin of.
 * An empty list means the state changed while the server checked.
 *
 * Pure (no `$app/*`), so the node vitest config reaches it. Anything it does
 * not recognise is dropped rather than shown half-stated, and a sign-in link
 * goes through `entryUrl` like every other workspace link.
 */
import { entryUrl, type LinkHostCheck } from '#lib/utils/workspaces.ts';

export type ErasureBlockerKind = 'workspace_member' | 'workspace_owner' | 'last_admin';

export interface ErasureBlocker {
	kind: ErasureBlockerKind;
	name: string;
	slug: string;
	/** Where to sign in to leave (a `workspace_member` blocker), else `null`. */
	sign_in_url: string | null;
}

const KINDS: readonly string[] = ['workspace_member', 'workspace_owner', 'last_admin'];
const MAX_BLOCKERS = 50;
const MAX_NAME_LENGTH = 80;

export function erasureBlockers(
	params: Record<string, unknown>,
	linkHost?: LinkHostCheck
): ErasureBlocker[] {
	const raw = params.blockers;
	if (!Array.isArray(raw)) return [];
	const out: ErasureBlocker[] = [];
	const seen = new Set<string>();
	for (const item of raw.slice(0, MAX_BLOCKERS)) {
		if (!item || typeof item !== 'object') continue;
		const row = item as Record<string, unknown>;
		const { kind, name, slug } = row;
		if (typeof kind !== 'string' || !KINDS.includes(kind)) continue;
		if (typeof name !== 'string' || !name.trim() || typeof slug !== 'string') continue;
		if (seen.has(kind + slug)) continue;
		seen.add(kind + slug);
		const label = name.trim();
		out.push({
			kind: kind as ErasureBlockerKind,
			name: label.length > MAX_NAME_LENGTH ? `${label.slice(0, MAX_NAME_LENGTH - 1)}…` : label,
			slug,
			sign_in_url: kind === 'workspace_member' ? entryUrl(row.sign_in_url, linkHost) : null
		});
	}
	return out;
}
