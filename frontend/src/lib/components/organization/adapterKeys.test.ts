import { describe, expect, it } from 'vitest';
import {
	ADAPTER_KEY_BLOCKS,
	adapterKeyProblem,
	adapterKeyState,
	adapterProviderChange,
	adapterProviderOptions,
	chosenProvider,
	isUsableHost,
	type AdapterKeyBlock
} from './adapterKeys.ts';

/**
 * The Provider keys panel's list, held to the backend's own registry: a block,
 * a secret or a provider added there and not here fails, and so does a `stage`
 * that claims more than the adapter's source does.
 */
const CREDENTIALS_PY = Object.values(
	import.meta.glob('../../../../../backend/app/services/provider_credentials.py', {
		query: '?raw',
		import: 'default',
		eager: true
	}) as Record<string, string>
)[0];

const ADAPTERS_PY = import.meta.glob(
	'../../../../../backend/app/services/{sanctions,enrichment,financing,fx,qms,peppol,punchout}_adapters/*.py',
	{ query: '?raw', import: 'default', eager: true }
) as Record<string, string>;

const PROVIDERS_PY = Object.values(
	import.meta.glob('../../../../../backend/app/api/organization_adapter_providers.py', {
		query: '?raw',
		import: 'default',
		eager: true
	}) as Record<string, string>
)[0];

const quoted = (text: string) => [...text.matchAll(/"([a-z0-9_]+)"/g)].map((x) => x[1]);
const withoutComments = (text: string) => text.replace(/#.*$/gm, '');

function between(open: string, close: string): string {
	const start = CREDENTIALS_PY.indexOf(open);
	expect(start, `${open} in provider_credentials.py`).toBeGreaterThan(-1);
	const from = start + open.length;
	return withoutComments(CREDENTIALS_PY.slice(from, CREDENTIALS_PY.indexOf(close, from)));
}

/** Registered providers of a family (its `mock` left out) → their source. */
function registered(block: string): Map<string, string> {
	const out = new Map<string, string>();
	for (const [path, source] of Object.entries(ADAPTERS_PY)) {
		if (!path.includes(`/${block}_adapters/`) || /\/(__init__|base|dispatcher)\.py$/.test(path)) {
			continue;
		}
		for (const [, name] of source.matchAll(/^@register_\w+_adapter\("([a-z0-9_]+)"\)/gm)) {
			if (name !== 'mock') out.set(name, source);
		}
	}
	return out;
}

const block = (name: string): AdapterKeyBlock => ADAPTER_KEY_BLOCKS.find((b) => b.block === name)!;

describe('the panel covers the backend registry', () => {
	it('lists every single-key adapter block, in order', () => {
		const blocks = quoted(between('ADAPTER_BLOCKS: tuple[str, ...] = (', '\n)'));
		expect(blocks.length).toBeGreaterThan(0);
		expect(ADAPTER_KEY_BLOCKS.map((b) => b.block)).toEqual(blocks);
	});

	it.each(ADAPTER_KEY_BLOCKS.map((b) => [b.block, b] as const))(
		'%s offers every secret the backend seals',
		(name, b) => {
			const fields = between('SECRET_FIELDS: dict[str, frozenset[str]] = {', '\n}');
			const own = new RegExp(`"${name}": frozenset\\(\\s*\\{([^}]*)\\}`).exec(fields);
			expect(own, `${name} in SECRET_FIELDS`).not.toBeNull();
			expect([b.secret.path, ...(b.hostPath ? [b.hostPath] : [])].sort()).toEqual(
				quoted(own![1]).sort()
			);
		}
	);

	it('binds a secret to a host exactly where the backend does', () => {
		const bound = quoted(between('BOUND_HOSTS: dict[str, tuple[str, str]] = {', '}'));
		expect(
			ADAPTER_KEY_BLOCKS.flatMap((b) => (b.hostPath ? [b.block, b.secret.path, b.hostPath] : []))
		).toEqual(bound);
	});

	it('has exactly the provider fields the backend writes', () => {
		const table = /EDITABLE_KEYS: [^=]+ = \{([\s\S]*?)\n\}/.exec(PROVIDERS_PY)![1];
		const editable = [...table.matchAll(/"(\w+)": \(([^)]*)\)/g)].map(([, block, keys]) => [
			block,
			quoted(keys)
		]);
		expect(
			ADAPTER_KEY_BLOCKS.filter((b) => b.config).map((b) => [
				b.block,
				['provider', ...b.config!.map((f) => f.path)]
			])
		).toEqual(editable);
	});

	it('reads each block where the backend stores it', () => {
		const moved = between('BLOCK_LOCATIONS: dict[str, tuple[str, ...]] = {', '}');
		for (const b of ADAPTER_KEY_BLOCKS) {
			const own = new RegExp(`"${b.block}": \\(([^)]*)\\)`).exec(moved);
			expect(b.location, b.block).toEqual(own ? quoted(own[1]) : [b.block]);
		}
	});

	it.each(ADAPTER_KEY_BLOCKS.map((b) => [b.block, b] as const))(
		'%s knows every registered provider and claims no more than its adapter does',
		(name, b) => {
			const adapters = registered(name);
			expect(adapters.size).toBeGreaterThan(0);
			expect(b.providers.map((p) => p.name).sort()).toEqual([...adapters.keys()].sort());
			for (const p of b.providers) {
				const source = adapters.get(p.name)!;
				const inert = /raise NotImplementedError|"provider_not_implemented"/.test(source);
				expect(p.stage === 'unfinished', `${p.name} makes no call`).toBe(inert);
				if (/skeleton/i.test(source)) {
					expect(p.stage, `${p.name} calls itself a skeleton`).not.toBe('ready');
				}
			}
		}
	);
});

