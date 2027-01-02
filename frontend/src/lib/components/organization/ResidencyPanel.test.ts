import { render } from 'svelte/server';
import { createRawSnippet } from 'svelte';
import { beforeAll, describe, expect, it, vi } from 'vitest';

// The i18n store reads `$app/env`, which has no module outside SvelteKit;
// rendered on the server path, `m()` answers from the English catalogue.
vi.mock('$app/env', () => ({ browser: false }));

import { ensureSlices } from '#lib/i18n/store.svelte.ts';
import ResidencyPanel from './ResidencyPanel.svelte';
import type { AiProcessing } from './panelState.ts';

/**
 * Organization → Data residency says where Claude processes requests, and lets
 * an admin save United States while it is only the platform default: only a
 * saved region limits anything (decisions §1011).
 */

beforeAll(() => ensureSlices('settings'));

function panel(props: {
	region?: string;
	savedRegion?: string;
	chosen?: boolean;
	aiProcessing?: AiProcessing | null;
}): string {
	return render(ResidencyPanel, {
		props: {
			region: 'us',
			savedRegion: 'us',
			chosen: true,
			aiProcessing: null,
			intro: createRawSnippet(() => ({ render: () => '<h2>Data Residency</h2>' })),
			loading: false,
			defaultRegion: 'us',
			regions: ['us', 'eu'],
			placement: {},
			alignment: null,
			saving: false,
			onsave: () => {},
			...props
		}
	}).body;
}

const notPinned = (reason: string): AiProcessing => ({
	status: 'not_pinned',
	inference_geo: null,
	reason
});

const saveDisabled = (html: string) => /<button[^>]*btn-save-section[^>]*disabled/.test(html);

describe('ResidencyPanel', () => {
	it('lets the default region be saved until it is chosen', () => {
		expect(saveDisabled(panel({ chosen: false }))).toBe(false);
		expect(saveDisabled(panel({ chosen: true }))).toBe(true);
		expect(saveDisabled(panel({ chosen: true, region: 'eu' }))).toBe(false);
	});

	it('says requests are limited only when they are pinned', () => {
		const limited = 'Every request to Claude is limited to the United States.';
		const pinned = panel({ aiProcessing: { status: 'pinned', inference_geo: 'us', reason: null } });
		expect(pinned).toContain(limited);
		for (const reason of [
			'no_region_chosen',
			'region_not_offered',
			'model_unsupported',
			'a_reason_this_build_does_not_know'
		]) {
			expect(panel({ aiProcessing: notPinned(reason) }), reason).not.toContain(limited);
		}
	});

	it('names the region Claude cannot be limited to', () => {
		const html = panel({
			region: 'eu',
			savedRegion: 'eu',
			aiProcessing: notPinned('region_not_offered')
		});
		expect(html).toContain('Claude cannot be limited to European Union.');
	});
});
