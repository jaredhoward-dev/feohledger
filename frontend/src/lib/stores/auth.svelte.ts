import { goto } from '$app/navigation';
import { api, ApiError, setToken, clearToken, hasToken } from '#lib/api.ts';
import { sessionRejection } from '#lib/api/sessionRejection.ts';
import { employeeAcceptanceRefusal } from '#lib/api/acceptanceRefusal.ts';
import { rememberNextForSso } from '#lib/utils/postLoginRedirect.ts';
import { knownClientFor, rememberKnownClient } from '#lib/utils/knownClient.ts';
import { ACCEPTED_LEGAL_VERSIONS } from '#lib/legal/acceptance.ts';
import { performAuthentication, performRegistration } from '#lib/webauthn.ts';
import type { OrgCapability } from '#lib/nav.ts';

export interface Passkey {
	id: string;
	name: string;
	transports: string | null;
	created_at: string | null;
	last_used_at: string | null;
}

/** The actions a step-up can authorize: the four factor changes, plus the
 * sensitive actions that demand a second factor (`dsar_unmasked_export` — an
 * unmasked-banking DSAR export, `ui/StepUpPrompt.svelte`; the four admin actions
 * of decisions §678, `stores/sensitiveStepUp.svelte.ts`). The server binds an
 * assertion to exactly one of these, so the value here is load-bearing — it
 * must match the operation of the call the proof is then sent with. Mirrors
 * `backend/app/schemas/auth.py::STEP_UP_OPERATIONS`. */
export type StepUpOperation =
	| 'totp_enroll'
	| 'totp_disable'
	| 'passkey_register'
	| 'passkey_delete'
	| 'dsar_unmasked_export'
	| 'erasure_override'
	| 'user_delete_override'
	| 'workspace_close'
	| 'scim_token_mint'
	| 'admin_role_grant'
	| 'sso_settings_update'
	| 'provider_credentials_update'
	| 'api_key_create'
	| 'role_permissions_update'
	| 'partner_access_grant'
	| 'partner_child_provision'
	| 'workspace_owner_transfer'
	| 'workspace_admin_recovery'
	| 'membership_leave'
	| 'account_export'
	| 'account_erasure'
	| 'account_email_change'
	| 'erp_data_delete'
	| 'workspace_owner_claim'
	| 'workspace_owner_claim_cancel'
	| 'workspace_owner_claim_back'
	| 'workspace_owner_claim_cosign'
	| 'ownership_dispute_file'
	| 'ownership_dispute_decide'
	| 'workspace_owner_account'
	| 'workspace_owner_confirm'
	| 'workspace_member_rehome'
	| 'admin_independence_confirm'
	| 'config_reconfirm'
	| 'config_discard';

/** Re-proof of account control, sent with any change to an existing second
 * factor. Any ONE of the three satisfies the server: the account password, a
 * code from the current authenticator, or a passkey assertion. */
export interface StepUpProof {
	password?: string;
	code?: string;
	assertion?: unknown;
}

/** One live sign-in on this account. `id` is the token's session handle — the
 * only thing the revoke endpoint accepts — and `current` marks the session
 * making the request, which the UI must never offer up for casual removal.
 * `ip` / `device` / `method` are best-effort and may be null. */
export interface ActiveSession {
	id: string;
	created_at: string;
	expires_at: string;
	ip: string | null;
	device: string | null;
	method: string | null;
	current: boolean;
	/** The session's latest renewal (decisions §681): when, and the network
	 *  and device it came from. Null until it first renews; absent from an
	 *  older backend. A session kept alive from somewhere unfamiliar shows here. */
	last_renewed_at?: string | null;
	last_ip?: string | null;
	last_device?: string | null;
	/** The phone app's device session (decisions §796): it stays signed in
	 *  until `expires_at`, its idle deadline, which each use moves. */
	device_session?: boolean;
}

