<script lang="ts">
	// The reason form of an audited override of open records: the deferred
	// erasure's (decisions §859, `/admin/privacy`) and the refused delete's
	// (§864, the Users panel). The caller owns the second factor
	// (`StepUpPrompt` with its own operation) and the request; this owns the
	// warning, the reason and the danger confirm, so both read alike.
	import Modal from '#lib/components/ui/Modal.svelte';
	import RowAction from '#lib/components/ui/RowAction.svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { OVERRIDE_REASON_MIN, overrideReasonReady } from '#lib/utils/overrideReason.ts';

	interface Props {
		open: boolean;
		title: string;
		body: string;
		reasonLabel: string;
		confirmLabel: string;
		/** Who the override removes, for the confirm button's accessible name. */
		subjectName: string;
		busy?: boolean;
		reason: string;
		/** `data-testid` of the reason field. */
		reasonTestId: string;
		onconfirm: () => void;
		onclose: () => void;
	}

	let {
		open,
		title,
		body,
		reasonLabel,
		confirmLabel,
		subjectName,
		busy = false,
		reason = $bindable(),
		reasonTestId,
		onconfirm,
		onclose,
	}: Props = $props();

	const uid = $props.id();
	const reasonId = `override-reason-${uid}`;
	const ready = $derived(overrideReasonReady(reason));
</script>

<Modal
	{open}
	ariaLabel={title}
	width="md"
	onclose={() => {
		if (!busy) onclose();
	}}
>
	<h2>{title}</h2>
	<div class="override-warning" role="alert">{body}</div>
	<form
		onsubmit={(e) => {
			e.preventDefault();
			if (ready && !busy) onconfirm();
		}}
	>
		<label class="override-label" for={reasonId}>{reasonLabel}</label>
		<textarea
			id={reasonId}
			data-testid={reasonTestId}
			bind:value={reason}
			rows="3"
			minlength={OVERRIDE_REASON_MIN}
			maxlength="500"
			aria-describedby="{reasonId}-hint"
			required
			disabled={busy}
		></textarea>
		<p class="override-hint" id="{reasonId}-hint">
			{m('admin.privacy.override.reasonHint', { n: OVERRIDE_REASON_MIN })}
		</p>
		<div class="modal-footer">
			<button type="button" class="btn-cancel" onclick={onclose} disabled={busy}>
				{m('common.cancel')}
			</button>
			<RowAction
				variant="danger"
				type="submit"
				ariaLabel={m('common.rowActionAria', { action: confirmLabel, name: subjectName })}
				disabled={!ready || busy}
			>
				{confirmLabel}
			</RowAction>
		</div>
	</form>
</Modal>

<style>
	.override-warning {
		background: color-mix(in srgb, var(--danger) 10%, transparent);
		border: 1px solid color-mix(in srgb, var(--danger) 35%, transparent);
		color: var(--danger);
		border-radius: 8px;
		padding: 0.75rem 1rem;
		font-size: 0.85rem;
		margin-bottom: 1rem;
	}

	.override-label {
		display: block;
		font-weight: 600;
		margin-bottom: 0.35rem;
	}

	textarea {
		width: 100%;
		resize: vertical;
	}

	.override-hint {
		margin: 0.35rem 0 1rem;
		color: var(--text-muted);
		font-size: 0.8rem;
	}
</style>
