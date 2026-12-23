/**
 * Localizing the backend's coded auth refusals — a refused factor-change
 * step-up (employee or supplier portal), a passkey ceremony with no usable
 * credential, and a refused out-of-office delegation.
 *
 * The backend sends `detail = {code, message, params}` for these
 * (`backend/app/api/refusals.py::coded_refusal`), and `api.ts` /
 * `portalApi.ts` lift `code` / `params` onto the thrown `ApiError`. This module turns a known code into the
 * reader's language; an unknown code — one this build predates — or no code at
 * all falls back to the server's English `message`, never to a blank toast.
 * Same arrangement as `einvoiceIssues.ts`: it imports nothing that pulls
 * `$app/*`, so the node vitest config can reach it, and `m` is passed in by the
 * caller rather than imported from the rune store.
 *
 * The table is hand-written rather than generated because it is a handful of
 * entries that change only alongside a deliberate auth decision; `authRefusals.test.ts`
 * pins each code against the backend's literal so a rename on either side
 * fails there.
 */
import type { MessageKey } from '#lib/i18n/messages.ts';
import { formatList } from '#lib/utils/list.ts';
import { apiErrorMessage, isApiErrorLike } from '#lib/utils/apiError.ts';

/** The structural slice of `ApiError` this needs — kept structural so the
 *  module never imports `#lib/api.ts` (which reaches `$app/env/public`). */
export interface CodedRefusal {
	code: string | null;
	params: Record<string, unknown>;
	message: string;
}

type Translate = (key: MessageKey, params?: Record<string, string | number>) => string;

const KEYS: Record<string, MessageKey> = {
	step_up_failed: 'authRefusal.stepUpFailed',
	step_up_sso_only: 'authRefusal.stepUpSsoOnly',
	// A factor's removal while a second factor is required of the account by
	// any workspace it belongs to (`api/auth.py::SECOND_FACTOR_STILL_REQUIRED`,
	// decisions §906). Names no workspace, this one included.
	second_factor_still_required: 'authRefusal.secondFactorStillRequired',
	passkey_wrong_host: 'authRefusal.passkeyWrongHost',
	passkey_not_registered: 'authRefusal.passkeyNotRegistered',
	portal_step_up_failed: 'authRefusal.portalStepUpFailed',
	// The second-factor gate on a sensitive action (`api/auth.require_sensitive_step_up`).
	sensitive_step_up_required: 'authRefusal.sensitiveStepUpRequired',
	sensitive_step_up_failed: 'authRefusal.sensitiveStepUpFailed',
	sensitive_step_up_no_factor: 'authRefusal.sensitiveStepUpNoFactor',
	sensitive_step_up_unavailable: 'authRefusal.sensitiveStepUpUnavailable',
	// Out-of-office delegation (`POST /api/auth/delegation`, decisions §511).
	delegation_invalid_id: 'authRefusal.delegationInvalidId',
	delegation_self: 'authRefusal.delegationSelf',
	delegation_until_invalid: 'authRefusal.delegationUntilInvalid',
	delegation_until_past: 'authRefusal.delegationUntilPast',
	delegation_delegate_not_found: 'authRefusal.delegationDelegateNotFound',
	delegation_delegate_cannot_approve: 'authRefusal.delegationDelegateCannotApprove'
};

/** The codes this build can state in the reader's language. */
export const AUTH_REFUSAL_CODES = Object.keys(KEYS);

function stringList(value: unknown): string[] | null {
	if (!Array.isArray(value) || value.length === 0) return null;
	if (!value.every((v) => typeof v === 'string' && v)) return null;
	return value as string[];
}

/**
 * The localized sentence for a coded refusal, or `null` when this build cannot
 * state it — then the caller renders `refusal.message`. A wrong-host refusal
 * whose params are missing or malformed is `null` too: a sentence with a blank
 * where the host belongs is worse than the server's complete English one.
 */
export function authRefusalText(refusal: CodedRefusal, t: Translate): string | null {
	if (!refusal.code) return null;
	const key = KEYS[refusal.code];
	if (!key) return null;
	if (refusal.code === 'passkey_wrong_host') {
		const hosts = stringList(refusal.params.registered_hosts);
		const host = refusal.params.host;
		if (!hosts || typeof host !== 'string' || !host) return null;
		return t(key, { hosts: formatList(hosts), host });
	}
	return t(key);
}

/** The backend's code for a refused factor removal (`SECOND_FACTOR_STILL_REQUIRED`). */
export const SECOND_FACTOR_STILL_REQUIRED = 'second_factor_still_required';

/**
 * Whether the server refused to remove a factor because a second factor is
 * required of the account. It says so only after the step-up, and `/auth/me`
 * carries no account-wide flag (decisions §906), so this answer is how the
 * profile page learns to stop offering the removal.
 */
export function isSecondFactorStillRequired(err: unknown): boolean {
	return isApiErrorLike(err) && (err as { code?: unknown }).code === SECOND_FACTOR_STILL_REQUIRED;
}

/**
 * Whether the profile page should still say a passkey cannot be removed, after
 * the server refused one with `second_factor_still_required`.
 *
 * The server's rule differs by factor (`api/auth.py`, decisions §768, §906):
 * the authenticator app cannot be turned off at all while a second factor is
 * required of the account, even when a passkey remains; a passkey is refused
 * only when it is the LAST factor (no authenticator, no other passkey). So a
 * refused passkey removal keeps holding only while that is still the account's
 * shape: exactly one passkey and no authenticator. An unknown list (`null`,
 * a failed load) claims nothing.
 */
export function lastPasskeyRemovalHeld(
	refused: boolean,
	passkeyCount: number | null,
	authenticatorEnrolled: boolean
): boolean {
	return refused && passkeyCount === 1 && !authenticatorEnrolled;
}

/**
 * What a page shows for an error from a step-up / passkey call: the localized
 * refusal when the error is a coded one this build knows, else the server's
 * own sentence (`apiErrorMessage`), else the caller's localized fallback.
 * A non-API error — a cancelled browser passkey prompt (`DOMException`), a
 * network `TypeError`, `webauthn.ts`'s own throws — gets the fallback, never
 * the browser's English.
 */
export function authErrorMessage(err: unknown, t: Translate, fallback: MessageKey): string {
	if (!isApiErrorLike(err)) return t(fallback);
	// Structural rather than `instanceof ApiError` (see `CodedRefusal`).
	const { code, params } = err as Error & { code?: unknown; params?: unknown };
	if (typeof code === 'string' && params && typeof params === 'object') {
		const localized = authRefusalText(
			{ code, params: params as Record<string, unknown>, message: err.message },
			t
		);
		if (localized) return localized;
	}
	return apiErrorMessage(err, t(fallback));
}
