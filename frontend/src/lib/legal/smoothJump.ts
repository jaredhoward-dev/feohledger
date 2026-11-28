/**
 * Smooth scrolling for ONE in-page jump, and for nothing else.
 *
 * The legal documents' contents list used to get its smoothness from
 * `scroll-behavior: smooth` on `html`. That also animated every scroll keyboard
 * focus causes, and at 320×720 — where the consent banner reserves ~460px of
 * `scroll-padding-bottom` (WCAG 2.4.11) — Tabbing onto a contents entry starts a
 * ~500ms focus scroll. Pressing Enter inside it raced two smooth scrolls, and
 * Chromium sometimes dropped the fragment jump and finished the focus scroll
 * instead: the URL said `#scope`, the section was a screen below
 * (`docs/known-issues.md`, decisions §609).
 *
 * So focus scrolling is instant, and a contents link calls this from its
 * `click` handler. It does not prevent the click: the browser's own fragment
 * navigation still runs (URL, history, `:target`, the sequential-focus
 * starting point all stay native). It only sets `scroll-behavior: smooth` on
 * the root for the click's default action — which runs synchronously after the
 * handler returns — and takes it off again once that scroll ends.
 *
 * Why not "navigate natively, then `scrollIntoView({behavior: 'smooth'})`":
 * with nothing smooth on the root the native jump is instant, so the section is
 * already in place and the smooth call has no distance left to animate.
 *
 * A reader who asked for less motion gets the instant jump, checked here and
 * by `app.css`'s reduced-motion rule (`scroll-behavior: auto !important`, which
 * also outranks the inline style this sets).
 */

/** The window surface this needs — a parameter so the unit test can fake it. */
export interface JumpWindow {
	matchMedia(query: string): { matches: boolean };
	addEventListener(type: 'scrollend', listener: () => void, options: { once: true }): void;
	removeEventListener(type: 'scrollend', listener: () => void): void;
	setTimeout(handler: () => void, ms: number): number;
	clearTimeout(id: number): void;
}

/**
 * How long the inline style may outlive the click when no `scrollend` arrives:
 * a jump to where the page already is scrolls nothing and fires none, and a
 * browser without `scrollend` (Safari before 18) never fires it. Comfortably
 * longer than a smooth scroll, which browsers cap well under a second.
 */
export const SMOOTH_JUMP_FALLBACK_MS = 1500;

export const REDUCED_MOTION_QUERY = '(prefers-reduced-motion: reduce)';

/**
 * Make the fragment navigation this click is about to perform scroll smoothly.
 * Returns whether it did (false under reduced motion).
 */
export function smoothNextFragmentJump(root: HTMLElement, win: JumpWindow): boolean {
	if (win.matchMedia(REDUCED_MOTION_QUERY).matches) return false;

	root.style.scrollBehavior = 'smooth';
	let timer = 0;
	const restore = () => {
		win.clearTimeout(timer);
		win.removeEventListener('scrollend', restore);
		root.style.removeProperty('scroll-behavior');
	};
	win.addEventListener('scrollend', restore, { once: true });
	timer = win.setTimeout(restore, SMOOTH_JUMP_FALLBACK_MS);
	return true;
}
