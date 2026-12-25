"""Whether every approval gate a workflow shows is one the engine enforces.

An invoice has ONE approval step: the first of its kind in the frozen steps,
which :func:`workflow_step_types.step_config` reads. A second approval step, or
the builder's ``parallel`` step, was drawn like a gate and never asked for
anyone's signature. Several approvals are the levels of the one step's chain,
or its CFO amount, so that is where the refusal points (``docs/decisions.md``
§944).

Asked at every door that stores steps or puts stored ones in force. Never asked
where steps are read or an invoice is approved: a definition already stored
opens, so that it can be mended, and an invoice already on it runs as before.
"""

from __future__ import annotations

from fastapi import HTTPException

from app.api.refusals import coded_refusal
from app.services.workflow_step_types import resolve_step_type

#: An approval step after the first. The engine reads the first only.
WORKFLOW_SECOND_APPROVAL_STEP = "workflow_second_approval_step"
#: A ``parallel`` step. No code collects its branches' approvals.
WORKFLOW_PARALLEL_APPROVAL_STEP = "workflow_parallel_approval_step"


def gate_problems(steps: object) -> list[dict]:
    """The coded refusal for each step that shows an approval nobody would be
    asked for, in order. A step that is switched off counts: switching it on is
    one click on the same steps, and switching off the first would not make the
    second the one that is read."""
    problems: list[dict] = []
    first: int | None = None
    for position, step in enumerate(steps if isinstance(steps, list) else [], start=1):
        if not isinstance(step, dict):
            continue
        kind = resolve_step_type(step.get("type"))
        stored = step.get("number")
        number = stored if type(stored) is int else position
        if kind == "parallel":
            problems.append(
                coded_refusal(
                    WORKFLOW_PARALLEL_APPROVAL_STEP,
                    f"Step {number}: a parallel approval step is not enforced. Remove it, and "
                    "add its approvers as levels of the workflow's approval step (approver "
                    "assignment: Chain).",
                    step=number,
                )
            )
        elif kind == "approval" and first is None:
            first = number
        elif kind == "approval":
            problems.append(
                coded_refusal(
                    WORKFLOW_SECOND_APPROVAL_STEP,
                    f"Step {number} is a second approval step and is not enforced: invoices "
                    f"follow only the first, step {first}. Remove step {number}, and add its "
                    f"approvers as a level of step {first} (approver assignment: Chain).",
                    step=number,
                    first=first,
                )
            )
    return problems


def refuse_unenforced_gates(*configs: object, status_code: int = 422) -> None:
    """Refuse a ``steps_config`` that shows a gate the engine does not enforce:
    422 for steps in the request, 409 for stored ones about to be put back or in
    force."""
    for config in configs:
        problems = gate_problems(config.get("steps") if isinstance(config, dict) else None)
        if problems:
            raise HTTPException(status_code=status_code, detail=problems[0])