interface User {
	id: string;
	email: string;
	full_name: string;
	organization_id: string;
	is_active: boolean;
	must_change_password: boolean;
	mfa_enabled: boolean;
	mfa_required_by_org: boolean;
	// Does THIS account have a password at all? False for every account
	// JIT-provisioned by OIDC/SAML or created by SCIM — `User.hashed_password
	// is not None` on the server. Independent of `password_sign_in_closed`
	// below, which is a property of the ORG, not the account: a member can
	// have no password in an org that has not closed password sign-in.
	// `/profile` reads it to replace the Change-password form, which such an
	// account could never submit, with a sentence.
	has_password: boolean;
	// Whether THIS session may change the account's name and email language:
	// the predicate `PATCH /api/auth/me` refuses on (a session a workspace's
	// sign-in provider opened may not, decisions §757). `/profile` reads it to
	// show a sentence in place of a Save that would be refused
	// (`utils/accountProfile.ts`). Absent on an older response: editable.
	account_profile_editable?: boolean;
	// The org has closed password sign-in (`sso_only`), so the server refuses
	// the password as a step-up proof too. The server's own predicate — the
	// one login and the step-up call — so `/profile` can stop offering a
	// password field exactly where it would be refused (docs/decisions.md §201).
	password_sign_in_closed: boolean;
	roles: string[];
	// Effective granular permissions (the union over the user's roles), from
	// GET /api/auth/me. Drives `can(perm)` for the split sensitive controls.
	// Older tokens / responses may omit it — treated as "no granular perms".
	permissions?: string[];
	// The plan features (`#lib/types/planFeatures.ts` keys) the org's live plan
	// grants, from GET /api/auth/me. Drives `hasFeature(f)`, which a gated
	// setting reads to show an upgrade prompt instead of a control the server
	// would refuse with a 402. Advisory — the server enforces every gate.
	entitlements?: string[];
	// The operator granted this WORKSPACE the partner (reseller) capability
	// (`Organization.is_partner`, decisions §574), which every `/api/partner`
	// route requires. Drives `hasCapability('partner')`, the Partner Admin
	// row's and page's gate. Absent (an older response) reads as not granted.
	is_partner?: boolean;
	// The account has not accepted the Terms of Service / Privacy Policy
	// versions in force (`docs/decisions.md` §495). The root layout draws
	// `layout/LegalAcceptStep` in the app shell's place while it is true, and
	// `acceptLegal()` clears it (§497). Optional: an older response omits it,
	// which reads as nothing to accept.
	legal_acceptance_required?: boolean;
	// The workspace has no INDEPENDENT active admin (decisions §703): none, or
	// only admins a partner's team added (`no_admin_dependent_only`).
	// `layout/NoAdminNotice` shows it to every user, naming the owner who can
	// restore admin access (`no_admin_owner`, null while there is no active
	// owner) and the managing partner (`no_admin_contact`), if any.
	workspace_without_admin?: boolean;
	no_admin_dependent_only?: boolean;
	no_admin_contact?: string | null;
	no_admin_owner?: string | null;
	/** With no active owner: a named owner still to join (`pending`), the
	 *  partner can name one (`partner_can_name`), or neither (`none`). */
	no_admin_owner_state?: 'pending' | 'partner_can_name' | 'none' | null;
	// This account's membership owns the workspace (decisions §703): only the
	// owner transfers ownership, and nothing removes the owner. Absent (an
	// older response) reads as not the owner.
	is_owner?: boolean;
	// The owner, in a workspace with no active admin: `layout/NoAdminNotice`
	// offers "Restore admin access" (`POST /api/organization/owner/recover`).
	can_recover_admin?: boolean;
	// For admins: settings suspended because a partner's team member who last
	// wrote them left (decisions §703). `layout/SuspendedConfigNotice` shows
	// it. Absent reads as none.
	suspended_config_count?: number;
	// For admins: payment controls such a person set, still in force and
	// waiting to be confirmed (decisions §948). The same notice shows it.
	config_review_count?: number;
	// For admins, while the ERP credential is suspended: payments paid here
	// still waiting to be written to the ERP (decisions §703). The same
	// notice says those bills stay open there. Absent reads as none.
	deferred_erp_writebacks?: number;
	// For the owner: an admin's open ownership claim (decisions §703) —
	// who claimed, and when ownership moves to them unless cancelled.
	// `layout/OwnerClaimNotice` shows it with Cancel.
	owner_claim_by?: string | null;
	owner_claim_completes_at?: string | null;
	// How that claim is backed (decisions §709): by proof of the owner's
	// email domain or by the workspace's admins, who backed it, and whether
	// the owner can still cancel it (not once backed, nor after their
	// workspace's identity provider deactivated them). Absent reads as an
	// unbacked claim the owner can cancel.
	owner_claim_backing?: 'domain' | 'admins' | null;
	owner_claim_backers?: string[];
	owner_claim_backing_domain?: string | null;
	owner_claim_cancellable?: boolean;
	// An admin of the platform-support workspace: decides ownership
	// disputes on /admin/ownership-disputes (decisions §709).
	is_platform_support?: boolean;
	// The owner of a workspace a partner named them owner of, who has not
	// confirmed it as theirs yet (decisions §703): `layout/NoAdminNotice`
	// offers "Confirm ownership" (`POST /api/organization/owner/confirm`).
	owner_confirmation_needed?: boolean;
	// The caller may start an ownership claim: the claim route's own verdict
	// (decisions §898), so no page restates who may. The roster offers it
	// from the owner's row; `layout/NoAdminNotice` when the workspace has no
	// owner (`workspace_without_owner`) or no admin of its own.
	can_claim_owner?: boolean;
	workspace_without_owner?: boolean;
	// Money roles held until the workspace confirms this person (a partner's
	// team member who added them left, decisions §703). Not in `roles`
	// meanwhile. `layout/HeldRolesNotice` names them.
	held_roles?: string[];
}

