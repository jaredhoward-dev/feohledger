<script lang="ts">
	/**
	 * Organization → Security: the org-wide MFA requirement, and the phone
	 * app's device session (decisions §818: off, or shorter limits than the
	 * platform's). Both are the page's own state, bound in, so an unsaved
	 * change survives a panel switch; the page owns the save and the "is
	 * enforcement live?" answer.
	 */
	import { m } from '#lib/i18n/store.svelte.ts';
	import {
		deviceSessionFormError,
		type DeviceSessionForm,
		type DeviceSessionLimits
	} from '#lib/types/deviceSessions.ts';

	let {
		mfaRequired = $bindable(),
		deviceSessions = $bindable(),
		deviceSessionLimits,
		enforcementActive,
		readOnly,
		saving,
		onsave
	}: {
		mfaRequired: boolean;
		deviceSessions: DeviceSessionForm;
		/** The platform's limits, the most a workspace may set. */
		deviceSessionLimits: DeviceSessionLimits | undefined;
		/** The server is enforcing it — false shows the "not yet active" warning. */
		enforcementActive: boolean;
		readOnly: boolean;
		saving: boolean;
		onsave: () => void;
	} = $props();

	const deviceError = $derived(deviceSessionFormError(deviceSessions, deviceSessionLimits));
</script>

<section class="card org-panel">
	<h2>{m('org.section.security')}</h2>
	<p class="card-hint">
		{m('org.security.hint')}
	</p>
	{#if readOnly}
		<p class="card-hint" data-testid="security-admin-only">
			{m('org.readOnly.sectionAdminOnly')}
		</p>
	{:else}
		<label class="switch-row">
			<input type="checkbox" bind:checked={mfaRequired} />
			<span>{m('org.security.requireMfa')}</span>
		</label>

		{#if mfaRequired && !enforcementActive}
			<p class="mfa-enforcement-warning" role="alert" data-testid="mfa-enforcement-inactive">
				{m('org.security.mfaEnforcementInactive')}
			</p>
		{/if}

		<fieldset class="device-sessions" data-testid="device-sessions">
			<legend>{m('org.security.deviceSessions')}</legend>
			<p class="card-hint">{m('org.security.deviceSessionsHint')}</p>
			<label class="switch-row">
				<input
					type="checkbox"
					bind:checked={deviceSessions.enabled}
					data-testid="device-sessions-enabled"
				/>
				<span>{m('org.security.deviceSessionsEnabled')}</span>
			</label>
			{#if deviceSessions.enabled}
				<div class="limit-grid">
					<label>
						<span>{m('org.security.deviceIdleDays')}</span>
						<input
							type="text"
							inputmode="numeric"
							pattern="[0-9]*"
							autocomplete="off"
							placeholder={deviceSessionLimits ? String(deviceSessionLimits.idle_days) : ''}
							bind:value={deviceSessions.idleDays}
							aria-invalid={deviceError === 'idleDays'}
							aria-describedby="device-idle-help"
							data-testid="device-idle-days"
						/>
						<small id="device-idle-help" class:field-error={deviceError === 'idleDays'}>
							{m('org.security.deviceLimitHelp', { max: deviceSessionLimits?.idle_days ?? '' })}
						</small>
					</label>
					<label>
						<span>{m('org.security.deviceAbsoluteDays')}</span>
						<input
							type="text"
							inputmode="numeric"
							pattern="[0-9]*"
							autocomplete="off"
							placeholder={deviceSessionLimits ? String(deviceSessionLimits.absolute_days) : ''}
							bind:value={deviceSessions.absoluteDays}
							aria-invalid={deviceError === 'absoluteDays'}
							aria-describedby="device-absolute-help"
							data-testid="device-absolute-days"
						/>
						<small id="device-absolute-help" class:field-error={deviceError === 'absoluteDays'}>
							{m('org.security.deviceLimitHelp', {
								max: deviceSessionLimits?.absolute_days ?? ''
							})}
						</small>
					</label>
				</div>
			{/if}
			<p class="card-hint">{m('org.security.deviceSessionsChange')}</p>
		</fieldset>

		<div class="section-footer">
			<button class="btn-save-section" disabled={saving || deviceError !== null} onclick={onsave}>
				{saving ? m('org.common.saving') : m('org.security.save')}
			</button>
		</div>
	{/if}
</section>

<style>
	.card {
		background: var(--surface);
		border: 1px solid var(--border);
		border-radius: 8px;
		padding: 20px 24px;
	}

	.card h2 {
		font-size: 1rem;
		font-weight: 600;
		margin: 0 0 4px;
	}

	.card-hint {
		font-size: 0.82rem;
		color: var(--text-muted);
		margin: 0 0 14px;
	}

	label {
		display: flex;
		flex-direction: column;
		gap: 4px;
	}

	/* The field label only — not the .color-field wrapper span (reset below). */
	label > span:first-child {
		font-size: 0.78rem;
		font-weight: 500;
		color: var(--text-muted);
		text-transform: uppercase;
		letter-spacing: 0.03em;
	}

	label.switch-row {
		flex-direction: row;
		align-items: center;
		gap: 10px;
		font-size: 0.9rem;
		color: var(--text);
		cursor: pointer;
	}

	label.switch-row span {
		font-size: 0.9rem;
		font-weight: 400;
		color: var(--text);
		text-transform: none;
		letter-spacing: normal;
	}

	label.switch-row input[type='checkbox'] {
		width: 16px;
		height: 16px;
		accent-color: var(--accent);
		cursor: pointer;
		flex-shrink: 0;
	}

	.mfa-enforcement-warning {
		color: var(--warning-on-tint);
		font-size: 0.82rem;
		font-weight: 600;
		margin: 8px 0 0;
	}

	.device-sessions {
		border: none;
		border-top: 1px solid var(--border);
		margin: 18px 0 0;
		padding: 16px 0 0;
	}

	.device-sessions legend {
		font-size: 0.9rem;
		font-weight: 600;
		padding: 0;
		margin-bottom: 4px;
	}

	.limit-grid {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
		gap: 14px;
		margin: 12px 0;
	}

	.limit-grid input:not([type='checkbox']):not([type='radio']) {
		padding: 7px 10px;
		border: 1px solid var(--border);
		border-radius: 6px;
		background: var(--surface);
		color: var(--text);
		font: inherit;
		max-width: 140px;
	}

	.limit-grid small {
		font-size: 0.78rem;
		color: var(--text-muted);
	}

	.limit-grid small.field-error {
		color: var(--danger);
		font-weight: 600;
	}

	.btn-save-section {
		padding: 8px 18px;
		border-radius: 6px;
		border: none;
		background: var(--accent-strong);
		color: #fff;
		font-size: 0.85rem;
		font-weight: 500;
		cursor: pointer;
		font-family: inherit;
		white-space: nowrap;
	}

	.btn-save-section:hover:not(:disabled) {
		opacity: 0.85;
	}

	.btn-save-section:disabled {
		opacity: 0.5;
		cursor: not-allowed;
	}
</style>
