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
	AdapterProviders,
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

const PROVIDERS = '/api/organization/adapter-providers';

/** Which provider each single-key adapter block uses
 *  (`backend/app/api/organization_adapter_providers.py`, decisions §936). */
export const getAdapterProviders = () => api.get<AdapterProviders>(PROVIDERS);

/** Change a block's provider or the fields beside it: only the keys sent, null
 *  clears one. A new provider or host drops the block's stored key. */
export const updateAdapterProvider = (
	block: CredentialBlock,
	body: Record<string, string | null>
) => api.put<AdapterProviders>(`${PROVIDERS}/${block}`, body);
