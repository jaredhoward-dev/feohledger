import type { ConditionStepConfig, WorkflowStep } from '#lib/types/workflow.ts';
import { isMoneyInput } from '#lib/utils/moneyInput.ts';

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

/** An account id as the server takes one: lower case, with hyphens. */
const ACCOUNT_ID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;

const isAccountId = (v: unknown): boolean => typeof v === 'string' && ACCOUNT_ID.test(v);
const isCount = (v: unknown): boolean => Number.isInteger(v) && (v as number) >= 1;
const isBound = (v: unknown): boolean =>
	v === null || ((typeof v === 'string' || typeof v === 'number') && isMoneyInput(String(v)));

/** Whether the server would take each value of a chain level. A key that is
 *  not there is the server's default, so it is fine. */
function levelIsSound(level: unknown): boolean {
	if (level === null || typeof level !== 'object' || Array.isArray(level)) return false;
	const l = level as Record<string, unknown>;
	const ids = (v: unknown) => Array.isArray(v) && v.every(isAccountId);
	const checks: Record<string, (v: unknown) => boolean> = {
		min_amount: isBound,
		max_amount: isBound,
		approver_ids: ids,
		escalation_to_user_ids: ids,
		required_approvals: isCount,
		escalation_hours: (v) => v === null || isCount(v),
		parallel_mode: (v) => v === 'any' || v === 'all',
		routing_rules: Array.isArray,
	};
	return Object.entries(checks).every(([key, ok]) => l[key] === undefined || ok(l[key]));
}

/**
 * `steps` with each unusable value the editor has no control for put back to
 * its default (decisions §883).
 *
 * The server refuses a save holding one, and nothing on the screen could mend
 * it: the count of a level where everyone must approve, the approver list or
 * the chain of an assignment that is not the one selected. None of them is
 * read in that mode, so resetting it changes nobody's approval. A usable value
 * is kept, so switching back still finds it, and a bad value the editor DOES
 * show is left for the reader to correct.
 */
export function withHiddenValuesReset(steps: WorkflowStep[]): WorkflowStep[] {
	return steps.map((s) => {
		if (s.type !== 'approval') return s;
		const cfg = { ...(s.config as unknown as Record<string, unknown>) };
		if (cfg.approver_strategy !== 'specific' && cfg.approver_ids !== undefined) {
			cfg.approver_ids = Array.isArray(cfg.approver_ids) ? cfg.approver_ids.filter(isAccountId) : [];
		}
		if (cfg.approver_strategy !== 'chain') {
			if (
				cfg.approval_chain !== undefined &&
				!(Array.isArray(cfg.approval_chain) && cfg.approval_chain.every(levelIsSound))
			) {
				cfg.approval_chain = [];
			}
		} else if (Array.isArray(cfg.approval_chain)) {
			cfg.approval_chain = cfg.approval_chain.map((level) =>
				level?.parallel_mode === 'all' &&
				level.required_approvals !== undefined &&
				!isCount(level.required_approvals)
					? { ...level, required_approvals: 1 }
					: level
			);
		}
		return { ...s, config: cfg as unknown as WorkflowStep['config'] };
	});
}
