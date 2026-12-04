/**
 * The retry loop around a sensitive action that may demand a second factor
 * (`api/auth.require_sensitive_step_up` on the backend, decisions §663).
 *
 * The first call goes out with no proof. When the server answers
 * `sensitive_step_up_required`, the prompter collects a code or passkey proof
 * and the call is resent with it; a proof that does not verify
 * (`sensitive_step_up_failed`) keeps the prompt open with the server's
 * localized reason, so the reader can try again. Any other refusal — the
 * account has no second factor, MFA is off on a deployment, a validation or
 * permission error — closes the prompt and reaches the caller unchanged, so
 * its existing error toast still applies. Cancelling rejects with
 * {@link StepUpCancelled}, whose message says the action was not saved.
 *
 * Pure (no runes, no `#lib/api.ts`), so it is unit-testable under the plain
 * Node vitest config; the root-mounted prompt lives in
 * `stores/sensitiveStepUp.svelte.ts` + `ui/SensitiveStepUpDialog.svelte`.
 */
import type { StepUpOperation, StepUpProof } from '#lib/stores/auth.svelte.ts';

export const SENSITIVE_STEP_UP_REQUIRED = 'sensitive_step_up_required';
export const SENSITIVE_STEP_UP_FAILED = 'sensitive_step_up_failed';

/** The reader cancelled the prompt; nothing was sent with a proof. Its
 *  message is the caller's localized sentence, so an existing
 *  `toast(err.message)` says what happened in the reader's language. */
export class StepUpCancelled extends Error {
	constructor(message = 'Second-factor confirmation cancelled') {
		super(message);
		this.name = 'StepUpCancelled';
	}
}

export function isStepUpCancelled(err: unknown): err is StepUpCancelled {
	return err instanceof StepUpCancelled;
}

export interface StepUpPrompter {
	/** Show the prompt (or keep it open with `error`); resolve with the proof,
	 *  or `null` when the reader cancels. */
	ask(operation: StepUpOperation, error: string | null): Promise<StepUpProof | null>;
	/** The call is being resent with a proof. */
	busy(on: boolean): void;
	close(): void;
}

function codeOf(err: unknown): string | null {
	const code = (err as { code?: unknown } | null)?.code;
	return typeof code === 'string' ? code : null;
}

export async function runWithStepUp<T>(
	operation: StepUpOperation,
	action: (stepUp?: StepUpProof) => Promise<T>,
	prompter: StepUpPrompter,
	describeFailure: (err: unknown) => string,
	cancelledMessage?: string
): Promise<T> {
	try {
		return await action(undefined);
	} catch (err) {
		if (codeOf(err) !== SENSITIVE_STEP_UP_REQUIRED) throw err;
	}
	let error: string | null = null;
	for (;;) {
		const proof = await prompter.ask(operation, error);
		if (!proof) {
			prompter.close();
			throw new StepUpCancelled(cancelledMessage);
		}
		prompter.busy(true);
		try {
			const result = await action(proof);
			prompter.close();
			return result;
		} catch (err) {
			const code = codeOf(err);
			if (code === SENSITIVE_STEP_UP_FAILED || code === SENSITIVE_STEP_UP_REQUIRED) {
				error = describeFailure(err);
				continue;
			}
			prompter.close();
			throw err;
		} finally {
			prompter.busy(false);
		}
	}
}
