import { describe, expect, it } from 'vitest';
import { dashboardTodos, type DashboardTodoInput } from './dashboardTodos.ts';

const base: DashboardTodoInput = {
	pipeline: {},
	openExceptions: 0,
	canApprove: true,
	awaitingMine: 0,
	canSeeExceptions: true
};

const ids = (input: Partial<DashboardTodoInput>) =>
	dashboardTodos({ ...base, ...input }).map((t) => [t.id, t.count]);

describe('dashboardTodos', () => {
	it('is empty when nothing waits', () => {
		expect(ids({ pipeline: { approved: 3, paid: 2 } })).toEqual([]);
	});

	it("splits review into the reader's own queue and other approvers'", () => {
		expect(ids({ pipeline: { ready_for_review: 3 }, awaitingMine: 1 })).toEqual([
			['awaitingYou', 1],
			['awaitingOthers', 2]
		]);
	});

	it('never says a bill waits for the reader when it waits for someone else (F08)', () => {
		// The sandbox: the admin keyed the only bill in review, so another
		// approver must decide it.
		expect(ids({ pipeline: { ready_for_review: 1 }, awaitingMine: 0 })).toEqual([
			['awaitingOthers', 1]
		]);
	});

	it('falls back to the plain review count when the queue is unknown', () => {
		expect(ids({ pipeline: { ready_for_review: 2 }, awaitingMine: null })).toEqual([
			['awaitingReview', 2]
		]);
	});

	it('gives a reader who cannot approve the plain review count', () => {
		expect(
			ids({ pipeline: { ready_for_review: 2 }, canApprove: false, awaitingMine: null })
		).toEqual([['awaitingReview', 2]]);
	});

	it('lists failed bills and open exceptions as needing attention, linked to their lists', () => {
		const todos = dashboardTodos({ ...base, pipeline: { failed: 1 }, openExceptions: 3 });
		expect(todos.map((t) => [t.id, t.count, t.href, t.attention])).toEqual([
			['failed', 1, '/invoices?status=failed', true],
			['exceptions', 3, '/exceptions', true]
		]);
	});

	it('leaves exceptions out for a reader who cannot open the queue', () => {
		expect(ids({ openExceptions: 3, canSeeExceptions: false })).toEqual([]);
	});

	it('links the reader’s queue to the My Approvals list', () => {
		const [todo] = dashboardTodos({ ...base, pipeline: { ready_for_review: 1 }, awaitingMine: 1 });
		expect(todo.href).toBe('/invoices?awaiting_my_decision=1');
	});
});
