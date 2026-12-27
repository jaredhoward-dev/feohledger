"""Steps that say they do something and do not: a condition, a webhook, an email
or a delay (``docs/decisions.md`` §990).

The engine moves an invoice through extraction, approval and ERP export. No code
reads the four types above on a real invoice, so a condition that says "skip
approval" skips nothing. A new one is refused at every door that takes steps from
a request. One already stored is left alone: it opens, saves, comes into force
and is restored as before, and the builder marks it and offers to remove it.
Nothing is lost by keeping it, because approval is asked for with or without it.
"""

from __future__ import annotations

from fastapi import HTTPException

from app.api.refusals import coded_refusal
from app.services.workflow_step_types import UNRUN_STEP_TYPES

#: A step of a kind nothing runs, where the workflow did not already have it.
WORKFLOW_STEP_NOT_RUN = "workflow_step_not_run"


def _of_kind(steps_config: object, kind: str) -> list[int]:
    """The number (or position, when it has none) of each step of ``kind``."""
    steps = steps_config.get("steps") if isinstance(steps_config, dict) else None
    return [
        step["number"] if type(step.get("number")) is int else position
        for position, step in enumerate(steps if isinstance(steps, list) else [], start=1)
        if isinstance(step, dict) and step.get("type") == kind
    ]


def added_unrun_steps(steps_config: object, *stored: object) -> list[dict]:
    """The coded refusal for each step nothing runs that ``steps_config`` has
    beyond what one of the ``stored`` configs holds. Counted by kind, not matched
    step by step: moving, renaming, editing or switching off a stored one is not
    adding one."""
    problems = []
    for kind in UNRUN_STEP_TYPES:
        kept = max((len(_of_kind(config, kind)) for config in stored), default=0)
        problems += [
            coded_refusal(
                WORKFLOW_STEP_NOT_RUN,
                f"Step {number}: a {kind} step is not run on invoices, so a new one cannot be "
                "added. Remove it.",
                step=number,
            )
            for number in _of_kind(steps_config, kind)[kept:]
        ]
    return sorted(problems, key=lambda problem: problem["params"]["step"])


def refuse_added_unrun_steps(steps_config: object, *stored: object) -> None:
    """422 for the first of :func:`added_unrun_steps`."""
    problems = added_unrun_steps(steps_config, *stored)
    if problems:
        raise HTTPException(status_code=422, detail=problems[0])
