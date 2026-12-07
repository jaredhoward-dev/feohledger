// The dashboard's "To do today" list (production sandbox finding F07): what the
// reader should act on now, each line a count and a link to the list that
// holds those bills. Pure, so its test pins which lines appear and in which
// order without mounting the page.
//
// Every count comes from a figure the server already computed: the pipeline's
// per-status tallies and `open_exceptions` from `GET /api/dashboard`, and the
// reader's own approval queue from `GET /api/invoices/counts?
// awaiting_my_decision=true` (the same set the invoices page's "My Approvals"
// chip lists, so the link lands on exactly the bills counted).

import type { MessageKey } from '#lib/i18n/messages.ts';

export type DashboardTodoId = 'awaitingYou' | 'awaitingOthers' | 'awaitingReview' | 'failed' | 'exceptions';

export interface DashboardTodo {
	id: DashboardTodoId;
	count: number;
	labelKey: MessageKey;
	href: string;
	/** Something is wrong (a failed bill, an open exception), not just waiting. */
	attention: boolean;
}

export interface DashboardTodoInput {
	/** `pipeline` from the dashboard response (status → count). */
	pipeline: Record<string, number>;
	openExceptions: number;
	/** Whether the reader holds `invoice.approve`. */
	canApprove: boolean;
	/** The reader's own approval queue; `null` when unknown (the read
	 *  failed). An unknown is never drawn as zero: the list falls back to the
	 *  plain "waiting for review" count. */
	awaitingMine: number | null;
	/** Whether the reader may open the exceptions queue. */
	canSeeExceptions: boolean;
}

export function dashboardTodos(input: DashboardTodoInput): DashboardTodo[] {
	const inReview = input.pipeline.ready_for_review ?? 0;
	const failed = input.pipeline.failed ?? 0;
	const todos: DashboardTodo[] = [];

	if (input.canApprove && input.awaitingMine !== null) {
		if (input.awaitingMine > 0) {
			todos.push({
				id: 'awaitingYou',
				count: input.awaitingMine,
				labelKey: 'dashboard.todo.awaitingYou',
				href: '/invoices?awaiting_my_decision=1',
				attention: false
			});
		}
		// In review, but not the reader's to decide: they created it, it is
		// over their limit, a named approver holds it. Said separately so "1
		// waiting for your approval" is never claimed for a bill the reader
		// cannot approve (finding F08's contradiction, on the dashboard).
		const others = Math.max(inReview - input.awaitingMine, 0);
		if (others > 0) {
			todos.push({
				id: 'awaitingOthers',
				count: others,
				labelKey: 'dashboard.todo.awaitingOthers',
				href: '/invoices?status=ready_for_review',
				attention: false
			});
		}
	} else if (inReview > 0) {
		// A reader who cannot approve, or whose own queue could not be read:
		// the plain fact, never a split the page cannot vouch for.
		todos.push({
			id: 'awaitingReview',
			count: inReview,
			labelKey: 'dashboard.todo.awaitingReview',
			href: '/invoices?status=ready_for_review',
			attention: false
		});
	}

	if (failed > 0) {
		todos.push({
			id: 'failed',
			count: failed,
			labelKey: 'dashboard.todo.failed',
			href: '/invoices?status=failed',
			attention: true
		});
	}
	if (input.canSeeExceptions && input.openExceptions > 0) {
		todos.push({
			id: 'exceptions',
			count: input.openExceptions,
			labelKey: 'dashboard.todo.exceptions',
			href: '/exceptions',
			attention: true
		});
	}
	return todos;
}
