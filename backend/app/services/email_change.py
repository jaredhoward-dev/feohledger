"""A person changing their own account's address (``docs/decisions.md`` §952).

The address is how the account signs in, where its password-reset links go and
how each of its workspaces knows the person, so moving it is moving the
account. The rules here; the HTTP surface is ``api/account_email``.

* **Two proofs, neither enough alone.** The request takes the account's own
  session and its step-up. The confirmation takes a session of the SAME account
  and the token mailed to the new address. A mistyped address therefore gives
  its reader nothing: they hold a token and no session. And whoever holds the
  session but not the new mailbox has changed nothing.
* **One standing request**, replaced by the next one. The token is random,
  stored as a SHA-256, single use, and lives :data:`REQUEST_TTL`.
* **Asking says nothing about the address asked for.** An address that already
  has an account gets the same row, the same answer and the same later 410; the
  only lookup is in :func:`send_request_mails`, which runs detached, after the
  response.
* **Refused** (:func:`refusal`) while a workspace of the account has single
  sign-on or a directory (SCIM) that matches people by address, and while the
  ownership of a workspace is in question.
* **On completion** everything a reader of the old mailbox could still use
  dies: password links, the emailed sign-in code, invitations, a pending
  signup, and approval links (``users.email_changed_at``).
* **Somebody else's change of the address** (an administrator's, a directory's)
  ends the password links, the sign-in code and the standing request too:
  :func:`end_old_address` before their commit and
  :func:`end_links_minted_meanwhile` after it (decisions §1004).

Addresses are personal data: nothing here logs one.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.email_change import EmailChangeRequest
from app.models.membership import Membership
from app.models.membership_invitation import MembershipInvitation
from app.models.organization import Organization
from app.models.owner_claim import OwnerClaim
from app.models.ownership_dispute import STATUS_OPEN, OwnershipDispute
from app.models.user import User
from app.services import audit_outbox, mfa, password_reset
from app.services.account_address import distrust_mailbox, set_account_email
from app.services.email_adapters import EmailMessage, get_email_adapter
from app.services.email_text import name_for_email
from app.services.signup_verifications import forget_address
from app.utils.emails import email_matches, mask_address, normalize_email

logger = logging.getLogger(__name__)

#: How long the mailed link works. Short: the person is at the keyboard.
REQUEST_TTL = timedelta(hours=1)

#: The audit rows. The request is recorded in the workspace it was made in and
#: the change in every workspace that has the person.
REQUESTED_ACTION = "auth.account.email_change_requested"
CANCELLED_ACTION = "auth.account.email_change_cancelled"
CHANGED_ACTION = "auth.account.email_changed"

#: :func:`refusal`'s answers (also the refusal codes on the wire).
MANAGED = "email_change_managed"
OWNERSHIP_OPEN = "email_change_ownership_open"


class RequestInvalid(Exception):
    """The token opens nothing: unknown, spent, expired, another account's, or
    the account's address changed since. One answer for all of them."""


class AddressTaken(RequestInvalid):
    """Another account has the address by now. Answered exactly like
    :class:`RequestInvalid`; apart only so the caller commits the spent
    request."""


