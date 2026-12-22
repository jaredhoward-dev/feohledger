import { describe, expect, it } from 'vitest';
import type { ConditionStepConfig, WorkflowStep } from '#lib/types/workflow.ts';
import {
	approversNamed,
	approversNamedUnseen,
	renumberSteps,
	stepToMend,
	withoutApprover,
} from './workflowSteps.ts';

const step = (number: number, name: string): WorkflowStep => ({
	number,
	type: 'approval',
	name,
	enabled: true,
	config: {} as WorkflowStep['config'],
});
const condition = (
	number: number,
	onTrue: number | null,
	onFalse: number | null
): WorkflowStep => ({
	number,
	type: 'condition',
	name: 'Branch',
	enabled: true,
	config: { rules: [], match: 'all', on_true_goto: onTrue, on_false_goto: onFalse },
});
const gotos = (s: WorkflowStep) => {
	const c = s.config as ConditionStepConfig;
	return [c.on_true_goto, c.on_false_goto];
};

describe('renumberSteps', () => {
	it('numbers the steps 1..n in their new order', () => {
		const out = renumberSteps([step(3, 'C'), step(1, 'A'), step(2, 'B')]);
		expect(out.map((s) => [s.number, s.name])).toEqual([
			[1, 'C'],
			[2, 'A'],
			[3, 'B'],
		]);
	});

	it('keeps a condition pointed at the same steps after a reorder', () => {
		// 1 Branch (true→3 Fast, false→4 Slow), 2 Mid, 3 Fast, 4 Slow; move Slow to the top.
		const before = [condition(1, 3, 4), step(2, 'Mid'), step(3, 'Fast'), step(4, 'Slow')];
		const moved = [before[3], before[0], before[1], before[2]];
		const out = renumberSteps(moved);
		const byName = Object.fromEntries(out.map((s) => [s.name, s.number]));
		expect(gotos(out[1])).toEqual([byName.Fast, byName.Slow]);
		expect(gotos(out[1])).toEqual([4, 1]);
	});

	it('sends a branch whose target was removed to the next step, never a different step', () => {
		// Remove step 3 (Fast): its old number now belongs to Slow.
		const out = renumberSteps([condition(1, 3, 4), step(2, 'Mid'), step(4, 'Slow')]);
		expect(gotos(out[0])).toEqual([null, 3]);
	});

	it('leaves "next step" (null) targets alone and does not mutate its input', () => {
		const input = [condition(2, null, 1), step(1, 'A')];
		const out = renumberSteps(input);
		expect(gotos(out[0])).toEqual([null, 2]);
		expect(gotos(input[0])).toEqual([null, 1]);
	});
});

describe('stepToMend', () => {
	const naming = (n: number, config: unknown): WorkflowStep => ({
		...step(n, `S${n}`),
		config: config as WorkflowStep['config'],
	});

	it('finds names on a step, a chain level, its escalation and a branch', () => {
		expect(
			approversNamed([
				naming(1, { approver_ids: ['a'], approver_id: 'b', gl_account: 'x' }),
				naming(2, { approval_chain: [{ approver_ids: ['c'], escalation_to_user_ids: ['d'] }] }),
				naming(3, { branches: [{ name: 'n', approver_ids: ['e'] }] }),
			])
		).toEqual(['a', 'b', 'c', 'd', 'e']);
	});

	it('opens the first step naming someone who is not active', () => {
		const steps = [
			condition(1, null, null),
			naming(2, { approver_ids: ['here'] }),
			naming(3, { approval_chain: [{ approver_ids: [], escalation_to_user_ids: ['gone'] }] }),
		];
		expect(stepToMend(steps, new Set(['here']))).toBe(2);
		// The saved steps were refused, but the canvas has since been mended.
		expect(stepToMend(steps, new Set(['here', 'gone']))).toBe(1);
		expect(stepToMend([condition(1, null, null)], new Set())).toBe(0);
	});
});

describe('names an editor has no control for (decisions §873)', () => {
	const config = {
		approver_strategy: 'manual',
		approver_id: 'a',
		approver_ids: ['b', 'c'],
		approval_chain: [{ name: 'L1', approver_ids: ['d'], escalation_to_user_ids: ['e', 'b'] }],
	};

	it('are the lists kept from another assignment, and the single approver', () => {
		const unseen = (approver_strategy: string) =>
			approversNamedUnseen('approval', { ...config, approver_strategy });
		expect(unseen('manual')).toEqual(['a', 'b', 'c', 'd', 'e', 'b']);
		expect(unseen('specific')).toEqual(['a', 'd', 'e', 'b']);
		expect(unseen('chain')).toEqual(['a', 'b', 'c']);
		expect(approversNamedUnseen('parallel', { branches: [{ approver_ids: ['x'] }] })).toEqual([]);
	});

	it('come off every place that names them, and nothing else changes', () => {
		expect(withoutApprover(config, 'b')).toEqual({
			...config,
			approver_ids: ['c'],
			approval_chain: [{ name: 'L1', approver_ids: ['d'], escalation_to_user_ids: ['e'] }],
		});
		expect(withoutApprover(config, 'a').approver_id).toBeNull();
		expect(withoutApprover(config, 'manual')).toEqual(config);
	});
});
