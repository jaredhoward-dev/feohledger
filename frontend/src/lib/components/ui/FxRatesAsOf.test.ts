import { createRawSnippet } from 'svelte';
import { render } from 'svelte/server';
import { afterEach, describe, expect, it, vi } from 'vitest';

// The component reaches the i18n store, which reads `$app/env` — a SvelteKit
// virtual module the plain vitest config does not provide.
vi.mock('$app/env', () => ({ browser: false }));

import type { DisplayFxRate } from '#lib/types/fx.ts';
import { interpolate } from '#lib/i18n/interpolate.ts';
import { SUPPORTED_LOCALES } from '#lib/i18n/locale.ts';
import { loadAllMessages } from '#lib/i18n/allMessages.ts';
import { setActiveFormatLocale } from '#lib/i18n/formatLocale.ts';
import { formatDate } from '#lib/utils/time.ts';
import FxRatesAsOf from './FxRatesAsOf.svelte';
import KpiCard from './KpiCard.svelte';

/** How old a displayed figure's exchange rates are (decisions §985). */
const rate = (over: Partial<DisplayFxRate> = {}): DisplayFxRate => ({
	source_currency: 'EUR',
	target_currency: 'USD',
	rate: '1.0850',
	as_of: '2026-12-26T15:45:00+00:00',
	stale: false,
	...over
});

const html = (rates: DisplayFxRate[] | null | undefined) =>
	render(FxRatesAsOf, { props: { rates } }).body;

/** The visible text, whitespace collapsed (ICU puts U+202F before AM/PM). */
const text = (body: string) =>
	body
		.replace(/<!--.*?-->/g, '')
		.replace(/<[^>]*>/g, '')
		.replace(/\s+/g, ' ')
		.trim();

const at = (iso: string) =>
	formatDate(iso, '—', {
		month: 'short',
		day: 'numeric',
		year: 'numeric',
		hour: 'numeric',
		minute: '2-digit'
	}).replace(/\s+/g, ' ');

afterEach(() => setActiveFormatLocale(undefined));

describe('FxRatesAsOf', () => {
	it('dates fresh rates, with no warning', () => {
		setActiveFormatLocale('en-US');
		const out = html([rate()]);
		expect(text(out)).toBe(`Rates as of ${at('2026-12-26T15:45:00Z')}`);
		expect(text(out)).toMatch(/2026.*\d:45 [AP]M$/);
		expect(out).not.toContain('data-stale');
	});

	it('warns in words when any one rate is stale', () => {
		const out = html([rate(), rate({ source_currency: 'GBP', stale: true })]);
		expect(text(out)).toMatch(/^Warning: exchange rates may be out of date\. Rates as of /);
		expect(out).toContain('data-stale="true"');
	});

	it('names the oldest rate, compared as moments and not as strings', () => {
		// 16:30+02:00 is 14:30Z: the oldest, though its string sorts last.
		const out = html([
			rate({ as_of: '2026-12-26T15:45:00Z' }),
			rate({ source_currency: 'GBP', as_of: '2026-12-26T16:30:00+02:00' }),
			rate({ source_currency: 'ZAR', as_of: '2026-12-26T15:10:00Z' })
		]);
		expect(text(out)).toContain(at('2026-12-26T14:30:00Z'));
	});

	it('renders nothing when nothing was converted, or the field is absent', () => {
		for (const none of [[], null, undefined]) expect(html(none)).not.toContain('fx-rates-as-of');
	});

	it.each(SUPPORTED_LOCALES)('says both sentences in %s, and they differ', async (locale) => {
		const all = (await loadAllMessages(locale)) as Record<string, string>;
		const asOf = interpolate(all['common.fxRates.asOf'], { time: 'T' }, locale);
		const stale = interpolate(all['common.fxRates.stale'], { time: 'T' }, locale);
		expect(asOf).toContain('T');
		expect(stale).toContain('T');
		expect(stale).not.toBe(asOf);
	});

	it('has a place inside a KPI card, under the qualifier line', () => {
		const foot = createRawSnippet(() => ({ render: () => '<p id="foot">rates</p>' }));
		const props = { value: 'Ready', label: 'Close readiness', sub: 'Threshold $500.00' };
		const out = render(KpiCard, { props: { ...props, foot } }).body;
		expect(out.indexOf('Threshold')).toBeGreaterThan(-1);
		expect(out.indexOf('id="foot"')).toBeGreaterThan(out.indexOf('Threshold'));
		expect(render(KpiCard, { props }).body).not.toContain('id="foot"');
	});
});
