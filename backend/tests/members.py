"""Test helpers for accounts acting through a membership (#614 Phase 2).

Since decisions §698 an account has no roles and no workspace of its own: a
``User`` acts through ONE bound ``Membership`` (``User.workspace_id``,
``User.roles``). These helpers build that shape for tests, so a fixture never
reaches for an account-level role that no longer exists.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

from app.models.membership import Membership
from app.models.user import Role, User, UserRole


def _as_role(role: Role | str) -> Role:
    return role if isinstance(role, Role) else Role(id=uuid.uuid4(), name=role)


#: Settings that belong to the membership, not the account (migration 0178).
_MEMBERSHIP_SETTINGS = ("notification_prefs", "device_tokens", "delegate_to_id", "delegate_until")


def fake_member(
    *,
    roles: list[Role | str] | tuple = (),
    organization_id: uuid.UUID | None = None,
    membership_active: bool = True,
    **user_kwargs,
) -> User:
    """An in-memory account bound to a membership with ``roles`` — for unit
    tests that never flush. ``organization_id`` is the workspace (and, as
    before Phase 2, the account's home). The per-membership settings
    (``_MEMBERSHIP_SETTINGS``, #614 Phase 5) land on the membership, where
    they live."""
    org_id = organization_id or user_kwargs.pop("organization_id", None) or uuid.uuid4()
    user_kwargs.setdefault("id", uuid.uuid4())
    settings = {k: user_kwargs.pop(k) for k in _MEMBERSHIP_SETTINGS if k in user_kwargs}
    user = User(organization_id=org_id, **user_kwargs)
    membership = Membership(
        id=uuid.uuid4(),
        user_id=user.id,
        organization_id=org_id,
        is_active=membership_active,
    )
    # After `is_active`: ending a membership clears its devices and
    # delegation, and a test may want an ended one that still holds some.
    for key, value in settings.items():
        setattr(membership, key, value)
    membership.roles = [_as_role(r) for r in roles]
    user.membership = membership
    return user


def membership_double(**fields) -> SimpleNamespace:
    """A plain stand-in for a ``Membership`` row, for a mocked session to hand
    the auth resolver or a serializer: EVERY column of the model, at the value
    a fresh row reads (``None``), with ``is_active`` true, no roles, and
    ``fields`` over the top. Built from the model's own columns, so a column
    added later (``roles_held_at``, say) reaches every fake at once instead
    of failing each hand-copied one."""
    values: dict = {column.key: None for column in Membership.__table__.columns}
    values.update(id=uuid.uuid4(), is_active=True, roles=[])
    unknown = set(fields) - set(values)
    if unknown:
        raise TypeError(f"Membership has no {sorted(unknown)}")
    values.update(fields)
    return SimpleNamespace(**values)


async def add_member(
    session,
    user: User,
    *,
    organization_id: uuid.UUID | None = None,
    role_ids: list[uuid.UUID] | tuple = (),
    is_active: bool = True,
    **settings,
) -> Membership:
    """Insert ``user``'s membership in ``organization_id`` (default: its home)
    with ``role_ids`` granted, flush, and bind it. ``user`` must be flushed.
    ``settings`` are the per-membership settings (``_MEMBERSHIP_SETTINGS``)."""
    unknown = set(settings) - set(_MEMBERSHIP_SETTINGS)
    if unknown:
        raise TypeError(f"not a membership setting: {sorted(unknown)}")
    membership = Membership(
        id=uuid.uuid4(),
        user_id=user.id,
        organization_id=organization_id or user.organization_id,
        is_active=is_active,
    )
    for key, value in settings.items():
        setattr(membership, key, value)
    session.add(membership)
    await session.flush()
    for role_id in role_ids:
        session.add(UserRole(membership_id=membership.id, role_id=role_id))
    await session.flush()
    await session.refresh(membership, ["roles"])
    user.membership = membership
    return membership
