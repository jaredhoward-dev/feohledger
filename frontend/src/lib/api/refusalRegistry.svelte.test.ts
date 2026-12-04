// The lazy coded-refusal registry (`refusalRegistry.svelte.ts`): `null` until
// its chunk lands, the registry's own answer after, and kept out of the app
// shell's static imports — the reason it exists (web-bundle-budget.yml,
// 2026-12-04 entry).
import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import * as registry from './codedRefusals';
import * as codes from './refusalCodes';
import type { MessageKey } from '../i18n/messages';

// Each key as its own text: resolvedOnly() reads a key it gets back unchanged
// as "not loaded", so translate to something else.
const t = (key: MessageKey) => `<${key}>`;
const STALE = { code: codes.INVOICE_STALE_EDIT, message: 'stale', params: {} };

describe('refusalRegistry', () => {
	it('answers null until the registry is loaded, then what the registry answers', async () => {
		const lazy = await import('./refusalRegistry.svelte');
		expect(lazy.localizeApiDetail(STALE, t)).toBeNull();
		expect(lazy.codedRefusalText(codes.INVOICE_STALE_EDIT, {}, t)).toBeNull();

		await lazy.loadRefusalRegistry();
		const expected = registry.localizeApiDetail(STALE, t);
		expect(expected).not.toBeNull();
		expect(lazy.localizeApiDetail(STALE, t)).toBe(expected);
		expect(lazy.codedRefusalText(codes.INVOICE_STALE_EDIT, {}, t)).toBe(
			registry.codedRefusalText(codes.INVOICE_STALE_EDIT, {}, t)
		);
		// Loaded once: a second call shares the settled load.
		await expect(lazy.loadRefusalRegistry()).resolves.toBeUndefined();
	});

	it('the registry re-exports the codes pages branch on, unchanged', () => {
		for (const name of Object.keys(codes) as (keyof typeof codes)[]) {
			expect(registry[name], name).toBe(codes[name]);
		}
	});

	it('the app shell never imports the registry statically', () => {
		// api.ts and the root layout are in every page's static closure; a
		// static import of the registry from either puts it back in the shell.
		for (const rel of ['../api.ts', '../../routes/+layout.svelte']) {
			const source = readFileSync(new URL(rel, import.meta.url), 'utf8');
			expect(source, rel).not.toMatch(/from '#lib\/api\/codedRefusals\.ts'/);
		}
	});
});
