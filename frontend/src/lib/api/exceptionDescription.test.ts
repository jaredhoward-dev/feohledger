/**
 * The queue's half of the exception-description contract (migration 0103).
 *
 * Pins the fallback order `exceptionDescription.ts` documents: no code → the
 * server's sentence; an unrenderable code → the WHOLE server sentence with no
 * duplicate findings list; a renderable composite → a localized frame plus each
 * finding localized (or its own English when this build predates its code).
 */
import { afterEach, describe, expect, it } from 'vitest';
import { exceptionDescriptionText, exceptionDescriptionTitle } from './exceptionDescription';
import { en } from '../i18n/locales/en';
import { messages as de } from '../i18n/locales/de';
import { interpolate } from '../i18n/interpolate';
import { setActiveFormatLocale } from '../i18n/formatLocale';

function translator(catalogue: Record<string, string>, locale: string) {
	return (key: string, params?: Record<string, string | number>) =>
		interpolate(catalogue[key], params, locale);
}

const translateEn = translator(en, 'en');
const translateDe = translator(de, 'de');

const LINE_OVER = {
	code: 'price_variance_over',
	params: {
		deltaPct: '+20.0',
		item: 'Widget',
		unitPrice: '12.00',
		baselineUnitPrice: '10.00',
		currency: 'ZAR'
	},
	message: "Unit price +20.0% over this vendor's baseline for Widget (12.00 ZAR vs 10.00 ZAR)"
};

