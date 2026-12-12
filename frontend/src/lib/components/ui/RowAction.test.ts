import { readFileSync } from 'node:fs';
import { createRawSnippet } from 'svelte';
import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';

import RowAction from './RowAction.svelte';

/**
 * `busy` is the in-flight state of a row action's own request. It must mark
 * the button `aria-busy` and `aria-disabled` (not native `disabled`, which
 * would drop the keyboard user's focus) and must stay absent when not set, so
 * every existing call site renders exactly as before. The click swallowing is
 * covered end to end by `tests-e2e/admin/api-keys.spec.ts`.
 */

const label = createRawSnippet(() => ({ render: () => '<span>Confirm</span>' }));

function button(props: Record<string, unknown>): string {
	const html = render(RowAction, { props: { children: label, ...props } }).body;
	const open = html.match(/<(button|a)\b[^>]*>/);
	if (!open) throw new Error(`no control rendered: ${html}`);
	return open[0];
}

describe('RowAction busy', () => {
	it('marks a busy button aria-busy and aria-disabled, not natively disabled', () => {
		const tag = button({ variant: 'danger', armed: true, busy: true });
		expect(tag).toMatch(/aria-busy="true"/);
		expect(tag).toMatch(/aria-disabled="true"/);
		expect(tag).toMatch(/\bbusy\b/);
		expect(tag).not.toMatch(/\sdisabled(=|\s|>)/);
	});

	it('renders no busy attributes when busy is omitted', () => {
		const tag = button({ variant: 'danger', armed: true });
		expect(tag).not.toMatch(/aria-busy/);
		expect(tag).not.toMatch(/aria-disabled/);
	});

	it('still renders native disabled from the disabled prop', () => {
		expect(button({ disabled: true })).toMatch(/\sdisabled(=""|\s|>)/);
	});

	it('ignores busy on the link form', () => {
		const tag = button({ href: '/admin', busy: true });
		expect(tag.startsWith('<a')).toBe(true);
		expect(tag).not.toMatch(/aria-busy/);
	});
});

describe('RowAction reason', () => {
	function html(props: Record<string, unknown>): string {
		return render(RowAction, { props: { children: label, ...props } }).body;
	}

	it('renders the reason above the button and points aria-describedby at it', () => {
		const out = html({ disabled: true, reason: 'A colleague must approve this.', reasonId: 'why-1' });
		const note = out.indexOf('id="why-1"');
		const btn = out.indexOf('<button');
		expect(note).toBeGreaterThanOrEqual(0);
		expect(note).toBeLessThan(btn);
		expect(out).toContain('A colleague must approve this.');
		expect(button({ disabled: true, reason: 'x', reasonId: 'why-1' })).toMatch(
			/aria-describedby="why-1"/
		);
	});

	it('generates a note id when none is given, and keeps an explicit describedby', () => {
		const out = html({ disabled: true, reason: 'x', describedby: 'other' });
		const id = out.match(/<span[^>]*\bid="([^"]+)"/)?.[1];
		expect(id).toBeTruthy();
		// Read from the same render: a second render may mint a different id.
		const tag = out.match(/<button\b[^>]*>/)?.[0] ?? '';
		expect(tag).toContain(`aria-describedby="${id} other"`);
	});

	it('renders no note and no describedby without a reason', () => {
		const out = html({ disabled: true });
		expect(out).not.toContain('refusal-note');
		expect(button({ disabled: true })).not.toMatch(/aria-describedby/);
	});
});

describe('RowAction trash (the quiet delete, decisions §789)', () => {
	function html(props: Record<string, unknown>): string {
		return render(RowAction, { props: { children: label, ...props } }).body;
	}
	const named = { variant: 'danger', trash: true, ariaLabel: 'Delete for INV-20419' };

	it('renders only the icon at rest, named by its row-specific aria-label', () => {
		const out = html(named);
		const tag = button(named);
		expect(out).toMatch(/<svg[^>]*class="trash-icon[^"]*"[^>]*aria-hidden="true"/);
		expect(out).not.toContain('Confirm');
		expect(tag).toContain('aria-label="Delete for INV-20419"');
		// The icon-only square: a 30×28 target, above WCAG 2.5.8's 24×24.
		expect(tag).toMatch(/\bicon\b/);
		expect(tag).toMatch(/\btrash\b/);
	});

	it('widens to its label once armed (the icon drops, so §773 widths hold)', () => {
		const out = html({ ...named, armed: true });
		expect(out).not.toContain('trash-icon');
		expect(out).toContain('Confirm');
		const tag = button({ ...named, armed: true });
		expect(tag).toMatch(/\barmed\b/);
		expect(tag).not.toMatch(/\bicon\b/);
	});

	it('keeps the label and the busy contract while its request runs', () => {
		const out = html({ ...named, armed: true, busy: true });
		expect(out).toContain('Confirm');
		const tag = button({ ...named, armed: true, busy: true });
		expect(tag).toMatch(/aria-busy="true"/);
		expect(tag).toMatch(/aria-disabled="true"/);
	});

	it('keeps the refusal note wired to aria-describedby', () => {
		const out = html({ ...named, disabled: true, reason: 'Posted invoices stay.', reasonId: 'why-t' });
		expect(out).toContain('Posted invoices stay.');
		expect(button({ ...named, disabled: true, reason: 'x', reasonId: 'why-t' })).toMatch(
			/aria-describedby="why-t"/
		);
	});

	it('draws no icon on a non-delete danger action (Void, Revoke…), which keeps its text', () => {
		const out = html({ variant: 'danger' });
		expect(out).not.toContain('trash-icon');
		expect(out).toContain('Confirm');
		expect(button({ variant: 'danger' })).toMatch(/variant-danger/);
	});
});

describe('RowAction quiet danger style', () => {
	// The style itself lives in the component's <style>; pin the rules the
	// direction depends on so a later edit cannot quietly bring the box back.
	const source = readFileSync(new URL('./RowAction.svelte', import.meta.url), 'utf8');

	it('has no border or fill at rest', () => {
		expect(source).toMatch(
			/\.row-action\.variant-danger \{\s*border-color: transparent;\s*background: transparent;/
		);
	});

	it('turns red on keyboard focus as well as on hover', () => {
		expect(source).toMatch(
			/\.row-action\.variant-danger:hover:not\(:disabled\):not\(\.busy\),\s*\.row-action\.variant-danger:focus-visible \{[^}]*color: var\(--danger\)/
		);
	});

	it('never lets the icon be the click target (arming removes it, and a click-outside handler would then un-arm)', () => {
		expect(source).toMatch(/\.trash-icon \{[^}]*pointer-events: none;/);
	});

	it('requires an aria-label when trash is set (a type error otherwise)', () => {
		expect(source).toMatch(/\{ trash: true; ariaLabel: string \}/);
	});
});
