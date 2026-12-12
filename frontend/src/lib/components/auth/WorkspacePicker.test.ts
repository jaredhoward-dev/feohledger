import { render } from 'svelte/server';
import { describe, expect, it, vi } from 'vitest';

// The i18n store reads `$app/env`, which has no module outside SvelteKit.
vi.mock('$app/env', () => ({ browser: false }));

import WorkspacePicker from './WorkspacePicker.svelte';

/**
 * The accessible name of each picker link, computed the way accname does for
 * a link with no `aria-label` / `title` and only inline text children (`<bdi>`,
 * `<span>`): its text content, whitespace collapsed and trimmed. That is the
 * name Playwright's `getByRole('link', { name })` matches, so the e2e
 * assertion in `tests-e2e/auth/workspace-switcher.spec.ts` is checked here
 * without a browser.
 */
/**
 * The text of a rendered fragment: comments and tags removed, repeated until
 * nothing changes, so a removal that joins two fragments into a new tag or
 * comment is removed too.
 */
function textContent(html: string): string {
	let previous: string;
	let text = html;
	do {
		previous = text;
		text = text.replace(/<!--[\s\S]*?-->/g, '').replace(/<[^>]*>/g, '');
	} while (text !== previous);
	return text;
}

function linkNames(html: string): string[] {
	const list = html.match(/<ul class="workspace-picker[^"]*"[^>]*>([\s\S]*?)<\/ul>/)?.[1] ?? '';
	return [...list.matchAll(/<a\b([^>]*)>([\s\S]*?)<\/a>/g)].map(([, attrs, inner]) => {
		expect(attrs).not.toMatch(/aria-label|title=/);
		return textContent(inner)
			.replace(/&amp;/g, '&')
			.replace(/\s+/g, ' ')
			.trim();
	});
}

describe('WorkspacePicker', () => {
	it("names each link by the workspace's name, then its address in brackets", () => {
		const { body } = render(WorkspacePicker, {
			props: {
				workspaces: [
					{ name: 'Acme Corp', sign_in_url: 'http://acme.localhost:7777/login?resume=1' },
					{ name: 'Globex', sign_in_url: 'https://globex.example.com/login?resume=1' }
				],
				lookupUrl: null
			}
		});
		const names = linkNames(body);
		expect(names).toEqual(['Acme Corp (acme.localhost:7777)', 'Globex (globex.example.com)']);
		// The e2e assertion's exact pattern (decisions §809).
		expect(names[0]).toMatch(/^Acme Corp \(.+\)$/);
	});

	it('isolates the typed name so it cannot reorder the address', () => {
		const { body } = render(WorkspacePicker, {
			props: {
				workspaces: [{ name: 'אקמה', sign_in_url: 'https://acme.example.com/login' }],
				lookupUrl: null
			}
		});
		expect(body).toMatch(/<bdi>אקמה<\/bdi>/);
		expect(linkNames(body)).toEqual(['אקמה (acme.example.com)']);
	});
});
