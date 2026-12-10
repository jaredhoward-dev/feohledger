"""Names shown beside a workspace's own records come from its own members
(#614 Phase 5, ``docs/decisions.md`` §734).

A tenant's rows name people by account id (``audit_log.actor_id``,
``uploaded_by_id``, an approver, a claimant). The name and address behind an
id live on the control-plane ``users`` row, which every workspace the person
belongs to shares. Resolving an id straight off that table therefore answers
with whatever the ACCOUNT says today, whoever is asking: after a workspace
erases or removes a person other workspaces share, its membership is gone but
the account lives on, and an unscoped lookup would keep printing the person's
live name and address beside that workspace's old rows.

:func:`member_names` is the one place a tenant-facing response turns an
account id into a name. It answers only for an account that holds a
membership in the asking workspace, in any state: a member the workspace
deactivated still did what its rows record, and still has a membership row.
An id with no membership there (removed, erased out of this workspace, or
never a member) is simply absent from the answer, exactly as an account that
no longer exists always was, so callers render their existing no-name label
and cannot tell the cases apart. An erased account is absent too: an erased
sole member keeps its membership on a tombstoned account, and answering
with the tombstone's label would set its rows apart from those of a person
erased out of this workspace alone, whose membership is gone. That
difference would tell an admin whether the erased person works elsewhere.

**A former member keeps the address this workspace recorded when they went**
(§NEW-FORMER). The auditor export and the per-invoice trail answer "who
approved this", and a workspace's own removal row (``user.deleted``,
``user.left_workspace``) already states the address the person had here.
:func:`former_member_addresses` reads that row and nothing else: never the
account, so the answer cannot change with anything the person does in
another workspace, and never for someone this workspace has since erased.
The name is not in that row (``services/user_audit``), so only the address
comes back.

``tests/test_member_name_lookup_guard.py`` lists every function under
``app/`` that reads ``users`` by account id, with why each is this resolver,
is membership-scoped itself, or needs neither.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.data_subject_request import (
    REQUEST_ERASURE,
    STATUS_COMPLETED,
    STATUS_NOOP,
    SUBJECT_USER,
    DataSubjectRequest,
)
from app.models.membership import Membership
from app.models.user import User
from app.models.workflow import AuditLog


@dataclass(frozen=True)
class MemberName:
    full_name: str
    email: str


#: The address an erasure leaves on the account row
#: (``services/privacy_erasure._redacted_email``): the only mark an erased
#: account carries.
_TOMBSTONE_PREFIX = "erased+"
_TOMBSTONE_SUFFIX = "@redacted.invalid"
#: The LIKE pattern for that address. Built once from the two constants, which
#: hold no LIKE wildcard (`@redacted.invalid` cannot be a real address:
#: `.invalid` is reserved), never from a caller's text.
_TOMBSTONE_PATTERN = _TOMBSTONE_PREFIX + "%" + _TOMBSTONE_SUFFIX


def is_erased_account(email: str | None) -> bool:
    """Has an erasure tombstoned the account this address is on?"""
    return bool(email and email.startswith(_TOMBSTONE_PREFIX) and email.endswith(_TOMBSTONE_SUFFIX))


def not_erased():
    """SQL predicate: the ``users`` row is not an erased account. For the
    member list and the people pickers, which leave erased accounts out
    (§738), and for :func:`member_names`, which names none (§734).

    Erased means BOTH marks an erasure leaves: the tombstone address and the
    account switched off. The address alone is not trusted: a workspace admin
    or an IdP can set a member's address, and a live member given a
    tombstone-shaped one must stay on the roster and in the access review,
    not vanish from them while still able to act.
    """
    return or_(User.is_active.is_(True), ~User.email.like(_TOMBSTONE_PATTERN))


def is_erased_member(user: User) -> bool:
    """The same test on a loaded account: tombstone address and switched off."""
    return not user.is_active and is_erased_account(user.email)


async def member_names(
    control_db: AsyncSession,
    organization_id: uuid.UUID,
    user_ids: Iterable[uuid.UUID | None],
) -> dict[uuid.UUID, MemberName]:
    """``{account id: name and address}`` for those of ``user_ids`` that hold
    a membership in ``organization_id`` (active or ended) on an account no
    erasure has tombstoned. Every other id is left out."""
    wanted = {uid for uid in user_ids if uid is not None}
    if not wanted:
        return {}
    rows = (
        await control_db.execute(
            select(User.id, User.full_name, User.email)
            .join(Membership, Membership.user_id == User.id)
            .where(
                Membership.organization_id == organization_id,
                User.id.in_(wanted),
                not_erased(),
            )
        )
    ).all()
    return {uid: MemberName(full_name=name, email=email) for uid, name, email in rows}


async def member_name_maps(
    control_db: AsyncSession,
    organization_id: uuid.UUID,
    user_ids: Iterable[uuid.UUID | None],
) -> tuple[dict[str, str], dict[str, str]]:
    """The same answer as two ``{str(account id): value}`` maps, names and
    addresses, the shape the audit serializers key on."""
    found = await member_names(control_db, organization_id, user_ids)
    return (
        {str(uid): m.full_name for uid, m in found.items()},
        {str(uid): m.email for uid, m in found.items()},
    )


#: The rows a workspace's own trail writes when a member goes, each carrying
#: the address they had here (``api/admin`` delete and bulk delete,
#: ``api/memberships`` leave).
REMOVAL_ACTIONS = ("user.deleted", "user.left_workspace")
#: The row a workspace holding an ended membership is sent when the person
#: deletes their own account (``api/account_privacy``).
ACCOUNT_ERASED_ACTION = "auth.account.erased"


async def former_member_addresses(
    tenant_db: AsyncSession,
    organization_id: uuid.UUID,
    user_ids: Iterable[uuid.UUID | None],
) -> dict[uuid.UUID, str]:
    """``{account id: address}`` for those of ``user_ids`` this workspace's
    own trail records as removed or as having left, read from the latest
    such row. An id this workspace has a record of erasing is left out,
    whenever that was: an erased person is named beside no record (§734).
    The record is a completed erasure in its request history, or the row it
    was sent when the person deleted their own account. Order is not
    weighed: someone erased here, added again and removed again stays
    unnamed, which errs toward showing less.

    Reads the workspace's database only. Meant for ids
    :func:`member_names` did not answer for; a current member's address is
    the account's, not an old row's.
    """
    wanted = {uid for uid in user_ids if uid is not None}
    if not wanted:
        return {}
    rows = (
        await tenant_db.execute(
            select(AuditLog.entity_id, AuditLog.details)
            .where(
                AuditLog.organization_id == organization_id,
                AuditLog.action.in_(REMOVAL_ACTIONS),
                AuditLog.entity_id.in_(wanted),
            )
            .order_by(AuditLog.created_at.asc())
        )
    ).all()
    latest: dict[uuid.UUID, str] = {}
    for entity_id, details in rows:
        email = details.get("email") if isinstance(details, dict) else None
        if isinstance(email, str) and email and not is_erased_account(email):
            latest[entity_id] = email
    if not latest:
        return {}
    held = list(latest)
    erased = set(
        (
            await tenant_db.execute(
                select(DataSubjectRequest.subject_id).where(
                    DataSubjectRequest.organization_id == organization_id,
                    DataSubjectRequest.request_type == REQUEST_ERASURE,
                    DataSubjectRequest.subject_type == SUBJECT_USER,
                    DataSubjectRequest.status.in_((STATUS_COMPLETED, STATUS_NOOP)),
                    DataSubjectRequest.subject_id.in_(held),
                )
            )
        )
        .scalars()
        .all()
    )
    erased.update(
        (
            await tenant_db.execute(
                select(AuditLog.entity_id).where(
                    AuditLog.organization_id == organization_id,
                    AuditLog.action == ACCOUNT_ERASED_ACTION,
                    AuditLog.entity_id.in_(held),
                )
            )
        )
        .scalars()
        .all()
    )
    return {uid: email for uid, email in latest.items() if uid not in erased}
