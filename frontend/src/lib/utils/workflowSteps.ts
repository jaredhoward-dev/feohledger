import type { ConditionStepConfig, WorkflowStep } from '#lib/types/workflow.ts';

/**
 * Renumber a workflow's steps 1..n in their new order, keeping every
 * condition's branch targets pointed at the SAME steps.
 *
 * A condition step names where each branch goes by step number
 * (`on_true_goto` / `on_false_goto`). Moving, adding or removing a step
 * renumbers the steps after it, so a plain renumber silently re-aims each
 * branch at whichever step now holds the old number. This maps every target
 * old number → new number. A target that no longer exists (its step was
 * removed) becomes `null`, "continue to the next step", which is the
 * builder's default, rather than a number that now names a different step.
 *
 * `steps` must still carry their OLD numbers, in the new order. Old numbers
 * are unique: the builder numbers 1..n and gives a new step n + 1.
 */
export function renumberSteps(steps: WorkflowStep[]): WorkflowStep[] {
	const newNumber = new Map(steps.map((s, i) => [s.number, i + 1]));
	const remap = (target: number | null): number | null =>
		target === null ? null : (newNumber.get(target) ?? null);

	return steps.map((s, i) => {
		if (s.type !== 'condition') return { ...s, number: i + 1 };
		const cfg = s.config as ConditionStepConfig;
		return {
			...s,
			number: i + 1,
			config: {
				...cfg,
				on_true_goto: remap(cfg.on_true_goto),
				on_false_goto: remap(cfg.on_false_goto),
			},
		};
	});
}

/** The keys that name people anywhere in a step: the server's `_NAMING_KEYS`
 *  (`services/workflow_approvers.py`). */
const NAMING_KEYS = new Set(['approver_id', 'approver_ids', 'escalation_to_user_ids']);

/** Every user id `node` names as an approver, at any depth: the step's own
 *  list, a chain level's, a level's escalation, a parallel branch's. */
export function approversNamed(node: unknown, naming = false): string[] {
	if (typeof node === 'string') return naming ? [node] : [];
	if (Array.isArray(node)) return node.flatMap((item) => approversNamed(item, naming));
	if (node === null || typeof node !== 'object') return [];
	return Object.entries(node).flatMap(([key, value]) =>
		approversNamed(value, NAMING_KEYS.has(key))
	);
}

/** The ids `config` names where its editor has no control for them: a list kept
 *  from another approver assignment, or the old single `approver_id`. The
 *  server still counts them, so they must be shown to be taken off. */
export function approversNamedUnseen(type: string, config: unknown): string[] {
	const { approver_ids, approval_chain, branches, ...rest } = config as Record<string, unknown>;
	const strategy = type === 'approval' ? rest.approver_strategy : null;
	return approversNamed({
		...rest,
		approver_ids: strategy === 'specific' ? [] : approver_ids,
		approval_chain: strategy === 'chain' ? [] : approval_chain,
		branches: type === 'parallel' ? [] : branches,
	});
}

/** `node` with `id` taken off everything that names people, at any depth. */
export function withoutApprover<T>(node: T, id: string): T {
	if (Array.isArray(node)) return node.map((item) => withoutApprover(item, id)) as T;
	if (node === null || typeof node !== 'object') return node;
	return Object.fromEntries(
		Object.entries(node).map(([key, value]) => {
			if (!NAMING_KEYS.has(key)) return [key, withoutApprover(value, id)];
			if (Array.isArray(value)) return [key, value.filter((v) => v !== id)];
			return [key, value === id ? null : value];
		})
	) as T;
}

/** The step to open when the server says the steps name someone who is not an
 *  active member: the first naming an id outside `activeIds`, else the first
 *  approval step, else the first step. */
export function stepToMend(steps: WorkflowStep[], activeIds: ReadonlySet<string>): number {
	const names = steps.findIndex((s) => approversNamed(s).some((id) => !activeIds.has(id)));
	if (names !== -1) return names;
	return Math.max(0, steps.findIndex((s) => s.type === 'approval'));
}
