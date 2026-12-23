<script lang="ts" generics="C">
	/**
	 * A dialog whose component is fetched when it is opened, so a page does not
	 * download the dialogs most visits never open:
	 *
	 *   {#if showCreate}
	 *     <LazyDialog load={createModal} title={m('…')} onclose={…}>
	 *       {#snippet children(CreateModal)}<CreateModal … />{/snippet}
	 *     </LazyDialog>
	 *   {/if}
	 *
	 * where `createModal` is `() => import('…/CreateModal.svelte')`. The dialog
	 * brings its own `ui/Modal`; this renders only the wait and the failure:
	 *
	 * - **On its way:** a floating loading line, out of the page's flow so
	 *   nothing moves, shown only once the wait is long enough to notice. It is
	 *   not a `Modal`: focus must still be on the button that opened the dialog
	 *   when the real one mounts, because that is where its focus trap returns
	 *   focus on close (WCAG 2.4.3).
	 * - **Did not arrive** (offline, or a deploy replaced the chunk): a dialog
	 *   that says so, with Retry and Escape, never a button that does nothing.
	 *   The first Retry fetches again. A second reloads the page: a chunk a
	 *   deploy replaced is only found by the new build, and some browsers
	 *   remember a failed module fetch until the document goes.
	 */
	import type { Snippet } from 'svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
	import LoadError from './LoadError.svelte';
	import LoadingState from './LoadingState.svelte';
	import Modal from './Modal.svelte';

	let {
		load,
		title,
		onclose,
		children
	}: {
		/** Fetches the dialog's module; called on mount and again by Retry. */
		load: () => Promise<{ default: C }>;
		/** Names the failure dialog: the label of what was being opened. */
		title: string;
		onclose: () => void;
		/** Renders the dialog, given its component. */
		children: Snippet<[C]>;
	} = $props();

	let retried = $state.raw<Promise<{ default: C }> | null>(null);
	const chunk = $derived(retried ?? load());

	// The wait is stated only once it is long enough to notice.
	let slow = $state(false);
	$effect(() => {
		void chunk;
		slow = false;
		const timer = setTimeout(() => (slow = true), 250);
		return () => clearTimeout(timer);
	});

	function retry() {
		if (retried) window.location.reload();
		else retried = load();
	}
</script>

{#await chunk}
	{#if slow}
		<div class="pending"><LoadingState testId="lazy-dialog-loading" /></div>
	{/if}
{:then mod}
	{@render children(mod.default)}
{:catch}
	<Modal ariaLabel={title} {title} width="sm" {onclose}>
		<LoadError
			message={m('shell.accountLoad.errorBody')}
			onretry={retry}
			testId="lazy-dialog-error"
		/>
		<div class="modal-footer">
			<button type="button" class="btn-cancel" onclick={onclose}>{m('common.cancel')}</button>
		</div>
	</Modal>
{/await}

<style>
	.pending {
		position: fixed;
		top: 50%;
		left: 50%;
		translate: -50% -50%;
		z-index: 100;
		padding: 12px 20px;
		border: 1px solid var(--border);
		border-radius: var(--radius);
		background: var(--surface);
		box-shadow: var(--shadow-float);
	}
</style>
