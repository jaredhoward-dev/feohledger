import { describe, it, expect } from 'vitest';
import {
	CONTRACT_STATUSES,
	CONTRACT_TYPES,
	CONTRACT_TYPE_LABEL_KEYS,
	STATUS_LABEL_KEYS,
	contractStatusLabelKey,
	contractTypeLabelKey,
	contractCurrencyField,
	contractUpdateBody,
	CONTRACT_LOCKED_FIGURE_FIELDS
} from './contract';
import type { Contract, ContractCreate } from './contract';
import { EN_ALL } from '#lib/i18n/allMessages.ts';

/**
 * Map-completeness guard for the contract label maps.
 *
 * `Record<ContractStatus, MessageKey>` already fails `pnpm check` when a
 * status joins the union with no key — but a key that names nothing in the
 * catalogue typechecks fine and renders the raw key string in the badge
 * (`m()` falls back key → raw). So the compile-time half is the union and
 * this is the runtime half: every key a badge can reach must exist in `en`.
 *
 * These maps were hardcoded English until this test existed, which is how the
 * `/contracts` list rendered a translated lifecycle action beside an
 * untranslated `Active` badge.
 */
describe('STATUS_LABEL_KEYS', () => {
	it('names a real catalogue key for every status', () => {
		for (const status of CONTRACT_STATUSES) {
			const key = STATUS_LABEL_KEYS[status];
			expect(key, `${status} has no label key`).toBeTruthy();
			expect(Object.keys(EN_ALL), `${status} → "${key}" is not in the catalogue`).toContain(key);
		}
	});

	it('never uses the raw enum value as its own label', () => {
		for (const status of CONTRACT_STATUSES) {
			expect(EN_ALL[STATUS_LABEL_KEYS[status]]).not.toBe(status);
		}
	});

	it('contractStatusLabelKey resolves a known status and returns null otherwise', () => {
		for (const status of CONTRACT_STATUSES) {
			expect(contractStatusLabelKey(status)).toBe(STATUS_LABEL_KEYS[status]);
		}
		// The caller renders the raw value — visible and searchable — rather
		// than a blank badge, so a status the backend adds first degrades
		// gracefully until this map catches up.
		expect(contractStatusLabelKey('renegotiating')).toBeNull();
	});
});

describe('CONTRACT_TYPE_LABEL_KEYS', () => {
	it('names a real catalogue key for every contract type', () => {
		for (const type of CONTRACT_TYPES) {
			const key = CONTRACT_TYPE_LABEL_KEYS[type];
			expect(key, `${type} has no label key`).toBeTruthy();
			expect(Object.keys(EN_ALL), `${type} → "${key}" is not in the catalogue`).toContain(key);
		}
	});

	it('contractTypeLabelKey returns null for an unknown type', () => {
		expect(contractTypeLabelKey('other')).toBe('contracts.type.other');
		expect(contractTypeLabelKey('barter')).toBeNull();
	});
});

describe('contractCurrencyField', () => {
	it('sends the stated code, normalised', () => {
		expect(contractCurrencyField(' eur ')).toEqual({ currency: 'EUR' });
	});
	it.each(['', '   ', null, undefined, 'EU', 'E1R'])('sends no currency for %j — never a default', (raw) => {
		expect(contractCurrencyField(raw)).toEqual({});
	});
});

describe('contractUpdateBody', () => {
	const held = {
		id: 'c1',
		contract_number: 'MSA-1',
		title: 'Old',
		description: null,
		contract_type: 'service',
		status: 'terminated',
		vendor_id: 'v1',
		vendor_name: 'V',
		currency: null,
		total_value: 120000,
		spend_limit: '500.00',
		not_to_exceed: false,
		start_date: '2026-01-01',
		end_date: null,
		signed_date: null,
		auto_renew: false,
		renewal_term_months: null,
		renewal_notice_days: 30,
		renewal_alert_sent_at: null,
		payment_terms: null,
		owner_user_id: null,
		file_url: null,
		file_key: null,
		terms: null,
		line_items: [
			{ id: 'l2', line_number: 20, item_code: null, description: 'B', quantity: 2, unit_price: '5.00', total: '10.00', gl_account: null },
			{ id: 'l1', line_number: 10, item_code: null, description: 'A', quantity: 1, unit_price: '1.50', total: '1.50', gl_account: '6000' }
		],
		spend: null,
		created_at: '',
		updated_at: ''
	} as unknown as Contract;

	// What the modal builds from that contract untouched, but for the title.
	const form: ContractCreate = {
		contract_number: 'MSA-1',
		vendor_id: 'v1',
		title: 'New',
		description: null,
		contract_type: 'service',
		total_value: '120000.00',
		spend_limit: '500',
		not_to_exceed: false,
		start_date: '2026-01-01',
		end_date: null,
		signed_date: null,
		auto_renew: false,
		renewal_term_months: null,
		renewal_notice_days: 30,
		payment_terms: null,
		line_items: [
			{ line_number: 10, item_code: null, description: 'A', quantity: 1, unit_price: '1.50', total: '1.50', gl_account: '6000' },
			{ line_number: 20, item_code: null, description: 'B', quantity: 2, unit_price: '5.00', total: '10.00', gl_account: null }
		]
	};

	it('sends no figure the form merely resends — a title-only save on a NULL-currency contract', () => {
		const body = contractUpdateBody(form, held);
		for (const field of CONTRACT_LOCKED_FIGURE_FIELDS) {
			expect(body, field).not.toHaveProperty(field);
		}
		expect(body.title).toBe('New');
		expect(body.contract_number).toBe('MSA-1');
	});

	it('keeps the contract’s own line numbers equal (10, 20 are not 1, 2)', () => {
		const renumbered = {
			...form,
			line_items: form.line_items!.map((li, i) => ({ ...li, line_number: i + 1 }))
		};
		expect(contractUpdateBody(renumbered, held)).toHaveProperty('line_items');
	});

	it('sends each figure that differs, and a stated currency on a contract with none', () => {
		const body = contractUpdateBody(
			{ ...form, currency: 'EUR', total_value: '120000.01', not_to_exceed: true, end_date: '2027-01-01' },
			held
		);
		expect(body).toMatchObject({
			currency: 'EUR',
			total_value: '120000.01',
			not_to_exceed: true,
			end_date: '2027-01-01'
		});
		expect(body).not.toHaveProperty('spend_limit');
		expect(contractUpdateBody({ ...form, currency: 'USD' }, { ...held, currency: 'USD' })).not.toHaveProperty(
			'currency'
		);
	});
});
