"""An invitation for an EXISTING account to join a workspace (control plane) —
#614 Phase 3, ``docs/decisions.md`` §703.

Why a table of its own
----------------------
A workspace admin adding someone whose address already has a FeohLedger
account elsewhere (an accounting firm's bookkeeper, a partner's staff member)
must not be able to put that account into their workspace on their own say:
the account is the person's, and the person accepts by signing in. Until then
NOTHING is granted, so the invitation is not a ``memberships`` row in a
"pending" state. It is a separate row that no session, role or member reader
ever looks at; the membership is written only when the invitee, signed in as
the invited account, accepts (``services/membership_invitations.accept``).

Two alternatives were rejected (§703): a pending membership row would have to
be excluded by every member reader (sign-in, the auth resolver, SCIM, SSO,
approver pickers, access reviews), and one that forgot would grant access
before consent; it would also make the account "shared" the moment anyone
invited it, which blocks its home admin's account-level actions
(``memberships.assert_sole_membership``) on a stranger's say-so.

Columns
-------
* ``email`` — the invited address, normalized (``utils/emails``). Matched
  case-insensitively against the accepting account's address at acceptance.
* ``full_name`` — the name the inviter typed. Shown only on the inviting
  workspace's roster while the invitation is pending; the account's own name
  is never read for it (it is the person's, and may come from another
  workspace).
* ``role_ids`` — the roles the inviter granted, as UUID strings. Re-read at
  acceptance against what still exists (a system role, or this workspace's own
  custom role), so a role deleted meanwhile is simply not granted.
* ``token_hash`` — SHA-256 of the single-use token in the emailed link. The
  token itself is never stored.
* ``via`` — ``admin`` (``POST /api/admin/users``) or ``partner``
  (``POST /api/partner/children/{id}/members``); ``partner_org_id`` names the
  partner for the latter.
* ``is_active`` — false while an admin has deactivated the pending row.
* ``mail_sent_at`` — when the mail carrying the CURRENT token went; NULL when
  none did (it failed, or has not been sent yet) and on rows from before the
  column (decisions §918).
* ``accepted_at`` / ``accepted_user_id`` / ``revoked_at`` — at most one is
  ever set; a live invitation has neither and an unexpired ``expires_at``.

At most one live invitation per address per workspace (the partial unique
index); inviting again revokes the earlier one first.

* ``rehomed_at``: a PARTNER invitation whose person the workspace's owner has
  since made the workspace's own (``services/partner_rehoming``, decisions
  §949): they no longer count as the partner's. Cleared, by the listeners at
  the foot of this module, when they and the workspace's partner come together
  again.

Foreign keys: ``organization_id`` cascades (an invitation is part of the
workspace; ``tenant_deletion`` also sweeps it explicitly, the order being the
check there), ``invited_by_id`` and ``accepted_user_id`` are set NULL when
the account goes (they are records, not dependencies).

Mirrored exactly by migrations 0171, 0198 and 0204 (``tests/test_schema_build_parity.py``).
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    and_,
    event,
    func,
    inspect,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import ColumnElement

from app.models.base import Base
from app.models.membership import Membership
from app.models.organization import Organization

INVITATION_VIA_ADMIN = "admin"
INVITATION_VIA_PARTNER = "partner"


class MembershipInvitation(Base):
    __tablename__ = "membership_invitations"
    __table_args__ = (
        CheckConstraint("via IN ('admin', 'partner')", name="ck_membership_invitations_via"),
        # One LIVE invitation per address per workspace. Partial, so accepted
        # and revoked rows stay as the record without blocking a new one.
        Index(
            "uq_membership_invitations_live",
            "organization_id",
            text("lower(email)"),
            unique=True,
            postgresql_where=text("accepted_at IS NULL AND revoked_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    # The account the invitation was sent to, bound when it was issued: only
    # that account accepts it, even if the address later names another one
    # (security review L2). Deleting the account deletes its invitations.
    invited_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    role_ids: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    via: Mapped[str] = mapped_column(String(20), nullable=False)
    # The partner workspace that sent a `via=partner` invitation. Acceptance
    # re-checks that it still parents this workspace and still holds partner
    # access; NULL (never set, or the partner is gone) fails that check.
    partner_org_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="SET NULL")
    )
    # An admin's "deactivate" on the pending row: it stays on the roster,
    # inactive, and cannot be accepted until reactivated (as a deactivated
    # account cannot sign in), so the row behaves like the one it looks like.
    is_active: Mapped[bool] = mapped_column(
        nullable=False, default=True, server_default=text("true")
    )
    invited_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    # Who last chose the roles (the inviter, or an admin who edited them):
    # the person whose authority acceptance re-checks.
    roles_set_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    # When the membership this partner invitation created was ended by the
    # partner mechanism (detach, the staffer's removal). Such an invitation no
    # longer marks the membership as partner-held: if the workspace later
    # reactivates the person, they are its own member.
    membership_ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Who ended it: "partner" (detach, the staffer's removal by the partner),
    # after which the partner may invite them back; "workspace" (the child's
    # own admin, SCIM or IdP removed them), after which only the child may.
    membership_ended_by: Mapped[str | None] = mapped_column(String(20))
    # When the workspace's confirmed owner made this person the workspace's own
    # (decisions §949). While set, `admin_independence.partner_path_user_ids`
    # leaves them out and the invitation is no live tie to the partner
    # (`live_partner_tie`). Cleared by the listeners below, never by a reader.
    rehomed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # When the mail with the current link went (``membership_invitations.
    # note_mailed``); NULL: no mail is known to have carried it. What a
    # partner's re-send reads to leave a fresh link alone (decisions §918).
    mail_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Accepting it makes the person the workspace's OWNER (decisions §703,
    # Owner model): the invitation a partner's provisioning sends the client
    # it named as owner when that address already had an account. Honoured
    # only while ``organizations.owner_handover_email`` still names its
    # address (``services/workspace_owner``).
    makes_owner: Mapped[bool] = mapped_column(
        nullable=False, default=False, server_default=text("false")
    )


def live_partner_tie() -> ColumnElement[bool]:
    """The one condition for "this membership is still the partner's": an
    accepted partner invitation, its membership neither ended since nor made
    the workspace's own by the owner (decisions §949). Whatever ends, names or
    counts a partner's people in a client asks this, never the ended stamp
    alone."""
    return and_(
        MembershipInvitation.via == INVITATION_VIA_PARTNER,
        MembershipInvitation.accepted_at.is_not(None),
        MembershipInvitation.accepted_user_id.is_not(None),
        MembershipInvitation.membership_ended_at.is_(None),
        MembershipInvitation.rehomed_at.is_(None),
    )


# --- A re-homed person and the partner come together again (decisions §949) ---
#
# Either side can close the gap: the person joins (or is reactivated in) the
# workspace that manages this one, or the workspace is linked to a partner they
# work for. Both end the re-homing for good: leaving the partner again does not
# restore it, only the owner's act does. On the mappers, not at the call sites,
# because a dozen paths join or reactivate a member (admin, SCIM, SSO, an
# invitation) and the row is what they share. AFTER the row is written: a
# re-homing holds that row or the account until it commits, so by the time
# these run they see what it wrote.
#
# Ending it makes the person the partner's in full, so offboarding or a detach
# ends them again: a membership still in force loses its "ended" stamp too,
# which may date from before the re-homing. One the workspace has ended keeps
# its stamp, or the partner could invite back someone the workspace removed.
#
# A join and a link that commit at the same moment would each miss the other.
# They meet at the partner's workspace row: a link holds it FOR UPDATE, a new
# membership takes it KEY SHARE through its foreign key, and a reactivation
# takes the same before its own row (`_member_rejoining`), the order every
# ending uses.


def _come_together(connection, partner_id: uuid.UUID, *where) -> None:
    table = MembershipInvitation.__table__
    ended = (*where, table.c.rehomed_at.is_not(None))
    in_force = (
        select(Membership.id)
        .where(
            Membership.organization_id == table.c.organization_id,
            Membership.user_id == table.c.accepted_user_id,
            Membership.is_active.is_(True),
        )
        .exists()
    )
    # Only what this partner brought in: a former one gets no reach back.
    connection.execute(
        table.update()
        .where(*ended, table.c.partner_org_id == partner_id, in_force)
        .values(membership_ended_at=None, membership_ended_by=None)
    )
    connection.execute(table.update().where(*ended).values(rehomed_at=None))


def _rejoined(membership: Membership) -> bool:
    history = inspect(membership).attrs.is_active.history
    return membership.is_active is not False and history.has_changes()


def _end_rehoming_of_member(connection, membership: Membership) -> None:
    table = MembershipInvitation.__table__
    managed = select(Organization.id).where(
        Organization.parent_org_id == membership.organization_id
    )
    _come_together(
        connection,
        membership.organization_id,
        table.c.accepted_user_id == membership.user_id,
        table.c.organization_id.in_(managed),
    )


@event.listens_for(Membership, "after_insert")
def _member_joined(_mapper, connection, membership: Membership) -> None:
    if membership.is_active is not False:
        _end_rehoming_of_member(connection, membership)


@event.listens_for(Membership, "before_update")
def _member_rejoining(_mapper, connection, membership: Membership) -> None:
    if _rejoined(membership):
        connection.execute(
            select(Organization.id)
            .where(Organization.id == membership.organization_id)
            .with_for_update(read=True, key_share=True)
        )


@event.listens_for(Membership, "after_update")
def _member_rejoined(_mapper, connection, membership: Membership) -> None:
    if _rejoined(membership):
        _end_rehoming_of_member(connection, membership)


@event.listens_for(Organization, "after_update")
def _workspace_adopted(_mapper, connection, org: Organization) -> None:
    if org.parent_org_id is None or not inspect(org).attrs.parent_org_id.history.has_changes():
        return
    table = MembershipInvitation.__table__
    staff = select(Membership.user_id).where(
        Membership.organization_id == org.parent_org_id, Membership.is_active.is_(True)
    )
    _come_together(
        connection,
        org.parent_org_id,
        table.c.organization_id == org.id,
        table.c.accepted_user_id.in_(staff),
    )
