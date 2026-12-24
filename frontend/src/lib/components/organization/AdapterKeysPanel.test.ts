import { render } from 'svelte/server';
import { beforeAll, describe, expect, it, vi } from 'vitest';
import { stripMarkupComments } from '#lib/testing/markupComments.ts';

// The i18n store reads `$app/env`, which has no module outside SvelteKit;
// rendered on the server path, `m()` answers from the English catalogue.
vi.mock('$app/env', () => ({ browser: false }));
vi.mock('$app/env/public', () => ({ PUBLIC_API_URL: '', PUBLIC_PLATFORM_DOMAINS: '' }));
vi.mock('$app/navigation', () => ({ goto: () => Promise.resolve() }));
vi.mock('$app/state', () => ({ page: { url: new URL('http://localhost/organization') } }));

import { ensureSlices } from '#lib/i18n/store.svelte.ts';
import type { ProviderCredentialStatus } from '#lib/types/providerCredentials.ts';
import AdapterKeysPanel from './AdapterKeysPanel.svelte';

/** What the panel shows for a set of settings and stored names. The save and
 *  remove flows are `tests-e2e/organization/adapter-keys.spec.ts`. */

const NONE: ProviderCredentialStatus = {
	erp: [],
	payments: [],
	cards: [],
	commerce: [],
	extraction: []
};

function html(settings: unknown, status: Partial<ProviderCredentialStatus> = {}, readOnly = false) {
	return stripMarkupComments(
		render(AdapterKeysPanel, {
			props: { settings, readOnly, userLoaded: true, initialStatus: { ...NONE, ...status } }
		}).body
	);
}
const has = (body: string, testId: string) => body.includes(`data-testid="${testId}"`);

beforeAll(() => ensureSlices('settings'));

describe('AdapterKeysPanel', () => {
	it('offers no key while no provider is set', () => {
		const body = html({});
		for (const block of ['sanctions', 'enrichment', 'fx', 'peppol', 'punchout']) {
			expect(body).toContain(`data-testid="adapter-keys-${block}" data-state="none"`);
		}
		expect(body).not.toContain('type="password"');
		expect(body).not.toContain('-remove"');
	});

	it('labels the unfinished families and offers them no key', () => {
		const body = html({ qms: { provider: 'generic' }, financing: { provider: 'c2fo' } });
		expect(body).toContain('data-testid="adapter-keys-qms" data-state="unfinished"');
		expect(body).toContain('data-testid="adapter-keys-financing" data-state="unfinished"');
		expect(body).not.toContain('type="password"');
	});

	it('takes a key for the provider in use, and says when it is untested', () => {
		const body = html(
			{
				fx: { provider: 'openexchangerates' },
				compliance: { sanctions: { provider: 'complyadvantage' } }
			},
			{ fx: ['api_key'] }
		);
		expect(has(body, 'adapter-keys-fx-secret')).toBe(true);
		// Stored: the remove toggle shows, and the field itself is empty.
		expect(has(body, 'adapter-keys-fx-secret-clear')).toBe(true);
		expect(has(body, 'adapter-keys-sanctions-secret-clear')).toBe(false);
		expect(has(body, 'adapter-keys-fx-untested')).toBe(false);
		expect(has(body, 'adapter-keys-sanctions-untested')).toBe(true);
	});

	it('lets a key no provider uses be removed', () => {
		const body = html({}, { qms: ['api_key'], fx: ['api_key'] });
		expect(has(body, 'adapter-keys-qms-remove')).toBe(true);
		expect(has(body, 'adapter-keys-fx-remove')).toBe(true);
		expect(has(body, 'adapter-keys-peppol-remove')).toBe(false);
	});

	it('asks for the supplier host, and says when a stored secret has none', () => {
		const settings = { punchout: { provider: 'cxml' } };
		const unbound = html(settings, { punchout: ['shared_secret'] });
		expect(has(unbound, 'adapter-keys-punchout-host')).toBe(true);
		expect(unbound).toContain('has no supplier host');
		expect(html(settings, { punchout: ['shared_secret', 'shared_secret_host'] })).not.toContain(
			'has no supplier host'
		);
	});

	it('shows a non-admin the notice alone', () => {
		const body = html({ fx: { provider: 'openexchangerates' } }, {}, true);
		expect(has(body, 'adapter-keys-admin-only')).toBe(true);
		expect(body).not.toContain('<fieldset');
	});
});