describe('exceptionDescriptionText', () => {
	it('renders a human-authored description (no code) as written', () => {
		expect(
			exceptionDescriptionText({ description: 'Wrong PO, please resubmit' }, translateDe)
		).toEqual({ summary: 'Wrong PO, please resubmit', findings: [] });
	});

	it('returns null when there is nothing to show', () => {
		expect(exceptionDescriptionText({ description: null }, translateEn)).toBeNull();
	});

	it('localizes a single finding in the warning’s own wording, no hardcoded $', () => {
		const out = exceptionDescriptionText(
			{
				description: 'Round amount: 5000.00 ZAR',
				description_code: 'round_amount',
				description_params: { amount: '5000.00', currency: 'ZAR' }
			},
			translateDe
		);
		expect(out?.findings).toEqual([]);
		expect(out?.summary).toMatch(/^Runder Betrag: /);
		expect(out?.summary).toContain('ZAR');
		expect(out?.summary).not.toContain('$');
	});

	it('decomposes a composite into a localized frame plus each finding', () => {
		const out = exceptionDescriptionText(
			{
				description: 'joined English fallback',
				description_code: 'exception.price_variance_findings',
				description_params: {
					count: 2,
					findings: [
						LINE_OVER,
						// A finding whose code this build predates keeps its own English.
						{ code: 'price_variance_sideways', params: {}, message: 'Server-only finding' }
					]
				}
			},
			translateDe
		);
		expect(out?.summary).toContain('2 Positionen');
		expect(out?.findings).toHaveLength(2);
		expect(out?.findings[0]).toMatch(/^Einzelpreis .* für Widget /);
		expect(out?.findings[0]).not.toContain('$');
		expect(out?.findings[1]).toBe('Server-only finding');
	});

	it('frames a billing-drift row in the reader\'s language (decisions §833)', () => {
		const out = exceptionDescriptionText(
			{
				description: 'joined English fallback',
				description_code: 'exception.billing_drift_findings',
				description_params: {
					count: 2,
					findings: [
						{
							code: 'new_charge_line',
							params: { item: 'Fraud Protection Program' },
							message: 'english line'
						},
						{ code: 'billing_sideways', params: {}, message: 'Server-only finding' }
					]
				}
			},
			translateDe
		);
		expect(out?.summary).toContain('2 Befunde zur Abrechnungsabweichung');
		expect(out?.findings).toHaveLength(2);
		expect(out?.findings[0]).not.toBe('english line');
		expect(out?.findings[0]).toContain('Fraud Protection Program');
		expect(out?.findings[1]).toBe('Server-only finding');
	});

	it('falls back to the whole description — without a duplicate list — for an unknown frame', () => {
		const out = exceptionDescriptionText(
			{
				description: 'Frame from the future: A; B',
				description_code: 'exception.from_the_future',
				description_params: { findings: [LINE_OVER] }
			},
			translateEn
		);
		expect(out).toEqual({ summary: 'Frame from the future: A; B', findings: [] });
	});

	it('falls back when a known code arrives with a missing parameter', () => {
		const out = exceptionDescriptionText(
			{
				description: 'Round amount: 5000.00 ZAR',
				description_code: 'round_amount',
				description_params: { currency: 'ZAR' }
			},
			translateEn
		);
		expect(out).toEqual({ summary: 'Round amount: 5000.00 ZAR', findings: [] });
	});

	// decisions §319: the ERP reconciliation sentences are catalogued too.
	it('localizes an ERP sentence, keeping the product name as written', () => {
		const out = exceptionDescriptionText(
			{
				description: 'QuickBooks Online reports this bill paid, but …',
				description_code: 'exception.erp_paid_unrecorded_in_run',
				description_params: { erp: 'QuickBooks Online' }
			},
			translateDe
		);
		expect(out?.findings).toEqual([]);
		expect(out?.summary).toMatch(/^QuickBooks Online meldet /);
		expect(out?.summary).toContain('Zahlungslauf');
	});

	it('says the locale’s own "your accounting system" for an ERP with no product name', () => {
		const out = exceptionDescriptionText(
			{
				description: 'Your accounting system reports this bill voided or cancelled, …',
				description_code: 'exception.erp_voided_after_post_unnamed',
				description_params: {}
			},
			translateDe
		);
		expect(out?.summary).toMatch(/^Ihr Buchhaltungssystem meldet /);
	});

	// The payment write-back / sync-back sentences (§331 follow-up): no ids, no
	// API path, and the open balance formatted as money in the reader's locale.
	it('localizes the write-back open-balance sentence with its money figure', () => {
		const out = exceptionDescriptionText(
			{
				description: 'QuickBooks Online recorded this invoice’s payment, but …',
				description_code: 'exception.erp_payment_writeback_balance_open',
				description_params: { erp: 'QuickBooks Online', amount: '2.00', currency: 'EUR' }
			},
			translateDe
		);
		expect(out?.summary).toMatch(/^QuickBooks Online hat die Zahlung /);
		// Money goes through the shared formatter with the row's currency.
		expect(out?.summary).toContain('€2.00');
		expect(out?.summary).not.toContain('{amount}');
	});

	// Decisions §585: while a discount credit of ours may stand, the open
	// balance names it (or the marker to look for) instead of asking a person
	// to close the difference, which would book the discount twice.
	it('localizes the pending discount credit, naming the credit', () => {
		const out = exceptionDescriptionText(
			{
				description: 'QuickBooks Online recorded this invoice’s payment, but …',
				description_code: 'exception.erp_discount_credit_pending',
				description_params: {
					erp: 'QuickBooks Online',
					amount: '2.00',
					currency: 'EUR',
					credit: 'VC-7'
				}
			},
			translateDe
		);
		expect(out?.summary).toMatch(/^QuickBooks Online hat die Zahlung /);
		expect(out?.summary).toContain('Gutschrift VC-7');
		expect(out?.summary).toContain('€2.00');
		expect(out?.summary).not.toContain('Gleichen Sie die Differenz');
	});

	it('localizes the unidentified discount credit, naming the marker to check for', () => {
		const out = exceptionDescriptionText(
			{
				description: 'Your accounting system recorded this invoice’s payment, but …',
				description_code: 'exception.erp_discount_credit_pending_unidentified_unnamed',
				description_params: {
					amount: '2.00',
					currency: 'EUR',
					marker: 'FeohLedger discount 3f2b'
				}
			},
			translateDe
		);
		expect(out?.summary).toMatch(/^Ihr Buchhaltungssystem hat die Zahlung /);
		expect(out?.summary).toContain('„FeohLedger discount 3f2b“');
		expect(out?.summary).not.toContain('{marker}');
	});

	it('localizes the sync-back failure, which names no ERP', () => {
		const out = exceptionDescriptionText(
			{
				description: 'This invoice’s payment settled, but …',
				description_code: 'exception.erp_sync_back_failed',
				description_params: {}
			},
			translateDe
		);
		expect(out?.summary).toContain('Verbuchung im Buchhaltungssystem wiederholen');
		expect(out?.summary).not.toMatch(/\/api\//);
	});

	it('falls back to English when a named ERP sentence arrives without the name', () => {
		const out = exceptionDescriptionText(
			{
				description: 'Xero reports this bill paid, but …',
				description_code: 'exception.erp_settled_short',
				description_params: {}
			},
			translateDe
		);
		expect(out).toEqual({ summary: 'Xero reports this bill paid, but …', findings: [] });
	});
});

describe('a `list` parameter (decisions §612)', () => {
	afterEach(() => setActiveFormatLocale(undefined));

	const conflict = {
		description: 'Approval chain cannot clear at “Directors”, “Board”: …',
		description_code: 'exception.approval_chain_conflict',
		description_params: { levels: ['Directors', 'Board'], conflict_set: 'abc' }
	};

	it('quotes and joins the level names in the reader’s locale', () => {
		setActiveFormatLocale('de');
		const out = exceptionDescriptionText(conflict, translateDe);
		expect(out?.summary).toContain('bei „Directors“ und „Board“ nicht');
		expect(out?.summary).not.toContain('“Directors”');
	});

	it('uses English quotes for an English reader', () => {
		setActiveFormatLocale('en');
		const out = exceptionDescriptionText(conflict, translateEn);
		expect(out?.summary).toContain('at “Directors”, “Board”:');
	});

	it('falls back to the server sentence when the list arrives pre-joined', () => {
		const out = exceptionDescriptionText(
			{ ...conflict, description_params: { levels: '“Directors”' } },
			translateDe
		);
		expect(out).toEqual({ summary: conflict.description, findings: [] });
	});
});

describe('exceptionDescriptionTitle', () => {
	it('puts the summary and each finding on its own line', () => {
		expect(exceptionDescriptionTitle({ summary: 'S', findings: ['A', 'B'] })).toBe('S\nA\nB');
	});
});
