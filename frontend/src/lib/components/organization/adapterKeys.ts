/**
 * What Organization → Provider keys offers: the single-key adapter blocks
 * (`services/provider_credentials.ADAPTER_BLOCKS`, decisions §659), the secret
 * each one takes, and the providers a key can be for.
 *
 * `adapterKeys.test.ts` reads the backend's own sources and fails when a block,
 * a secret or a registered provider is missing here, or when a provider's
 * `stage` claims more than its adapter does.
 *
 * The panel writes keys, never which provider a block uses: `PATCH
 * /api/organization` drops the stored key when that changes, so a key is only
 * offered once the block names a provider that would use it.
 */
import type { MessageKey } from '#lib/i18n/messages.ts';
import type { CredentialBlock, SecretFieldInput } from '#lib/types/providerCredentials.ts';

/**
 * - `ready` — a real integration.
 * - `untested` — calls the provider's published API, but the backend still
 *   marks it a skeleton: never run against a live account. Offered, and says so.
 * - `unfinished` — makes no call at all. A key for it is never offered.
 */
export type AdapterStage = 'ready' | 'untested' | 'unfinished';

export interface AdapterProvider {
	/** The backend registry name (`settings.<block>.provider`). */
	name: string;
	/** A product name, the same in every locale. */
	label: string;
	stage: AdapterStage;
}

export interface AdapterKeyBlock {
	block: CredentialBlock;
	titleKey: MessageKey;
	/** Where the block sits in `Organization.settings`. */
	location: readonly string[];
	secret: { path: string; labelKey: MessageKey };
	/** The host the secret is bound to and typed with (decisions §895). */
	hostPath?: string;
	/** Every registered provider except `mock`, which takes no key. */
	providers: readonly AdapterProvider[];
}

const API_KEY = { path: 'api_key', labelKey: 'org.adapterKeys.apiKey' } as const;

export const ADAPTER_KEY_BLOCKS: readonly AdapterKeyBlock[] = [
	{
		block: 'sanctions',
		titleKey: 'org.adapterKeys.block.sanctions',
		location: ['compliance', 'sanctions'],
		secret: API_KEY,
		providers: [
			{ name: 'complyadvantage', label: 'ComplyAdvantage', stage: 'untested' },
			{ name: 'dowjones', label: 'Dow Jones Risk & Compliance', stage: 'untested' },
			{ name: 'refinitiv', label: 'LSEG World-Check One', stage: 'untested' }
		]
	},
	{
		block: 'enrichment',
		titleKey: 'org.adapterKeys.block.enrichment',
		location: ['enrichment'],
		secret: API_KEY,
		providers: [
			{ name: 'dun_bradstreet', label: 'Dun & Bradstreet Direct+', stage: 'untested' },
			{ name: 'clearbit', label: 'Clearbit', stage: 'untested' }
		]
	},
	{
		block: 'financing',
		titleKey: 'org.adapterKeys.block.financing',
		location: ['financing'],
		secret: API_KEY,
		// Nothing in the app calls this family yet either (docs/followups.md).
		providers: [{ name: 'c2fo', label: 'C2FO', stage: 'unfinished' }]
	},
	{
		block: 'fx',
		titleKey: 'org.adapterKeys.block.fx',
		location: ['fx'],
		secret: API_KEY,
		providers: [{ name: 'openexchangerates', label: 'Open Exchange Rates', stage: 'ready' }]
	},
	{
		block: 'qms',
		titleKey: 'org.adapterKeys.block.qms',
		location: ['qms'],
		secret: API_KEY,
		providers: [{ name: 'generic', label: 'QMS (REST)', stage: 'unfinished' }]
	},
	{
		block: 'peppol',
		titleKey: 'org.adapterKeys.block.peppol',
		location: ['peppol'],
		secret: API_KEY,
		providers: [{ name: 'as4_gateway', label: 'PEPPOL AS4', stage: 'ready' }]
	},
	{
		block: 'punchout',
		titleKey: 'org.adapterKeys.block.punchout',
		location: ['punchout'],
		secret: { path: 'shared_secret', labelKey: 'org.adapterKeys.sharedSecret' },
		hostPath: 'shared_secret_host',
		providers: [{ name: 'cxml', label: 'cXML', stage: 'untested' }]
	}
];

export type AdapterKeyState =
	/** The block names a provider that uses a key. */
	| { kind: 'offered'; provider: AdapterProvider }
	/** No provider of this family is finished, whatever the block names. */
	| { kind: 'unfinished' }
	/** The block names no provider, or the built-in `mock`. */
	| { kind: 'none' }
	/** The block names a provider with no adapter. */
	| { kind: 'unsupported'; name: string };

/** Whether a key can be entered for `block`, from the stored settings and the
 *  provider the server falls back to when they name none. */
export function adapterKeyState(
	block: AdapterKeyBlock,
	settings: unknown,
	defaults: Record<string, string> = {}
): AdapterKeyState {
	if (block.providers.every((p) => p.stage === 'unfinished')) return { kind: 'unfinished' };
	let node = settings;
	for (const key of [...block.location, 'provider']) {
		node =
			node && typeof node === 'object' ? (node as Record<string, unknown>)[key] : undefined;
	}
	const name = (typeof node === 'string' && node.trim()) || defaults[block.block] || '';
	if (!name || name.toLowerCase() === 'mock') return { kind: 'none' };
	const provider = block.providers.find((p) => p.name === name.toLowerCase());
	if (!provider) return { kind: 'unsupported', name };
	return provider.stage === 'unfinished' ? { kind: 'unfinished' } : { kind: 'offered', provider };
}

/** A light mirror of `provider_credentials.normalize_host`, so a mistyped host
 *  is refused in the reader's language; the server still decides. */
export function isUsableHost(value: string): boolean {
	const text = value.trim();
	if (!text || /[\s\\]/.test(text)) return false;
	try {
		const url = new URL(text.includes('://') ? text : `https://${text}`);
		return /^https?:$/.test(url.protocol) && !!url.hostname && !url.username && !url.password;
	} catch {
		return false;
	}
}

/** What stops this save, as a message key, or `null` when it can be sent. */
export function adapterKeyProblem(
	block: AdapterKeyBlock,
	input: SecretFieldInput,
	host: string
): MessageKey | null {
	const typed = input.value.trim() !== '';
	const hostTyped = !!block.hostPath && host.trim() !== '';
	if (!typed && !hostTyped) return input.clear ? null : 'org.adapterKeys.nothingToSave';
	if (!block.hostPath) return null;
	if (!typed || !hostTyped) return 'org.adapterKeys.hostMissing';
	return isUsableHost(host) ? null : 'org.adapterKeys.hostInvalid';
}
