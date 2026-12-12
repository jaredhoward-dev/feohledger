<script lang="ts">
	import type { Snippet } from 'svelte';
	import RefusalNote from './RefusalNote.svelte';

	type Variant = 'default' | 'accent' | 'success' | 'danger';

	type Common = {
		/** Color treatment. `default` = neutral border, accent on hover.
		 *  `accent` / `success` = colored border + matching text. `danger` is
		 *  the QUIET destructive style (decisions §789): no box at rest, muted
		 *  text, red on hover and keyboard focus, a red tint once armed. */
		variant?: Variant;
		/** When true, applies a red "armed" tint — used for two-step destructive
		 *  confirmation (one click arms, second click commits). */
		armed?: boolean;
		/** When true, renders a tighter padded square — for icon-only buttons. */
		icon?: boolean;
		disabled?: boolean;
		/** The action's own request is in flight. The button refuses further
		 *  clicks and announces `aria-busy`, so an armed confirm cannot send its
		 *  request twice. Spelled `aria-disabled` rather than `disabled` so a
		 *  keyboard user who just pressed it keeps focus (a natively disabled
		 *  button drops focus to `<body>`). Ignored for the `href` form. */
		busy?: boolean;
		title?: string;
		ariaLabel?: string;
		/** Id of an element describing the action — e.g. why a disabled action
		 *  is disabled, so a screen reader hears the reason, not just "dimmed". */
		describedby?: string;
		/** Why the action is refused, when the reader can act on it (a
		 *  verdict's `refusalText`). Non-empty renders a `RefusalNote` on its
		 *  own line above the button and adds it to `aria-describedby`; pair it
		 *  with `disabled` (frontend/docs/ui-patterns.md § Whether to offer an
		 *  action). Ignored for the `href` form. */
		reason?: string;
		/** Id for the reason note (defaults to a generated one) — set it when a
		 *  test or another control needs to find the note. */
		reasonId?: string;
		/** When set, renders as an `<a>` for client-side navigation. */
		href?: string;
		/** Click handler. */
		onclick?: (e: MouseEvent) => void;
		/** Button type for non-link form contexts. */
		type?: 'button' | 'submit';
		children: Snippet;
	};

	/**
	 * `trash` turns a destructive row action that DELETES or REMOVES the row's
	 * record into a quiet trash icon at rest; it widens to its label
	 * ("Confirm", or the busy label) once armed or busy. The armed form is
	 * exactly today's armed button, icon dropped, so the action column keeps
	 * the width §773 sized for de "Bestätigen". With no visible
	 * text at rest the icon needs a name, so `ariaLabel` is required here — the
	 * row-specific `common.rowActionAria` ("Delete for INV-20419").
	 * Actions that are not deletes (Revoke, Void, Detach…) keep their text
	 * label in the quiet danger style instead (frontend/docs/ui-patterns.md
	 * § Row actions).
	 */
	type Props = Common & ({ trash?: false } | { trash: true; ariaLabel: string });

	let {
		variant = 'default',
		armed = false,
		icon = false,
		trash = false,
		disabled = false,
		busy = false,
		title,
		ariaLabel,
		describedby,
		reason,
		reasonId,
		href,
		onclick,
		type = 'button',
		children,
	}: Props = $props();

	const uid = $props.id();
	const noteId = $derived(reasonId ?? `${uid}-reason`);
	const describedbyIds = $derived(
		[reason ? noteId : null, describedby ?? null].filter(Boolean).join(' ') || null
	);

	// At rest a trash action shows only its icon; armed or busy it shows
	// its label instead, so "Confirm" is spelled out before the second click.
	const iconOnly = $derived(trash && !armed && !busy);

	function handleClick(e: MouseEvent) {
		if (busy) {
			// Swallow it whole: a row action's click usually also opens or
			// un-arms something further up the tree.
			e.preventDefault();
			e.stopPropagation();
			return;
		}
		onclick?.(e);
	}
</script>

