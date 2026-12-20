import { describe, expect, it } from 'vitest';
import { canOverrideDelete, overrideReasonReady } from './overrideReason.ts';
import { enSettings } from '#lib/i18n/locales/settings/en.ts';

describe('overrideReasonReady', () => {
	it('judges the reason trimmed, as the server does', () => {
		expect(overrideReasonReady('')).toBe(false);
		expect(overrideReasonReady(' '.repeat(40))).toBe(false);
		expect(overrideReasonReady('  too short  ')).toBe(false);
		expect(overrideReasonReady('Ticket 118: vendor abandoned it')).toBe(true);
	});
});

describe('canOverrideDelete (decisions §864)', () => {
	const holds = { open_invoices: 1 };

	it('is offered to an admin for a member open records hold', () => {
		expect(canOverrideDelete({ isAdmin: true, isOwner: false, holds })).toBe(true);
	});

	it('is never offered to a user-manager who is not an admin, nor for the owner', () => {
		expect(canOverrideDelete({ isAdmin: false, isOwner: false, holds })).toBe(false);
		expect(canOverrideDelete({ isAdmin: true, isOwner: true, holds })).toBe(false);
	});

	it('is not offered when nothing open holds them (another cause refused it)', () => {
		for (const none of [undefined, null, {}, { open_invoices: 0 }, 'x']) {
			expect(canOverrideDelete({ isAdmin: true, isOwner: false, holds: none })).toBe(false);
		}
	});
});

describe('the override dialogs state the real risk (decisions §864)', () => {
	// Segregation compares account ids, and an address added again is a new
	// account in none of the open records' sets: the dialog must not promise
	// the kept id protects anything (`docs/known-issues.md`, keep the id on
	// re-add).
	it.each(['admin.users.deleteOverride.body', 'admin.privacy.override.body'] as const)(
		'%s warns that a re-added address is a new account the records do not stop',
		(key) => {
			const body = enSettings[key];
			expect(body).toContain('becomes a new account');
			expect(body).toContain('will not stop it');
			expect(body).not.toMatch(/nobody added later/i);
		}
	);
});
