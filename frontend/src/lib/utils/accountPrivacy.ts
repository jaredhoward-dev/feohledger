/**
 * What still holds an account, from a 409 `account_erasure_blocked` refusal's
 * `params.blockers` (`POST /api/auth/account/erasure`, #614 Phase 5): a
 * workspace the person is still a member of, owns, or is the last admin of,
 * and open records in the workspace they are signed in to that still rest on
 * their account id (unpaid invoices they entered or approved, approvals
 * waiting on them, a payment run they created: decisions §754), each as a
 * kind and a count. An empty list means the state changed while the server
 * checked.
 *
 * Pure (no `$app/*`), so the node vitest config reaches it. Anything it does
 * not recognise is dropped rather than shown half-stated, and a sign-in link
 * goes through `entryUrl` like every other workspace link.
 */
import { entryUrl, type LinkHostCheck } from '#lib/utils/workspaces.ts';

/** `backend/app/services/segregation_holds.py::KINDS`, in its order. */
export const OPEN_RECORD_KINDS = [
	'open_invoices',
	'open_receiving',
	'open_quality_inspections',
	'open_exceptions',
	'open_approvals',
	'open_approval_steps',
	'workflow_approver',
	'open_payment_runs',
	'open_expenses',
	'open_expense_preapprovals',
	'open_requisitions',
	'open_vendor_changes',
	'open_vendor_reviews',
	'open_portal_logins',
	'recurring_templates',
	'open_intake_requests'
] as const;
export type OpenRecordKind = (typeof OPEN_RECORD_KINDS)[number];

export type ErasureBlockerKind =
	| 'workspace_member'
	| 'workspace_owner'
	| 'last_admin'
	| OpenRecordKind;

export interface ErasureBlocker {
	kind: ErasureBlockerKind;
	name: string;
	slug: string;
	/** Where to sign in to leave (a `workspace_member` blocker), else `null`. */
	sign_in_url: string | null;
	/** How many records, for an open-record kind; `null` for the others. */
	count: number | null;
}

export function isOpenRecordKind(kind: string): kind is OpenRecordKind {
	return (OPEN_RECORD_KINDS as readonly string[]).includes(kind);
}

/**
 * `{kind: count}` (a refusal's `params.holds`) as the kinds this client can
 * state, in the server's order, positive whole counts only.
 */
export function openRecordCounts(raw: unknown): { kind: OpenRecordKind; count: number }[] {
	if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return [];
	const holds = raw as Record<string, unknown>;
	const out: { kind: OpenRecordKind; count: number }[] = [];
	for (const kind of OPEN_RECORD_KINDS) {
		const count = holds[kind];
		if (typeof count === 'number' && Number.isInteger(count) && count > 0) out.push({ kind, count });
	}
	return out;
}

const KINDS: readonly string[] = ['workspace_member', 'workspace_owner', 'last_admin', ...OPEN_RECORD_KINDS];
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
		let count: number | null = null;
		if (isOpenRecordKind(kind)) {
			// A count the page cannot state is no blocker it can state.
			if (typeof row.count !== 'number' || !Number.isInteger(row.count) || row.count < 1) continue;
			count = row.count;
		}
		seen.add(kind + slug);
		const label = name.trim();
		out.push({
			kind: kind as ErasureBlockerKind,
			name: label.length > MAX_NAME_LENGTH ? `${label.slice(0, MAX_NAME_LENGTH - 1)}…` : label,
			slug,
			sign_in_url: kind === 'workspace_member' ? entryUrl(row.sign_in_url, linkHost) : null,
			count
		});
	}
	return out;
}
