"""The no-code builder's steps, checked before a workflow is stored.

Besides the four canonical steps (``extraction``, ``approval``, ``erp_export``,
``done``) a ``steps_config`` can hold five builder types: ``condition``,
``parallel``, ``webhook``, ``email`` and ``delay``. **No code runs any of them.**
A new one is refused where steps are stored (``workflow_unrun_steps``,
``docs/decisions.md`` §990; ``workflow_gates`` for ``parallel``, §944). A
workflow stored with one still opens, saves and runs, so the shape of its config
is still checked here, as it was when it was saved.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import HTTPException
from pydantic import BaseModel, ValidationError

from app.api.refusals import coded_refusal
from app.schemas.workflow import STEP_CONFIG_MODELS, WorkflowStepConfig
from app.services.workflow_gates import gate_problems, refuse_unenforced_gates
from app.services.workflow_signability import signability_problems
from app.services.workflow_step_types import (
    BUILDER_STEP_TYPES,
    clashing_steps,
    is_known_step_type,
    resolve_step_type,
)

# condition rule vocabulary — kept in sync with the spec + the frontend types.
CONDITION_FIELDS = {"amount", "currency", "vendor_id", "gl_account", "cost_center", "department"}
CONDITION_OPERATORS = {"gt", "gte", "lt", "lte", "eq", "ne", "in", "not_in", "starts_with"}
_HTTP_METHODS = {"POST", "GET", "PUT"}
_EMAIL_RECIPIENTS = {"approver", "vendor", "custom"}


# ---------------------------------------------------------------------------
# validation
# ---------------------------------------------------------------------------


def _validate_condition(config: dict, label: str) -> list[str]:
    errors: list[str] = []
    rules = config.get("rules")
    if not isinstance(rules, list) or not rules:
        errors.append(f"{label}: condition needs a non-empty 'rules' list")
        rules = rules if isinstance(rules, list) else []
    for i, rule in enumerate(rules):
        if not isinstance(rule, dict):
            errors.append(f"{label}: rule {i} must be an object")
            continue
        field = rule.get("field")
        operator = rule.get("operator")
        if field not in CONDITION_FIELDS:
            errors.append(
                f"{label}: rule {i} has unknown field '{field}' "
                f"(expected one of {sorted(CONDITION_FIELDS)})"
            )
        if operator not in CONDITION_OPERATORS:
            errors.append(
                f"{label}: rule {i} has unknown operator '{operator}' "
                f"(expected one of {sorted(CONDITION_OPERATORS)})"
            )
        if "value" not in rule:
            errors.append(f"{label}: rule {i} is missing 'value'")
    match = config.get("match", "all")
    if match not in {"all", "any"}:
        errors.append(f"{label}: 'match' must be 'all' or 'any' (got '{match}')")
    for goto_key in ("on_true_goto", "on_false_goto"):
        goto = config.get(goto_key)
        if goto is not None and not isinstance(goto, int):
            errors.append(f"{label}: '{goto_key}' must be an int step number or null")
    return errors


def _validate_parallel(config: dict, label: str) -> list[str]:
    errors: list[str] = []
    branches = config.get("branches")
    if not isinstance(branches, list) or not branches:
        errors.append(f"{label}: parallel needs a non-empty 'branches' list")
        branches = branches if isinstance(branches, list) else []
    for i, branch in enumerate(branches):
        if not isinstance(branch, dict):
            errors.append(f"{label}: branch {i} must be an object")
            continue
        approver_ids = branch.get("approver_ids")
        if not isinstance(approver_ids, list):
            errors.append(f"{label}: branch {i} 'approver_ids' must be a list")
    join = config.get("join", "all")
    if join not in {"all", "any"}:
        errors.append(f"{label}: 'join' must be 'all' or 'any' (got '{join}')")
    min_approvals = config.get("min_approvals")
    if min_approvals is not None:
        if not isinstance(min_approvals, int) or min_approvals < 1:
            errors.append(f"{label}: 'min_approvals' must be a positive int or null")
        elif isinstance(branches, list) and branches and min_approvals > len(branches):
            errors.append(
                f"{label}: 'min_approvals' ({min_approvals}) exceeds branch count ({len(branches)})"
            )
    return errors


def _validate_webhook(config: dict, label: str) -> list[str]:
    errors: list[str] = []
    url = config.get("url")
    if not url or not isinstance(url, str):
        errors.append(f"{label}: webhook is missing a 'url'")
    elif not (url.startswith("http://") or url.startswith("https://")):
        errors.append(f"{label}: webhook 'url' must start with http:// or https://")
    method = config.get("method") or "POST"
    if method not in _HTTP_METHODS:
        errors.append(f"{label}: webhook 'method' must be one of {sorted(_HTTP_METHODS)}")
    timeout = config.get("timeout_seconds")
    if timeout is not None and (not isinstance(timeout, int) or timeout <= 0):
        errors.append(f"{label}: webhook 'timeout_seconds' must be a positive int")
    return errors


def _validate_email(config: dict, label: str) -> list[str]:
    errors: list[str] = []
    to_kind = config.get("to", "custom")
    if to_kind not in _EMAIL_RECIPIENTS:
        errors.append(f"{label}: email 'to' must be one of {sorted(_EMAIL_RECIPIENTS)}")
    if to_kind == "custom":
        addrs = config.get("to_addresses")
        if not isinstance(addrs, list) or not addrs:
            errors.append(f"{label}: email with to='custom' needs 'to_addresses'")
    if not config.get("subject"):
        errors.append(f"{label}: email is missing a 'subject'")
    return errors


def _validate_delay(config: dict, label: str) -> list[str]:
    errors: list[str] = []
    duration = config.get("duration_seconds")
    until_field = config.get("until_field")
    if duration is None and not until_field:
        errors.append(f"{label}: delay needs 'duration_seconds' or 'until_field'")
    if duration is not None and (not isinstance(duration, int) or duration < 0):
        errors.append(f"{label}: delay 'duration_seconds' must be a non-negative int")
    return errors


_VALIDATORS = {
    "condition": _validate_condition,
    "parallel": _validate_parallel,
    "webhook": _validate_webhook,
    "email": _validate_email,
    "delay": _validate_delay,
}


@dataclass(frozen=True)
class StepProblem:
    """One value of a step that ``WorkflowStepConfig`` refuses.

    ``step`` is the step's own number, or its position when it has none that can
    be shown; ``level`` counts from 1, as the editor does, and is ``None`` for a
    field outside an approval chain. ``field`` is the key as it is stored. The
    value is never carried: it is whatever was in someone's file."""

    step: int
    level: int | None
    field: str
    why: str


