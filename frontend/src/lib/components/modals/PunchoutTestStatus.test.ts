import { render } from 'svelte/server';
import { beforeAll, describe, expect, it, vi } from 'vitest';

vi.mock('#lib/i18n/store.svelte.ts', async () => {
	const { EN_ALL } = await import('#lib/i18n/allMessages.ts');
	const { interpolate } = await import('#lib/i18n/interpolate.ts');
	const text = EN_ALL as Record<string, string>;
	return {
		m: (key: string, params?: Record<string, string | number>) =>
			interpolate(text[key] ?? key, params, 'en'),
		hasMessage: (key: string) => key in text
	};
});

import PunchoutTestStatus from './PunchoutTestStatus.svelte';
import panel from './PunchoutTestPanel.svelte?raw';
import punchoutModal from './PunchoutModal.svelte?raw';
import type { PunchoutTest } from '#lib/types/catalog.ts';
import { loadRefusalRegistry } from '#lib/api/refusalRegistry.svelte.ts';
import { loadAllMessages } from '#lib/i18n/allMessages.ts';
import { SUPPORTED_LOCALES } from '#lib/i18n/locale.ts';

/**
 * An administrator's test of a supplier's returns says whether one arrived and
 * was verified, arrived and was not (and why), or has not arrived (decisions
 * §991).
 */

const WAITING: PunchoutTest = {
	id: 't',
	catalog_id: 'c',
	status: 'pending',
	start_url: 'https://supplier.example/punchout?x=1',
	started_at: '2026-12-26T10:00:00+00:00',
	outcome: null,
	outcome_at: null,
	problem: null,
	overdue: false
};
const AT = '2026-12-26T10:05:00+00:00';

function html(test: PunchoutTest | null, props: Record<string, unknown> = {}): string {
	return render(PunchoutTestStatus, {
		props: { test, onstart: () => {}, oncheck: () => {}, ...props }
	}).body;
}

const buttons = (body: string) => [...body.matchAll(/<button\b[^>]*>/g)].map((x) => x[0]);

// The app loads the coded refusals as a lazy chunk at startup.
beforeAll(loadRefusalRegistry);

describe('PunchoutTestStatus', () => {
	it('offers only a start for a catalog never tested', () => {
		const body = html(null);
		expect(body).toContain('Start a test');
		expect(buttons(body)).toHaveLength(1);
		expect(body).not.toContain('punchout-test-result');
	});

	it('says nothing has arrived, and what to check once it is overdue', () => {
		const waiting = html(WAITING);
		expect(waiting).toContain('No return has arrived yet.');
		expect(waiting).toContain('Check for the return');
		expect(waiting).toContain('href="https://supplier.example/punchout?x=1"');

		const overdue = html({ ...WAITING, overdue: true });
		expect(overdue).toContain('including everything after the question mark');
	});

	it.each([
		['punchout_test_not_signed', 'The return had no signature.'],
		['punchout_test_wrong_signature', "The return's signature is wrong."],
		['punchout_test_too_large', 'too large to be read'],
		['punchout_test_secret_not_set', 'no signing secret set']
	])('says an unverified return arrived, and why: %s', (code, sentence) => {
		const body = html({
			...WAITING,
			outcome: 'not_verified',
			outcome_at: AT,
			problem: { code, message: 'server English', params: {} }
		});
		expect(body).toContain('A return arrived, but it was not accepted');
		expect(body).toContain(sentence);
		expect(body).not.toContain('server English');
		// The supplier can correct it and send again.
		expect(body).toContain('Check for the return');
	});

	it('tells a cart nobody could use from a signature problem', () => {
		const body = html({
			...WAITING,
			outcome: 'cart_refused',
			outcome_at: AT,
			problem: { code: 'mixed_cart_currency', message: 'x', params: {} }
		});
		expect(body).toContain('arrived correctly signed, but');
		expect(body).toContain('more than one currency');
	});

	it('says a verified return arrived, and offers only another test', () => {
		const body = html({
			...WAITING,
			status: 'returned',
			start_url: null,
			outcome: 'verified',
			outcome_at: AT
		});
		expect(body).toContain('The return arrived, correctly signed');
		expect(buttons(body)).toHaveLength(1);
		expect(body).toContain('Start a new test');
		expect(body).not.toContain('<a ');
	});

	it('says an expired test expired, unless a return had arrived', () => {
		const expired = { ...WAITING, status: 'expired', start_url: null };
		expect(html(expired)).toContain('This test expired.');
		const answered = html({ ...expired, outcome: 'not_verified', outcome_at: AT });
		expect(answered).toContain('A return arrived, but');
		expect(answered).not.toContain('This test expired.');
		expect(buttons(answered)).toHaveLength(1);
	});

	it('states the result in a live region that is there before it is', () => {
		expect(html(null)).toMatch(/role="status"/);
	});

	it.each([[{ starting: true }], [{ checking: true }]])('holds both buttons while %j', (busy) => {
		const found = buttons(html(WAITING, busy));
		expect(found).toHaveLength(2);
		for (const b of found) expect(b).toMatch(/\bdisabled\b/);
	});

	it('links to nothing but an http(s) page', () => {
		expect(html({ ...WAITING, start_url: 'javascript:alert(1)' })).not.toContain('<a ');
	});

	it('is mounted for an administrator only, and reads the last test on opening', () => {
		expect(punchoutModal).toMatch(
			/\{#if auth\.hasAnyRole\('admin'\)\}\s*<PunchoutTestPanel catalogId=\{catalog\.id\} \/>/
		);
		expect(panel).toMatch(/onMount\(load\)/);
	});

	it('has its own sentence for each state in all six locales', async () => {
		const states = ['waiting', 'notArrived', 'expired', 'verified', 'cartRefused', 'notVerified'];
		for (const locale of SUPPORTED_LOCALES) {
			const all = (await loadAllMessages(locale)) as Record<string, string>;
			const texts = states.map((s) => all[`catalogs.punchout.test.${s}`]);
			expect(new Set(texts).size, locale).toBe(states.length);
			expect(texts.every(Boolean), locale).toBe(true);
		}
	});
});
