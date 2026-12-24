"""Whether the levels of an approval chain can be signed by the people they name.

Each value of a level can be well formed and the chain still be one nobody can
finish: a level asking for three approvals that names two people, or two levels
that name only the same person, who may sign one. Asked where a workflow is
saved, imported or put in force (:func:`refuse_unsignable_levels`), and never
where one is read or an invoice is approved: a workflow already stored loads,
and an invoice already on it runs, as before (``docs/decisions.md`` §921).

Certain is refused, possible is a warning (:func:`approval_warnings`). Who can
sign what is ``approval_chain``'s answer, the one the approval itself uses.

One warning depends on the day and not on the steps alone: a level that names
nobody and reaches past the step's CFO limit, in a workspace where nobody active
holds the CFO role (:func:`open_levels_past_cfo_limit`, §940).
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from decimal import Decimal
from itertools import product
from math import prod

from fastapi import HTTPException
from pydantic import ValidationError

from app.api.refusals import coded_refusal
from app.schemas.workflow import ApprovalStepConfig
from app.services import approval_chain
from app.services.workflow_step_types import resolve_step_type

#: A level whose minimum amount is above its maximum: it applies to no invoice.
WORKFLOW_LEVEL_BAND_EMPTY = "workflow_level_band_empty"
#: A level asking for more approvals than the people it names could give.
WORKFLOW_LEVEL_APPROVERS_SHORT = "workflow_level_approvers_short"
#: Levels that need more different people than they name, on every invoice.
WORKFLOW_LEVELS_SHARE_APPROVERS = "workflow_levels_share_approvers"
#: The same on some invoices: a warning, never a refusal.
WORKFLOW_LEVELS_MAY_SHARE_APPROVERS = "workflow_levels_may_share_approvers"
#: A level that names nobody and applies above the step's CFO limit, while the
#: workspace has no CFO: a warning, never a refusal (decisions §940).
WORKFLOW_LEVEL_OPEN_WITHOUT_CFO = "workflow_level_open_without_cfo"

# Bounds on the work one save can ask for. Past the first two nothing is said
# about levels together; past the third the conditions are not worked through,
# and levels that could clash are warned about.
_MAX_LEVELS = 50
_MAX_SEATS = 100
_MAX_CASES = 500
# The whole of one chain's judging, in ways tried plus two for every level each
# question is about. It runs on the event loop. Past it, what was found so far
# is a warning, and nothing is refused.
_MAX_WORK = 6000

_Needs = dict[int, list[list[frozenset[str]]]]


def _ways(level: dict, index: int) -> list[list[frozenset[str]]]:
    """Each way ``level`` could clear on a fresh chain, escalation included;
    empty when it never could. The one use of ``approval_chain``'s private
    reading, so that a save and an approval cannot disagree."""
    started = approval_chain.started_level(level, index)
    return approval_chain._ways_to_clear(started, (), approval_chain._exact_count(started))


class _OutOfWork(Exception):
    """One chain has used up :data:`_MAX_WORK`."""


class _Judge:
    """Asks which levels of one chain can be signed together, within a bound on
    the work all its questions take."""

    def __init__(self, needs: _Needs) -> None:
        self.needs = needs
        self.work = 0

    def can_all_clear(self, levels: Sequence[int]) -> bool:
        """Whether ``levels`` can all clear with nobody signing two of them. True
        when there are too many ways to try: only a certain no counts."""
        if self.work > _MAX_WORK:
            raise _OutOfWork
        tried = [0]
        try:
            return (
                approval_chain._share_out([(i, self.needs[i]) for i in levels], tried) is not None
            )
        except approval_chain._TooManyChoices:
            return True
        finally:
            self.work += 2 * len(levels) + tried[0]

    def smallest_clash(self, levels: Sequence[int]) -> tuple[int, ...]:
        """Those of ``levels`` that clash, with none that could be left out;
        fewer are left out once the work is used up."""
        kept = list(levels)
        for index in levels:
            without = [i for i in kept if i != index]
            try:
                if not self.can_all_clear(without):
                    kept = without
            except _OutOfWork:
                break
        return tuple(kept)


def _people(level: dict) -> int:
    named = {str(uid) for uid in level.get("approver_ids") or []}
    if level.get("escalation_hours"):
        named.update(str(uid) for uid in level.get("escalation_to_user_ids") or [])
    return len(named)


def _band_is_empty(level: dict) -> bool:
    low, high = (approval_chain._to_decimal(level.get(k)) for k in ("min_amount", "max_amount"))
    return low is not None and high is not None and low > high


def _amounts(chain: Sequence[dict]) -> list[Decimal]:
    """One amount from every range in which the same bands apply, from zero up:
    each bound, and a figure between each two and past the last."""
    stored = (level.get(key) for level in chain for key in ("min_amount", "max_amount"))
    bounds = (approval_chain._to_decimal(value) for value in stored)
    points = sorted({Decimal(0), *(b for b in bounds if b is not None and b > 0)})
    between = [(a + b) / 2 for a, b in zip(points, points[1:], strict=False)]
    return [*points, *between, points[-1] + 1]


def _field_values(chain: Sequence[dict]) -> dict[str, list[str | None]]:
    """For each field a routing rule reads, enough values to meet every
    combination of rules that can be met: nothing, one no rule mentions, each
    one mentioned, and one that only begins with it."""
    values: dict[str, set[str]] = {}
    for level in chain:
        for rule in level.get("routing_rules") or []:
            value = rule["value"]
            mentioned = value if isinstance(value, list) else [value]
            seen = values.setdefault(rule["field"], {"\x00"})
            seen.update(mentioned)
            if rule["operator"] == "starts_with":
                seen.update(f"{v}\x00" for v in mentioned)
    return {field: [None, *sorted(seen)] for field, seen in values.items()}


def _applying_together(chain: Sequence[dict]) -> Iterator[tuple[int, ...]] | None:
    """The sets of levels some invoice could meet, by the routing the approval
    uses; ``None`` when there are too many cases to work through."""
    amounts, fields = _amounts(chain), _field_values(chain)
    if len(amounts) * prod(len(v) for v in fields.values()) > _MAX_CASES:
        return None
    position = {id(level): i for i, level in enumerate(chain)}
    return (
        tuple(
            position[id(level)]
            for level in approval_chain.resolve_applicable_levels(
                chain, amount, invoice_attrs=dict(zip(fields, values, strict=True))
            )
        )
        for amount in amounts
        for values in product(*fields.values())
    )


def _clashes(chain: Sequence[dict]) -> tuple[list[tuple[int, ...]], bool]:
    """``(clashes, certain)``: the sets of levels that cannot all be signed, and
    whether every invoice meets one."""
    needs = {i: _ways(level, i) for i, level in enumerate(chain)}
    seats = sum(max((len(way) for way in ways), default=0) for ways in needs.values())
    everyone = tuple(needs)
    judge = _Judge(needs)
    if len(chain) > _MAX_LEVELS or seats > _MAX_SEATS or judge.can_all_clear(everyone):
        return [], False
    cases = _applying_together(chain)
    if cases is None:
        always = [
            i
            for i, lv in enumerate(chain)
            if lv.get("min_amount") is None
            and lv.get("max_amount") is None
            and not lv.get("routing_rules")
        ]
        if not judge.can_all_clear(always):
            return [judge.smallest_clash(always)], True
        return [judge.smallest_clash(everyone)], False
    sets = sorted(set(cases))
    stuck: list[tuple[int, ...]] = []
    try:
        for together in sets:
            if not judge.can_all_clear(together):
                stuck.append(together)
    except _OutOfWork:
        return [judge.smallest_clash(stuck[0] if stuck else everyone)], False
    clashes: set[tuple[int, ...]] = set()
    for together in stuck:
        clashes.add(judge.smallest_clash(together))
        if judge.work > _MAX_WORK:
            break
    return sorted(clashes), len(stuck) == len(sets)


def _chains(steps: object) -> Iterator[tuple[int, list[dict]]]:
    """``(step number, chain)`` of each approval step that uses its chain. A step
    with a value the schema refuses is left to that refusal."""
    for number, config in _chain_steps(steps):
        yield number, config.get("approval_chain", [])


def _chain_steps(steps: object) -> Iterator[tuple[int, dict]]:
    """``(step number, config)`` of the same steps."""
    for position, step in enumerate(steps if isinstance(steps, list) else [], start=1):
        if not isinstance(step, dict) or resolve_step_type(step.get("type")) != "approval":
            continue
        config = step.get("config")
        if not isinstance(config, dict) or config.get("approver_strategy") != "chain":
            continue
        try:
            ApprovalStepConfig.model_validate(config)
        except ValidationError:
            continue
        number = step.get("number")
        shown = number if type(number) is int else position
        yield shown, config


def _level_findings(number: int, chain: Sequence[dict]) -> Iterator[dict]:
    """What is wrong with each level by itself."""
    for level, config in enumerate(chain, start=1):
        where = f"Step {number}, approval level {level}"
        if _band_is_empty(config):
            yield coded_refusal(
                WORKFLOW_LEVEL_BAND_EMPTY,
                f"{where}: the minimum amount is above the maximum amount, so the level "
                "would apply to no invoice.",
                step=number,
                level=level,
            )
        if not _ways(config, level - 1):
            required, people = config.get("required_approvals", 1), _people(config)
            yield coded_refusal(
                WORKFLOW_LEVEL_APPROVERS_SHORT,
                f"{where} asks for {required} approvals, more than it has approvers "
                f"({people}, counting who it escalates to). Add approvers or ask for fewer "
                "approvals.",
                step=number,
                level=level,
                required=required,
                people=people,
            )


def _share_finding(code: str, number: int, clash: Sequence[int]) -> dict:
    levels = [i + 1 for i in clash]
    named = ", ".join(str(n) for n in levels)
    when = (
        "need more different people than they name"
        if code == WORKFLOW_LEVELS_SHARE_APPROVERS
        else "can apply to the same invoice and then need more different people than they name"
    )
    return coded_refusal(
        code,
        f"Step {number}: approval levels {named} {when}. One person can approve only one "
        "level. Add approvers to these levels.",
        step=number,
        levels=levels,
    )


def signability_problems(steps: object) -> list[dict]:
    """The coded refusal for each thing that is certain: a level that could
    never apply or never clear, and levels no set of people could sign on any
    invoice. Levels are judged together only when each is sound by itself."""
    problems: list[dict] = []
    for number, chain in _chains(steps):
        alone = list(_level_findings(number, chain))
        problems += alone
        if alone:
            continue
        clashes, certain = _clashes(chain)
        if certain:
            problems.append(_share_finding(WORKFLOW_LEVELS_SHARE_APPROVERS, number, clashes[0]))
    return problems


def open_levels_past_cfo_limit(steps: object) -> list[dict]:
    """A warning for each level that names nobody and can apply to an invoice
    above its step's CFO limit (``require_cfo_above``). Past the limit only a
    CFO's signature counts, so the level is open to the workspace's CFOs alone;
    true of the workflow only while there are none, which the caller asks
    (``approval_chain.workspace_has_active_cfo``). Read as the approval reads
    them: the limit by ``finite_money_threshold``, the level by
    ``names_nobody``. A level whose maximum is at or below the limit never
    meets the gate through its amount; routing rules and exchange rates are not
    worked through, as for every warning here."""
    found: list[dict] = []
    for number, config in _chain_steps(steps):
        limit = approval_chain.finite_money_threshold(config.get("require_cfo_above"))
        if limit is None:
            continue
        for level, stored in enumerate(config.get("approval_chain") or [], start=1):
            if not approval_chain.names_nobody(stored) or _band_is_empty(stored):
                continue
            high = approval_chain._to_decimal(stored.get("max_amount"))
            if high is not None and high <= limit:
                continue
            found.append(
                coded_refusal(
                    WORKFLOW_LEVEL_OPEN_WITHOUT_CFO,
                    f"Step {number}, approval level {level} names no approver, so anyone who "
                    "can approve may sign it. Above this step's CFO limit only a CFO's "
                    "approval counts, and nobody active in this workspace is a CFO, so "
                    "invoices above the limit would wait at this level. Give someone the CFO "
                    "role, or change the limit.",
                    step=number,
                    level=level,
                )
            )
    return found


def approval_warnings(steps: object, *, has_cfo: bool = True) -> list[dict]:
    """The levels that some invoices would meet together and that no set of
    people could then all sign, in a refusal's shape. Says nothing about a chain
    :func:`signability_problems` refuses, stored ones included.

    ``has_cfo=False``, for a workspace where nobody active holds the CFO role,
    adds the levels open to everyone that reach past the CFO limit
    (:func:`open_levels_past_cfo_limit`, decisions §940)."""
    warnings: list[dict] = [] if has_cfo else open_levels_past_cfo_limit(steps)
    for number, chain in _chains(steps):
        if any(_level_findings(number, chain)):
            continue
        clashes, certain = _clashes(chain)
        if not certain:
            warnings += [
                _share_finding(WORKFLOW_LEVELS_MAY_SHARE_APPROVERS, number, clash)
                for clash in clashes
            ]
    return warnings


def refuse_unsignable_levels(*configs: object, status_code: int = 422) -> None:
    """Refuse a ``steps_config`` whose approval levels nobody could complete:
    422 for steps in the request, 409 for stored ones about to be put back or in
    force."""
    for config in configs:
        problems = signability_problems(config.get("steps") if isinstance(config, dict) else None)
        if problems:
            raise HTTPException(status_code=status_code, detail=problems[0])
