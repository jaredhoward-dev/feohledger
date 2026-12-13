/**
 * The signed-in account's workspaces, as the browser reads them (#614 Phase 4).
 *
 * Two server answers carry a list of workspaces, and both become links:
 *
 * - `GET /api/auth/memberships` — the account's workspaces, for the sidebar
 *   switcher and the profile card (decisions §717). A session the account
 *   did not establish with its own proof is told its current workspace alone,
 *   in the same shape, so nothing here can tell the two apart — and nothing
 *   here tries to.
 * - a 403 `wrong_workspace` sign-in refusal's `params.workspaces` — the
 *   workspaces that password opens, for the picker on `/login`
 *   (decisions §718). Possibly empty.
 *
 * Entering another workspace is always a full navigation to that workspace's
 * own sign-in page (`sign_in_url`); there is no session switch. So the one
 * thing this module must get right is what may become an `href`: an http(s)
 * URL and nothing else, whatever a response claims.
 *
 * Pure (no `$app/*`, no store), so the node vitest config reaches it. The app
 * shell never imports this module (the sidebar reaches it, with the store,
 * through a dynamic import): what the shell needs of it, the `resume` marker's
 * reader, lives in `utils/postLoginRedirect.ts`.
 */

import { RESUME_PARAM } from '#lib/utils/postLoginRedirect.ts';

/** One row of `GET /api/auth/memberships`. */
export interface WorkspaceMembership {
	name: string;
	slug: string;
	/** The workspace's own sign-in page as a link ({@link entryUrl}), or `null`
	 *  when the server has none to give; then the row is shown without one. */
	sign_in_url: string | null;
	/** The workspace this session is signed in to. */
	current: boolean;
	is_owner: boolean;
	/** Role names in the CURRENT workspace only; empty for every other row
	 *  (roles are a membership's, and are told only where the session acts). */
	role_names: string[];
}

/** One workspace of a `wrong_workspace` refusal's picker. */
export interface PickerWorkspace {
	name: string;
	/** Its sign-in page as a link ({@link entryUrl}). */
	sign_in_url: string;
}

/** The server caps both lists at 50; a longer one is cut, never trusted. */
export const MAX_WORKSPACES = 50;

/**
 * `raw` as an absolute http(s) URL, else `null`. Every link this feature
 * renders goes through here, so a `javascript:` or `data:` URL from a
 * compromised or mistaken response is never an `href`.
 */
export function httpUrl(raw: unknown): string | null {
	if (typeof raw !== 'string' || !raw) return null;
	try {
		const url = new URL(raw);
		if (url.protocol !== 'https:' && url.protocol !== 'http:') return null;
		// `https://real-name@other.example/` reads as the first and goes to
		// the second; no sign-in link of ours carries credentials.
		if (url.username || url.password) return null;
		return url.href;
	} catch {
		return null;
	}
}

/**
 * Which hosts a workspace link may point at. The server only ever lists
 * platform workspace hosts (never a customer's own domain: decisions
 * §718); a caller that knows the platform's domains passes
 * `tenant.ts::isPlatformWorkspaceHost` so a link anywhere else is dropped even
 * if a response carried one. Omitted, every http(s) host is allowed.
 */
export type LinkHostCheck = (hostname: string) => boolean;

/** A workspace name is its admin's to choose; it is shown as text, cut to a
 *  length no real name needs so it cannot fill the panel with a message. */
export const MAX_NAME_LENGTH = 80;

/**
 * A workspace's sign-in page as the switcher links to it: the server's
 * `sign_in_url`, asking that page to carry an already-signed-in visitor
 * straight in (`?resume=1`, decisions §741). The marker goes only on a `/login` page; any other URL is
 * linked as the server gave it. Not a URL at all → `null`.
 */
