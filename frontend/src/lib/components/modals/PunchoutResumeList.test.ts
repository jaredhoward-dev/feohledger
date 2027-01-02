import { render } from 'svelte/server';
import { describe, expect, it, vi } from 'vitest';

vi.mock('#lib/i18n/store.svelte.ts', async () => {
	const { en } = await import('#lib/i18n/locales/en.ts');
	const { interpolate } = await import('#lib/i18n/interpolate.ts');
	return {
		m: (key: string, params?: Record<string, string | number>) =>
			interpolate((en as Record<string, string>)[key] ?? key, params, 'en')
	};
});

import PunchoutResumeList from './PunchoutResumeList.svelte';
import punchoutModal from './PunchoutModal.svelte?raw';
import type { PunchoutSessionSummary } from '#lib/types/catalog.ts';
import { en } from '#lib/i18n/locales/en.ts';
import { messages as de } from '#lib/i18n/locales/de.ts';
import { messages as fr } from '#lib/i18n/locales/fr.ts';
import { messages as es } from '#lib/i18n/locales/es.ts';
import { messages as ptBR } from '#lib/i18n/locales/pt-BR.ts';
import { messages as ja } from '#lib/i18n/locales/ja.ts';

/**
 * A buyer closes a session they left open from its row (decisions §970). The
 * list asks; `PunchoutModal` holds which row is being asked about and makes
 * the call. These pin what each row offers in each of those states.
 */

function session(id: string, status: string): PunchoutSessionSummary {
	const returned = status === 'returned';
	return {
		id,
		catalog_id: 'cat-1',
		status,
		cart_line_count: returned ? 2 : 0,
		cart_total: returned ? 31.5 : null,
		currency: returned ? 'USD' : null,
		created_at: '2026-12-24T10:00:00+00:00',
		returned_at: returned ? '2026-12-24T10:20:00+00:00' : null
	} as PunchoutSessionSummary;
}

const SESSIONS = [session('ret', 'returned'), session('pen', 'pending')];

function rows(props: Record<string, unknown> = {}): Record<string, string> {
	const html = render(PunchoutResumeList, {
		props: {
			sessions: SESSIONS,
			onresume: () => {},
			onaskdiscard: () => {},
			onkeep: () => {},
			ondiscard: () => {},
			...props
		}
	}).body;
	const items = html.match(/<li\b[\s\S]*?<\/li>/g) ?? [];
	expect(items).toHaveLength(SESSIONS.length);
	const [ret = '', pen = ''] = items;
	return { ret, pen };
}

const buttons = (li: string) =>
	[...li.matchAll(/<button\b([^>]*)>([\s\S]*?)<\/button>/g)].map((x) => ({
		attrs: x[1],
		// The server render puts hydration comments around the text; read the
		// text between them (this compares a label, it sanitizes nothing).
		text: x[2]
			.split(/<!--[\s\S]*?-->/)
			.join('')
			.trim()
	}));

describe('PunchoutResumeList', () => {
	it('offers Resume and Discard on every open session, each named by its start', () => {
		for (const li of Object.values(rows())) {
			const [resume, discard] = buttons(li);
			expect(buttons(li)).toHaveLength(2);
			expect(resume.text).toBe('Resume');
			expect(discard.text).toBe('Discard');
			expect(discard.attrs).toMatch(/aria-label="Discard the session started [^"]*2026[^"]*"/);
			expect(discard.attrs).toMatch(/type="button"/);
			expect(discard.attrs).not.toMatch(/\bdisabled\b/);
			expect(li).not.toContain('punchout-discard-confirm');
		}
	});

	it('asks again in the row before discarding, and says when a cart goes with it', () => {
		const pending = rows({ confirmingId: 'pen' });
		expect(pending.pen).toContain('Discard this session?');
		expect(buttons(pending.pen).map((b) => b.text)).toEqual(['Discard', 'Keep']);
		expect(buttons(pending.pen)[0].attrs).toMatch(/class="[^"]*btn-danger/);
		// The other row is as it was.
		expect(buttons(pending.ret).map((b) => b.text)).toEqual(['Resume', 'Discard']);

		const returned = rows({ confirmingId: 'ret' });
		expect(returned.ret).toContain('Discard this session and its cart?');
		expect(returned.ret).not.toContain('Discard this session?');
	});

	it('says which session is being discarded and holds every other action', () => {
		const { ret, pen } = rows({ confirmingId: 'pen', discardingId: 'pen' });
		expect(buttons(pen).map((b) => b.text)).toEqual(['Discarding…', 'Keep']);
		for (const b of [...buttons(pen), ...buttons(ret)]) {
			expect(b.attrs).toMatch(/\bdisabled\b/);
		}
	});

	it.each([[{ busy: true }], [{ openingId: 'ret' }]])(
		'holds Discard while the panel is busy with %j',
		(props) => {
			for (const li of Object.values(rows(props))) {
				expect(buttons(li)[1].attrs).toMatch(/\bdisabled\b/);
			}
		}
	);

	it('has every sentence in all six locales, the question differing with a cart', () => {
		const keys = [
			'catalogs.punchout.resume.discard',
			'catalogs.punchout.resume.discardAria',
			'catalogs.punchout.resume.discardConfirm',
			'catalogs.punchout.resume.discardConfirmCart',
			'catalogs.punchout.resume.discardKeep',
			'catalogs.punchout.resume.discarding',
			'catalogs.punchout.toast.discarded',
			'catalogs.punchout.toast.discardFailed'
		] as const;
		for (const [name, cat] of Object.entries({ en, de, fr, es, 'pt-BR': ptBR, ja })) {
			const messages = cat as Record<string, string>;
			for (const key of keys) expect(messages[key], `${name} ${key}`).toMatch(/\S/);
			expect(messages['catalogs.punchout.resume.discardAria'], name).toContain('{date}');
			expect(messages['catalogs.punchout.resume.discardConfirm'], name).not.toBe(
				messages['catalogs.punchout.resume.discardConfirmCart']
			);
			if (name !== 'en') {
				expect(messages['catalogs.punchout.resume.discardConfirm'], name).not.toBe(
					en['catalogs.punchout.resume.discardConfirm']
				);
			}
		}
	});
});

describe('PunchoutModal discarding a session', () => {
	it('drops the row on success and reads the list again on a refusal', () => {
		const body = /async function discard\(sessionId: string\) \{([\s\S]*?)\n\t\}\n/.exec(
			punchoutModal
		)?.[1];
		expect(body).toBeTruthy();
		expect(body).toContain('await discardPunchoutSession(sessionId)');
		expect(body).toMatch(/openSessions = openSessions\.filter\(\(s\) => s\.id !== sessionId\)/);
		expect(body).toMatch(/catch \(err\) \{[\s\S]*await loadOpenSessions\(\)/);
		expect(body).toMatch(/finally \{[\s\S]*discardingId = null;[\s\S]*confirmingId = null;/);
	});

	it('discards only after the row has asked', () => {
		expect(punchoutModal).toContain('onaskdiscard={(id) => (confirmingId = id)}');
		expect(punchoutModal).toContain('onkeep={() => (confirmingId = null)}');
		expect(punchoutModal).toContain('ondiscard={discard}');
	});
});
