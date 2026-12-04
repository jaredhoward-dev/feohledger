import { describe, expect, it } from 'vitest';
import {
	bankLayout,
	bankPayload,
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
