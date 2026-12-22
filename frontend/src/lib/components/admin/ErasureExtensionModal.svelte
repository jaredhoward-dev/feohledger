<script lang="ts">
	// An admin's extension of the time to answer a deferred erasure (GDPR Art.
	// 12(3), decisions §867). The caller owns the request; this owns the two
	// fields and says what the person is told. That depends on who asked: their
	// own request emails them the date and the reason (§874), the workspace's
	// tells them nothing, so the copy states that one case.
	import Modal from '#lib/components/ui/Modal.svelte';
	import RowAction from '#lib/components/ui/RowAction.svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { extensionReady, type ExtensionWindow } from '#lib/types/privacy.ts';
	import { OVERRIDE_REASON_MIN } from '#lib/utils/overrideReason.ts';
	import { formatDate } from '#lib/utils/time.ts';

	interface Props {
		open: boolean;
		/** The dates an extension may set, and the day to tell the person by. */
		window: ExtensionWindow | null;
		/** The person asked for this themselves, so they are emailed about it. */
		ownRequest: boolean;
		/** Which request it is, for the confirm button's accessible name. */
		subjectName: string;
		busy?: boolean;
		reason: string;
		due: string;
		onconfirm: () => void;
		onclose: () => void;
	}

	let {
		open,
		window,
		ownRequest,
		subjectName,
		busy = false,
		reason = $bindable(),
		due = $bindable(),
		onconfirm,
		onclose
	}: Props = $props();

	const uid = $props.id();
	const ready = $derived(window !== null && extensionReady(reason, due, window));
</script>

<Modal
	{open}
	ariaLabel={m('admin.privacy.extension.title')}
	width="md"
	onclose={() => {
		if (!busy) onclose();
	}}
>
	{#if window}
		<h2>{m('admin.privacy.extension.title')}</h2>
		<p class="body">
			{m(ownRequest ? 'admin.privacy.extension.bodyOwn' : 'admin.privacy.extension.bodyWorkspace', {
				date: formatDate(window.tellBy)
			})}
		</p>
		<form
			onsubmit={(e) => {
				e.preventDefault();
				if (ready && !busy) onconfirm();
			}}
		>
			<label for="extension-due-{uid}">{m('admin.privacy.extension.due')}</label>
			<input
				id="extension-due-{uid}"
				type="date"
				data-testid="erasure-extension-due"
				min={window.from}
				max={window.to}
				bind:value={due}
				aria-describedby="extension-range-{uid}"
				required
				disabled={busy}
			/>
			<p class="range" id="extension-range-{uid}">
				{m('admin.privacy.extension.range', {
					from: formatDate(window.from),
					to: formatDate(window.to),
					tellBy: formatDate(window.tellBy)
				})}
			</p>
			<label for="extension-reason-{uid}">
				{m(ownRequest ? 'admin.privacy.extension.reasonOwn' : 'admin.privacy.extension.reasonWorkspace')}
			</label>
			<textarea
				id="extension-reason-{uid}"
				data-testid="erasure-extension-reason"
				bind:value={reason}
				rows="3"
				minlength={OVERRIDE_REASON_MIN}
				maxlength="500"
				aria-describedby="extension-reason-hint-{uid}"
				required
				disabled={busy}
			></textarea>
			<p class="range" id="extension-reason-hint-{uid}">
				{m('admin.privacy.override.reasonHint', { n: OVERRIDE_REASON_MIN })}
			</p>
			<div class="modal-footer">
				<button type="button" class="btn-cancel" onclick={onclose} disabled={busy}>
					{m('common.cancel')}
				</button>
				<RowAction
					variant="accent"
					type="submit"
					ariaLabel={m('common.rowActionAria', {
						action: m('admin.privacy.extension.confirm'),
						name: subjectName
					})}
					disabled={!ready || busy}
				>
					{m('admin.privacy.extension.confirm')}
				</RowAction>
			</div>
		</form>
	{/if}
</Modal>

<style>
	.body {
		margin: 0 0 1rem;
		font-size: 0.85rem;
	}

	label {
		display: block;
		font-weight: 600;
		margin-bottom: 0.35rem;
	}

	.range {
		margin: 0.35rem 0 1rem;
		color: var(--text-muted);
		font-size: 0.8rem;
	}

	textarea {
		width: 100%;
		resize: vertical;
	}
</style>
