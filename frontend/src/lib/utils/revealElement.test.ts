import { describe, expect, it, vi } from 'vitest';

import { REVEALED_ATTR, revealElement } from './revealElement.ts';

/** A minimal element: attributes, focus, scroll and one-shot listeners. */
function fakeElement(attrs: Record<string, string> = {}) {
	const attributes = new Map(Object.entries(attrs));
	const listeners = new Map<string, () => void>();
	return {
		attributes,
		listeners,
		hasAttribute: (n: string) => attributes.has(n),
		setAttribute: (n: string, v: string) => void attributes.set(n, v),
		removeAttribute: (n: string) => void attributes.delete(n),
		scrollIntoView: vi.fn(),
		focus: vi.fn(),
		addEventListener: (type: string, fn: () => void) => void listeners.set(type, fn)
	};
}

describe('revealElement', () => {
	it('makes a non-control focusable by script only, scrolls it to centre, focuses it', () => {
		const el = fakeElement();
		revealElement(el as unknown as HTMLElement);
		expect(el.attributes.get('tabindex')).toBe('-1');
		expect(el.scrollIntoView).toHaveBeenCalledWith({ block: 'center' });
		expect(el.focus).toHaveBeenCalledWith({ preventScroll: true });
	});

	it('keeps an existing tabindex', () => {
		const el = fakeElement({ tabindex: '0' });
		revealElement(el as unknown as HTMLElement);
		expect(el.attributes.get('tabindex')).toBe('0');
	});

	it('marks the element until focus leaves it', () => {
		const el = fakeElement();
		revealElement(el as unknown as HTMLElement);
		expect(el.attributes.has(REVEALED_ATTR)).toBe(true);
		el.listeners.get('blur')!();
		expect(el.attributes.has(REVEALED_ATTR)).toBe(false);
	});
});