describe('adapterKeyState', () => {
	it('reads the server’s live default when settings name no provider', () => {
		const defaults = { peppol: 'as4_gateway' };
		expect(adapterKeyState(block('peppol'), {}, defaults).kind).toBe('offered');
		expect(adapterKeyState(block('peppol'), {}).kind).toBe('none');
		// A workspace that chose `mock` stays off it.
		const mock = { peppol: { provider: 'mock' } };
		expect(adapterKeyState(block('peppol'), mock, defaults).kind).toBe('none');
	});

	it('offers a key only for a provider that would use it', () => {
		const sanctions = (provider: unknown) =>
			adapterKeyState(block('sanctions'), { compliance: { sanctions: { provider } } });
		expect(sanctions(' ComplyAdvantage ')).toMatchObject({
			kind: 'offered',
			provider: { name: 'complyadvantage', stage: 'untested' }
		});
		expect(sanctions('mock')).toEqual({ kind: 'none' });
		expect(sanctions(null)).toEqual({ kind: 'none' });
		expect(sanctions('acme')).toEqual({ kind: 'unsupported', name: 'acme' });
	});

	it('reads missing or malformed settings as no provider', () => {
		for (const settings of [undefined, null, {}, { fx: 'x' }, { fx: null }]) {
			expect(adapterKeyState(block('fx'), settings)).toEqual({ kind: 'none' });
		}
	});

	it('never offers an unfinished provider, even one the block names', () => {
		expect(adapterKeyState(block('qms'), { qms: { provider: 'generic' } })).toEqual({
			kind: 'unfinished'
		});
		expect(adapterKeyState(block('financing'), {})).toEqual({ kind: 'unfinished' });
	});
});

describe('adapterKeyProblem', () => {
	const input = (value = '', clear = false) => ({ value, clear });

	it('asks for something to save', () => {
		expect(adapterKeyProblem(block('fx'), input('  '), '')).toBe('org.adapterKeys.nothingToSave');
		expect(adapterKeyProblem(block('fx'), input('fake-key'), '')).toBeNull();
		expect(adapterKeyProblem(block('fx'), input('', true), '')).toBeNull();
	});

	it('takes the punch-out secret and its host together', () => {
		const punchout = block('punchout');
		expect(adapterKeyProblem(punchout, input('fake'), '')).toBe('org.adapterKeys.hostMissing');
		expect(adapterKeyProblem(punchout, input('', true), 'catalog.example.com')).toBe(
			'org.adapterKeys.hostMissing'
		);
		expect(adapterKeyProblem(punchout, input('fake'), 'not a host')).toBe(
			'org.adapterKeys.hostInvalid'
		);
		expect(adapterKeyProblem(punchout, input('fake'), 'catalog.example.com')).toBeNull();
		expect(adapterKeyProblem(punchout, input('', true), '')).toBeNull();
	});

	it('refuses the host spellings the server refuses', () => {
		expect(isUsableHost('https://catalog.example.com:8443/start')).toBe(true);
		for (const bad of [
			'ftp://catalog.example.com',
			'https://user:pw@catalog.example.com',
			'https://evil.example\\@good.example/'
		]) {
			expect(isUsableHost(bad), bad).toBe(false);
		}
	});
});

describe('choosing a provider', () => {
	const view = (provider: string | null, fields: Record<string, string | null> = {}) => ({
		provider,
		in_force: provider ?? 'mock',
		source: 'workspace' as const,
		available: ['mock', 'as4_gateway', 'clearbit', 'dun_bradstreet'],
		fields
	});
	const values = (...args: Parameters<typeof adapterProviderOptions>) =>
		adapterProviderOptions(...args).map((o) => `${o.kind}:${o.value}`);

	it('has one "none" without a deployment default, and tells it apart with one', () => {
		expect(chosenProvider(view('mock'))).toBe('');
		expect(values(block('peppol'), view('mock'))).toEqual(['none:', 'ready:as4_gateway']);
		expect(chosenProvider(view('mock'), 'as4_gateway')).toBe('mock');
		expect(values(block('peppol'), view(null), 'as4_gateway')).toEqual([
			'default:',
			'none:mock',
			'ready:as4_gateway'
		]);
	});

	it('marks an untested provider and keeps an unknown stored one visible', () => {
		expect(values(block('enrichment'), view('acme'))).toEqual([
			'none:',
			'untested:dun_bradstreet',
			'untested:clearbit',
			'unknown:acme'
		]);
	});

	it('never lists an unfinished provider, or one the server does not have', () => {
		expect(values(block('qms'), { ...view(null), available: ['generic'] })).toEqual(['none:']);
		expect(values(block('fx'), view(null))).toEqual(['none:']);
	});

	it('sends only what changed, and says when the key goes with it', () => {
		const stored = view('as4_gateway', {
			gateway_url: 'https://a.example.com',
			sender_scheme: null,
			sender_value: null
		});
		const change = (provider: string, fields: Record<string, string>) =>
			adapterProviderChange(block('peppol'), stored, { provider, fields });
		const same = { gateway_url: 'https://a.example.com ', sender_scheme: '', sender_value: '' };
		expect(change('as4_gateway', same)).toEqual({ body: null, dropsKey: false });
		expect(change('as4_gateway', { ...same, sender_scheme: '9930' })).toEqual({
			body: { sender_scheme: '9930' },
			dropsKey: false
		});
		expect(change('as4_gateway', { ...same, gateway_url: '' })).toEqual({
			body: { gateway_url: null },
			dropsKey: true
		});
		expect(change('', {})).toEqual({ body: { provider: null }, dropsKey: true });
	});
});
