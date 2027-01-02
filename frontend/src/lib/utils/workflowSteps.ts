import type {
	ApprovalLevelConfig,
	ApprovalStepConfig,
	ConditionStepConfig,
	WorkflowStep,
} from '#lib/types/workflow.ts';
import { compareDecimal } from '#lib/utils/compareDecimal.ts';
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

/** Each step drawn as an approval that nobody would be asked for, as the
 *  server's own coded refusal with the position of the step: an approval step
 *  after the first, and any parallel step. An invoice follows one approval step
 *  (`services/workflow_gates.py`, decisions §944). */
export function unenforcedGates(
	steps: WorkflowStep[]
): { index: number; code: string; params: Record<string, unknown> }[] {
	const first = steps.find((s) => s.type === 'approval');
	return steps.flatMap((s, index) => {
		if (s.type === 'parallel') {
			return [{ index, code: 'workflow_parallel_approval_step', params: { step: s.number } }];
		}
		if (first === undefined || s.type !== 'approval' || s === first) return [];
		const params = { step: s.number, first: first.number };
		return [{ index, code: 'workflow_second_approval_step', params }];
	});
}

/** The kinds of step nothing runs on an invoice: the server's `UNRUN_STEP_TYPES`
 *  (`services/workflow_step_types.py`, decisions §990). */
const NOT_RUN = new Set<string>(['condition', 'webhook', 'email', 'delay']);

/** Whether a stored step does nothing on an invoice. */
export function notRun(step: WorkflowStep): boolean {
	return NOT_RUN.has(step.type);
}

/** `steps` without those, renumbered. */
export function withoutNotRun(steps: WorkflowStep[]): WorkflowStep[] {
	return renumberSteps(steps.filter((s) => !notRun(s)));
}

/** An account id as the server takes one: lower case, with hyphens. */
const ACCOUNT_ID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;

const isAccountId = (v: unknown): boolean => typeof v === 'string' && ACCOUNT_ID.test(v);
const isCount = (v: unknown): boolean => Number.isInteger(v) && (v as number) >= 1;
const isBound = (v: unknown): boolean =>
	v === null || ((typeof v === 'string' || typeof v === 'number') && isMoneyInput(String(v)));

/** The first value of a chain level the server would not take, by its key; null
 *  when it takes them all. A key that is not there is the server's default, so
 *  it is fine. */
function unsoundField(level: unknown): string | null {
	if (level === null || typeof level !== 'object' || Array.isArray(level)) return 'approval_chain';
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
	return Object.keys(checks).find((key) => l[key] !== undefined && !checks[key](l[key])) ?? null;
}

/** A list of a stored level: empty when the key is not there (the server's
 *  default), `null` when what is stored is no list. The two are never the same
 *  thing: an empty approver list opens the level to everyone who may approve. */
export function storedList<T>(value: T[] | null | undefined): T[] | null {
	if (value === undefined) return [];
	return Array.isArray(value) ? value : null;
}

/** A level as it is drawn. One stored as no level at all has nothing to show
 *  but that its approvers must be chosen (decisions §921). */
export function shownLevel(level: ApprovalLevelConfig): ApprovalLevelConfig {
	const readable = level !== null && typeof level === 'object' && !Array.isArray(level);
	return readable ? level : ({ approver_ids: null } as unknown as ApprovalLevelConfig);
}

/** A level with one edit made to it, starting from what is drawn: an unreadable
 *  level that is only renamed still has no approvers chosen. Without that its
 *  missing list would be the server's default, open to every approver. */
export function patchedLevel(
	level: ApprovalLevelConfig,
	patch: Partial<ApprovalLevelConfig>
): ApprovalLevelConfig {
	return { ...shownLevel(level), ...patch };
}

/** Whether a level's minimum is above its maximum, so that it would apply to no
 *  invoice. Text that is no amount is another refusal's to name. */
export function bandIsEmpty(level: ApprovalLevelConfig): boolean {
	const [low, high] = [level.min_amount, level.max_amount].map((v) => String(v ?? '').trim());
	return isMoneyInput(low) && isMoneyInput(high) && compareDecimal(low, high) > 0;
}

/** How many people a level has when that is fewer than the approvals it asks
 *  for, else null: those it names and, once it escalates, its targets. The
 *  server's rule (`services/workflow_signability.py`, decisions §921). */
export function approversShort(level: ApprovalLevelConfig): number | null {
	const named = storedList(level.approver_ids);
	if (!named?.length || (level.parallel_mode ?? 'any') !== 'any') return null;
	const targets = level.escalation_hours ? (storedList(level.escalation_to_user_ids) ?? []) : [];
	const people = new Set([...named, ...targets]).size;
	return people < (level.required_approvals ?? 1) ? people : null;
}

/** What the server would refuse about the first chain level it would refuse, as
 *  its own coded refusal, with the position of the step to open; null when it
 *  would take them all. Only a chain in use is on the screen to be corrected.
 *  Levels that name too few people BETWEEN them are the server's to find. */
export function chainProblem(
	steps: WorkflowStep[]
): { index: number; code: string; params: Record<string, unknown> } | null {
	for (const [index, step] of steps.entries()) {
		const cfg = step.config as ApprovalStepConfig;
		if (step.type !== 'approval' || cfg.approver_strategy !== 'chain') continue;
		const invalid = (level: number | null, field: string) => ({
			index,
			code: 'workflow_approval_invalid',
			params: { step: step.number, level, field },
		});
		const chain = storedList(cfg.approval_chain);
		if (chain === null) return invalid(null, 'approval_chain');
		for (const [i, level] of chain.entries()) {
			const params = { step: step.number, level: i + 1 };
			const field = unsoundField(level);
			if (field !== null) return invalid(i + 1, field);
			if (bandIsEmpty(level)) return { index, code: 'workflow_level_band_empty', params };
			const people = approversShort(level);
			if (people !== null) {
				const required = level.required_approvals;
				return {
					index,
					code: 'workflow_level_approvers_short',
					params: { ...params, required, people },
				};
			}
		}
	}
	return null;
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
				!(Array.isArray(cfg.approval_chain) && cfg.approval_chain.every((level) => unsoundField(level) === null))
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
