/**
 * Take the reader to an element a toast points at: scroll it into view, move
 * keyboard focus onto it and mark it until focus leaves.
 *
 * A toast's "Show" action uses this (`ui/Toast.svelte`, `docs/ui-patterns.md`
 * § Toast actions), so a message such as "Extraction failed" takes the reader
 * to the activity entry instead of telling them to go and find it.
 *
 * - The element takes focus even if it is not a control: it gets
 *   `tabindex="-1"` (focusable by script, never a Tab stop), so a screen
 *   reader reads it and the next Tab continues from there (WCAG 2.4.3).
 * - The scroll is instant, like every focus scroll here (`legal/smoothJump.ts`
 *   explains why smooth focus scrolling races), and centred, so the entry is
 *   not left under a sticky header or the toast stack.
 * - `data-revealed` draws the accent ring (`app.css`) whatever the input
 *   modality: `:focus-visible` is not shown after a mouse click on the toast's
 *   button, and a pointer user needs to see where they were taken too. It is
 *   taken off when focus leaves.
 */
export const REVEALED_ATTR = 'data-revealed';

export function revealElement(el: HTMLElement): void {
	if (!el.hasAttribute('tabindex')) el.setAttribute('tabindex', '-1');
	el.scrollIntoView({ block: 'center' });
	el.focus({ preventScroll: true });
	el.setAttribute(REVEALED_ATTR, '');
	el.addEventListener('blur', () => el.removeAttribute(REVEALED_ATTR), { once: true });
}
