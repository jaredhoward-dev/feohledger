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
import type {
	AdapterProviders,
	ProviderCredentialStatus
} from '#lib/types/providerCredentials.ts';
import { ADAPTER_KEY_BLOCKS, type ProviderDraft } from './adapterKeys.ts';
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

/** `GET /api/organization/adapter-providers` for these settings. */
function providersFor(settings: Record<string, any>, defaults: Record<string, string> = {}): AdapterProviders {
	const blocks: AdapterProviders['blocks'] = {};
	for (const b of ADAPTER_KEY_BLOCKS) {
		if (!b.config) continue;
		const own = settings[b.block] ?? {};
		blocks[b.block] = {
			provider: own.provider ?? null,
			in_force: own.provider ?? defaults[b.block] ?? 'mock',
			source: own.provider ? 'workspace' : defaults[b.block] ? 'deployment' : 'built_in',
			available: ['mock', ...b.providers.map((p) => p.name)],
			fields: Object.fromEntries(b.config.map((f) => [f.path, own[f.path] ?? null]))
		};
	}
	return { blocks };
}

function html(
	settings: Record<string, unknown>,
	status: Partial<ProviderCredentialStatus> = {},
	readOnly = false,
	providers: AdapterProviders | null = providersFor(settings, status.default_providers),
	drafts: Record<string, ProviderDraft> = {}
) {
	return stripMarkupComments(
		render(AdapterKeysPanel, {
			props: {
				settings,
				readOnly,
				userLoaded: true,
				initialStatus: { ...NONE, ...status },
				initialProviders: providers,
				drafts
			}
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

	it('has a provider picker for every block but sanctions and the unfinished ones', () => {
		const body = html({ compliance: { sanctions: { provider: 'dowjones' } } });
		for (const block of ['enrichment', 'fx', 'peppol', 'punchout']) {
			expect(has(body, `adapter-provider-${block}`), block).toBe(true);
		}
		for (const block of ['sanctions', 'financing', 'qms']) {
			expect(has(body, `adapter-provider-${block}`), block).toBe(false);
		}
		// Sanctions says which provider is on, read-only.
		expect(body).toContain('Provider: Dow Jones Risk &amp; Compliance');
		// A provider never run against a live account says so in the list itself.
		expect(body).toContain('Clearbit (not tested with a live account)');
	});

	it('shows the fields beside the provider only for a live one', () => {
		expect(has(html({}), 'adapter-provider-peppol-gateway_url')).toBe(false);
		const body = html({
			peppol: { provider: 'as4_gateway', gateway_url: 'https://ap.example.com' }
		});
		expect(has(body, 'adapter-provider-peppol-gateway_url')).toBe(true);
		expect(has(body, 'adapter-provider-peppol-sender_value')).toBe(true);
		expect(body).toContain('value="https://ap.example.com"');
	});

	it('takes no key while a new provider or host is not saved', () => {
		const settings = {
			enrichment: { provider: 'clearbit' },
			peppol: { provider: 'as4_gateway', gateway_url: 'https://a.example.com' }
		};
		const draft = (provider: string, fields = {}) => ({ provider, fields });
		const shown = (drafts: Record<string, ProviderDraft>) =>
			html(settings, {}, false, providersFor(settings), drafts);

		const picked = shown({ enrichment: draft('dun_bradstreet') });
		expect(has(picked, 'adapter-keys-enrichment-secret')).toBe(false);
		expect(has(picked, 'adapter-keys-enrichment-save')).toBe(false);
		expect(picked).toContain('Save the provider first');
		// Another block's key is not affected.
		expect(has(picked, 'adapter-keys-peppol-secret')).toBe(true);

		const moved = shown({ peppol: draft('as4_gateway', { gateway_url: 'https://b.example.com' }) });
		expect(has(moved, 'adapter-keys-peppol-secret')).toBe(false);
		// The sender id does not decide where the key goes.
		const sender = shown({ peppol: draft('as4_gateway', { sender_scheme: '9930' }) });
		expect(has(sender, 'adapter-keys-peppol-secret')).toBe(true);
	});

	it('names the deployment default and takes a key for it', () => {
		const body = html({}, { default_providers: { peppol: 'as4_gateway' } });
		expect(body).toContain('Default for this installation (PEPPOL AS4)');
		expect(has(body, 'adapter-keys-peppol-secret')).toBe(true);
	});

	it('waits for the providers before it says anything about them', () => {
		const body = html({}, {}, false, null);
		expect(has(body, 'adapter-keys-loading')).toBe(true);
		expect(body).not.toContain('<fieldset');
	});

	it('shows a non-admin the notice alone', () => {
		const body = html({ fx: { provider: 'openexchangerates' } }, {}, true);
		expect(has(body, 'adapter-keys-admin-only')).toBe(true);
		expect(body).not.toContain('<fieldset');
	});
});
