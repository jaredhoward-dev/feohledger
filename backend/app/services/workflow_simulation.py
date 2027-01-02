"""Dry run of a workflow: what the engine would do with an invoice of an amount.

Pure and side-effect-free. Given a ``steps_config`` and the invoice's amount in
the workspace's reporting currency, list the steps in order with what each would
do, the state the invoice would end in, and what is doubtful.

It says only what the engine does (``docs/decisions.md`` §990):

- a ``condition``, ``webhook``, ``email`` or ``delay`` step is listed as
  ``not_run``. No branch is taken and no step is skipped, because none is on a
  real invoice;
- so is a ``parallel`` step, which nobody is asked for (§944), and a step after
  the first of its kind, since the engine reads the first alone;
- the approval step is answered by ``extraction.decide_auto_approve``, the rule
  the engine itself asks, so an amount limit reads here as it does there.
"""

from __future__ import annotations

from decimal import Decimal

from app.services.approval_chain import GateAmount, finite_money_threshold
from app.services.workflow_gates import gate_problems
from app.services.workflow_step_types import (
    BUILDER_STEP_TYPES,
    resolve_step_type,
    step_config,
    step_enabled,
    steps_of,
)

_TERMINAL_BY_LAST_TYPE = {
    "erp_export": "sent_to_erp",
    "approval": "approved",
    "done": "done",
}

NOT_RUN = "not_run"


def _extraction(step: dict) -> tuple[str, str]:
    cfg = step.get("config") or {}
    if cfg.get("auto_approve_enabled"):
        thr = cfg.get("auto_approve_threshold", 0.95)
        return "extracted", f"Extract fields; auto-approve above {thr} confidence."
    return "extracted", "Extract invoice fields for review."


def _approval(steps_config: dict, amount: GateAmount) -> tuple[str, str]:
    from app.services.extraction import decide_auto_approve

    cfg = step_config(steps_config, "approval")
    # No extraction result here, so the confidence trigger is left out, as it is
    # when an invoice is submitted by hand (`api/workflow.complete`).
    if decide_auto_approve({}, cfg, overall_confidence=0.0, amount=amount):
        limit = finite_money_threshold(cfg.get("auto_approve_below"))
        return (
            "auto_approved",
            f"Under the auto-approve limit of {limit}, so approved without a person unless "
            "another check holds it.",
        )
    strategy = cfg.get("approver_strategy", "manual")
    return "approval_required", f"Route for approval (strategy: {strategy})."


def simulate(steps_config: dict, amount: GateAmount | Decimal) -> dict:
    """Walk ``steps_config`` for an invoice of ``amount``.

    Returns a dict matching ``schemas.workflow.SimulationResult``:
    ``{"path": [...], "terminal_state": str, "warnings": [str]}``.
    """
    steps = (steps_config or {}).get("steps", []) or []
    gate = amount if isinstance(amount, GateAmount) else GateAmount(amount=amount)
    # A stored workflow can still hold a step drawn as an approval that nobody
    # is asked for, so say so (decisions §944).
    warnings: list[str] = [problem["message"] for problem in gate_problems(steps)]
    numbers: set[int] = set()
    for s in steps:
        num = s.get("number")
        if num is None:
            warnings.append(f"Step '{s.get('name', '?')}' has no number and is not listed here.")
        elif num in numbers:
            warnings.append(f"Duplicate step number {num}.")
        numbers.add(num)

    ordered = [s for s in steps if s.get("number") is not None]
    ordered.sort(key=lambda s: s["number"])
    if not ordered:
        return {"path": [], "terminal_state": "new", "warnings": warnings or ["No steps to run."]}

    limit = finite_money_threshold(step_config(steps_config, "approval").get("auto_approve_below"))
    if limit is not None and not gate.expressible:
        warnings.append(
            f"This amount could not be put into {gate.currency}, so the auto-approve limit was "
            "not applied."
        )

    path: list[dict] = []
    last_executed_type = None
    for step in ordered:
        kind = resolve_step_type(step.get("type"))
        name = step.get("name") or kind
        if kind in BUILDER_STEP_TYPES or step is not steps_of(steps_config, kind)[0]:
            outcome, detail = NOT_RUN, "Not run on invoices. The other steps go on without it."
        elif not step_enabled(steps_config, kind):
            outcome, detail = "skipped", "Step is disabled."
        else:
            last_executed_type = kind
            if kind == "extraction":
                outcome, detail = _extraction(step)
            elif kind == "approval":
                outcome, detail = _approval(steps_config, gate)
            elif kind == "erp_export":
                outcome, detail = "exported", "Send the approved invoice to the ERP."
            else:
                outcome, detail = "done", "Workflow complete."
        path.append(
            {
                "step_number": step["number"],
                "type": kind,
                "name": name,
                "outcome": outcome,
                "detail": detail,
            }
        )

    terminal_state = _TERMINAL_BY_LAST_TYPE.get(last_executed_type, "new")
    return {"path": path, "terminal_state": terminal_state, "warnings": warnings}
