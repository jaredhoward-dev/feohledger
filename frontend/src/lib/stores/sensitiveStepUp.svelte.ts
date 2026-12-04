/**
 * The app-wide second-factor prompt for sensitive admin actions (decisions
 * §678): granting a gated role, giving a custom role catalog permissions,
 * saving the SSO configuration or provider credentials, minting an API key.
 *
 * A caller wraps its request:
 *
 *     await withSensitiveStepUp('api_key_create', (stepUp) => api.post(url, { name, step_up: stepUp }));
 *
 * and the ONE `ui/SensitiveStepUpDialog.svelte` mounted in the root layout
 * collects a code or passkey when the server asks for one, then the request is
 * resent. A cancel rejects with `StepUpCancelled` (`utils/sensitiveStepUp.ts`),
 * whose localized message ("not saved") the caller's error path shows as is. The earlier per-panel flows (workspace close, the
 * unmasked DSAR export, the SCIM token) keep their own `StepUpPrompt`.
 */
import { authErrorMessage } from '#lib/api/authRefusals.ts';
import { m } from '#lib/i18n/store.svelte.ts';
import type { StepUpOperation, StepUpProof } from '#lib/stores/auth.svelte.ts';
import { runWithStepUp, type StepUpPrompter } from '#lib/utils/sensitiveStepUp.ts';

interface PromptState {
	operation: StepUpOperation;
	error: string | null;
	busy: boolean;
	resolve: ((proof: StepUpProof | null) => void) | null;
}

let prompt = $state<PromptState | null>(null);

const prompter: StepUpPrompter = {
	ask(operation, error) {
		return new Promise((resolve) => {
			prompt = { operation, error, busy: false, resolve };
		});
	},
	busy(on) {
		if (prompt) prompt.busy = on;
	},
	close() {
		prompt = null;
	}
};

/** State + answers for the dialog. */
export const sensitiveStepUp = {
	get open(): boolean {
		return prompt !== null;
	},
	get operation(): StepUpOperation | null {
		return prompt?.operation ?? null;
	},
	get error(): string | null {
		return prompt?.error ?? null;
	},
	get busy(): boolean {
		return prompt?.busy ?? false;
	},
	proof(proof: StepUpProof): void {
		const resolve = prompt?.resolve;
		if (!prompt || !resolve) return;
		prompt.resolve = null;
		resolve(proof);
	},
	cancel(): void {
		const resolve = prompt?.resolve;
		if (prompt) prompt.resolve = null;
		resolve?.(null);
	}
};

/** Run `action`, prompting for a second factor when the server demands one. */
export function withSensitiveStepUp<T>(
	operation: StepUpOperation,
	action: (stepUp?: StepUpProof) => Promise<T>
): Promise<T> {
	return runWithStepUp(
		operation,
		action,
		prompter,
		(err) => authErrorMessage(err, m, 'stepUpPrompt.failed'),
		m('stepUpPrompt.cancelled')
	);
}