def _refused(model: type[BaseModel], value: dict) -> list[tuple[int | None, str, str, str]]:
    """``(level, field, error type, why)`` for each field ``model`` refuses. Only
    the verdict is used: ``value`` is left as it is, unknown keys included."""
    try:
        model.model_validate(value)
    except ValidationError as exc:
        found: dict[tuple, tuple] = {}
        for error in exc.errors(include_url=False, include_context=False, include_input=False):
            loc = error["loc"]
            level = None
            field = str(loc[0]) if loc else "config"
            if field == "approval_chain" and len(loc) > 1:
                level = int(loc[1]) + 1
                field = str(loc[2]) if len(loc) > 2 else field
            # One line per field: a union reports each arm it tried.
            found.setdefault((level, field), (level, field, error["type"], error["msg"]))
        return list(found.values())
    return []


def step_problems(steps: object, *, complete: bool = False) -> list[StepProblem]:
    """Every refused value on ``steps``, in order (decisions §883).

    The models create and edit already go through, asked rather than restated,
    so a field added to one is checked at every door. An alias is read as the
    type it stands for; two steps of one kind under different names are refused,
    since either could be the one meant. ``complete`` also refuses a step with
    no ``number`` or ``name``, as create does; steps already stored, and an
    experiment's arms, may lack them. An unknown type is not reported here:
    :func:`validate_builder_steps` does."""
    problems: list[StepProblem] = []
    clashes = {position for position, _ in clashing_steps(steps)}
    for position, step in enumerate(steps if isinstance(steps, list) else [], start=1):
        if not isinstance(step, dict) or not is_known_step_type(step.get("type")):
            continue
        kind = resolve_step_type(step["type"])
        number = _shown_number(step, position)
        if position in clashes:
            why = f"another step here is also a {kind} step, under a different type name"
            problems.append(StepProblem(number, None, "type", why))
        config = step.get("config", {})
        own = {**step, "type": kind, "config": {}}
        problems += [
            StepProblem(number, level, field, why)
            for level, field, error, why in _refused(WorkflowStepConfig, own)
            if complete or error != "missing"
        ]
        if not isinstance(config, dict):
            problems.append(StepProblem(number, None, "config", "Input should be an object"))
        elif kind in STEP_CONFIG_MODELS:
            problems += [
                StepProblem(number, level, field, why)
                for level, field, _, why in _refused(STEP_CONFIG_MODELS[kind], config)
            ]
    return problems


