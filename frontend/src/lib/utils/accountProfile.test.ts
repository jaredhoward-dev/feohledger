import { describe, expect, it } from 'vitest';
import { PROFILE_NAME_LOCK_KEYS, profileNameLock } from './accountProfile.ts';
import { EN_ALL } from '#lib/i18n/allMessages.ts';

const base = { has_password: true, password_sign_in_closed: false };

describe('profileNameLock', () => {
	it('leaves the name editable when the server says this session may change it', () => {
		expect(profileNameLock({ ...base, account_profile_editable: true })).toBeNull();
	});

	it('reads an older response without the flag as editable', () => {
		expect(profileNameLock(base)).toBeNull();
		expect(profileNameLock(null)).toBeNull();
	});

	it('never sends a person with no password to sign in with one', () => {
		expect(
			profileNameLock({ ...base, has_password: false, account_profile_editable: false })
		).toBe('managed');
	});

	it('does not call a person with a password one without, where it is not accepted here', () => {
		expect(
			profileNameLock({ ...base, password_sign_in_closed: true, account_profile_editable: false })
		).toBe('closedHere');
	});

	it('has a sentence for every lock, and only the no-password one says there is none', () => {
		expect(Object.keys(PROFILE_NAME_LOCK_KEYS).sort()).toEqual(['closedHere', 'managed', 'proof']);
		expect(EN_ALL[PROFILE_NAME_LOCK_KEYS.managed]).not.toMatch(/sign in/i);
		expect(EN_ALL[PROFILE_NAME_LOCK_KEYS.managed]).toMatch(/without a password of your own/);
		expect(EN_ALL[PROFILE_NAME_LOCK_KEYS.closedHere]).not.toMatch(/without a password/);
	});

	it('points a person with a usable password at signing in with it', () => {
		expect(profileNameLock({ ...base, account_profile_editable: false })).toBe('proof');
	});
});
