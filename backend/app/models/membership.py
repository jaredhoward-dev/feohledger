"""A person's membership in a workspace (control plane) — #614 Phase 1.

Why
---
``users.email`` is unique and ``User.organization_id`` is one column, so today
an account belongs to exactly one workspace. Multi-workspace membership
(accounting firms running AP for several client tenants, #614) separates the
two: the ``User`` row is the ACCOUNT (the person and their credentials), a
``Membership`` row is that account's place in ONE workspace.

Phase 1 is storage only (``docs/decisions.md`` §682). Every account has
exactly one membership, its home workspace (``User.organization_id``), written
by the same transaction that creates the account
(``services/memberships.add_home_membership``) and backfilled for every
account that predates it (migration 0169). Nothing READS this table yet:
sign-in, roles, permissions and deactivation still go through ``users`` and
``user_roles`` exactly as before. Roles move onto the membership in Phase 2,
together with their readers (§682 says why not now).

Column semantics in Phase 1:

* ``is_active`` — the workspace has not ended this MEMBERSHIP. No Phase 1 path
  ends one (removing a person still deactivates the account,
  ``users.is_active``, which stays the only flag anything reads), so every row
  is true. Phase 2 moves deactivation here and re-derives it from
  ``users.is_active`` in the migration that switches the readers.
* ``accepted_at`` — when the membership came into force. Every Phase 1
  membership is in force from creation (there is no invite flow yet), so it is
  the creation time; Phase 3's invites leave it NULL until the invitee accepts.
* ``invited_by_id`` — the employee who added this person, where one did (the
  admin "add user" path). NULL for self-service signup, SCIM, SSO JIT and every
  backfilled row: no honest source exists for those.

Foreign keys: ``user_id`` cascades — a membership is part of the account, so
every path that deletes an account (admin delete, provisioning rollback,
erasure) removes it without having to know the table. ``organization_id`` does
not: a workspace deletion sweeps memberships explicitly
(``tenant_deletion.CONTROL_DELETIONS``), the same "the order is the check"
rule as the other control-plane tables. ``invited_by_id`` is set NULL when the
inviter's account goes: it is a record, not a dependency.

Mirrored exactly by migrations 0169, 0171, 0173 and 0175 so a ``create_all`` control plane and a
migrated one match (``tests/test_schema_build_parity.py``).
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.models.base import Base


class Membership(Base):
    __tablename__ = "memberships"
    __table_args__ = (
        # One membership per (account, workspace). Its leading column also
        # serves "every membership of this account".
        UniqueConstraint("user_id", "organization_id", name="uq_memberships_user_org"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False, index=True
    )
    is_active: Mapped[bool] = mapped_column(
        nullable=False, default=True, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    invited_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # When this workspace last ended the membership (`is_active` set false),
    # kept in step by the validator below for every ORM writer. An invitation
    # sent AFTER it may bring the person back; one sent before may not
    # (decisions §703). NULL while active.
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # While the person has not yet joined (`accepted_at` NULL): when the link
    # they were last sent stops working. Lets the roster show "invited" and
    # "expired" alike for a new account and an invitation (§703).
    invite_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Who granted this membership its system `admin` role, and through what
    # (`services/admin_independence`: `member`, `scim`, `sso`, `signup`,
    # `provision`, `operator`, `recovery`); cleared when `admin` is taken
    # away. Decides whether the admin is independent of a partner's staff
    # (decisions §703). NULL on rows that predate it: unknown, read as
    # independent (no honest source exists, the §141 rule). No FK: a record.
    admin_granted_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    admin_granted_via: Mapped[str | None] = mapped_column(String(20))
    # The workspace's owner or an independent admin confirmed this person is
    # the client's own (`POST /api/admin/users/{id}/confirm-independent`):
    # an admin a partner's staffer onboarded then counts as independent.
    client_confirmed_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    client_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Whether the `admin` grant came from someone independent AT THE GRANT
    # (decisions §703: independence is transitive). NULL: not known (a grant
    # older than migration 0175), read by `services/admin_independence`.
    admin_grant_independent: Mapped[bool | None] = mapped_column(Boolean)
    # The membership's money roles (`api/permissions.money_role`) are HELD:
    # a partner's leaver added this person, and until the owner or an
    # independent admin confirms them those roles grant nothing (§703).
    roles_held_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    roles_held_by_event: Mapped[str | None] = mapped_column(String(100))
    roles_released_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    roles_released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The workspace's own identity provider deactivated this person through
    # SCIM while they owned the workspace (decisions §709). The owner cannot
    # be removed, so the deactivation is refused, but it is recorded here: an
    # owner the workspace's IdP says has left no longer stops an ownership
    # claim by cancelling it. Set only when the SCIM token's minter was
    # independent (an IdP the workspace's own people configured); cleared
    # when that IdP reactivates them.
    idp_deactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    @validates("is_active")
    def _stamp_end(self, _key, value):
        # Stamped on the change only: a repeated deactivation (an IdP
        # re-sending `active: false`) keeps the original end (fraudster
        # re-review N11).
        if value:
            self.ended_at = None
        elif self.is_active is not False or self.ended_at is None:
            self.ended_at = datetime.now(UTC)
        return value

    # The account (Phase 2): loaded with the membership by the auth resolver.
    user: Mapped["User"] = relationship(foreign_keys=[user_id])  # noqa: F821
    # This membership's roles (`user_roles` is keyed by membership, §698).
    roles: Mapped[list["Role"]] = relationship(  # noqa: F821
        secondary="user_roles", back_populates="memberships"
    )

    @property
    def roles_in_force(self) -> list["Role"]:  # noqa: F821
        """See :func:`roles_in_force`."""
        return roles_in_force(self)


def roles_in_force(membership) -> list:
    """The roles of ``membership`` that grant anything: every role, less the
    money roles (`api/permissions.money_role`) while they are HELD
    (`roles_held_at`, decisions §703). Every authority read goes through this,
    by way of `User.roles`; `Membership.roles` itself is the raw grant, for
    the roster, the role editor and the audit trail."""
    roles = membership.roles
    if getattr(membership, "roles_held_at", None) is None:
        return roles
    from app.api.permissions import money_role

    return [r for r in roles or () if not money_role(r)]
