import { describe, expect, it } from 'vitest';
import { canOverrideDelete, overrideReasonReady } from './overrideReason.ts';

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