def _shown_number(step: dict, position: int) -> int:
    number = step.get("number")
    return number if isinstance(number, int) and not isinstance(number, bool) else position


#: A workflow step holds a value the schema refuses. Named for the approval
#: step, whose values decide who may approve and how much.
WORKFLOW_APPROVAL_INVALID = "workflow_approval_invalid"


def step_refusal(steps: object, *, complete: bool = False) -> dict | None:
    """The coded refusal for the first of :func:`step_problems`, or ``None``.
    ``params.level`` is null for a field outside an approval chain."""
    problems = step_problems(steps, complete=complete)
    if not problems:
        return None
    first = problems[0]
    where = f"Step {first.step}"
    if first.level is not None:
        where += f", approval level {first.level}"
    return coded_refusal(
        WORKFLOW_APPROVAL_INVALID,
        f"{where}: the value of '{first.field}' is not valid.",
        step=first.step,
        level=first.level,
        field=first.field,
    )


def refuse_stored_step_problems(*configs: object) -> None:
    """409 when a stored ``steps_config`` about to be written back or put in
    force holds a value the schema refuses (decisions §883), or shows an approval
    gate the engine does not enforce (§944). Steps stored before the checks, or
    edited in the database, can."""
    for config in configs:
        refusal = step_refusal(config.get("steps") if isinstance(config, dict) else None)
        if refusal is not None:
            raise HTTPException(status_code=409, detail=refusal)
        refuse_unenforced_gates(config, status_code=409)


def _validate_extraction(config: dict, label: str) -> list[str]:
    """Confidence bar on the canonical ``extraction`` step.

    `decide_auto_approve` compares `overall_confidence >= auto_approve_threshold`;
    a non-numeric bar is a `TypeError` out of a pure function, and one outside
    0..1 can never be met (or is always met). Both now disable the confidence
    trigger fail-closed at runtime — this refuses them at the boundary."""
    errors: list[str] = []
    raw = config.get("auto_approve_threshold")
    if raw is None:
        return errors
    if isinstance(raw, bool):
        return [f"{label}: 'auto_approve_threshold' must be a number, not a boolean"]
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return [f"{label}: 'auto_approve_threshold' must be a number (got {raw!r})"]
    if not (0.0 <= value <= 1.0):
        errors.append(f"{label}: 'auto_approve_threshold' must be between 0 and 1 (got {raw!r})")
    return errors


