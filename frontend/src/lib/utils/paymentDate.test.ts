import { describe, expect, it } from 'vitest';
import { paymentDateQualifierKey, paymentHistoryDate } from './paymentDate.ts';

const CREATED = '2026-06-01T10:00:00Z';
const COMPLETED = '2026-06-20T10:00:00Z';

describe('paymentHistoryDate', () => {
	it('shows a completed payment its paid day, unqualified', () => {
		expect(paymentHistoryDate({ status: 'completed', created_at: CREATED, completed_at: COMPLETED })).toEqual({
			at: COMPLETED,
			qualifier: null
		});
	});

	it('marks an in-flight payment by its created day as not yet paid', () => {
		for (const status of ['pending', 'submitted', 'processing', 'pending_compliance']) {
			expect(paymentHistoryDate({ status, created_at: CREATED, completed_at: null })).toEqual({
				at: CREATED,
				qualifier: 'createdOn'
			});
		}
	});

	it('never reads a failure day as a paid day', () => {
		for (const status of ['failed', 'cancelled', 'voided']) {
			expect(paymentHistoryDate({ status, created_at: CREATED, completed_at: COMPLETED })).toEqual({
				at: CREATED,
				qualifier: 'created'
			});
		}
	});

	it("says a card leg's date is the day its card was issued (§790)", () => {
		expect(
			paymentHistoryDate({
				status: 'completed',
				created_at: CREATED,
				completed_at: COMPLETED,
				card_charge_settled: false
			})
		).toEqual({ at: COMPLETED, qualifier: 'cardNotCharged' });
		expect(
			paymentHistoryDate({
				status: 'completed',
				created_at: CREATED,
				completed_at: COMPLETED,
				card_charge_settled: true
			})
		).toEqual({ at: COMPLETED, qualifier: 'cardIssued' });
	});

	it('falls back to the created day when a completed row carries no completed_at', () => {
		expect(paymentHistoryDate({ status: 'completed', created_at: CREATED })).toEqual({
			at: CREATED,
			qualifier: 'created'
		});
	});
});

describe('paymentDateQualifierKey', () => {
	it('maps each qualifier to its message, and a paid day to none', () => {
		expect(paymentDateQualifierKey(null)).toBeNull();
		expect(paymentDateQualifierKey('createdOn')).toBe('payments.history.createdOn');
		expect(paymentDateQualifierKey('created')).toBe('payments.history.created');
		expect(paymentDateQualifierKey('cardNotCharged')).toBe('payments.history.cardNotCharged');
		expect(paymentDateQualifierKey('cardIssued')).toBe('payments.history.cardIssued');
	});
});
