import { render } from 'svelte/server';
import { describe, expect, it, vi } from 'vitest';

vi.mock('$app/env', () => ({ browser: false }));

import { ensureSlices } from '#lib/i18n/store.svelte.ts';
import HelpTip from './HelpTip.svelte';

/**
 * The tip's name before and after the help catalogue slice lands: English is
 * as lazy as every other locale, so there is a moment with no copy at all.
 */
const label = () =>
	render(HelpTip, { props: { term: 'three-way-match' } }).body.match(/aria-label="([^"]*)"/)?.[1];

describe('HelpTip', () => {
	it('is named in plain words until its slice lands, then by the catalogue', async () => {
		expect(label()).toBe('About three way match');
		await ensureSlices('help');
		expect(label()).toBe('About Three-way match');
	});
});
