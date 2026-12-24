import { describe, expect, it } from 'vitest';
import { confirmFailure, isAddressRefusal, lockedAddressKey } from './emailChange.ts';
import { enWorkspaces } from '#lib/i18n/locales/workspaces/en.ts';

describe('lockedAddressKey', () => {
	it('states each reason, and never nothing', () => {
		const said = [
			'account_proof_required',
			'email_change_ownership_open',
			'email_change_managed',
			'something_newer',
			null
		].map((reason) => enWorkspaces[lockedAddressKey(reason)]);
		expect(new Set(said).size).toBe(3);
		expect(said.every(Boolean)).toBe(true);
	});
});

describe('confirmFailure', () => {
	it.each([
		['changed', { status: 503, code: 'email_changed_not_signed_out' }],
		['spent', { status: 410, code: 'email_change_invalid' }],
		['final', { status: 409, code: 'email_change_managed' }],
		['final', { status: 403, code: 'account_proof_required' }],
		['retry', { status: 429, code: null }],
		['retry', { status: 503, code: 'email_change_unavailable' }],
		['retry', { status: 500, code: null }],
		['retry', new TypeError('Failed to fetch')],
		['retry', undefined]
	])('%s', (expected, err) => {
		expect(confirmFailure(err)).toBe(expected);
	});
});

describe('isAddressRefusal', () => {
	it('takes only what is wrong with the typed address', () => {
		expect(isAddressRefusal('email_change_same_address')).toBe(true);
		expect(isAddressRefusal('email_change_address_invalid')).toBe(true);
		expect(isAddressRefusal('email_change_managed')).toBe(false);
		expect(isAddressRefusal(null)).toBe(false);
	});
});
