import { describe, expect, it } from 'vitest';
import type { ApprovalLevelConfig, ConditionStepConfig, WorkflowStep } from '#lib/types/workflow.ts';
import {
	approversNamed,
	approversNamedUnseen,
	approversShort,
	bandIsEmpty,
	chainProblem,
	notRun,
	patchedLevel,
	renumberSteps,
	stepToMend,
	unenforcedGates,
	storedList,
	withHiddenValuesReset,
	withoutApprover,
	withoutNotRun,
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
	config: { on_true_goto: onTrue, on_false_goto: onFalse },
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

describe('unusable values the editor hides (decisions §883)', () => {
	const ID = '0f8fad5b-d9cb-469f-a165-70867728950e';
	const reset = (config: unknown) =>
		withHiddenValuesReset([
			{ ...step(1, 'A'), type: 'approval', config: config as WorkflowStep['config'] },
		])[0].config;

	it('resets a count nobody reads, and only that one', () => {
		const chain = (parallel_mode: string, required_approvals: unknown) => ({
			approver_strategy: 'chain',
			approval_chain: [{ parallel_mode, required_approvals, approver_ids: [ID] }],
		});
		for (const bad of [null, 0, '2', true]) {
			expect(reset(chain('all', bad))).toEqual(chain('all', 1));
			// On screen for an `any` level: left for the reader to correct.
			expect(reset(chain('any', bad))).toEqual(chain('any', bad));
		}
		expect(reset(chain('all', 3))).toEqual(chain('all', 3));
	});

	it('resets an approver list only while another assignment is selected', () => {
		const listed = (approver_strategy: string, approver_ids: unknown) => ({
			approver_strategy,
			approver_ids,
		});
		expect(reset(listed('manual', null))).toEqual(listed('manual', []));
		expect(reset(listed('chain', [ID, 'someone', 7]))).toEqual(listed('chain', [ID]));
		expect(reset(listed('manual', [ID]))).toEqual(listed('manual', [ID]));
		expect(reset(listed('specific', ['someone']))).toEqual(listed('specific', ['someone']));
	});

	it('drops a hidden chain with an unusable level, and keeps a usable one', () => {
		const kept = (approval_chain: unknown) => ({ approver_strategy: 'manual', approval_chain });
		const sound = [
			{ name: 'L1', min_amount: '0', max_amount: 5000, approver_ids: [ID], escalation_hours: null },
		];
		expect(reset(kept(sound))).toEqual(kept(sound));
		for (const bad of [null, [null], [{ approver_ids: null }], [{ min_amount: 'lots' }]]) {
			expect(reset(kept(bad))).toEqual(kept([]));
		}
	});

	it('leaves other steps alone', () => {
		const other = [condition(1, null, null)];
		expect(withHiddenValuesReset(other)).toEqual(other);
	});
});

describe('a chain level the server would refuse (decisions §921)', () => {
	const [ANN, BEN, CAT] = [1, 2, 3].map((n) => `00000000-0000-0000-0000-00000000000${n}`);
	const level = (over: Record<string, unknown>) =>
		({
			name: 'L',
			min_amount: null,
			max_amount: null,
			approver_ids: [ANN, BEN],
			required_approvals: 1,
			parallel_mode: 'any',
			routing_rules: [],
			escalation_hours: null,
			escalation_to_user_ids: [],
			...over,
		}) as unknown as ApprovalLevelConfig;
	const chain = (approval_chain: unknown, approver_strategy = 'chain'): WorkflowStep => ({
		...step(4, 'Sign-off'),
		config: { approver_strategy, approval_chain } as unknown as WorkflowStep['config'],
	});

	it('tells a list that is not there from one that cannot be read', () => {
		expect(storedList(undefined)).toEqual([]);
		expect(storedList([1])).toEqual([1]);
		for (const bad of [null, 0, false, {}, 'x']) expect(storedList(bad as null)).toBeNull();
	});

	it('counts the people a level has against the approvals it asks for', () => {
		const three = { required_approvals: 3 };
		expect(approversShort(level(three))).toBe(2);
		expect(approversShort(level({ required_approvals: 2 }))).toBeNull();
		expect(approversShort(level({ required_approvals: 2, approver_ids: [ANN, ANN] }))).toBe(1);
		// Only a level that escalates gains its targets, and a new one only.
		const to = { ...three, escalation_to_user_ids: [CAT] };
		expect(approversShort(level(to))).toBe(2);
		expect(approversShort(level({ ...to, escalation_hours: 2 }))).toBeNull();
		expect(
			approversShort(level({ ...three, escalation_hours: 2, escalation_to_user_ids: [BEN] }))
		).toBe(2);
		// Open to everyone, everyone must approve, and unreadable: not a shortage.
		for (const over of [{ approver_ids: [] }, { parallel_mode: 'all' }, { approver_ids: null }]) {
			expect(approversShort(level({ ...three, ...over }))).toBeNull();
		}
	});

	it('compares a band as amounts, not as text', () => {
		const band = (min_amount: unknown, max_amount: unknown) =>
			bandIsEmpty(level({ min_amount, max_amount }));
		expect(band('100', '50')).toBe(true);
		expect(band(100, '99.99')).toBe(true);
		expect(band('9', '10')).toBe(false);
		expect(band('100', '100.00')).toBe(false);
		expect(band('100', null)).toBe(false);
		expect(band('lots', '1')).toBe(false);
	});

	it('keeps an unreadable level refused until its approvers are chosen', () => {
		for (const stored of [null, 7, [], 'level']) {
			const renamed = patchedLevel(stored as never, { name: 'Director' });
			expect(chainProblem([chain([renamed])])?.params.field).toBe('approver_ids');
			const chosen = patchedLevel(renamed, { approver_ids: [] });
			expect(chainProblem([chain([chosen])])).toBeNull();
		}
	});

	it('names the first level to correct, and the step to open', () => {
		const found = (...levels: unknown[]) => chainProblem([step(1, 'Other'), chain(levels)]);
		expect(found(level({}), level({ required_approvals: 3 }))).toEqual({
			index: 1,
			code: 'workflow_level_approvers_short',
			params: { step: 4, level: 2, required: 3, people: 2 },
		});
		expect(found(level({ min_amount: '2', max_amount: '1' }))).toEqual({
			index: 1,
			code: 'workflow_level_band_empty',
			params: { step: 4, level: 1 },
		});
		const invalid = (at: number | null, field: string) => ({
			index: 1,
			code: 'workflow_approval_invalid',
			params: { step: 4, level: at, field },
		});
		expect(found(level({ approver_ids: null }))).toEqual(invalid(1, 'approver_ids'));
		expect(found(level({}), null)).toEqual(invalid(2, 'approval_chain'));
		expect(chainProblem([step(1, 'Other'), chain({})])).toEqual(invalid(null, 'approval_chain'));
		expect(found(level({}), {})).toBeNull();
		// Not in use, so nothing on the screen to correct.
		expect(chainProblem([chain([level({ approver_ids: null })], 'manual')])).toBeNull();
	});
});

describe('approvals nobody would be asked for (decisions §944)', () => {
	const other = (number: number, type: WorkflowStep['type']): WorkflowStep => ({
		...step(number, type),
		type,
	});

	it('names every approval step after the first, switched off or not', () => {
		const steps = [
			other(1, 'extraction'),
			{ ...step(2, 'A'), enabled: false },
			step(3, 'B'),
			step(4, 'C'),
		];
		const second = (index: number) => ({
			index,
			code: 'workflow_second_approval_step',
			params: { step: index + 1, first: 2 },
		});
		expect(unenforcedGates(steps)).toEqual([second(2), second(3)]);
		expect(unenforcedGates(steps.slice(0, 2))).toEqual([]);
	});

	it('names a parallel step, with or without an approval step', () => {
		const found = [
			{ index: 0, code: 'workflow_parallel_approval_step', params: { step: 1 } },
		];
		expect(unenforcedGates([other(1, 'parallel')])).toEqual(found);
		expect(unenforcedGates([other(1, 'parallel'), step(2, 'A')])).toEqual(found);
	});
});

describe('steps nothing runs (decisions §990)', () => {
	const kinds = (types: WorkflowStep['type'][]) =>
		types.map((type, i): WorkflowStep => ({ ...step(i + 1, type), type }));

	it('are the condition, webhook, email and delay, and no other', () => {
		const steps = kinds([
			'extraction', 'condition', 'approval', 'webhook', 'email', 'delay', 'parallel', 'erp_export',
		]);
		expect(steps.filter(notRun).map((s) => s.type)).toEqual([
			'condition', 'webhook', 'email', 'delay',
		]);
		const left = withoutNotRun(steps);
		expect(left.map((s) => [s.number, s.type])).toEqual([
			[1, 'extraction'], [2, 'approval'], [3, 'parallel'], [4, 'erp_export'],
		]);
	});
});
