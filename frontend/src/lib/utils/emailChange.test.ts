import { describe, expect, it } from 'vitest';
import { lockedAddressKey } from './emailChange.ts';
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
