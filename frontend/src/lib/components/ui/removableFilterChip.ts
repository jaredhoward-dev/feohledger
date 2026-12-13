/**
 * Where focus goes once a `RemovableFilterChip` has removed itself.
 *
 * Clearing the filter unmounts the chip, and a removed focused element drops
 * the keyboard user's focus to `<body>` — the next Tab starts from the top of
 * the page (WCAG 2.4.3 Focus Order). So the chip hands focus on: to the
 * element its page names, else the page's `<h1>` (every page renders one via
 * `PageHeader`). A target that is not focusable by itself (a heading, a
 * container) gets `tabindex="-1"` so it can take programmatic focus without
 * joining the Tab order.
 *
 * Kept apart from the component so the node-environment vitest can drive it
 * with a fake element.
 */
export interface FocusableLike {
	tabIndex: number;
	hasAttribute(name: string): boolean;
	setAttribute(name: string, value: string): void;
	focus(options?: { preventScroll?: boolean }): void;
}

export function returnFocusAfterClear(
	target: FocusableLike | null | undefined,
	fallback: () => FocusableLike | null | undefined
): FocusableLike | null {
	const el = target ?? fallback() ?? null;
	if (!el) return null;
	if (el.tabIndex < 0 && !el.hasAttribute('tabindex')) el.setAttribute('tabindex', '-1');
	el.focus({ preventScroll: true });
	return el;
}
