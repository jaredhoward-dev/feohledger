"""Who a workflow's steps may name (``docs/decisions.md`` §868).

A handover replaces a departed person's id on every workflow and experiment.
An edit prepared before it, or an old version restored after it, would write
the id back, and invoices would again wait for an account that can never act.
So creating, editing and restoring a workflow, and creating and editing an
experiment, go through :func:`naming_approvers`. An import does not: it is
stored switched off, often from another workspace, for its approvers to be
chosen here (``docs/followups.md``).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager

from fastapi import HTTPException
from sqlalchemy import select

from app.api.refusals import coded_refusal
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

    def refuse_added(self, after: object, *, before: object = None) -> None:
        """409 when ``after`` names someone ``before`` did not who is not an
        active member. An id already there passes, so steps that still name
        someone gone can be edited, and mended, like any others."""
        added = approvers_named(after) - approvers_named(before)
        if gone := added - self._active:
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
    could see as a deadlock."""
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
        )
        yield _Approvers(frozenset(active.scalars()))