interface TokenResponse {
	access_token: string;
	token_type: string;
	must_change_password?: boolean;
	/** The known-client proof (decisions §892); kept by `utils/knownClient`. */
	known_client?: string | null;
}

export interface MFAChallenge {
	mfa_required: true;
	mfa_challenge_token: string;
	methods: string[]; // "totp" | "passkey" | "email"
	must_enroll: boolean;
	known_client?: string | null;
}

type LoginResult =
	| { kind: 'ok' }
	| { kind: 'mfa'; challenge: MFAChallenge };

/**
 * Where loading the signed-in account (`GET /api/auth/me`) stands. The root
 * layout renders the app shell only once `user` is set, so it reads this to
 * draw something honest in the meantime: a loading state while `/me` is in
 * flight, and a Retry / Log out panel when it failed. Before this, a 5xx or a
 * network failure left `loggedIn` true and `user` null, which drew nothing at
 * all — a blank page with no way out.
 *
 * - `idle` — never asked (or signed out); the layout starts the load.
 * - `loading` — a request is in flight.
 * - `ready` — `user` holds the account.
 * - `error` — the last load failed for a reason other than the session ending.
 */
export type UserStatus = 'idle' | 'loading' | 'ready' | 'error';

function createAuthStore() {
	let user = $state<User | null>(null);
	let loggedIn = $state(hasToken());
	let userStatus = $state<UserStatus>('idle');
	// The layout, `login()`, a factor change and a Retry can each ask for
	// `/me`; only the most recent request's answer is applied, so an older
	// one (sent with a token since replaced) can never land last.
	let latestLoad = 0;
	// A session ended in this document without a reload (`forgetEndedSession`).
	let sessionEndedHere = false;

	async function login(email: string, password: string): Promise<LoginResult> {
		const res = await api.post<TokenResponse | MFAChallenge>('/api/auth/login', {
			email,
			password,
			// Someone else's wrong passwords for this address do not refuse a
			// client that has signed in with it before (decisions §892).
			known_client: await knownClientFor('employee', email),
		});
		await rememberKnownClient('employee', email, res.known_client);
		// MFA challenge — caller routes to the verify page
		if ('mfa_required' in res && res.mfa_required) {
			return { kind: 'mfa', challenge: res };
		}
		const tok = res as TokenResponse;
		setToken(tok.access_token);
		loggedIn = true;
		await fetchUser();
		return { kind: 'ok' };
	}

	async function completeMfa(challengeToken: string, code: string, method: 'totp' | 'email') {
		const res = await api.post<TokenResponse>('/api/auth/mfa/verify', {
			challenge_token: challengeToken,
			code,
			method,
		});
		setToken(res.access_token);
		loggedIn = true;
		await fetchUser();
	}

	async function requestEmailMfa(challengeToken: string) {
		await api.post('/api/auth/mfa/challenge/email', { challenge_token: challengeToken });
	}

	// --- WebAuthn / passkey LOGIN (the passkey factor of the MFA step) -----

	async function completePasskey(challengeToken: string) {
		// 1. Ask the server for an authentication challenge scoped to this user.
		const start = await api.post<{ options: any }>('/api/auth/mfa/passkey/authenticate', {
			challenge_token: challengeToken,
		});
		// 2. Run the browser ceremony (prompts Touch ID / security key).
		const credential = await performAuthentication(start.options);
		// 3. Hand the signed assertion back for verification + a real token.
		const res = await api.post<TokenResponse>('/api/auth/mfa/passkey/authenticate/verify', {
			challenge_token: challengeToken,
			credential,
		});
		setToken(res.access_token);
		loggedIn = true;
		await fetchUser();
	}

	// --- WebAuthn / passkey ENROLLMENT (authenticated, on the profile) -----

	async function listPasskeys(): Promise<Passkey[]> {
		return api.get<Passkey[]>('/api/auth/mfa/passkey');
	}

	/**
	 * Re-prove account control with a passkey the account already has, so it
	 * can change its factors. This is the ONLY step-up an SSO-only account can
	 * offer — it has no password to re-type and no authenticator code.
	 *
	 * Deliberately the same browser code as the passkey LOGIN ceremony
	 * (`performAuthentication`); only the challenge differs. The server mints
	 * that challenge bound to `operation`, so the returned proof authorizes
	 * that action and nothing else — pass it to the matching call.
	 */
	async function passkeyStepUp(operation: StepUpOperation): Promise<StepUpProof> {
		const start = await api.post<{ options: any }>('/api/auth/mfa/step-up/passkey', {
			operation,
		});
		return { assertion: await performAuthentication(start.options) };
	}

	/**
	 * Register a passkey. `stepUp` re-proves control of the account — the
	 * backend requires it whenever a second factor is ALREADY in force, so a
	 * stolen session can't quietly bind an attacker's authenticator. The
	 * account password, a code from the current authenticator, or an assertion
	 * from `passkeyStepUp('passkey_register')` all work; omit it for the first
	 * factor on an account that has none.
	 */
	async function registerPasskey(
		name: string,
		stepUp: StepUpProof = {},
	): Promise<Passkey> {
		const start = await api.post<{ options: any }>('/api/auth/mfa/passkey/register', stepUp);
		const credential = await performRegistration(start.options);
		const saved = await api.post<Passkey>('/api/auth/mfa/passkey/register/verify', {
			credential,
			name,
		});
		// A new factor may change the displayed MFA state — refresh the user.
		await fetchUser();
		return saved;
	}

	/**
	 * Remove a passkey. Deleting a factor is a step-up operation for the same
	 * reason adding one is — a stolen session must not be able to strip the
	 * account's second factor — so the backend always requires `stepUp` here
	 * (the passkey being deleted is itself a live factor). Credentials go in
	 * the request BODY, never the URL.
	 */
	async function deletePasskey(id: string, stepUp: StepUpProof = {}): Promise<void> {
		await api.delete(`/api/auth/mfa/passkey/${id}`, stepUp);
		await fetchUser();
	}

	// --- Active sessions ("where you're signed in") -----------------------
	//
	// The remedy for a token you believe is compromised. The list and the
	// single revoke act on the caller's sessions in THIS workspace (sessions
	// belong to a membership, decisions §721), scoped server-side, so
	// there is nothing to pass but the session handle.

	async function listSessions(): Promise<ActiveSession[]> {
		return api.get<ActiveSession[]>('/api/auth/sessions');
	}

	async function revokeSession(id: string): Promise<void> {
		await api.delete(`/api/auth/sessions/${id}`);
	}

	/**
	 * End every other session and return how many ended. `workspace` (the
	 * default) ends this workspace's; `account` ends the account's in every
	 * workspace it belongs to, which the server allows only from a session
	 * signed in with the account's own password or passkey (403
	 * `account_proof_required` otherwise; decisions §721).
	 */
	async function revokeOtherSessions(scope: 'workspace' | 'account' = 'workspace'): Promise<number> {
		const res = await api.post<{ revoked: number }>('/api/auth/sessions/revoke-others', { scope });
		return res.revoked;
	}

	/**
	 * Load (or refresh) the signed-in account. Never throws — the outcome is in
	 * `userStatus`. A refresh that fails keeps the account already loaded: a
	 * passing outage while re-reading it after a factor change must not tear
	 * the whole app down to an error panel.
	 */
	async function fetchUser(): Promise<void> {
		const load = ++latestLoad;
		const hadToken = hasToken();
		userStatus = 'loading';
		try {
			const me = await api.get<User>('/api/auth/me');
			if (load !== latestLoad) return;
			user = me;
			// A successful /me means the token is good — keep `loggedIn` in sync.
			// The SSO callback (and any flow that obtains a token without going
			// through login()/completeMfa()) relies on this to flip the flag,
			// otherwise the layout sees `!loggedIn` and bounces back to /login.
			loggedIn = true;
			userStatus = 'ready';
		} catch (err) {
			if (load !== latestLoad) return;
			const ended =
				err instanceof ApiError && sessionRejection(err.status, err.code) !== null;
			if (hadToken && ended && !hasToken()) {
				// The session is over (a 401, or a token for another workspace):
				// `api.ts::endSessionIfRejected` cleared the token and is already
				// navigating to /login with the reason and the page in its URL.
				// Stay on the loading state for the moment that takes rather than
				// flash an error panel, or race that navigation with our own.
				user = null;
				return;
			}
			if (!hasToken()) {
				// No token any more and nothing navigating (another tab signed
				// out, before or during the request): a signed-out visitor, and
				// the layout's auth wall takes it from here.
				user = null;
				loggedIn = false;
				userStatus = 'idle';
				return;
			}
			// A 5xx, a timeout, the network: the token is still held, so this is
			// still a signed-in session (the SSO callbacks reach here having set
			// a token without `login()`). Keep a loaded account; otherwise say it
			// failed so the layout can offer Retry / Log out instead of bouncing
			// a valid session to /login.
			loggedIn = true;
			userStatus = user ? 'ready' : 'error';
		}
	}

	/**
	 * Accept the Terms / Privacy versions this build carries
	 * (`POST /api/auth/legal-acceptance`) and take the account it answers with,
	 * so `legal_acceptance_required` clears without a second `/me`. Throws the
	 * `ApiError` for the caller to state: a 422 `legal_acceptance_required`
	 * (the versions in force changed since this bundle loaded) or a 429.
	 */
	// Any call the server-side gate refused (403 `legal_acceptance_required`,
	// decisions §505) — after a version bump in an open session — puts the
	// accept step up, as a `/me` saying so would.
	employeeAcceptanceRefusal.listen(() => {
		if (user && !user.legal_acceptance_required) {
			user = { ...user, legal_acceptance_required: true };
		}
	});

	async function acceptLegal(): Promise<void> {
		const me = await api.post<User>('/api/auth/legal-acceptance', ACCEPTED_LEGAL_VERSIONS);
		// A `/me` still in flight was sent before the acceptance; its answer
		// must not land after this one and put the step back.
		latestLoad++;
		user = me;
		userStatus = 'ready';
	}

	async function logout() {
		try {
			await api.post('/api/auth/logout', {});
		} catch {
			// Proceed with client-side logout even if server call fails
		}
		clearToken();
		// A /me still in flight must not land after this and sign the page
		// back in; nor may an abandoned SSO attempt's destination outlive it.
		latestLoad++;
		rememberNextForSso(null);
		user = null;
		loggedIn = false;
		userStatus = 'idle';
		window.location.href = '/login';
	}

	/**
	 * Sign this document's app state out of a session that ended without a
	 * reload (decisions §783). `api.ts` ends a refused session with a
	 * client-side `goto` to `/login`, not a document load, so nothing resets
	 * the store the way a reload did: `loggedIn` and the old account would
	 * survive onto the sign-in page, and with them the session keeper and the
	 * notification poll the root layout runs while they are set. The layout
	 * calls this once a sign-in page is showing, which is the earliest point
	 * that cannot tear down a page an unsaved-changes prompt is still holding
	 * open. A no-op while a token is held — a sign-in in progress, or another
	 * tab's — or when nothing is signed in here.
	 */
	function forgetEndedSession(): void {
		if (!loggedIn || hasToken()) return;
		latestLoad++;
		user = null;
		loggedIn = false;
		userStatus = 'idle';
		sessionEndedHere = true;
	}

	/**
	 * Open the app at `target` once a sign-in completes. Normally a `goto`; but
	 * after a session ended in THIS document (`forgetEndedSession`) the next
	 * one starts in a fresh document, as it did when every expiry reloaded the
	 * page. The list stores, the admin caches and the rest of the app's module
	 * state still hold what the ended session loaded, and whoever signs in now
	 * — on a shared machine, perhaps someone else — must not see it, nor have
	 * a cache skip the load their own permissions would govern.
	 */
	function openApp(target: string): void {
		if (sessionEndedHere) window.location.assign(target);
		else void goto(target);
	}

	function hasRole(role: string): boolean {
		return user?.roles.includes(role) ?? false;
	}

	function hasAnyRole(...roles: string[]): boolean {
		return roles.some((r) => hasRole(r));
	}

	/** True if the user's effective granular permissions include `perm`.
	 * Mirrors the backend `require_permission(...)` gate so the gated UI
	 * control and the API gate can't drift. Use this for the split sensitive
	 * actions (payment execute/void, run approve, vendor bank-change approve,
	 * vendor block/unblock, user management); keep `isManager`/`isCfo` for
	 * everything still on `require_roles`. */
	function can(perm: string): boolean {
		return user?.permissions?.includes(perm) ?? false;
	}

	/** True if the org's live plan grants plan feature `feature`
	 * (`#lib/types/planFeatures.ts`). Mirrors the backend's
	 * `require_entitlement(FEATURE_*)` so a gated control and its API gate
	 * agree; absent (an older response) reads as "not granted", the
	 * fail-closed direction the server takes too. */
	function hasFeature(feature: string): boolean {
		return user?.entitlements?.includes(feature) ?? false;
	}

	/** True if the operator granted the caller's workspace `capability`
	 * (`#lib/nav.ts` `OrgCapability`), or for `platformSupport`, the caller
	 * is an admin of the platform-support workspace (decisions §709). Mirrors the backend's
	 * `require_partner_capability` so the Partner Admin row, its page and the
	 * API agree; absent reads as "not granted", as the server does. */
	function hasCapability(capability: OrgCapability): boolean {
		if (capability === 'platformSupport') return user?.is_platform_support === true;
		return capability === 'partner' && user?.is_partner === true;
	}

	return {
		get user() { return user; },
		get loggedIn() { return loggedIn; },
		get userStatus() { return userStatus; },
		get isAdmin() { return hasRole('admin'); },
		get isManager() { return hasAnyRole('admin', 'ap_manager'); },
		get isCfo() { return hasAnyRole('admin', 'cfo'); },
		get isClerkOnly() { return user?.roles.length === 1 && hasRole('ap_clerk'); },
		login,
		completeMfa,
		requestEmailMfa,
		completePasskey,
		listPasskeys,
		passkeyStepUp,
		registerPasskey,
		deletePasskey,
		listSessions,
		revokeSession,
		revokeOtherSessions,
		logout,
		forgetEndedSession,
		openApp,
		fetchUser,
		acceptLegal,
		hasRole,
		hasAnyRole,
		can,
		hasFeature,
		hasCapability,
	};
}

export const auth = createAuthStore();
