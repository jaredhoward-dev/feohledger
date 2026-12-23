/**
 * The known-client proof a password sign-in returns (decisions §892).
 *
 * The server counts failed passwords against the submitted address, so anyone
 * typing it can spend that budget. A client that has proven the password
 * before sends the proof it was given back, and its attempts are counted
 * against a budget of its own instead: someone else's wrong guesses no longer
 * refuse this browser. The proof is bound to the address it was minted for
 * (and, on the portal, to the tenant; `localStorage` is per origin and the
 * portal's tenant is the origin's host, so per address is already per tenant).
 * It is kept under a SHA-256 digest of the normalised address, so the stored
 * map is not a plain list of who signed in here, though anyone with access to
 * this storage could still test a guessed address against it. It outlives a
 * sign-out on purpose: it only moves this client's budget, and the server
 * ends it when the password changes (decisions §892).
 *
 * Losing it costs nothing but that relief: a missing or stale proof just
 * means the shared budget, so every storage failure is swallowed.
 */

import { storageGet, storageSet } from '#lib/utils/safeStorage.ts';

export type KnownClientScope = 'employee' | 'portal';

// Literal keys, so the Cookie Notice's inventory guard sees them
// (`src/lib/legal/storageInventory.test.ts`); both are listed on /legal/cookies.
const EMPLOYEE_KNOWN_CLIENT_KEY = 'feoh_known_client';
const PORTAL_KNOWN_CLIENT_KEY = 'portal_feoh_known_client';

function storageKey(scope: KnownClientScope): string {
	return scope === 'portal' ? PORTAL_KNOWN_CLIENT_KEY : EMPLOYEE_KNOWN_CLIENT_KEY;
}
/** Addresses remembered per scope; the oldest is dropped past this. */
export const KNOWN_CLIENT_MAX_ADDRESSES = 5;

async function addressKey(email: string): Promise<string | null> {
	const subtle = globalThis.crypto?.subtle;
	if (!subtle) return null;
	const bytes = new TextEncoder().encode(email.trim().toLowerCase());
	const digest = await subtle.digest('SHA-256', bytes);
	return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, '0')).join('');
}

function readMap(scope: KnownClientScope): [string, string][] {
	try {
		const raw = storageGet(storageKey(scope));
		const parsed: unknown = raw ? JSON.parse(raw) : [];
		return Array.isArray(parsed)
			? parsed.filter(
					(e): e is [string, string] =>
						Array.isArray(e) && typeof e[0] === 'string' && typeof e[1] === 'string'
				)
			: [];
	} catch {
		return [];
	}
}

/** The proof stored for this address, or `undefined`. */
export async function knownClientFor(
	scope: KnownClientScope,
	email: string
): Promise<string | undefined> {
	try {
		const key = await addressKey(email);
		if (!key) return undefined;
		return readMap(scope).find(([k]) => k === key)?.[1];
	} catch {
		return undefined;
	}
}

/** Keep the proof a sign-in returned for this address (newest first). */
export async function rememberKnownClient(
	scope: KnownClientScope,
	email: string,
	proof: string | null | undefined
): Promise<void> {
	if (!proof) return;
	try {
		const key = await addressKey(email);
		if (!key) return;
		const rest = readMap(scope).filter(([k]) => k !== key);
		const next = [[key, proof], ...rest].slice(0, KNOWN_CLIENT_MAX_ADDRESSES);
		storageSet(storageKey(scope), JSON.stringify(next));
	} catch {
		// Private mode or a full quota: the shared budget still applies.
	}
}