{#if href}
	<a
		class="row-action"
		class:variant-accent={variant === 'accent'}
		class:variant-success={variant === 'success'}
		class:variant-danger={variant === 'danger'}
		class:armed
		class:icon
		{href}
		title={title ?? null}
		aria-label={ariaLabel ?? null}
	>
		{@render children()}
	</a>
{:else}
	{#if reason}<RefusalNote id={noteId} {reason} />{/if}
	<button
		class="row-action"
		class:variant-accent={variant === 'accent'}
		class:variant-success={variant === 'success'}
		class:variant-danger={variant === 'danger'}
		class:armed
		class:icon={icon || iconOnly}
		class:trash
		class:busy
		{type}
		{disabled}
		onclick={handleClick}
		title={title ?? null}
		aria-label={ariaLabel ?? null}
		aria-describedby={describedbyIds}
		aria-disabled={busy || null}
		aria-busy={busy || null}
	>
		{#if iconOnly}
			<svg
				class="trash-icon"
				width="15"
				height="15"
				viewBox="0 0 24 24"
				fill="none"
				stroke="currentColor"
				stroke-width="2"
				stroke-linecap="round"
				stroke-linejoin="round"
				aria-hidden="true"
				focusable="false"
			>
				<polyline points="3 6 5 6 21 6" />
				<path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6" />
				<path d="M10 11v6M14 11v6" />
				<path d="M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2" />
			</svg>
		{:else}
			{@render children()}
		{/if}
	</button>
{/if}

<style>
	.row-action {
		padding: 4px 12px;
		border-radius: 4px;
		border: 1px solid var(--border);
		background: var(--surface);
		color: var(--text-muted);
		font-size: 0.8rem;
		cursor: pointer;
		font-family: inherit;
		text-decoration: none;
		display: inline-flex;
		align-items: center;
		justify-content: center;
		gap: 4px;
		line-height: 1.2;
		white-space: nowrap;
		transition:
			border-color 0.15s,
			color 0.15s,
			background 0.15s;
	}

	.row-action.icon {
		padding: 0;
		width: 30px;
		height: 28px;
	}

	.row-action:hover:not(:disabled):not(.busy) {
		border-color: var(--accent);
		color: var(--accent);
	}

	/* --- accent: persistent accent border, accent-tinted hover */
	.row-action.variant-accent {
		border-color: var(--accent);
		color: var(--accent);
	}

	.row-action.variant-accent:hover:not(:disabled) {
		background: color-mix(in srgb, var(--accent) 8%, transparent);
	}

	/* --- success: green border + text */
	.row-action.variant-success {
		border-color: var(--success);
		color: var(--success);
	}

	.row-action.variant-success:hover:not(:disabled) {
		background: color-mix(in srgb, var(--success) 10%, transparent);
	}

	/* --- danger: the QUIET destructive style (decisions §789). No box at
	   rest, so a table of rows reads as data until the pointer or the
	   keyboard reaches the control; --text-muted on --surface clears 4.5:1 in
	   both themes (app.css), so the label / icon stays legible. Red on hover
	   AND on :focus-visible (the global focus ring still draws), armed = a
	   red tint with its border back. */
	.row-action.variant-danger {
		border-color: transparent;
		background: transparent;
	}

	.row-action.variant-danger:hover:not(:disabled):not(.busy),
	.row-action.variant-danger:focus-visible {
		border-color: transparent;
		color: var(--danger);
	}

	/* A trash icon at rest is a 30×28 target — above WCAG 2.5.8's 24×24. */
	.row-action.trash.icon {
		width: 30px;
		height: 28px;
	}

	/* The icon is never the click target. Arming swaps it out for the label, so
	   a page's click-outside handler (which un-arms on a click whose target is
	   not inside `.row-action`) would otherwise see a node already removed from
	   the document and un-arm the button its own click just armed. */
	.trash-icon {
		flex: none;
		pointer-events: none;
	}

	.row-action.variant-danger.armed,
	.row-action.variant-danger.armed:hover:not(:disabled),
	.row-action.variant-danger.armed:focus-visible {
		border-color: var(--danger);
		background: color-mix(in srgb, var(--danger) 10%, transparent);
		color: var(--danger);
	}

	.row-action:disabled {
		opacity: 0.6;
		cursor: not-allowed;
	}

	.row-action.busy {
		opacity: 0.6;
		cursor: progress;
	}
</style>
