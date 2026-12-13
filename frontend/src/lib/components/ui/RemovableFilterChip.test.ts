import { readFileSync } from 'node:fs';
import { render } from 'svelte/server';
import { describe, expect, it, vi } from 'vitest';

vi.mock('#lib/i18n/store.svelte.ts', async () => {
	const { en } = await import('#lib/i18n/locales/en.ts');
	const { interpolate } = await import('#lib/i18n/interpolate.ts');
	return {
		m: (key: string, params?: Record<string, string | number>) =>
			interpolate((en as Record<string, string>)[key] ?? key, params, 'en'),
	};
});

import RemovableFilterChip from './RemovableFilterChip.svelte';
import { returnFocusAfterClear, type FocusableLike } from './removableFilterChip.ts';

/**
 * The `?held_by=` chip was hand-copied on seven pages, each a toggle-shaped
 * `aria-pressed="true"` button that only ever cleared, and whose removal
 * dropped focus to `<body>`. One component now; these pin its contract and
 * that no page went back to the copy.
 */

function chip(props: Record<string, unknown>): string {
	const html = render(RemovableFilterChip, {
		props: { label: 'Held by this person', onclear: () => {}, ...props },
	}).body;
	const open = html.match(/<button\b[^>]*>/);
	if (!open) throw new Error(`no button rendered: ${html}`);
	return open[0];
}

describe('RemovableFilterChip', () => {
	it('is not a toggle: no aria-pressed', () => {
		expect(chip({})).not.toMatch(/aria-pressed/);
	});

	it('names what pressing it does and keeps the visible label in that name', () => {
		const tag = chip({ testId: 'held-by-filter' });
		expect(tag).toMatch(/aria-label="Clear filter: Held by this person"/);
		expect(tag).toMatch(/data-testid="held-by-filter"/);
		expect(tag).toMatch(/type="button"/);
	});
});

function fakeElement(tabIndex: number, attrs: Record<string, string> = {}) {
	const el: FocusableLike & { attrs: Record<string, string> } = {
		tabIndex,
		attrs,
		hasAttribute: (n) => n in el.attrs,
		setAttribute: (n, v) => {
			el.attrs[n] = v;
		},
		focus: vi.fn(),
	};
	return el;
}

describe('returnFocusAfterClear', () => {
	it('focuses the page-supplied target', () => {
		const target = fakeElement(0);
		const fallback = vi.fn(() => fakeElement(-1));
		expect(returnFocusAfterClear(target, fallback)).toBe(target);
		expect(target.focus).toHaveBeenCalledOnce();
		expect(fallback).not.toHaveBeenCalled();
		expect(target.attrs).toEqual({});
	});

	it('falls back to the heading and makes it programmatically focusable', () => {
		const heading = fakeElement(-1);
		expect(returnFocusAfterClear(null, () => heading)).toBe(heading);
		expect(heading.attrs.tabindex).toBe('-1');
		expect(heading.focus).toHaveBeenCalledOnce();
	});

	it('leaves an explicit tabindex alone', () => {
		const el = fakeElement(-1, { tabindex: '-1' });
		returnFocusAfterClear(el, () => null);
		expect(el.attrs).toEqual({ tabindex: '-1' });
	});

	it('does nothing when there is nowhere to go', () => {
		expect(returnFocusAfterClear(undefined, () => null)).toBeNull();
	});
});

describe('adoption', () => {
	const PAGES = [
		'workflows',
		'intake',
		'requisitions',
		'recurring',
		'exceptions',
		'invoices',
		'payments',
	];

	it.each(PAGES)('%s renders the held_by chip through the shared component', (page) => {
		const src = readFileSync(new URL(`../../../routes/${page}/+page.svelte`, import.meta.url), 'utf8');
		expect(src).toMatch(/<RemovableFilterChip[\s\S]*?testId="held-by-filter"/);
		expect(src).not.toMatch(/data-testid="held-by-filter"/);
	});
});
