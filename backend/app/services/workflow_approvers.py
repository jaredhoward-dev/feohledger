"""Who a workflow's steps may name, and whether anyone they name is left to
sign (``docs/decisions.md`` §868, §873).

A handover replaces a departed person's id on every workflow and experiment.
An edit prepared before it, or an old version restored after it, would write
the id back, and invoices would again wait for an account that can never act.
So creating, editing and restoring a workflow, and creating and editing an
experiment, go through :func:`naming_approvers`. An import does not: it is
stored switched off, often from another workspace, for its approvers to be
chosen here.

Nothing holds or hands over the steps of a workflow that is switched off, so
they can name someone long gone. The two doors that put stored steps in force,
switching a workflow on and starting an experiment, therefore check EVERY
approver those steps name, not only the ones a change adds (§873).

A recall puts an invoice back before the approvers frozen on it:
:func:`nobody_left_to_approve` says when they can no longer approve it (§873).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Collection, Mapping
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.refusals import coded_refusal
from app.models.invoice import Invoice
from app.models.membership import Membership
from app.models.user import User

WORKFLOW_APPROVER_NOT_MEMBER = "workflow_approver_not_member"

#: The keys that name people anywhere in a ``steps_config``: an approval step,
#: a level of its chain, a level's escalation, a parallel branch.
_NAMING_KEYS = frozenset({"approver_id", "approver_ids", "escalation_to_user_ids"})


def approvers_named(node: object, *, _naming: bool = False) -> set[uuid.UUID]:
    """Every account id ``node`` names as an approver, at any depth. Text that
    is not an id names no account, so nobody's departure can have left it."""
    if isinstance(node, Mapping):
        found: set[uuid.UUID] = set()
        for key, value in node.items():
            found |= approvers_named(value, _naming=key in _NAMING_KEYS)
        return found
    if isinstance(node, (list, tuple)):
        return set().union(*(approvers_named(item, _naming=_naming) for item in node))
    if _naming and isinstance(node, str):
        try:
            return {uuid.UUID(node)}
        except ValueError:
            pass
    return set()


class _Approvers:
    def __init__(self, active: frozenset[uuid.UUID]) -> None:
        self._active = active

    def refuse_in_force(self, steps_config: object, *, experiment: str | None = None) -> None:
        """409 when ``steps_config``, about to govern new invoices, names
        anyone who is not an active member, however long it has (§873).
        ``experiment`` names the running experiment whose arms these are, when
        they are not the workflow's own steps: they are put right there."""
        self.refuse_added(steps_config, experiment=experiment)

    def refuse_added(
        self, after: object, *, before: object = None, experiment: str | None = None
    ) -> None:
        """409 when ``after`` names someone ``before`` did not who is not an
        active member. An id already there passes, so steps that still name
        someone gone can be edited, and mended, like any others."""
        added = approvers_named(after) - approvers_named(before)
        if gone := added - self._active:
            if experiment is not None:
                raise HTTPException(
                    status_code=409,
                    detail=coded_refusal(
                        WORKFLOW_APPROVER_NOT_MEMBER,
                        f"The experiment '{experiment}' running on this workflow names "
                        f"{len(gone)} approver(s) who are not active members of this "
                        "workspace. Stop or conclude it first.",
                        count=len(gone),
                        experiment=experiment,
                    ),
                )
            raise HTTPException(
                status_code=409,
                detail=coded_refusal(
                    WORKFLOW_APPROVER_NOT_MEMBER,
                    f"These steps name {len(gone)} approver(s) who are not active members "
                    "of this workspace. Choose active members instead.",
                    count=len(gone),
                ),
            )


@asynccontextmanager
async def naming_approvers(
    organization_id: uuid.UUID, *configs: object
) -> AsyncIterator[_Approvers]:
    """Hold everyone ``configs`` names where they are while the caller writes
    them: enter BEFORE locking the row the steps are on, and commit it before
    leaving.

    A leave and an erasure lock the account first and the workspace's records
    after it. Without this lock, someone found active here could be gone, and
    their handover past this row, by the time the steps land; and taken after
    the row's lock it would wait on them across two databases, which neither
    could see as a deadlock.

    The account and the membership are held, not what the person may do: a
    role taken away or a delegation ended in the same moment is not waited
    for."""
    named = set().union(*(approvers_named(config) for config in configs))
    if not named:
        yield _Approvers(frozenset())
        return
    from app.database import control_session_factory

    async with control_session_factory() as control:
        await control.execute(
            select(User.id).where(User.id.in_(named)).order_by(User.id).with_for_update(read=True)
        )
        active = await control.execute(
            select(Membership.user_id)
            .join(User, User.id == Membership.user_id)
            .where(
                Membership.organization_id == organization_id,
                Membership.user_id.in_(named),
                Membership.is_active.is_(True),
                User.is_active.is_(True),
            )
            .order_by(Membership.id)
            # A partner's detach ends its staff's memberships holding only the
            # workspace's row, never their accounts.
            .with_for_update(read=True, of=Membership)
        )
        yield _Approvers(frozenset(active.scalars()))


