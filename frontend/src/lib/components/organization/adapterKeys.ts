/**
 * What Organization → Provider keys offers: the single-key adapter blocks
 * (`services/provider_credentials.ADAPTER_BLOCKS`, decisions §659), the secret
 * each one takes, and the providers a key can be for.
 *
 * `adapterKeys.test.ts` reads the backend's own sources and fails when a block,
 * a secret or a registered provider is missing here, or when a provider's
 * `stage` claims more than its adapter does.
 *
 * A key is only offered once the block names a provider that would use it,
 * because the server drops the stored key when that changes. A block with
 * `config` has its provider chosen on the page (`AdapterProviderForm.svelte`,
 * decisions §936); sanctions has none, its adapters being untried.
 */
import type { MessageKey } from '#lib/i18n/messages.ts';
import type {
	AdapterProviderView,
	CredentialBlock,
	SecretFieldInput
} from '#lib/types/providerCredentials.ts';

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
	/** The provider can be chosen here, with these fields beside it
	 *  (`organization_adapter_providers.EDITABLE_KEYS`). */
	config?: readonly { path: string; labelKey: MessageKey; url?: boolean }[];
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
		],
		config: [{ path: 'base_url', labelKey: 'org.adapterKeys.baseUrl', url: true }]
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
		providers: [{ name: 'openexchangerates', label: 'Open Exchange Rates', stage: 'ready' }],
		config: []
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
		providers: [{ name: 'as4_gateway', label: 'PEPPOL AS4', stage: 'ready' }],
		config: [
			{ path: 'gateway_url', labelKey: 'org.adapterKeys.gatewayUrl', url: true },
			{ path: 'sender_scheme', labelKey: 'org.adapterKeys.senderScheme' },
			{ path: 'sender_value', labelKey: 'org.adapterKeys.senderValue' }
		]
	},
	{
		block: 'punchout',
		titleKey: 'org.adapterKeys.block.punchout',
		location: ['punchout'],
		secret: { path: 'shared_secret', labelKey: 'org.adapterKeys.sharedSecret' },
		hostPath: 'shared_secret_host',
		providers: [{ name: 'cxml', label: 'cXML', stage: 'untested' }],
		config: []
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

export interface AdapterProviderOption {
	/** `''` names no provider: the server's default applies. */
	value: string;
	label: string;
	kind: 'none' | 'default' | 'ready' | 'untested' | 'unknown';
}

/** The picker's value for what is stored. With no live default, naming none and
 *  naming `mock` are the same thing, so both read as "none". */
export function chosenProvider(view: AdapterProviderView, deploymentDefault = ''): string {
	const name = (view.provider ?? '').toLowerCase();
	return name === 'mock' && !deploymentDefault ? '' : name;
}

/** What the picker offers. An unfinished provider never is; a stored name with
 *  no adapter is shown as it is, so the picker does not claim another. */
export function adapterProviderOptions(
	block: AdapterKeyBlock,
	view: AdapterProviderView,
	deploymentDefault = ''
): AdapterProviderOption[] {
	const labelOf = (name: string) =>
		block.providers.find((p) => p.name === name.toLowerCase())?.label ?? name;
	const none = { label: '', kind: 'none' } as const;
	const options: AdapterProviderOption[] = deploymentDefault
		? [
				{ value: '', label: labelOf(deploymentDefault), kind: 'default' },
				{ value: 'mock', ...none }
			]
		: [{ value: '', ...none }];
	for (const p of block.providers) {
		if (p.stage === 'unfinished' || !view.available.includes(p.name)) continue;
		options.push({ value: p.name, label: p.label, kind: p.stage });
	}
	const chosen = chosenProvider(view, deploymentDefault);
	if (!options.some((o) => o.value === chosen)) {
		options.push({ value: chosen, label: view.provider ?? chosen, kind: 'unknown' });
	}
	return options;
}

/** The keys a save would send (`null` when nothing changed), and whether the
 *  server would then remove the stored key (`destination_secrets_to_drop`). */
export function adapterProviderChange(
	block: AdapterKeyBlock,
	view: AdapterProviderView,
	form: { provider: string; fields: Record<string, string> },
	deploymentDefault = ''
): { body: Record<string, string | null> | null; dropsKey: boolean } {
	const body: Record<string, string | null> = {};
	let dropsKey = false;
	if (form.provider !== chosenProvider(view, deploymentDefault)) {
		body.provider = form.provider || null;
		dropsKey = true;
	}
	for (const f of block.config ?? []) {
		if (!(f.path in form.fields)) continue;
		const value = form.fields[f.path].trim();
		if (value === (view.fields[f.path] ?? '')) continue;
		body[f.path] = value || null;
		if (f.url) dropsKey = true;
	}
	return { body: Object.keys(body).length ? body : null, dropsKey };
}

/** A provider choice typed and not saved yet. Holds no secret, so the page
 *  keeps it while the reader looks at another section. */
export interface ProviderDraft {
	provider: string;
	fields: Record<string, string>;
}

/** What the provider form shows: `draft` over what is stored, and what saving
 *  it would do. While `dropsKey` is true no key may be typed: the key field
 *  belongs to the STORED provider and host, and a key typed under a newly
 *  picked one would be sealed for, and sent to, the old one. */
export function providerFormState(
	block: AdapterKeyBlock,
	view: AdapterProviderView,
	draft: ProviderDraft | undefined,
	deploymentDefault = ''
) {
	const provider = draft?.provider ?? chosenProvider(view, deploymentDefault);
	const fields = Object.fromEntries(
		(block.config ?? []).map((f) => [f.path, draft?.fields[f.path] ?? view.fields[f.path] ?? ''])
	);
	const live = (provider || deploymentDefault || 'mock') !== 'mock';
	const change = adapterProviderChange(
		block,
		view,
		{ provider, fields: live ? fields : {} },
		deploymentDefault
	);
	return { provider, fields, live, ...change };
}
