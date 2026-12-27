"""The workflow step-type vocabulary — one source of truth for all of it.

Two disjoint families of step type live in the same ``steps_config`` JSONB:

``CANONICAL_STEP_TYPES``
    The linear pipeline that drives the invoice state machine. **Its order is
    load-bearing** — a ``WorkflowStep.step_number`` is this tuple's 1-based
    index, and ``complete_current_step`` finds the open step by ordering on
    that number. Nothing may be appended, reordered, or removed without a data
    migration for the rows already carrying those numbers.

``BUILDER_STEP_TYPES``
    The no-code builder's other types. Nothing runs them on an invoice, so they
    deliberately have **no** step number and are never persisted as a
    ``WorkflowStep``. They stay in the vocabulary because stored workflows hold
    them; no save takes a new one (``docs/decisions.md`` §944, §990).

Why this module exists: the two lists used to be hand-copied into
``workflow_engine`` and ``workflow_builder`` with no cross-check, plus a third
copy as the ``Literal`` on ``schemas.workflow.WorkflowStepConfig.type``.
``workflow_engine.is_known_step_type`` was written to be the shared gate and
never called from production, so nothing validated a persisted step type at
all — and the engine resolved a step number with a bare ``.index()`` that
raised ``ValueError: 'condition' is not in list``, a 500 naming no cause, for
exactly the builder types that helper existed to recognise.

The posture matches ``decisions §29`` (a mis-typed provider name never resolves
to the fixture adapter): a step type we do not recognise is **refused by name**,
never quietly coerced into something plausible. Silently ignoring an unknown
type is the dangerous outcome here — a typo'd ``"aproval"`` step reads as "no
approval step configured", which drops the approval gate off the workflow.

Pure module: stdlib only, no ORM, no IO. Import it from anywhere.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping

# The canonical linear pipeline. ORDER IS LOAD-BEARING (see module docstring).
CANONICAL_STEP_TYPES: tuple[str, ...] = ("extraction", "approval", "erp_export", "done")

# The no-code builder's orchestration types — config-only, never a WorkflowStep.
BUILDER_STEP_TYPES: tuple[str, ...] = ("condition", "parallel", "webhook", "email", "delay")

# The builder types that promise an effect nothing carries out. `parallel` is the
# fifth: it promises an approval, so `workflow_gates` refuses it outright.
UNRUN_STEP_TYPES: tuple[str, ...] = ("condition", "webhook", "email", "delay")

# Everything a persisted `steps_config` may legally name.
KNOWN_STEP_TYPES: frozenset[str] = frozenset(CANONICAL_STEP_TYPES) | frozenset(BUILDER_STEP_TYPES)

# Backwards-compatible aliases for old step type names. Callers still pass
# these (`api/workflow.py` and `services/review.py` both do), and rows written
# before the rename carry the canonical name — `create_workflow_step` resolves
# before persisting so a query filtering on "approval" can't miss an alias row.
STEP_TYPE_ALIASES: dict[str, str] = {
    "upload": "extraction",
    "review": "approval",
    "erp_push": "erp_export",
}


class UnknownStepTypeError(ValueError):
    """A step type that is neither canonical, a builder type, nor a legacy alias.

    Subclasses ``ValueError`` so an existing ``except ValueError`` around the
    old bare ``.index()`` still catches it.
    """


class NonCanonicalStepTypeError(ValueError):
    """A *recognised* builder step type used where a pipeline step is required.

    Distinct from :class:`UnknownStepTypeError` because the two mean opposite
    things to whoever reads the log: this one says the workflow config is fine
    and the caller asked the wrong question; the other says the config itself
    names something that does not exist.
    """


def resolve_step_type(step_type: object) -> str:
    """Map a legacy alias onto its canonical name; pass everything else through.

    Never raises — classification is :func:`is_known_step_type`'s job. What is
    not text (free-form JSON can hold anything) names no type.
    """
    if not isinstance(step_type, str):
        return ""
    return STEP_TYPE_ALIASES.get(step_type, step_type)


def is_known_step_type(step_type: str | None) -> bool:
    """True if ``step_type`` is a canonical pipeline step, a legacy alias, or a
    no-code builder step type.

    This is the gate the definition-save chokepoint runs so an unrecognised type
    can never reach persistence (and therefore can never reach the engine).
    """
    return resolve_step_type(step_type) in KNOWN_STEP_TYPES


# There is deliberately NO boolean `is_canonical_step_type` here. It existed,
# had no caller and no test, and it collapsed the one distinction this module
# was written to draw: it answers `False` for both `"condition"` (a recognised
# builder type used in the wrong place) and `"aproval"` (a typo that is not a
# step type at all), which is exactly the silent coercion the module docstring
# refuses. `canonical_step_index` is the canonical-ness question, and it
# answers it BY NAME — `NonCanonicalStepTypeError` vs `UnknownStepTypeError`.
# Where a plain predicate really is enough, `workflow_builder` asks the inverse
# after `is_known_step_type` has already passed (`step_type not in
# BUILDER_STEP_TYPES`), which `tests/test_workflow_step_types.py` pins as
# equivalent to "resolves into CANONICAL_STEP_TYPES" for every known name.


def canonical_step_index(step_type: str | None) -> int:
    """The 1-based ``WorkflowStep.step_number`` for a canonical pipeline step.

    Raises :class:`NonCanonicalStepTypeError` for a builder type and
    :class:`UnknownStepTypeError` for anything else — both naming the offending
    value, so the failure is diagnosable from one log line. This replaces the
    bare ``STEP_TYPES.index(...)`` whose ``ValueError`` said only
    ``list.index(x): x not in list``.
    """
    resolved = resolve_step_type(step_type)
    if resolved in CANONICAL_STEP_TYPES:
        return CANONICAL_STEP_TYPES.index(resolved) + 1
    if resolved in BUILDER_STEP_TYPES:
        raise NonCanonicalStepTypeError(
            f"step type {resolved!r} is a no-code builder step, which orchestrates "
            "config only and has no place in the invoice pipeline — it is never "
            "persisted as a workflow step"
        )
    raise UnknownStepTypeError(
        f"unknown workflow step type {step_type!r}; expected one of "
        f"{sorted(KNOWN_STEP_TYPES)} (or a legacy alias {sorted(STEP_TYPE_ALIASES)})"
    )


# ---------------------------------------------------------------------------
# Reading a stored ``steps_config``
# ---------------------------------------------------------------------------
#
# Definitions, versions and frozen snapshots can name a step by its old alias.
# A reader that compares the raw ``type`` finds no such step, and "no approval
# step" reads as no cap, no CFO gate and no named approvers (decisions §883).
# So nothing under ``app/`` compares a step's raw type with a pipeline name:
# it asks here (``tests/test_workflow_step_types.py`` scans for one that does).

#: The cap of an approval step nobody can say the meaning of. It is no number,
#: so the maximum-amount gate refuses every approval, by hand or automatic.
UNDECIDED = "undecided: this workflow has two approval steps under different type names"
#: The same for a step whose ``config`` is there but is no object.
NO_CONFIG = "undecided: this workflow's approval step has a config that is not an object"


def spellings_of(step_type: str) -> tuple[str, ...]:
    """The canonical name of ``step_type``, then every alias of it."""
    kind = resolve_step_type(step_type)
    return (kind, *(alias for alias, name in STEP_TYPE_ALIASES.items() if name == kind))


def steps_of(steps_config: object, step_type: str) -> list[dict]:
    """Every step of the kind ``step_type``, under any of its names, in order."""
    kind = resolve_step_type(step_type)
    steps = steps_config.get("steps") if isinstance(steps_config, dict) else None
    return [
        step
        for step in (steps if isinstance(steps, list) else [])
        if isinstance(step, dict) and resolve_step_type(step.get("type")) == kind
    ]


def mixes_names(steps: list[dict]) -> bool:
    """Whether ``steps``, all of one kind, go by more than one name. The first
    of a kind decides, but while aliases went unread that was the first by its
    canonical name, so neither may be picked over the other in silence."""
    return len({step.get("type") for step in steps}) > 1


def step_config(steps_config: object, step_type: str) -> dict:
    """The config of the first step of a kind; ``{}`` when there is none. Of
    steps that mix names, none: an approval step then refuses every approval
    (:data:`UNDECIDED`), and the others do nothing on their own. The same for a
    config that is there but is no object (:data:`NO_CONFIG`), null included;
    a missing one is empty."""
    steps = steps_of(steps_config, step_type)
    approval = resolve_step_type(step_type) == "approval"
    if mixes_names(steps):
        return {"max_invoice_amount": UNDECIDED} if approval else {}
    config = steps[0].get("config", {}) if steps else {}
    if not isinstance(config, dict):
        return {"max_invoice_amount": NO_CONFIG} if approval else {}
    return config


def unreadable_field(config: Mapping) -> str | None:
    """The key to name when :func:`step_config` could not read the approval
    step at all: ``type`` for two under different names, ``config`` for one
    that is no object. ``None`` for a config it could."""
    cap = config.get("max_invoice_amount")
    return {UNDECIDED: "type", NO_CONFIG: "config"}.get(cap) if isinstance(cap, str) else None


def step_enabled(steps_config: object, step_type: str) -> bool:
    """Whether a kind of step is on: yes when there is none, and when either of
    two that mix names is. Only a literal ``False`` switches approval off, so a
    null cannot let an invoice past it."""
    steps = steps_of(steps_config, step_type)
    if not steps:
        return True
    if resolve_step_type(step_type) == "approval":
        on = [step.get("enabled", True) is not False for step in steps]
    else:
        on = [bool(step.get("enabled", True)) for step in steps]
    return any(on) if mixes_names(steps) else on[0]


def clashing_steps(steps: object) -> Iterator[tuple[int, dict]]:
    """``(position, step)``, from 1, of each step under an alias in a list that
    also has one of its kind under another name."""
    config = {"steps": steps}
    for position, step in enumerate(steps if isinstance(steps, list) else [], start=1):
        if (
            isinstance(step, dict)
            and isinstance(step.get("type"), str)
            and step["type"] in STEP_TYPE_ALIASES
            and mixes_names(steps_of(config, step["type"]))
        ):
            yield position, step


def with_canonical_types(steps_config: object) -> object:
    """``steps_config`` with each aliased step under its canonical name and
    nothing else changed; as it is when names clash, since renaming one of two
    would hide which it was."""
    steps = steps_config.get("steps") if isinstance(steps_config, dict) else None
    if not isinstance(steps, list) or any(True for _ in clashing_steps(steps)):
        return steps_config
    return {
        **steps_config,
        "steps": [
            {**step, "type": resolve_step_type(step["type"])}
            if isinstance(step, dict) and isinstance(step.get("type"), str)
            else step
            for step in steps
        ],
    }