class ChangeRefused(Exception):
    """:func:`refusal` said no; ``code`` is which."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class LinksNotEnded(Exception):
    """The store holding the old address's links could not be reached, so
    nothing was changed."""


@dataclass
class Changed:
    previous_email: str
    email: str
    full_name: str
    #: Audit rows owed, for ``audit_outbox.deliver_now`` after the commit.
    owed: list[uuid.UUID] = field(default_factory=list)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


async def refusal(db: AsyncSession, user_id: uuid.UUID, *, now: datetime) -> str | None:
    """Why this account may not change its address now, or None.

    ``email_change_managed``: a workspace with a membership row of the account,
    ended ones included, signs people in through its own identity provider or
    keeps them through SCIM. Both find a person by the address their directory
    asserts. Changed here alone, the next sign-in would miss the member and
    create a second account under the old address, with the least role and,
    where the membership had been ended, past that ending.

    ``email_change_ownership_open``: a claim on, or a dispute over, a workspace
    this person owns or is claiming is open (a claim can be backed by the
    domain of the owner's address), or an invitation to own a workspace waits
    for them, which only their present address can accept.
    """
    orgs = (
        await db.execute(
            select(Organization.settings, Organization.scim_bearer_hash)
            .join(Membership, Membership.organization_id == Organization.id)
            .where(Membership.user_id == user_id)
        )
    ).all()
    for org_settings, scim_hash in orgs:
        sso = (org_settings or {}).get("sso") if isinstance(org_settings, dict) else None
        sso = sso if isinstance(sso, dict) else {}
        # What the admin configured, whatever the plan or the block's health
        # say today: either can come back without the person knowing.
        if scim_hash or sso.get("scim_bearer_hash") or sso.get("enabled"):
            return MANAGED

    own = select(Membership.id).where(Membership.user_id == user_id)
    claim = (
        select(OwnerClaim.id)
        .where(
            OwnerClaim.resolved_at.is_(None),
            or_(OwnerClaim.claimant_user_id == user_id, OwnerClaim.owner_membership_id.in_(own)),
        )
        .limit(1)
    )
    dispute = (
        select(OwnershipDispute.id)
        .where(
            OwnershipDispute.status == STATUS_OPEN,
            or_(
                OwnershipDispute.requester_user_id == user_id,
                OwnershipDispute.owner_membership_id.in_(own),
            ),
        )
        .limit(1)
    )
    handover = (
        select(MembershipInvitation.id)
        .where(
            MembershipInvitation.invited_user_id == user_id,
            MembershipInvitation.makes_owner.is_(True),
            MembershipInvitation.accepted_at.is_(None),
            MembershipInvitation.revoked_at.is_(None),
            MembershipInvitation.expires_at > now,
        )
        .limit(1)
    )
    for question in (claim, dispute, handover):
        if (await db.execute(question)).first() is not None:
            return OWNERSHIP_OPEN
    return None


async def standing_request(
    db: AsyncSession, user: User, *, now: datetime
) -> EmailChangeRequest | None:
    """The account's request that a confirmation would still accept."""
    row = (
        await db.execute(select(EmailChangeRequest).where(EmailChangeRequest.user_id == user.id))
    ).scalar_one_or_none()
    return row if row is not None and _still_good(row, user, now) else None


def _still_good(row: EmailChangeRequest, account: User, now: datetime) -> bool:
    return row.expires_at > now and normalize_email(row.previous_email) == normalize_email(
        account.email
    )


async def record_request(
    db: AsyncSession, user: User, *, new_email: str, now: datetime
) -> tuple[str, datetime]:
    """Replace the account's standing request; the token to mail, and when it
    stops working. The caller commits. Never looks ``new_email`` up."""
    token = secrets.token_urlsafe(32)
    values = {
        "previous_email": user.email,
        "new_email": normalize_email(new_email),
        "token_hash": hash_token(token),
        "created_at": now,
        "expires_at": now + REQUEST_TTL,
    }
    await db.execute(
        pg_insert(EmailChangeRequest)
        .values(id=uuid.uuid4(), user_id=user.id, **values)
        .on_conflict_do_update(index_elements=[EmailChangeRequest.user_id], set_=values)
    )
    return token, values["expires_at"]


async def cancel(db: AsyncSession, user_id: uuid.UUID) -> bool:
    """Drop the standing request; whether there was one. The caller commits."""
    result = await db.execute(
        delete(EmailChangeRequest).where(EmailChangeRequest.user_id == user_id)
    )
    return bool(result.rowcount)


async def confirm(db: AsyncSession, *, user_id: uuid.UUID, token: str, now: datetime) -> Changed:
    """Change the account's address, in ``db``'s transaction; the caller
    commits (on :class:`AddressTaken` too, which spends the request).

    Locks the account first, then the workspaces its audit rows name, then its
    invitations by id: the order acceptance, removal and erasure take (§884).
    """
    account = (
        await db.execute(
            select(User)
            .where(User.id == user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    # Under the lock: of two presses the second finds the row gone.
    row = (
        await db.execute(
            select(EmailChangeRequest)
            .where(
                EmailChangeRequest.user_id == user_id,
                EmailChangeRequest.token_hash == hash_token(token),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if (
        account is None
        or row is None
        or not account.is_active
        or account.erased_at is not None
        or not _still_good(row, account, now)
    ):
        raise RequestInvalid()
    # Again, not only when it was asked for: a workspace may have turned single
    # sign-on on since.
    if (code := await refusal(db, user_id, now=now)) is not None:
        raise ChangeRefused(code)

    previous, new = account.email, row.new_email
    full_name = account.full_name
    await db.delete(row)
    await db.flush()
    try:
        # Assigned inside the savepoint: `uq_users_email_lower` decides, so two
        # people reaching for one address cannot both have it.
        async with db.begin_nested():
            set_account_email(account, new, at=now)
            await db.flush()
    except IntegrityError:
        raise AddressTaken() from None

    changed = Changed(previous_email=previous, email=new, full_name=full_name)
    changed.owed = await _owe_audit_rows(db, user_id, previous=previous, new=new)
    await _end_invitation_links(db, user_id, previous)
    await forget_address(db, previous)
    # Before the commit, so a store that cannot be reached changes nothing.
    try:
        await end_mailed_links(user_id)
    except Exception as exc:  # noqa: BLE001
        logger.error("Address not changed (user=%s): %s", user_id, type(exc).__name__)
        raise LinksNotEnded() from exc
    return changed


async def end_mailed_links(user_id: uuid.UUID) -> None:
    """End the password links and the emailed sign-in code out for the account.

    Called before the commit (above) and again after it: one minted in between
    went to the old address."""
    await password_reset.revoke_outstanding(user_id)
    await mfa.clear_email_otp(user_id)


async def end_old_address(db: AsyncSession, account: User) -> None:
    """An administrator or a directory has moved ``account``'s address, in
    ``db``'s transaction: end what a reader of the old mailbox could still use
    (decisions §1004). The caller commits, and has the account row locked.

    Only for a change ``set_account_email`` reported: a directory resends the
    same address on every sync. Last before the commit, because ended links are
    not brought back by a rollback. Raises :class:`LinksNotEnded` when the
    store cannot be reached; the caller rolls back, so nothing was changed.
    """
    await _end_what_is_stored(db, account)
    try:
        await end_mailed_links(account.id)
    except Exception as exc:  # noqa: BLE001
        logger.error("Address not changed (user=%s): %s", account.id, type(exc).__name__)
        raise LinksNotEnded() from exc


async def distrust_old_address(db: AsyncSession, account: User) -> None:
    """The half of :func:`end_old_address` that needs no store, for a member
    who ends the request inactive while the change of address has to wait for
    the directory's retry (decisions §1004). The caller commits.

    Password links stay in the store until it answers. They open nothing for
    an account with no membership in force, and
    :func:`end_links_on_reactivation` ends them before it has one again."""
    distrust_mailbox(account)
    await _end_what_is_stored(db, account)


async def end_links_on_reactivation(db: AsyncSession, user_id: uuid.UUID) -> None:
    """Before the commit that puts an ended membership back in force: end the
    password links and the sign-in code of an account whose address was ever
    changed or due to be. Raises :class:`LinksNotEnded`; the caller rolls back.

    Not for every account: ending them is felt in the person's other
    workspaces, and a mailbox nobody disowned is still theirs."""
    if await db.scalar(select(User.email_changed_at).where(User.id == user_id)) is None:
        return
    try:
        await end_mailed_links(user_id)
    except Exception as exc:  # noqa: BLE001
        logger.error("Member not reactivated (user=%s): %s", user_id, type(exc).__name__)
        raise LinksNotEnded() from exc


async def _end_what_is_stored(db: AsyncSession, account: User) -> None:
    """The waiting change of address, and the roster's promise of a link."""
    # Deleted, not left to `_still_good`: a second rename back to the address
    # it was asked from would make it good again.
    await cancel(db, account.id)
    now = utcnow()
    membership = account.membership
    if (
        membership is not None
        and membership.accepted_at is None
        and membership.invite_expires_at is not None
        and membership.invite_expires_at > now
    ):
        # Their set-password link dies below, so the roster stops promising it.
        membership.invite_expires_at = now
    await db.flush()


async def end_links_minted_meanwhile(user_id: uuid.UUID) -> bool:
    """After the commit of :func:`end_old_address`'s caller: a link or a code
    minted between the two went to the old address. Whether they were ended.
    Never raises: the change is made, and a failed answer would deny it."""
    try:
        await end_mailed_links(user_id)
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "Address changed, links minted meanwhile not ended (user=%s): %s",
            user_id,
            type(exc).__name__,
        )
        return False
    return True


async def _owe_audit_rows(
    db: AsyncSession, user_id: uuid.UUID, *, previous: str, new: str
) -> list[uuid.UUID]:
    """One row for each workspace with the person, queued in this transaction
    (§875). Each says what changed about ITS member and names no other
    workspace. One whose membership has ended is told that the address changed
    and not what to: the person is no longer its member."""
    members = (
        await db.execute(
            select(Membership.organization_id, Membership.is_active)
            .where(Membership.user_id == user_id)
            .order_by(Membership.organization_id)
        )
    ).all()
    owed = []
    for organization_id, in_force in members:
        details: dict = {"changed_fields": ["email"]}
        if in_force:
            details |= {"previous_email": previous, "email": new}
        owed.append(
            await audit_outbox.enqueue(
                db,
                # Not `row_id_for`: an address can change more than once.
                row_id=uuid.uuid4(),
                organization_id=organization_id,
                actor_id=user_id,
                action=CHANGED_ACTION,
                entity_type="auth",
                entity_id=user_id,
                details=details,
            )
        )
    return owed


async def _end_invitation_links(db: AsyncSession, user_id: uuid.UUID, previous: str) -> None:
    """Make the links of invitations sent to the old address unusable, for
    good: matching on the address alone would revive them if the person ever
    changed back.

    The rows stay pending on the inviting workspace's roster. That workspace
    has no member here and is told nothing; its admin invites the new address
    when the person asks."""
    waiting = (
        (
            await db.execute(
                select(MembershipInvitation.id)
                .where(
                    MembershipInvitation.accepted_at.is_(None),
                    MembershipInvitation.revoked_at.is_(None),
                    or_(
                        MembershipInvitation.invited_user_id == user_id,
                        and_(
                            MembershipInvitation.invited_user_id.is_(None),
                            email_matches(MembershipInvitation.email, previous),
                        ),
                    ),
                )
                .order_by(MembershipInvitation.id)
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    for invitation_id in waiting:
        await db.execute(
            update(MembershipInvitation)
            .where(MembershipInvitation.id == invitation_id)
            # The hash of a token nobody was ever given.
            .values(token_hash=hash_token(secrets.token_urlsafe(32)))
            .execution_options(synchronize_session=False)
        )


async def purge_expired(db: AsyncSession, *, now: datetime) -> int:
    """Delete requests nobody can confirm any more. The caller commits."""
    result = await db.execute(
        delete(EmailChangeRequest)
        .where(EmailChangeRequest.expires_at < now)
        .execution_options(synchronize_session=False)
    )
    return int(result.rowcount or 0)


# --- mail ---------------------------------------------------------------------


_NOT_YOU = (
    "If this wasn't you, sign in now, change your password and sign out everywhere "
    "else on your profile page. Then tell your workspace's administrator."
)


def _confirm_mail(*, to: str, url: str) -> EmailMessage:
    """No name: a mistyped address belongs to a stranger."""
    return EmailMessage(
        to=to,
        subject="Confirm your new FeohLedger email address",
        body_text=(
            "Hi,\n\n"
            "You asked to use this address for your FeohLedger account. Open this link, "
            "sign in with your present address if asked, and press Confirm:\n\n"
            f"  {url}\n\n"
            "The link works once, for 1 hour. Nothing changes until you confirm.\n\n"
            "If you didn't ask for this, ignore this email.\n"
        ),
        links=(url,),
        preheader="Nothing changes until you confirm.",
    )


def _address_in_use_mail(*, to: str) -> EmailMessage:
    """To an address that already has an account. Says nothing of who asked."""
    return EmailMessage(
        to=to,
        subject="Your FeohLedger email address",
        body_text=(
            "Hi,\n\n"
            "Someone asked to use this address for another FeohLedger account. It already "
            "has an account of its own, so nothing was changed and there is nothing to do.\n\n"
            "If it was you, sign in with this address, or change this account's address "
            "first.\n"
        ),
        preheader="Nothing was changed.",
    )


def _requested_notice(*, to: str, full_name: str, new_email: str) -> EmailMessage:
    return EmailMessage(
        to=to,
        subject="A change of your FeohLedger email address was requested",
        body_text=(
            f"Hi {name_for_email(full_name, fallback='there')},\n\n"
            "Someone signed in to your FeohLedger account asked to change its address to "
            f"{mask_address(new_email)}. It changes only once that is confirmed from the new "
            "address. You can cancel the request on your profile page.\n\n"
            f"{_NOT_YOU}\n"
        ),
        preheader="It changes only once the new address is confirmed.",
    )


def _changed_notice(*, to: str, full_name: str, new_email: str) -> EmailMessage:
    return EmailMessage(
        to=to,
        subject="Your FeohLedger email address was changed",
        body_text=(
            f"Hi {name_for_email(full_name, fallback='there')},\n\n"
            f"Your FeohLedger account now signs in as {mask_address(new_email)}. This address "
            "no longer signs in, and links we sent to it have stopped working. Every other "
            "session was signed out.\n\n"
            "If this wasn't you, tell your workspace's administrator at once: they can end "
            "the account's access.\n"
        ),
        preheader="This address no longer signs in.",
    )


async def _send(message: EmailMessage, *, user_id: uuid.UUID, what: str) -> None:
    try:
        await get_email_adapter().send(message)
    except Exception as exc:  # noqa: BLE001
        # The class only: an SMTP refusal's text can quote the recipient.
        logger.error("Address %s mail failed (user=%s): %s", what, user_id, type(exc).__name__)


async def send_request_mails(
    *, user_id: uuid.UUID, previous_email: str, new_email: str, full_name: str, url: str
) -> None:
    """Detached, after the response: tell the old address, then the new one.

    Whether the new address has an account is looked up here and nowhere
    earlier, so neither the answer nor how long it took can say."""
    from app.database import control_session_factory

    await _send(
        _requested_notice(to=previous_email, full_name=full_name, new_email=new_email),
        user_id=user_id,
        what="request notice",
    )
    async with control_session_factory() as db:
        taken = (
            await db.execute(select(User.id).where(email_matches(User.email, new_email)).limit(1))
        ).first() is not None
    await _send(
        _address_in_use_mail(to=new_email) if taken else _confirm_mail(to=new_email, url=url),
        user_id=user_id,
        what="confirmation",
    )


async def send_changed_notice(*, user_id: uuid.UUID, changed: Changed) -> None:
    await _send(
        _changed_notice(
            to=changed.previous_email, full_name=changed.full_name, new_email=changed.email
        ),
        user_id=user_id,
        what="change notice",
    )


def utcnow() -> datetime:
    return datetime.now(UTC)