# Canonical (engine) steps whose config carries runtime-load-bearing numbers.
# Separate from `_VALIDATORS` so the builder-step contract stays exactly as it
# was: these run IN ADDITION, keyed by canonical type.
_CANONICAL_VALIDATORS = {
    "extraction": _validate_extraction,
}


def validate_builder_steps(steps: list[dict], *, complete: bool = False) -> list[str]:
    """Validate a steps list before it is persisted as a workflow definition.

    Returns a list of human-readable error strings (empty list = valid).

    Five checks:

    1. **Every step's ``type`` must be one the platform recognises** — a
       canonical engine step, a legacy alias, or one of the five builder types
       (``is_known_step_type``, the shared vocabulary). This is the gate that
       was missing: ``POST /api/workflows/import`` takes ``steps_config`` as a
       free-form dict, so it is the one save path a Pydantic ``Literal`` does
       not already constrain, and an unrecognised type used to persist happily
       and then be *silently ignored* at runtime — a typo'd ``"aproval"`` step
       reads to the engine as "no approval step configured", which drops the
       approval gate off the workflow rather than failing loudly.
    2. **Builder-step config shape** — the five builder types are inspected by
       ``_VALIDATORS``. Also cross-checks every ``condition`` ``goto`` target
       against the set of step numbers actually present, so a dangling branch is
       caught before persist.
    3. **The step itself** — its own fields and its config, by the models create
       and edit use (:func:`step_problems`, decisions §883), and the
       ``extraction`` step's ``auto_approve_threshold``.
    4. **Whether anyone could complete the approval levels**
       (``workflow_signability.signability_problems``, decisions §921).
    5. **Whether every approval gate shown is enforced**
       (``workflow_gates.gate_problems``, decisions §944).
    """
    errors: list[str] = []
    if not isinstance(steps, list):
        return ["steps must be a list"]

    for p in step_problems(steps, complete=complete):
        level = "" if p.level is None else f" level {p.level}"
        errors.append(f"step {p.step}{level}: '{p.field}' is not valid: {p.why}")
    errors += [p["message"] for p in (*gate_problems(steps), *signability_problems(steps))]

    step_numbers = [s.get("number") for s in steps if isinstance(s, dict)]

    for step in steps:
        if not isinstance(step, dict):
            errors.append("each step must be an object")
            continue
        step_type = step.get("type")
        if not is_known_step_type(step_type):
            errors.append(
                f"step {step.get('number')}: unknown step type {step_type!r} "
                "— a step type the platform does not recognise would be ignored "
                "at runtime, silently removing that step from the workflow"
            )
            continue
        canonical_validator = _CANONICAL_VALIDATORS.get(resolve_step_type(step_type))
        if step_type not in BUILDER_STEP_TYPES and canonical_validator is None:
            continue  # canonical step with no runtime-load-bearing numbers
        number = step.get("number")
        name = step.get("name") or step_type
        label = f"step {number} ('{name}')"
        config = step.get("config")
        if canonical_validator is not None and config is None:
            # A canonical step's `config` is OPTIONAL — `{"number": 1, "type":
            # "approval"}` with no config at all is a valid step (it is how a
            # minimal experiment variant is written). Absent means "no thresholds
            # to check", not "malformed". The five BUILDER types below genuinely
            # require a config object, and keep demanding one.
            config = {}
        if not isinstance(config, dict):
            errors.append(f"{label}: 'config' must be an object")
            continue

        if canonical_validator is not None:
            errors.extend(canonical_validator(config, label))
        if step_type not in BUILDER_STEP_TYPES:
            continue

        errors.extend(_VALIDATORS[step_type](config, label))

        # goto-target integrity for conditions.
        if step_type == "condition":
            for goto_key in ("on_true_goto", "on_false_goto"):
                goto = config.get(goto_key)
                if isinstance(goto, int) and goto not in step_numbers:
                    errors.append(
                        f"{label}: '{goto_key}' points at step {goto}, "
                        f"which does not exist in this workflow"
                    )

    return errors