export function entryUrl(signInUrl: unknown, linkHost?: LinkHostCheck): string | null {
	const href = httpUrl(signInUrl);
	if (!href) return null;
	const url = new URL(href);
	if (linkHost && !linkHost(url.hostname)) return null;
	// Exactly `/login`, the one path `tenantHostRoute` forwards from.
	if (url.pathname !== '/login') return href;
	url.searchParams.set(RESUME_PARAM, '1');
	return url.href;
}

function record(value: unknown): Record<string, unknown> | null {
	return value && typeof value === 'object' && !Array.isArray(value)
		? (value as Record<string, unknown>)
		: null;
}

/**
 * Control (Cc), format (Cf: direction overrides, zero-width joiners) and
 * line / paragraph separator (Zl, Zp) characters: the ones the backend's
 * workspace-name rule refuses (`services/workspace_names.py`, decisions §809).
 * A name stored before that rule can still carry one, and a trailing U+202E
 * would reverse the address printed after it, so each becomes a space.
 */
const HIDDEN_CHARACTERS = /[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu;

function name(value: unknown): string | null {
	if (typeof value !== 'string') return null;
	const text = value.replace(HIDDEN_CHARACTERS, ' ').replace(/\s+/g, ' ').trim();
	if (!text) return null;
	return text.length > MAX_NAME_LENGTH ? `${text.slice(0, MAX_NAME_LENGTH - 1)}…` : text;
}

/**
 * The listing as the UI may render it: malformed rows dropped, URLs vetted
 * and turned into entry links, the current workspace first, at most one row
 * marked current.
 */
export function parseMemberships(raw: unknown, linkHost?: LinkHostCheck): WorkspaceMembership[] {
	if (!Array.isArray(raw)) return [];
	const rows: WorkspaceMembership[] = [];
	const slugs = new Set<string>();
	let sawCurrent = false;
	for (const item of raw.slice(0, MAX_WORKSPACES)) {
		const row = record(item);
		const label = row && name(row.name);
		if (!row || !label || typeof row.slug !== 'string') continue;
		// A slug names one workspace; a repeat is listed once.
		if (slugs.has(row.slug)) continue;
		slugs.add(row.slug);
		const current: boolean = row.current === true && !sawCurrent;
		sawCurrent ||= current;
		rows.push({
			name: label,
			slug: row.slug,
			sign_in_url: entryUrl(row.sign_in_url, linkHost),
			current,
			is_owner: row.is_owner === true,
			role_names:
				current && Array.isArray(row.role_names)
					? row.role_names.filter((r): r is string => typeof r === 'string' && r !== '')
					: []
		});
	}
	return rows.sort((a, b) => Number(b.current) - Number(a.current));
}

/**
 * The host a workspace's sign-in link points at, shown beside its name to a
 * reader outside it: the name is whatever its admin typed, the address is the
 * part nobody but FeohLedger chose (decisions §809). Empty for anything that
 * is not an http(s) URL.
 */
export function workspaceHost(url: string): string {
	try {
		const parsed = new URL(url);
		return parsed.protocol === 'https:' || parsed.protocol === 'http:' ? parsed.host : '';
	} catch {
		return '';
	}
}

/**
 * The workspaces a `wrong_workspace` refusal names (`params.workspaces`), each
 * with a usable sign-in link. A row without one is dropped: the picker is a
 * list of places to go, and a name with nowhere to go only says the account
 * exists somewhere.
 */
export function pickerWorkspaces(
	params: Record<string, unknown>,
	linkHost?: LinkHostCheck
): PickerWorkspace[] {
	const raw = params.workspaces;
	if (!Array.isArray(raw)) return [];
	const rows: PickerWorkspace[] = [];
	const links = new Set<string>();
	for (const item of raw.slice(0, MAX_WORKSPACES)) {
		const row = record(item);
		const label = row && name(row.name);
		const url = row && entryUrl(row.sign_in_url, linkHost);
		if (!label || !url || links.has(url)) continue;
		links.add(url);
		rows.push({ name: label, sign_in_url: url });
	}
	return rows;
}
