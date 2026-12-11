import { expect, test, type Locator } from '@playwright/test';

/**
 * Asserts that a control a person must press is usable at the viewport the
 * test runs in: it is visible, it is inside the viewport once scrolled to, and
 * nothing is drawn over its centre.
 *
 * Playwright's own click already refuses a covered element — but as a timeout,
 * after retrying for the whole action window, with the overlapping element
 * named only deep in the log. The production sandbox run of 2026-12-06 found
 * exactly that shape (F10: on a 390 px phone the PDF preview sat over the
 * invoice form, so Save and Approve could not be reached), and the one desktop
 * viewport the suite ran at never saw it. The journey (`journeys/`) runs at a
 * phone and a laptop width (`playwright.config.ts`, projects `phone` and
 * `laptop`) and calls this on the key control of each step, so a layout
 * regression reads as "Save is covered by div.pdf-preview at 390×844", on the
 * step where the customer meets it, instead of a click that timed out.
 *
 * Covered means: `document.elementFromPoint` at the control's centre is neither
 * the control nor one of its descendants. A control the user must scroll to is
 * fine (it is scrolled into view first, as a click would); one that stays out
 * of the viewport after that, or has no box at all, is not.
 */
export async function expectUsable(locator: Locator, name: string): Promise<void> {
	const page = locator.page();
	const viewport = page.viewportSize();
	const where = viewport
		? `${viewport.width}×${viewport.height} (${test.info().project.name})`
		: test.info().project.name;

	await expect(locator, `${name} is visible at ${where}`).toBeVisible();
	await locator.scrollIntoViewIfNeeded();
	await expect(locator, `${name} is in the viewport at ${where}`).toBeInViewport();

	await expect
		.poll(
			() =>
				locator.evaluate((node) => {
					const box = node.getBoundingClientRect();
					const x = box.left + box.width / 2;
					const y = box.top + box.height / 2;
					const hit = document.elementFromPoint(x, y);
					if (hit === null) return 'nothing (the centre is outside the viewport)';
					if (hit === node || node.contains(hit)) return '';
					const id = hit.id ? `#${hit.id}` : '';
					const cls = hit.className && typeof hit.className === 'string'
						? '.' + hit.className.trim().split(/\s+/).slice(0, 3).join('.')
						: '';
					const testId = hit.getAttribute('data-testid');
					return `${hit.tagName.toLowerCase()}${id}${cls}${testId ? `[data-testid="${testId}"]` : ''}`;
				}),
			{ message: `${name} is covered at ${where}` }
		)
		.toBe('');
}