def _depends_on_the_figures(level: Mapping) -> bool:
    """Whether a correction could route the invoice away from ``level``."""
    return (
        level.get("min_amount") is not None
        or level.get("max_amount") is not None
        or bool(level.get("routing_rules"))
    )


def _seats_nobody_fills(
    level: Mapping, gone: Collection[str], delegates: Mapping[str, str], refused: Collection[str]
) -> set[str]:
    """Those of ``gone`` on ``level``, or among its escalation targets, whose
    delegate cannot sign for them. One person signs a level once
    (``approval_chain.delegated_seat``): a delegate with a seat of their own
    there fills only that one, and one standing in for two fills one."""
    seats = [str(uid) for uid in level.get("approver_ids") or []]
    signing = set(seats)
    empty: set[str] = set()
    for uid in (*seats, *map(str, level.get("escalation_to_user_ids") or [])):
        if uid not in gone:
            continue
        delegate = delegates.get(uid)
        if delegate is None or delegate in refused or delegate in signing:
            empty.add(uid)
        else:
            signing.add(delegate)
    return empty


async def nobody_left_to_approve(
    db: AsyncSession,
    invoice: Invoice,
    instance,
    *,
    recaller_id: uuid.UUID,
    approval_config: dict,
    org_settings: dict | None,
) -> Literal["recaller", "departed"] | None:
    """Why ``invoice``, its approval recalled by ``recaller_id``, could not be
    approved again because someone its frozen steps name can no longer approve
    here; ``None`` when it could, or when everyone they name still can
    (decisions §873).

    ``recaller``: it could, had someone else recalled it (a recaller may not
    sign what they reopen, §374). ``departed``: it could not, whoever asks.

    Who may sign is the approve door's own answer, never restated: the people
    segregation of duties refuses (``approval_chain.escalation_ineligible``),
    who holds `invoice.approve` in this workspace today
    (``approval_chain.active_approvers``), an active delegate, and, for a
    chain, ``approval_chain.segregation_conflicts`` over the levels every
    invoice routes to, with those who cannot approve counted among the refused.
    One level that cannot clear strands the invoice, so one is enough. A step
    or level that names nobody is open to every approver and never refuses.

    Not judged: whatever reads figures a recall exists to change (§680), which
    is the CFO and maximum-amount gates and a level with an amount band or a
    routing rule, since the corrected invoice may not route to it; and a chain
    only segregation strands, which stays a recall that opens an
    ``approval_chain_conflict`` (§606).
    """
    from app.services.approval_chain import (
        UnreadableApprovalStep,
        _route_chain,
        active_approvers,
        active_delegates,
        escalation_ineligible,
        inspection_recorders,
        receipt_recorders,
        refuse_unreadable_step,
        segregation_conflicts,
        specific_approver_ids,
        started_level,
    )

    strategy = approval_config.get("approver_strategy")
    levels: list[dict] = []
    applicable: list[dict] = []
    try:
        refuse_unreadable_step(approval_config)
        if strategy == "specific":
            named = set(specific_approver_ids(approval_config))
        elif strategy == "chain" and instance is not None:
            applicable, _ = _route_chain(invoice, approval_config, org_settings=org_settings)
    except UnreadableApprovalStep:
        # Nobody can approve it, whoever is still here; the approval says why.
        return None
    if strategy == "chain" and instance is not None:
        levels = [
            started_level(level, i)
            for i, level in enumerate(applicable)
            if level.get("approver_ids") and not _depends_on_the_figures(level)
        ]
        named = {
            str(uid)
            for level in levels
            for key in ("approver_ids", "escalation_to_user_ids")
            for uid in level[key]
        }
    elif strategy != "specific":
        return None
    if not named:
        return None
    organization_id = invoice.organization_id
    gone = named - await active_approvers(named, organization_id)
    if not gone:
        return None

    delegates = await active_delegates(named, organization_id)
    others: set[str] = set()
    with_recaller: set[str] = set()
    if approval_config.get("require_segregation", True) is not False:
        others = escalation_ineligible(
            invoice,
            approval_config,
            await receipt_recorders(db, invoice),
            await inspection_recorders(db, invoice),
        )
        with_recaller = others | {str(recaller_id)}

    def stranded(refused: Collection[str]) -> bool:
        if strategy == "specific":
            # The door takes any named approver's delegate here.
            return not ((named - gone) | set(delegates.values())) - set(refused)
        for level in levels:
            empty = _seats_nobody_fills(level, gone, delegates, refused)
            for conflict in segregation_conflicts([level], set(refused) | empty):
                if empty & set(conflict["blocked_user_ids"]):
                    return True
        return False

    if not stranded(with_recaller):
        return None
    return "departed" if stranded(others) else "recaller"
