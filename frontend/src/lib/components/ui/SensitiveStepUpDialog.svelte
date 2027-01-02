<script lang="ts">
	/**
	 * The single second-factor prompt for sensitive admin actions, mounted
	 * once in the root layout and driven by `#lib/stores/sensitiveStepUp.svelte.ts`.
	 * Pages never render it — they wrap the request in `withSensitiveStepUp`.
	 */
	import StepUpPrompt from './StepUpPrompt.svelte';
	import { sensitiveStepUp } from '#lib/stores/sensitiveStepUp.svelte.ts';
	import type { StepUpOperation } from '#lib/stores/auth.svelte.ts';
	import type { MessageKey } from '#lib/i18n/messages.ts';
	import { m } from '#lib/i18n/store.svelte.ts';

	const HINTS: Partial<Record<StepUpOperation, MessageKey>> = {
		admin_role_grant: 'stepUpPrompt.hint.adminRoleGrant',
		sso_settings_update: 'stepUpPrompt.hint.ssoSettingsUpdate',
		provider_credentials_update: 'stepUpPrompt.hint.providerCredentialsUpdate',
		api_key_create: 'stepUpPrompt.hint.apiKeyCreate',
		role_permissions_update: 'stepUpPrompt.hint.rolePermissionsUpdate',
		partner_access_grant: 'stepUpPrompt.hint.partnerAccessGrant',
		partner_child_provision: 'stepUpPrompt.hint.partnerChildProvision',
		admin_independence_confirm: 'stepUpPrompt.hint.adminIndependenceConfirm',
		config_reconfirm: 'stepUpPrompt.hint.configReconfirm',
		config_discard: 'stepUpPrompt.hint.configDiscard',
		user_delete_override: 'stepUpPrompt.hint.userDeleteOverride',
		erp_data_delete: 'stepUpPrompt.hint.erpDataDelete'
	};

	const operation = $derived(sensitiveStepUp.operation ?? 'api_key_create');
	const hint = $derived(m(HINTS[operation] ?? 'stepUpPrompt.hint.apiKeyCreate'));
</script>

<StepUpPrompt
	open={sensitiveStepUp.open}
	{operation}
	{hint}
	busy={sensitiveStepUp.busy}
	error={sensitiveStepUp.error}
	onproof={(proof) => sensitiveStepUp.proof(proof)}
	oncancel={() => sensitiveStepUp.cancel()}
/>
