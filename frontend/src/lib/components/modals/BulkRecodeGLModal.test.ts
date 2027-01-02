// @vitest-environment jsdom
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const post = vi.hoisted(() => vi.fn());
const toast = vi.hoisted(() => vi.fn());

// Vitest resolves `svelte` to its server build, which cannot mount; see
// `payments/dialogBusyClose.test.ts`.
const browserBuild = vi.hoisted(() => async (file: string) => {
	const { realpathSync } = await import('node:fs');
	return vi.importActual(`${realpathSync('node_modules/svelte')}/src/${file}`);
});
vi.mock('svelte', () => browserBuild('index-client.js'));
vi.mock('svelte/internal/init-operations', () => browserBuild('internal/init-operations.js'));
vi.mock('#lib/api.ts', () => ({ api: { post } }));
vi.mock('#lib/components/ui/Toast.svelte', () => ({ toast }));
vi.mock('#lib/components/help/HelpTip.svelte', () => ({ default: () => {} }));
vi.mock('#lib/i18n/store.svelte.ts', async () => {
	const { EN_ALL } = await import('#lib/i18n/allMessages.ts');
	const { interpolate } = await import('#lib/i18n/interpolate.ts');
	return {
		m: (key: string, params?: Record<string, string | number>) =>
			interpolate((EN_ALL as Record<string, string>)[key] ?? key, params, 'en')
	};
});

import BulkRecodeGLModal from './BulkRecodeGLModal.svelte';

/**
 * The pass saves each invoice by itself and answers 200 with what it left out
 * (decisions §1002), so a success alone does not mean everything previewed was
 * applied.
 */

const SKIPPED = {
	immutable_status: 0,
	still_extracting: 0,
	no_vendor: 0,
	no_change: 0,
	no_prior_no_ai: 0,
	ai_failed: 0,
	invalid_code: 0,
	changed_during_run: 0,
	not_saved: 0
};
const change = {
	invoice_id: 'inv-1',
	invoice_number: 'INV-1',
	vendor_name: 'Acme Paper',
	old_gl: null,
	new_gl: '6100',
	source: 'vendor_prior'
};
const report = (over: Record<string, unknown>, skipped = {}) => ({
	matched: 3,
	ai_candidates: 0,
	by_source: { vendor_prior: 3, ai: 0 },
	changes: [change],
	...over,
	skipped: { ...SKIPPED, ...skipped }
});

let modal: ReturnType<typeof mount>;
const onapplied = vi.fn();
const onclose = vi.fn();

beforeEach(() => {
	vi.clearAllMocks();
	modal = mount(BulkRecodeGLModal, { target: document.body, props: { onclose, onapplied } });
	flushSync();
});
afterEach(() => unmount(modal));

async function press() {
	document.body.querySelector<HTMLButtonElement>('.actions .btn-primary')!.click();
	await vi.waitFor(() => {
		flushSync();
		expect(document.body.querySelector('.actions .btn-primary:disabled')).toBeNull();
	});
}

describe('Bulk re-code GL, after an apply', () => {
	it.each([
		[{ applied: 3 }, {}, 'Re-coded 3 invoices', 'success'],
		[
			{ applied: 1 },
			{ changed_during_run: 1, not_saved: 1 },
			'Re-coded 1 invoice. 2 were left unchanged: they changed meanwhile or could not be saved.',
			'warning'
		]
	])('says what was re-coded and what was left out (%o)', async (applied, skipped, text, kind) => {
		post.mockResolvedValueOnce(report({ would_change: 3, dry_run: true }));
		await press();
		post.mockResolvedValueOnce(report({ ...applied, dry_run: false }, skipped));
		await press();
		expect(post.mock.calls.map(([, body]) => body.dry_run)).toEqual([true, false]);
		expect(toast.mock.calls).toEqual([[text, kind]]);
		expect(onapplied).toHaveBeenCalledOnce();
		expect(onclose).toHaveBeenCalledOnce();
	});
});
