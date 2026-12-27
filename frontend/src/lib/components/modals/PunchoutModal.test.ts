// @vitest-environment jsdom
import { flushSync, mount, unmount, type Component } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const calls = vi.hoisted(() => ({
	start: vi.fn(),
	read: vi.fn(),
	list: vi.fn(),
	roles: ['ap_clerk'] as string[]
}));

// Vitest resolves `svelte` to its server build, which cannot mount; see
// `payments/dialogBusyClose.test.ts`.
const browserBuild = vi.hoisted(() => async (file: string) => {
	const { realpathSync } = await import('node:fs');
	return vi.importActual(`${realpathSync('node_modules/svelte')}/src/${file}`);
});
vi.mock('svelte', () => browserBuild('index-client.js'));
vi.mock('svelte/internal/init-operations', () => browserBuild('internal/init-operations.js'));
vi.mock('#lib/api/catalogs.ts', () => ({
	startPunchout: calls.start,
	getPunchoutSession: calls.read,
	listOpenPunchoutSessions: calls.list,
	convertPunchoutSession: vi.fn(),
	discardPunchoutSession: vi.fn(),
	getPunchoutTest: vi.fn(),
	startPunchoutTest: vi.fn()
}));
vi.mock('#lib/stores/auth.svelte.ts', () => ({
	auth: { hasAnyRole: (...roles: string[]) => roles.some((r) => calls.roles.includes(r)) }
}));
vi.mock('#lib/components/ui/Toast.svelte', () => ({ toast: vi.fn() }));
vi.mock('#lib/i18n/store.svelte.ts', async () => {
	const { EN_ALL } = await import('#lib/i18n/allMessages.ts');
	const { interpolate } = await import('#lib/i18n/interpolate.ts');
	return {
		ensureSlices: async () => {},
		hasMessage: (key: string) => key in EN_ALL,
		m: (key: string, params?: Record<string, string | number>) =>
			interpolate((EN_ALL as Record<string, string>)[key] ?? key, params, 'en')
	};
});

import PunchoutModal from './PunchoutModal.svelte';
import { en } from '#lib/i18n/locales/en.ts';

/**
 * A session that expired, or was discarded in another tab, while the panel held
 * it: the panel says so and offers a new start in place of Refresh. An inactive
 * catalog, which the API starts nothing on, offers none (decisions §999).
 */

const catalog = { id: 'cat-1', name: 'Paper Co', catalog_type: 'punchout', is_active: true };

function session(id: string, status: string, extra: Record<string, unknown> = {}) {
	return { id, catalog_id: 'cat-1', status, start_url: null, cart_items: [], ...extra };
}

const REFRESH = en['catalogs.punchout.refresh'];
const START = en['catalogs.punchout.start'];

const button = (label: string) =>
	[...document.querySelectorAll('button')].find((b) => b.textContent?.trim() === label);
const note = () => document.querySelector('[data-testid="punchout-session-closed"]');

let mounted: Record<string, unknown> | undefined;

async function settle() {
	await new Promise((r) => setTimeout(r, 0));
	flushSync();
}

async function press(label: string) {
	const found = button(label);
	if (!found) throw new Error(`no button "${label}"`);
	found.click();
	await settle();
}

async function open(over: Record<string, unknown> = {}) {
	mounted = mount(PunchoutModal as unknown as Component<Record<string, unknown>>, {
		target: document.body,
		props: { catalog: { ...catalog, ...over }, onclose: vi.fn(), onconverted: vi.fn() }
	});
	flushSync();
	await settle();
}

beforeEach(() => {
	calls.roles = ['ap_clerk'];
	calls.start.mockReset().mockResolvedValue({ session_id: 's1', start_url: '' });
	calls.read.mockReset();
	calls.list.mockReset().mockResolvedValue([]);
});

afterEach(async () => {
	if (mounted) await unmount(mounted);
	mounted = undefined;
	document.body.innerHTML = '';
});

describe('a session that closed while the panel held it', () => {
	it.each(['expired', 'cancelled'])('says so, and offers a new start, once the session is %s', async (status) => {
		calls.read.mockResolvedValueOnce(session('s1', 'pending'));
		await open();
		await press(START);
		expect(button(REFRESH)).toBeTruthy();
		expect(button(START)).toBeUndefined();
		expect(note()).toBeNull();
		// The live region is there before the note, so the note is announced.
		const region = document.querySelector('.status-row')?.closest('[role="status"]');
		expect(region).toBeTruthy();

		calls.read.mockResolvedValueOnce(session('s1', status));
		await press(REFRESH);
		expect(note()?.textContent?.trim()).toBe(en['catalogs.punchout.sessionClosed']);
		expect(region?.contains(note())).toBe(true);
		expect(button(REFRESH)).toBeUndefined();

		calls.start.mockResolvedValueOnce({ session_id: 's2', start_url: '' });
		calls.read.mockResolvedValueOnce(session('s2', 'pending'));
		await press(START);
		expect(calls.start).toHaveBeenCalledTimes(2);
		expect(calls.read).toHaveBeenLastCalledWith('s2');
		expect(note()).toBeNull();
		expect(button(REFRESH)).toBeTruthy();
	});

	it('gives the new session its own timed re-read', async () => {
		const due = { cart_overdue_in_seconds: 0 };
		calls.read
			.mockResolvedValueOnce(session('s1', 'pending', due))
			.mockResolvedValueOnce(session('s1', 'expired'))
			.mockResolvedValueOnce(session('s2', 'pending', due))
			.mockResolvedValue(session('s2', 'pending', { cart_overdue: true }));
		await open();
		await press(START);
		await vi.waitFor(() => expect(note()).not.toBeNull());

		calls.start.mockResolvedValueOnce({ session_id: 's2', start_url: '' });
		await press(START);
		await vi.waitFor(() =>
			expect(document.querySelector('[data-testid="punchout-cart-overdue"]')).not.toBeNull()
		);
		expect(calls.read.mock.calls.map(([id]) => id)).toEqual(['s1', 's1', 's2', 's2']);
	});
});

describe('an inactive catalog', () => {
	it('says no session can be started and offers none', async () => {
		await open({ is_active: false });
		expect(button(START)).toBeUndefined();
		expect(document.querySelector('[data-testid="punchout-cannot-start"]')?.textContent?.trim()).toBe(
			en['catalogs.punchout.inactive']
		);
	});

	it('still opens a session left open, and offers no new start once it is closed', async () => {
		calls.list.mockResolvedValue([
			{ ...session('s1', 'returned'), cart_line_count: 1, created_at: '2026-12-24T10:00:00Z' }
		]);
		calls.read.mockResolvedValueOnce(session('s1', 'cancelled'));
		await open({ is_active: false });
		await press(en['catalogs.punchout.resume.open']);
		expect(note()?.textContent?.trim()).toBe(en['catalogs.punchout.inactive']);
		expect(button(START)).toBeUndefined();
	});
});
