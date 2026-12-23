import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
	KNOWN_CLIENT_MAX_ADDRESSES,
	knownClientFor,
	rememberKnownClient,
} from './knownClient';

// The suite runs in node: a map-backed `localStorage` stands in for the browser's.
function memoryStorage() {
	const items = new Map<string, string>();
	return {
		getItem: (k: string) => items.get(k) ?? null,
		setItem: (k: string, v: string) => void items.set(k, String(v)),
		values: () => [...items.values()].join('')
	};
}

// `#lib/utils/safeStorage.ts` reads `window.localStorage`.
function stubStorage(store: object) {
	vi.stubGlobal('localStorage', store);
	vi.stubGlobal('window', { localStorage: store });
}

describe('known-client proof storage (decisions §892)', () => {
	let storage: ReturnType<typeof memoryStorage>;
	beforeEach(() => {
		storage = memoryStorage();
		stubStorage(storage);
	});
	afterEach(() => vi.unstubAllGlobals());

	it('keeps a proof per address, case- and whitespace-insensitively', async () => {
		await rememberKnownClient('employee', 'Ada@Example.com ', 'p1');
		expect(await knownClientFor('employee', 'ada@example.com')).toBe('p1');
		expect(await knownClientFor('employee', 'bob@example.com')).toBeUndefined();
	});

	it('keeps the scopes apart', async () => {
		await rememberKnownClient('employee', 'ada@example.com', 'p1');
		expect(await knownClientFor('portal', 'ada@example.com')).toBeUndefined();
	});

	it('never stores the address itself', async () => {
		await rememberKnownClient('employee', 'ada@example.com', 'p1');
		expect(storage.values()).toContain('p1');
		expect(storage.values()).not.toContain('ada');
	});

	it('replaces an address’s proof and drops the oldest past the cap', async () => {
		for (let i = 0; i <= KNOWN_CLIENT_MAX_ADDRESSES; i++) {
			await rememberKnownClient('employee', `u${i}@example.com`, `p${i}`);
		}
		expect(await knownClientFor('employee', 'u0@example.com')).toBeUndefined();
		await rememberKnownClient('employee', 'u1@example.com', 'newer');
		expect(await knownClientFor('employee', 'u1@example.com')).toBe('newer');
	});

	it('swallows storage the browser blocks (decisions §514)', async () => {
		stubStorage({
			getItem: () => {
				throw new Error('blocked');
			},
			setItem: () => {
				throw new Error('blocked');
			}
		});
		await rememberKnownClient('employee', 'ada@example.com', 'p1');
		expect(await knownClientFor('employee', 'ada@example.com')).toBeUndefined();
	});

	it('ignores a missing proof and a corrupt store', async () => {
		await rememberKnownClient('employee', 'ada@example.com', null);
		expect(await knownClientFor('employee', 'ada@example.com')).toBeUndefined();
		localStorage.setItem('feoh_known_client', '{not json');
		expect(await knownClientFor('employee', 'ada@example.com')).toBeUndefined();
	});
});
