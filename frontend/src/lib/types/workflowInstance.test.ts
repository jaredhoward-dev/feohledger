import { describe, expect, it } from 'vitest';

import {
	chainLevelRemaining,
	distinctApprovedCount,
	filledSeats,
	type ChainLevelState
} from './workflowInstance.ts';

function level(over: Partial<ChainLevelState>): ChainLevelState {
	return {
		level: 0,
		name: 'Directors',
		required: 2,
		approver_ids: ['x', 'y'],
		approvals: [],
		parallel_mode: 'any',
		escalation_hours: null,
		escalation_to_user_ids: [],
		entered_at: null,
		escalations: [],
		...over
	};
}

// The backend's `approval_chain.filled_seats` / `_level_satisfied` (decisions §858).
describe('chain level seats', () => {
	it("counts a delegate's signature as the delegator's seat", () => {
		const l = level({ approvals: [{ user_id: 'd', approved_at: '', on_behalf_of: 'x' }] });
		expect([...filledSeats(l)]).toEqual(['x']);
		expect(chainLevelRemaining(l)).toBe(1);
		expect(chainLevelRemaining({ ...l, parallel_mode: 'all' })).toBe(1);
	});

	it('counts a person and their delegate as one seat', () => {
		const l = level({
			approvals: [
				{ user_id: 'd', approved_at: '', on_behalf_of: 'x' },
				{ user_id: 'x', approved_at: '' }
			]
		});
		expect(distinctApprovedCount(l)).toBe(1);
		expect(chainLevelRemaining(l)).toBe(1);
	});

	it('is satisfied once every seat is filled', () => {
		const l = level({
			parallel_mode: 'all',
			approvals: [
				{ user_id: 'd', approved_at: '', on_behalf_of: 'x' },
				{ user_id: 'y', approved_at: '' }
			]
		});
		expect(chainLevelRemaining(l)).toBe(0);
	});
});
