import { describe, expect, it } from 'vitest';
import { runRecordedCount, runRecordedMessage } from './runRecorded';

const run = (recorded: number | null, recordable: number, unknown = 0) => ({
	payments_recorded: recorded,
	payments_recordable: recordable,
	payments_record_unknown: unknown
});

describe('runRecordedMessage', () => {
	it('says every payment is recorded only when every one is', () => {
		expect(runRecordedMessage(run(3, 3))).toEqual({ key: 'payments.runs.recorded.all' });
	});

	it('counts what is recorded, none included', () => {
		expect(runRecordedMessage(run(1, 3))).toEqual({
			key: 'payments.runs.recorded.some',
			params: { recorded: 1, total: 3 }
		});
		expect(runRecordedMessage(run(0, 3))).toEqual({
			key: 'payments.runs.recorded.some',
			params: { recorded: 0, total: 3 }
		});
	});

	it('names the payments whose outcome is not known instead of implying they failed', () => {
		expect(runRecordedMessage(run(2, 5, 1))).toEqual({
			key: 'payments.runs.recorded.someUnknown',
			params: { recorded: 2, total: 5, unknown: 1 }
		});
	});

	it('says nothing when no outcome is known, nothing is recordable or nothing writes back', () => {
		expect(runRecordedMessage(run(0, 4, 4))).toBeNull();
		expect(runRecordedMessage(run(0, 0))).toBeNull();
		expect(runRecordedMessage(run(null, 0))).toBeNull();
		expect(runRecordedMessage({})).toBeNull();
	});

	it('never counts more than there are', () => {
		expect(runRecordedCount(run(5, 3))).toBe(3);
	});
});
