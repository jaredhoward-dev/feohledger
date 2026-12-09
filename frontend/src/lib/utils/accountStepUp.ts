/**
 * The ACCOUNT step-up (decisions §703): "the account's password, plus its
 * second factor when it has one" — what transferring workspace ownership and
 * restoring the owner's admin access ask for (`api/auth.require_account_step_up`
 * on the backend).
 *
 * Unlike the sensitive-action step-up (`utils/sensitiveStepUp.ts`, a second
 * factor only), this one can need TWO proofs at once, so the dialog that
 * collects it (`ui/AccountStepUpDialog.svelte`) shows a field per proof. Which
 * ones it shows first is read off the signed-in account (`/api/auth/me`), and
 * corrected by the server: a `403 account_step_up_required` lists in `needs`
 * exactly the proofs it wants, and the dialog shows those.
 *
 * Pure (no runes, no `#lib/api.ts`), so vitest's node config reaches it.
 */
import type { StepUpProof } from '#lib/stores/auth.svelte.ts';
import { isCompleteStepUpCode } from '#lib/utils/stepUpCode.ts';

export type AccountProof = 'password' | 'second_factor';

export const ACCOUNT_STEP_UP_REQUIRED = 'account_step_up_required';

function codeOf(err: unknown): string | null {
	const code = (err as { code?: unknown } | null)?.code;
	return typeof code === 'string' ? code : null;
}

/** The slice of `/api/auth/me` the first guess reads. */
export interface AccountFactors {
	has_password: boolean;
	password_sign_in_closed: boolean;
	mfa_enabled: boolean;
}

/**
 * What to ask for before the server has said: the password when the account
 * has one that signs in here, and a second factor when the account has an
 * authenticator app — or when it has no usable password, since then the
 * second factor is the only proof it can give. A passkey-only second factor
 * is not visible on `/me`; the server's `needs` adds it on the first try.
 */
export function initialNeeds(user: AccountFactors | null): AccountProof[] {
	if (!user) return ['password'];
	const passwordUsable = user.has_password && !user.password_sign_in_closed;
	const needs: AccountProof[] = [];
	if (passwordUsable) needs.push('password');
	if (user.mfa_enabled || !passwordUsable) needs.push('second_factor');
	return needs;
}

function proofList(value: unknown): AccountProof[] | null {
	if (!Array.isArray(value)) return null;
	const out = value.filter((v): v is AccountProof => v === 'password' || v === 'second_factor');
	return out.length ? [...new Set(out)] : null;
}

/**
 * The proofs a `403 account_step_up_required` asks for, from its `needs`
 * (on the raw `detail`, or in `params` should the server move it there);
 * `null` for any other error, or one that names no proof this build knows.
 */
export function needsFromRefusal(err: unknown): AccountProof[] | null {
	if (codeOf(err) !== ACCOUNT_STEP_UP_REQUIRED) return null;
	const e = err as { detail?: unknown; params?: unknown };
	const fromDetail =
		e.detail && typeof e.detail === 'object' ? (e.detail as { needs?: unknown }).needs : undefined;
	const fromParams =
		e.params && typeof e.params === 'object' ? (e.params as { needs?: unknown }).needs : undefined;
	return proofList(fromDetail) ?? proofList(fromParams);
}

/** The proof sent did not verify (a wrong password or code). The server's
 *  sentence for it is written for a factor change, so the dialog states its
 *  own; an SSO-only tenant's `step_up_sso_only` keeps the server's, which
 *  names the proofs that tenant accepts. */
export function isWrongProof(err: unknown): boolean {
	const code = codeOf(err);
	return code === 'step_up_failed' || code === 'sensitive_step_up_failed';
}

/** Every field the dialog shows is filled (a passkey is its own submit). */
export function proofReady(needs: readonly AccountProof[], password: string, code: string): boolean {
	if (needs.includes('password') && !password) return false;
	if (needs.includes('second_factor') && !isCompleteStepUpCode(code)) return false;
	return true;
}

/** The `step_up` body: only the proofs asked for, never an empty field. */
export function buildAccountProof(
	needs: readonly AccountProof[],
	values: { password?: string; code?: string; assertion?: unknown }
): StepUpProof {
	const proof: StepUpProof = {};
	if (needs.includes('password') && values.password) proof.password = values.password;
	if (needs.includes('second_factor')) {
		if (values.assertion !== undefined) proof.assertion = values.assertion;
		else if (values.code) proof.code = values.code;
	}
	return proof;
}
