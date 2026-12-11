<script lang="ts">
	/**
	 * The warning before the signed-in session ends, mounted once in the root
	 * layout and driven by `#lib/stores/sessionKeeper.svelte.ts` (decisions §681).
	 *
	 * Two kinds:
	 * - `idle` — nobody has used the page for most of the idle window. "Stay
	 *   signed in" renews the session (it is the safe answer, so it takes focus
	 *   and is what Escape and a backdrop click mean); "Sign out" is the ordinary
	 *   logout. WCAG 2.2.1: the user is warned two minutes ahead and extends the
	 *   time with one action.
	 * - `final` — the session reaches a limit no renewal moves (the absolute
	 *   limit, or the workspace's sign-in rules changed). Nothing to extend, so
	 *   the warning says when it ends and that signing in again returns here.
	 *
	 * The employee app mounts it with its defaults; the supplier portal passes
	 * its own keeper and sign-out (`portalSessionKeeper`, decisions §780).
	 *
	 * The countdown is drawn every second but hidden from assistive technology:
	 * a live region ticking each second would talk over the user. The sentence
	 * read out names the time remaining when the dialog opens.
	 */
	import Modal from '#lib/components/ui/Modal.svelte';
	import { auth } from '#lib/stores/auth.svelte.ts';
	import { sessionKeeper, type SessionKeeper } from '#lib/stores/sessionKeeper.svelte.ts';
	import { formatCountdown } from '#lib/utils/sessionClock.ts';
	import { m } from '#lib/i18n/store.svelte.ts';

	let {
		keeper = sessionKeeper,
		onSignOut = () => auth.logout()
	}: {
		/** The keeper driving the warning; the employee app's by default. */
		keeper?: SessionKeeper;
		/** "Sign out" on the idle warning; the employee logout by default. */
		onSignOut?: () => unknown;
	} = $props();

	let now = $state(Date.now());
	const warning = $derived(keeper.warning);

	$effect(() => {
		if (!warning) return;
		now = Date.now();
		const timer = setInterval(() => (now = Date.now()), 1000);
		return () => clearInterval(timer);
	});

	const countdown = $derived(warning ? formatCountdown(warning.endsAtMs, now) : '');
	// The sentence names the remaining time as of opening (minutes, rounded up),
	// so a screen reader hears it once rather than every second.
	const minutesLeft = $derived(
		warning ? Math.max(1, Math.ceil((warning.endsAtMs - Date.now()) / 60_000)) : 0
	);
</script>

<Modal
	open={warning?.kind === 'idle'}
	ariaLabel={m('common.session.idleTitle')}
	title={m('common.session.idleTitle')}
	width="sm"
	onclose={() => keeper.staySignedIn()}
>
	<p class="modal-hint" data-testid="session-expiry-body">
		{m('common.session.idleBody', { minutes: minutesLeft })}
	</p>
	<p class="countdown" aria-hidden="true" data-testid="session-expiry-countdown">{countdown}</p>
	{#if keeper.renewError}
		<p class="renew-error" role="alert">{m('common.session.renewFailed')}</p>
	{/if}
	<div class="modal-footer">
		<button type="button" class="btn-cancel" onclick={() => onSignOut()}>
			{m('common.session.signOut')}
		</button>
		<button
			type="button"
			class="btn-primary"
			data-autofocus
			disabled={keeper.renewing}
			onclick={() => keeper.staySignedIn()}
		>
			{m('common.session.stay')}
		</button>
	</div>
</Modal>

<Modal
	open={warning?.kind === 'final'}
	ariaLabel={m('common.session.finalTitle')}
	title={m('common.session.finalTitle')}
	width="sm"
	onclose={() => keeper.acknowledgeFinal()}
>
	<p class="modal-hint" data-testid="session-expiry-body">
		{m('common.session.finalBody', { minutes: minutesLeft })}
	</p>
	<p class="countdown" aria-hidden="true" data-testid="session-expiry-countdown">{countdown}</p>
	<div class="modal-footer">
		<button
			type="button"
			class="btn-primary"
			data-autofocus
			onclick={() => keeper.acknowledgeFinal()}
		>
			{m('common.session.ok')}
		</button>
	</div>
</Modal>

<style>
	.countdown {
		font-size: 1.5rem;
		font-variant-numeric: tabular-nums;
		font-weight: 600;
		margin: 0.5rem 0 1rem;
	}

	.renew-error {
		color: var(--danger);
		margin: 0 0 1rem;
	}
</style>
