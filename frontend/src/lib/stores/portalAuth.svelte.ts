import { portalApi, setPortalToken, clearPortalToken, hasPortalToken } from '#lib/portalApi.ts';
import { ACKNOWLEDGED_PORTAL_VERSIONS } from '#lib/legal/acceptance.ts';
import { portalAcceptanceRefusal } from '#lib/api/acceptanceRefusal.ts';
import { goto } from '$app/navigation';
import { knownClientFor, rememberKnownClient } from '#lib/utils/knownClient.ts';

interface PortalUser {
	id: string;
	email: string;
	full_name: string;
	must_change_password: boolean;
	mfa_enabled: boolean;
	vendor_id: string;
	vendor_name: string;
	vendor_status: string;
	// True while the supplier has not acknowledged the Privacy Policy version in
	// force: the portal layout draws its blocking step in place of the shell
	// until `acknowledgeLegal()` clears it (`docs/decisions.md` §500). Optional:
	// an older response omits it, which reads as nothing to acknowledge.
	legal_acceptance_required?: boolean;
}

interface PortalTokenResponse {
	access_token: string;
	token_type: string;
	must_change_password?: boolean;
	/** The known-client proof (decisions §892); kept by `utils/knownClient`. */
	known_client?: string | null;
}

interface PortalMFAChallengeResponse {
	mfa_required: boolean;
	mfa_challenge_token: string;
	methods: string[];
	known_client?: string | null;
}

interface PortalMFAEnrollStart {
	secret: string;
	provisioning_uri: string;
	qr_code_data_url: string;
}

// Discriminated login result — mirrors the employee auth store. `'ok'` means a
// real access token was minted; `'mfa'` means the password checked out but the
// vendor still owes a TOTP code (the login page routes to the MFA step).
type LoginResult = { kind: 'ok' } | { kind: 'mfa'; challenge: string };

function isChallenge(
	res: PortalTokenResponse | PortalMFAChallengeResponse
): res is PortalMFAChallengeResponse {
	return (res as PortalMFAChallengeResponse).mfa_challenge_token !== undefined;
}

function createPortalAuth() {
	let user = $state<PortalUser | null>(null);
	let loggedIn = $state(hasPortalToken());
	// A session ended in this document without a reload (`forgetEndedSession`).
	let sessionEndedHere = false;

	async function login(email: string, password: string): Promise<LoginResult> {
		const res = await portalApi.post<PortalTokenResponse | PortalMFAChallengeResponse>(
			'/api/portal/auth/login',
			// The known-client proof, as on the employee sign-in (decisions §892).
			{ email, password, known_client: await knownClientFor('portal', email) }
		);
		await rememberKnownClient('portal', email, res.known_client);
		if (isChallenge(res)) {
			return { kind: 'mfa', challenge: res.mfa_challenge_token };
		}
		setPortalToken(res.access_token);
		loggedIn = true;
		await fetchUser();
		return { kind: 'ok' };
	}

	// Second factor: trade the login-issued challenge token + a code for a real
	// access token. `method` picks the factor — `totp` (authenticator, default)
	// or `email` (the on-demand email-OTP backup).
	async function completeMfa(
		challenge_token: string,
		code: string,
		method: 'totp' | 'email' = 'totp'
	) {
		const res = await portalApi.post<PortalTokenResponse>('/api/portal/auth/mfa/challenge', {
			challenge_token,
			code,
			method,
		});
		setPortalToken(res.access_token);
		loggedIn = true;
		await fetchUser();
	}

	// Request the email-OTP backup code be sent to the vendor's account address.
	// The login-issued challenge token is the credential. Returns 204 regardless
	// of whether a code was actually sent (no account enumeration).
	async function requestEmailMfa(challenge_token: string) {
		await portalApi.post('/api/portal/auth/mfa/challenge/email', { challenge_token });
	}

	async function fetchUser() {
		try {
			user = await portalApi.get<PortalUser>('/api/portal/auth/me');
		} catch {
			user = null;
		}
	}

	// Any call the server-side gate refused (403
	// `privacy_acknowledgement_required`, decisions §505) puts the step up, as
	// a `/me` saying so would.
	portalAcceptanceRefusal.listen(() => {
		if (user && !user.legal_acceptance_required) {
			user = { ...user, legal_acceptance_required: true };
		}
	});

	// The portal re-prompt's submit: posts the Privacy Policy version this build
	// carries and takes the profile the endpoint answers with, so the flag
	// clears (and the shell renders) without a second `/me`. A refusal — the
	// coded 422 for a stale build, a 429 — is thrown for the step to state.
	async function acknowledgeLegal(): Promise<void> {
		user = await portalApi.post<PortalUser>(
			'/api/portal/auth/legal-acknowledgement',
			ACKNOWLEDGED_PORTAL_VERSIONS
		);
	}

	async function changePassword(current_password: string, new_password: string) {
		user = await portalApi.post<PortalUser>('/api/portal/auth/change-password', {
			current_password,
			new_password,
		});
	}

	// --- MFA enrollment management (authenticated portal session) ---

	async function startMfaEnrollment(): Promise<PortalMFAEnrollStart> {
		return portalApi.post<PortalMFAEnrollStart>('/api/portal/auth/mfa/enroll', {});
	}

	async function verifyMfaEnrollment(code: string) {
		user = await portalApi.post<PortalUser>('/api/portal/auth/mfa/verify', { code });
	}

	async function disableMfa(code: string) {
		user = await portalApi.post<PortalUser>('/api/portal/auth/mfa/disable', { code });
	}

	async function logout() {
		try {
			await portalApi.post('/api/portal/auth/logout', {});
		} catch {
			// client-side logout regardless
		}
		clearPortalToken();
		user = null;
		loggedIn = false;
		if (typeof window !== 'undefined') window.location.href = '/portal/login';
	}

	/**
	 * Sign the portal's state out of a session the server ended in this
	 * document: the 401 bounce (`portalApi.ts`, decisions §782) clears the
	 * token and navigates client-side, so no reload resets `loggedIn` / `user`.
	 * The portal layout calls this once `/portal/login` shows. A no-op unless
	 * the token is gone while the state still reads signed in.
	 */
	function forgetEndedSession(): void {
		if (!loggedIn || hasPortalToken()) return;
		user = null;
		loggedIn = false;
		sessionEndedHere = true;
	}

	/**
	 * Open the portal at `target` once a sign-in completes. Normally a `goto`;
	 * but after a session ended in THIS document (`forgetEndedSession`) the
	 * next one starts in a fresh document, as it did when every expiry
	 * reloaded the page: the portal's list pages and stores still hold what
	 * the ended session loaded, and the supplier signing in now — perhaps
	 * another one, on a shared machine — must not see it (decisions §783).
	 */
	function openApp(target: string): void {
		if (sessionEndedHere) window.location.assign(target);
		else void goto(target);
	}

	return {
		get user() {
			return user;
		},
		get loggedIn() {
			return loggedIn;
		},
		login,
		completeMfa,
		requestEmailMfa,
		logout,
		forgetEndedSession,
		openApp,
		fetchUser,
		changePassword,
		acknowledgeLegal,
		startMfaEnrollment,
		verifyMfaEnrollment,
		disableMfa,
	};
}

export const portalAuth = createPortalAuth();
