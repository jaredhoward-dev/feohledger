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

from app.models.membership import Membership
from app.models.user import User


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
