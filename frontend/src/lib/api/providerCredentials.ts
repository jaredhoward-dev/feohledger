/**
 * Tenant provider credentials — ERP, payment-rail and card-issuer secrets
 * (admin only).
 *
 * Write-only end to end: values go out on {@link updateProviderCredentials}
 * and never come back on any read — the status lists stored path NAMES. Don't
 * add a helper that tries to fetch a value; the backend has no endpoint that
 * serves one.
 */
import { api } from '#lib/api.ts';
import { withSensitiveStepUp } from '#lib/stores/sensitiveStepUp.svelte.ts';
import type {
	CredentialBlock,
	ProviderCredentialStatus,
	ProviderCredentialUpdate
} from '#lib/types/providerCredentials.ts';

const BASE = '/api/organization/credentials';

export const getProviderCredentials = () => api.get<ProviderCredentialStatus>(BASE);

/** Save one block's secrets. Every save asks for a second factor (decisions
 *  §678): the root step-up prompt collects it and the call is resent; a cancel
 *  rejects with `StepUpCancelled`. The reset below needs none. */
export const updateProviderCredentials = (block: CredentialBlock, body: ProviderCredentialUpdate) =>
	withSensitiveStepUp('provider_credentials_update', (stepUp) =>
		api.put<ProviderCredentialStatus>(
			`${BASE}/${block}`,
			stepUp ? { ...body, step_up: stepUp } : body
		)
	);

/**
 * Remove every stored secret of one block WITHOUT opening it — the way out
 * when the sealed value can no longer be opened and so every save of the block
 * answers 503 `credential_block_unopenable` (decisions §464). The admin then
 * types each key again.
 */
export const resetProviderCredentials = (block: CredentialBlock) =>
	api.delete<ProviderCredentialStatus>(`${BASE}/${block}`);
