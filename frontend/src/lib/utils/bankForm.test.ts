import { describe, expect, it } from 'vitest';
import {
	apBankChangePayload,
	bankLayout,
	bankPayload,
	hasNumbers,
	NUMBER_FIELDS,
	missingFields,
	serverFieldErrors,
	visibleFields,
} from './bankForm.ts';

describe('bankLayout', () => {
	it('picks the layout the destination country needs', () => {
		expect(bankLayout('us')).toBe('us');
		expect(bankLayout('GB')).toBe('gb');
		expect(bankLayout('DE')).toBe('iban');
		expect(bankLayout('ZA')).toBe('swift');
		expect(bankLayout('')).toBeNull();
		expect(bankLayout('U1')).toBeNull();
	});
});

describe('missingFields', () => {
	it('asks for a country before anything else', () => {
		expect(missingFields('', { account_number: '123' })).toEqual({ country: 'required' });
	});

	it('refuses an account number with no routing number for a US bank', () => {
		expect(missingFields('US', { account_number: '12345678' })).toEqual({
			routing_number: 'required',
		});
	});

	it('asks for IBAN and SWIFT in an IBAN country', () => {
		expect(missingFields('FR', {})).toEqual({ iban: 'required', swift_bic: 'required' });
	});
});

describe('bankPayload', () => {
	it('sends only the fields the chosen country shows', () => {
		// A routing number typed before switching to the UK is not sent.
		expect(
			bankPayload('GB', {
				routing_number: '021000021',
				sort_code: '20-00-00',
				account_number: ' 12345678 ',
			})
		).toEqual({ country: 'GB', sort_code: '20-00-00', account_number: '12345678' });
		expect(visibleFields('us')).toContain('wire_routing_number');
		expect(visibleFields(null)).toEqual([]);
	});
});

describe('serverFieldErrors', () => {
	it('reads the coded refusal and ignores anything else', () => {
		expect(
			serverFieldErrors({
				code: 'bank_details_invalid',
				params: { fields: { iban: 'country_mismatch', routing_number: 'bogus' } },
			})
		).toEqual({ iban: 'country_mismatch' });
		expect(serverFieldErrors({ code: 'other', params: {} })).toBeNull();
		expect(serverFieldErrors(new Error('boom'))).toBeNull();
	});
});

describe('apBankChangePayload (the AP bank-change dialog)', () => {
	const base = {
		country: 'us',
		bank_name: 'First Bank',
		numbers: {},
		counterparty_id: '',
		account_last4: '4321',
		routing_last4: '0021',
		wire_routing_last4: '9593',
		mailing_address: { street: '', city: '', state: '', postal: '', country: '' },
	};

	it('sends no full-number key when none was typed, so the numbers on file survive', () => {
		const out = apBankChangePayload(base);
		for (const field of NUMBER_FIELDS) expect(out).not.toHaveProperty(field);
		expect(out).toMatchObject({ country: 'US', bank_name: 'First Bank', account_last4: '4321' });
	});

	it('a new US account replaces the old one whole, wire ABA included', () => {
		const out = apBankChangePayload({
			...base,
			numbers: { routing_number: ' 021-000-021 ', account_number: '1234 5678 90' },
		});
		expect(out).toMatchObject({
			routing_number: '021000021',
			account_number: '1234567890',
			// Not typed → cleared, or wires would still go to the old bank.
			wire_routing_number: '',
			sort_code: '',
			iban: '',
			swift_bic: '',
			// Display digits follow the new numbers, not the old account's.
			account_last4: '7890',
			routing_last4: '0021',
			wire_routing_last4: '',
			// The old account's type and legacy BIC spellings go with it.
			account_type: '',
			bic: '',
			swift: '',
		});
	});

	it('only the chosen country\'s fields travel; a UK sort code shows its last 2', () => {
		const out = apBankChangePayload({
			...base,
			country: 'GB',
			numbers: { sort_code: '12-34-56', account_number: '12345678', routing_number: '021000021' },
		});
		expect(out).toMatchObject({
			sort_code: '12-34-56',
			account_number: '12345678',
			routing_number: '',
			routing_last4: '56',
			account_last4: '5678',
		});
	});

	it('normalizes an IBAN and BIC', () => {
		const out = apBankChangePayload({
			...base,
			country: 'de',
			numbers: { iban: 'de89 3704 0044 0532 0130 00', swift_bic: 'cobadeffxxx' },
		});
		expect(out).toMatchObject({
			iban: 'DE89370400440532013000',
			swift_bic: 'COBADEFFXXX',
			account_number: '',
		});
	});

	it('hasNumbers ignores the bank name and fields of another country', () => {
		expect(hasNumbers('US', { bank_name: 'x' })).toBe(false);
		expect(hasNumbers('US', { iban: 'DE89' })).toBe(false);
		expect(hasNumbers('US', { account_number: '1' })).toBe(true);
	});
});
