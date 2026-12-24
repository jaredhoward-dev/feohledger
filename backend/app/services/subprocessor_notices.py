"""Send the DPA's sub-processor change notice to every customer organisation.

Issue #427 / `docs/decisions.md` §321. `/legal/dpa` § 8 promises at least 30
days' notice before a new sub-processor begins processing a customer's data.
The change log is data (`services/subprocessor_changelog.py`); this module is
the half that tells customers. Adding a ``notice=True`` entry to the change log
and deploying is the whole procedure: the published table regenerates from the
same entry, and this sweep emails it.

Who is told
-----------
Every **active holder of the system ``admin`` role** in each organisation that
existed on the entry's publication date. An organisation created after that
date signed up against a register that already listed the change.

And the organisation's **privacy contact**, when an administrator has recorded
one (``services/privacy_contact``, decisions §950): as well as the
administrators, never instead. It is written to after them, and only once one
of them was reached, so an address on its own never settles a notice, and a
notice nobody was told of is retried without mailing it every tick. An address
that is also an administrator's gets one email. The address is read when the
notice is claimed: changing it later never re-sends a notice already given.

The notice is **contractual, not a product notification**: it is sent straight
through the email adapter, never through ``notification_dispatch`` — whose
per-user preferences could switch it off — and it is in English, the language
of the DPA it is given under, whatever the recipient's email locale. It goes
out unbranded: the processor giving notice is the platform, not a reseller's
white-label.

Idempotent and auditable
------------------------
Each (entry, organisation) moves through the ``subprocessor_notices`` ledger in
short transactions, so no lock is ever held across an email send or a tenant
round trip (the ``post_commit`` rule):

1. **Claim** — insert the UNIQUE pair ``ON CONFLICT DO NOTHING`` and commit. A
   second replica or a re-run finds the row and sends nothing. A claim with no
   ``sent_at`` older than :data:`CLAIM_TIMEOUT` belongs to a run that died
   mid-send and is re-taken — the one path that can email an organisation twice
   (at-least-once on a crash: a duplicate notice is recoverable, a missing one
   is the defect this closes). Each claim is stamped with the clock read when
   it is taken, not the tick's start, so a tick that runs past the timeout does
   not write claims that are already stale.
2. **Send** — to each active administrator, then the privacy contact. If no
   administrator could be emailed the claim
   is deleted and the next tick retries; otherwise ``sent_at``, the counts, the
   recipient user ids and ``late`` are committed, and the emails are never
   re-sent from here on. Both writes match the run's own ``claimed_at``: a run
   whose claim went stale and was re-taken by another stamps nothing
   (:class:`ClaimLost`), leaving the row to the run that now holds it.
   An organisation with **no active administrator** is not a failure of the
   sweep — there is nobody it could have told — so it is counted apart
   (``organizations_without_admin``), its claim released, and it stays owed
   until it has one or an operator records a delivery by hand
   (:func:`record_manual_delivery`, decisions §594).
3. **Audit** — the tenant's ``privacy.subprocessor_notice_sent`` row, then
   ``audited_at``. A failed audit write counts as a tick failure and is retried
   on its own every tick until it lands; it never re-sends the notice. The row
   is keyed by ``correlation_id`` = the notice id and written only if absent, so
   a stamp that failed after the row committed never appends a second one.

The 30 days are measured, not assumed: each row stores the entry's effective
date and ``late`` — true when the notice reached the organisation with fewer
than :data:`NOTICE_PERIOD_DAYS` days to go (an urgent entry, or a sweep that was
switched off). The tick counts late notices (``late_notices``) in its sweep-health
counters and log line; ``GET /api/health/sweeps`` does not carry raw counters
(§24), only the names of the attention counters below (§594).

Disabled by default (``FEOH_SUBPROCESSOR_NOTICES_ENABLED``) like every sweep
that emails; a deployed environment refuses to boot with it off
(``config._require_subprocessor_notices_in_deployed_envs``). Never moves money.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import settings
from app.database import control_session_factory
from app.models.membership import Membership
from app.models.organization import Organization
from app.models.subprocessor_notice import SubprocessorNotice
from app.models.user import Role, User, UserRole
from app.models.workflow import AuditLog
from app.services.audit import log_action
from app.services.email_adapters import get_email_adapter
from app.services.email_adapters.base import EmailMessage
from app.services.privacy_contact import stored_contact
from app.services.subprocessor_changelog import (
    CHANGELOG,
    NOTICE_PERIOD_DAYS,
    OBJECTION_CONTACT,
    ChangelogEntry,
    long_date,
    notice_entries,
)
from app.services.sweep_health import SWEEP_SUBPROCESSOR_NOTICES, run_sweep_loop
from app.utils.emails import normalize_email

logger = logging.getLogger(__name__)

ADMIN_ROLE = "admin"
AUDIT_ACTION = "privacy.subprocessor_notice_sent"
#: An operator delivered a notice by hand the sweep could not (decisions §594).
MANUAL_AUDIT_ACTION = "privacy.subprocessor_notice_delivered_by_hand"
PRIVACY_CONTACT_CHANNEL = "privacy-contact"
#: Who an operator's by-hand delivery went to. Categories, never an address.
MANUAL_CHANNELS = ("missed-administrators", "contract-contact", PRIVACY_CONTACT_CHANNEL)
#: In a ledger row's ``recipient_user_ids``, beside the administrators' ids: the
#: organisation's privacy contact was reached. A category, never its address.
PRIVACY_CONTACT = "privacy_contact"
#: A claim this old with nothing sent belongs to a run that died mid-send.
CLAIM_TIMEOUT = timedelta(hours=1)


class NoNoticeDelivered(RuntimeError):
    """No administrator of the organisation could be sent the notice."""


class ClaimLost(RuntimeError):
    """This run's claim went stale mid-send and another run re-took it; the
    re-taking run owns the row, so this one records nothing. Counted as a tick
    failure: the organisation may have been emailed by both runs."""


class ManualDeliveryRefused(ValueError):
    """A by-hand delivery cannot be recorded for this (entry, organisation)."""


class NoActiveAdministrator(NoNoticeDelivered):
    """The organisation has nobody the notice could go to. Not a send failure:
    counted as ``organizations_without_admin``, never as a tick failure."""


@dataclass
class NoticeResult:
    """Per-tick outcome; field names are the health payload's counters."""

    entries_due: int = 0
    organizations_notified: int = 0
    emails_sent: int = 0
    late_notices: int = 0
    #: Recipients the provider refused on a notice that otherwise went out.
    failed_recipients: int = 0
    #: Owed organisations with no active administrator to tell (still owed).
    organizations_without_admin: int = 0
    #: Partly delivered notices with no by-hand delivery recorded yet. Unlike
    #: ``failed_recipients`` (this tick's sends only) it stays non-zero until
    #: an operator records the resend, so it is what the alert keys on.
    partial_deliveries_unresolved: int = 0
    audits_written: int = 0
    failures: int = 0


@dataclass
class _Recipient:
    #: None for the privacy contact, which is an address and not an account.
    user_id: uuid.UUID | None
    email: str
    full_name: str


@dataclass
class PartialDelivery:
    """A sent notice that some of the organisation's recipients missed."""

    entry_id: str
    organization_id: uuid.UUID
    sent_at: datetime
    recipients: int
    failed_recipients: int
    #: A privacy contact is on record and the ledger does not say it was reached
    #: (refused, or recorded since the notice went out).
    privacy_contact_not_reached: bool = False


@dataclass
class OwedNotice:
    """One entry and the organisations still owed its notice (dry run)."""

    entry: ChangelogEntry
    organization_ids: list[uuid.UUID] = field(default_factory=list)


def _published_cutoff(entry: ChangelogEntry) -> datetime:
    """Organisations created before the end of the publication day are told."""
    return datetime.combine(entry.published_on + timedelta(days=1), time.min, tzinfo=UTC)


def is_late(entry: ChangelogEntry, sent_on: date) -> bool:
    """Did this notice leave fewer than the promised days before the change?"""
    assert entry.effective_on is not None
    return (entry.effective_on - sent_on).days < NOTICE_PERIOD_DAYS


def register_url() -> str:
    return f"{settings.public_url.rstrip('/')}/legal/sub-processors#change-log"


def dpa_url() -> str:
    return f"{settings.public_url.rstrip('/')}/legal/dpa#sub-processor-changes"


def render_notice(
    entry: ChangelogEntry,
    *,
    org_name: str,
    recipient_name: str,
    sent_on: date,
    privacy_contact: bool = False,
) -> tuple[str, str]:
    """(subject, plaintext body) for one recipient. English by design — see
    the module docstring. Carries the org name and the change only; nothing
    about the recipient beyond the greeting name. ``privacy_contact``: the
    reader is the recorded address, who may hold no account here, so it says
    why they are written to and who can change that."""
    assert entry.effective_on is not None
    from app.services.email_text import as_email_name, name_for_email

    # Typed by whoever named the workspace: through the shared filter, so a
    # name cannot add a line or a link to a notice sent from our address
    # (decisions §809).
    org_name = as_email_name(org_name, fallback="unnamed")
    recipient_name = name_for_email(recipient_name, fallback="there")
    effective = long_date(entry.effective_on)
    subject = f"Notice of a sub-processor change for {org_name}, effective {effective}"
    why = (
        f"You are receiving this because an administrator of the {org_name} workspace on "
        "FeohLedger recorded this address as its privacy contact."
        if privacy_contact
        else f"You are receiving this as an administrator of the {org_name} workspace on "
        "FeohLedger."
    )
    lines = [
        f"Hi {recipient_name},",
        "",
        f"{why} Our Data Processing Addendum promises your organisation notice "
        "before we engage a new sub-processor, replace one, or change what one "
        "receives. This is that notice.",
        "",
        f"Change: {entry.change}",
        f"Published: {long_date(entry.published_on)}",
        # A late notice (the sweep was off, or an urgent entry) can go out on
        # or after the day the change took effect; say so rather than claim
        # a future date.
        f"Took effect: {effective}"
        if entry.effective_on <= sent_on
        else f"Takes effect: {effective}",
    ]
    if entry.urgent_reason:
        lines += [
            "",
            f"This change is being made on less than {NOTICE_PERIOD_DAYS} days' notice, "
            f"for this reason: {entry.urgent_reason}",
        ]
    lines += [
        "",
        f"The full register and its dated change log: {register_url()}",
        "",
        "You may object on reasonable data-protection grounds within "
        f"{NOTICE_PERIOD_DAYS} days of this notice by writing to {OBJECTION_CONTACT} "
        "and stating your grounds. What happens next is set out in the Data "
        f"Processing Addendum: {dpa_url()}",
        "",
        "This is a contractual notice, not a product notification: it goes to the active "
        "administrators of your workspace, and to its privacy contact if one is recorded, "
        "and cannot be turned off in notification settings.",
    ]
    if privacy_contact:
        lines.append(
            "An administrator of the workspace can change or remove this address in its "
            "organization settings."
        )
    return subject, "\n".join(lines)


async def _admins(control_db: AsyncSession, org_id: uuid.UUID) -> list[_Recipient]:
    from app.services.admin_independence import admin_in_force

    rows = (
        await control_db.execute(
            select(User.id, User.email, User.full_name)
            # The workspace's active admins by MEMBERSHIP (#614 Phase 2): the
            # admin grant on an active membership here, account not off. An
            # admin of another workspace is not this one's administrator.
            .join(Membership, Membership.user_id == User.id)
            .join(UserRole, UserRole.membership_id == Membership.id)
            .join(Role, Role.id == UserRole.role_id)
            # The system role only (a custom role that happens to be named
            # "admin" is not the organisation's administrator), and not HELD
            # (decisions §703): a held admin is not the workspace's
            # administrator until the client confirms them.
            .where(Membership.organization_id == org_id, *admin_in_force())
            .order_by(User.created_at, User.id)
        )
    ).all()
    return [_Recipient(user_id=r[0], email=r[1], full_name=r[2]) for r in rows]


def _stale_claim(now: datetime):
    return (SubprocessorNotice.sent_at.is_(None)) & (
        SubprocessorNotice.claimed_at < now - CLAIM_TIMEOUT
    )


async def owed_notices(
    control_db: AsyncSession,
    *,
    now: datetime,
    entries: tuple[ChangelogEntry, ...] = CHANGELOG,
) -> list[OwedNotice]:
    """Every published notice entry with the organisations not yet told —
    no ledger row, or only a claim abandoned mid-send."""
    owed: list[OwedNotice] = []
    for entry in notice_entries(now.date(), entries):
        settled = select(SubprocessorNotice.organization_id).where(
            SubprocessorNotice.entry_id == entry.id, ~_stale_claim(now)
        )
        org_ids = (
            (
                await control_db.execute(
                    select(Organization.id)
                    .where(
                        Organization.created_at < _published_cutoff(entry),
                        Organization.id.not_in(settled),
                    )
                    .order_by(Organization.id)
                )
            )
            .scalars()
            .all()
        )
        owed.append(OwedNotice(entry=entry, organization_ids=list(org_ids)))
    return owed


async def _claim(
    control_db: AsyncSession, entry: ChangelogEntry, org_id: uuid.UUID, *, now: datetime
) -> uuid.UUID | None:
    claimed = (
        await control_db.execute(
            pg_insert(SubprocessorNotice)
            .values(
                id=uuid.uuid4(),
                entry_id=entry.id,
                organization_id=org_id,
                claimed_at=now,
                effective_on=entry.effective_on,
                recipients=0,
                failed_recipients=0,
                late=False,
            )
            .on_conflict_do_nothing(constraint="uq_subprocessor_notices_entry_org")
            .returning(SubprocessorNotice.id)
        )
    ).scalar_one_or_none()
    if claimed is not None:
        return claimed
    # Re-take a claim whose run died before anything was recorded as sent. The
    # WHERE re-checks staleness under the row lock, so two runs cannot both win.
    return (
        await control_db.execute(
            update(SubprocessorNotice)
            .where(
                SubprocessorNotice.entry_id == entry.id,
                SubprocessorNotice.organization_id == org_id,
                _stale_claim(now),
            )
            .values(claimed_at=now)
            .returning(SubprocessorNotice.id)
        )
    ).scalar_one_or_none()


async def _write_audit(control_db: AsyncSession, notice_id: uuid.UUID, *, now: datetime) -> bool:
    """Write the tenant audit row for a SENT notice, then stamp ``audited_at``.

    Raises on failure (the ``dunning_sweep`` rule); the notice stays sent and
    only the audit is retried. False when there is nothing to do (already
    audited, or the organisation is gone with its tenant).

    **Exactly one row per notice.** The tenant row and the control-plane stamp
    live in two databases, so a stamp that fails after the tenant commit leaves
    the row written and ``audited_at`` NULL, and the next tick comes back. The
    row is therefore written only when the tenant holds no ``AUDIT_ACTION`` row
    with ``correlation_id`` = the notice id — checked and inserted in one tenant
    transaction under an advisory lock on the notice id, so two replicas
    retrying the same stamp cannot both insert.

    That check needs the row to exist once the transaction commits, so it is
    written **synchronously in every audit mode**, as
    ``audit_dispatch.dispatch_durable_auth_audit`` does: in ``lambda`` mode the
    ordinary path only enqueues to SQS, and a message still in flight is
    invisible to the check (a retry would append a second row once the Lambda
    caught up). It is the same ``log_action`` row the Lambda would write.
    """
    # Resolved at call time: tests and `dispatch_engine_scope` swap it. The
    # same per-organisation tenant-engine shape as `dunning_sweep` and
    # `audit_dispatch._write_auth_audit`: a control-plane sweep has no request,
    # so no `X-Tenant-Slug` for `get_tenant_db` to resolve.
    from app.database import get_tenant_engine

    row = (
        await control_db.execute(
            select(SubprocessorNotice, Organization.db_name)
            .join(Organization, Organization.id == SubprocessorNotice.organization_id)
            .where(
                SubprocessorNotice.id == notice_id,
                SubprocessorNotice.sent_at.is_not(None),
                SubprocessorNotice.audited_at.is_(None),
            )
        )
    ).first()
    if row is None:
        await control_db.rollback()
        return False
    notice, db_name = row
    entry = next((e for e in CHANGELOG if e.id == notice.entry_id), None)
    sent_on = notice.sent_at.date()
    details = {
        "entry_id": notice.entry_id,
        "effective_on": notice.effective_on.isoformat(),
        "sent_on": sent_on.isoformat(),
        "notice_days": (notice.effective_on - sent_on).days,
        "late": notice.late,
        # User ids, never addresses (PII-out-of-logs).
        "recipient_user_ids": [r for r in notice.recipient_user_ids or [] if r != PRIVACY_CONTACT],
        "privacy_contact_notified": PRIVACY_CONTACT in (notice.recipient_user_ids or []),
        "failed_recipients": notice.failed_recipients,
    }
    if entry is not None:
        details["published_on"] = entry.published_on.isoformat()
        details["urgent"] = bool(entry.urgent_reason)
    organization_id = notice.organization_id
    await control_db.rollback()
    factory = async_sessionmaker(get_tenant_engine(db_name), expire_on_commit=False)
    async with factory() as tenant_db:
        try:
            await tenant_db.execute(
                select(func.pg_advisory_xact_lock(func.hashtextextended(str(notice_id), 0)))
            )
            already = (
                await tenant_db.execute(
                    select(AuditLog.id)
                    .where(AuditLog.action == AUDIT_ACTION, AuditLog.correlation_id == notice_id)
                    .limit(1)
                )
            ).scalar_one_or_none()
            if already is None:
                await log_action(
                    tenant_db,
                    correlation_id=notice_id,
                    organization_id=organization_id,
                    actor_id=None,  # the platform giving notice, no human actor
                    action=AUDIT_ACTION,
                    entity_type="organization",
                    entity_id=organization_id,
                    details=details,
                )
            await tenant_db.commit()
        except BaseException:
            await tenant_db.rollback()
            raise
    await control_db.execute(
        update(SubprocessorNotice).where(SubprocessorNotice.id == notice_id).values(audited_at=now)
    )
    await control_db.commit()
    return True


async def partial_deliveries(control_db: AsyncSession) -> list[PartialDelivery]:
    """Sent notices some recipients did not receive: the operator's view
    (``scripts/subprocessor_notices.py list``). Ids and counts only."""
    rows = (
        await control_db.execute(
            select(
                SubprocessorNotice.entry_id,
                SubprocessorNotice.organization_id,
                SubprocessorNotice.sent_at,
                SubprocessorNotice.recipients,
                SubprocessorNotice.failed_recipients,
            )
            .where(
                SubprocessorNotice.sent_at.is_not(None),
                SubprocessorNotice.failed_recipients > 0,
            )
            .order_by(SubprocessorNotice.entry_id, SubprocessorNotice.sent_at)
        )
    ).all()
    return [PartialDelivery(*r) for r in rows]


async def _manual_record_exists(tenant_db: AsyncSession, notice_id: uuid.UUID) -> bool:
    return (
        await tenant_db.execute(
            select(AuditLog.id)
            .where(AuditLog.action == MANUAL_AUDIT_ACTION, AuditLog.correlation_id == notice_id)
            .limit(1)
        )
    ).scalar_one_or_none() is not None


async def without_administrator(
    control_db: AsyncSession, org_ids: list[uuid.UUID]
) -> set[uuid.UUID]:
    """The organisations among ``org_ids`` with no active administrator — the
    ones only the by-hand procedure can reach (``scripts/... list``)."""
    return {org_id for org_id in org_ids if not await _admins(control_db, org_id)}


async def unresolved_partial_deliveries(control_db: AsyncSession) -> list[PartialDelivery]:
    """Partly delivered notices no operator has yet recorded a by-hand
    delivery for (decisions §594). The record is the tenant's own
    ``MANUAL_AUDIT_ACTION`` row, so each candidate's tenant is asked; a
    notice whose organisation is gone is nobody's to resend and is skipped.
    Partial deliveries are rare, so this is one tenant round trip per open
    case per tick."""
    from app.database import get_tenant_engine

    rows = (
        await control_db.execute(
            select(
                SubprocessorNotice.id,
                Organization.db_name,
                SubprocessorNotice.entry_id,
                SubprocessorNotice.organization_id,
                SubprocessorNotice.sent_at,
                SubprocessorNotice.recipients,
                SubprocessorNotice.failed_recipients,
                SubprocessorNotice.recipient_user_ids,
                Organization.settings,
            )
            .join(Organization, Organization.id == SubprocessorNotice.organization_id)
            .where(
                SubprocessorNotice.sent_at.is_not(None),
                SubprocessorNotice.failed_recipients > 0,
            )
            .order_by(SubprocessorNotice.entry_id, SubprocessorNotice.sent_at)
        )
    ).all()
    await control_db.rollback()
    open_cases: list[PartialDelivery] = []
    for notice_id, db_name, *partial, reached, org_settings in rows:
        factory = async_sessionmaker(get_tenant_engine(db_name), expire_on_commit=False)
        async with factory() as tenant_db:
            if not await _manual_record_exists(tenant_db, notice_id):
                missed = PRIVACY_CONTACT not in (reached or []) and bool(
                    stored_contact(org_settings)
                )
                open_cases.append(PartialDelivery(*partial, privacy_contact_not_reached=missed))
    return open_cases


async def record_manual_delivery(
    control_db: AsyncSession,
    entry_id: str,
    org_id: uuid.UUID,
    *,
    channel: str,
    recorded_by: str,
    sent_on: date,
    now: datetime | None = None,
    entries: tuple[ChangelogEntry, ...] = CHANGELOG,
) -> uuid.UUID:
    """Record that an operator delivered a notice by hand (decisions §594).

    Two cases, and nothing else:

    - **Partly delivered** — a sent notice with ``failed_recipients > 0``. The
      operator resent it to the missed administrators, the privacy contact or
      the contract contact; the tenant gets one ``MANUAL_AUDIT_ACTION`` row keyed by the
      notice id, which is what takes it out of
      ``partial_deliveries_unresolved``.
    - **No active administrator** — the organisation is owed and has nobody
      the sweep can email. The operator sent it to the contract contact; a
      ledger row is written as sent with ``recipients=0`` (so the sweep stops
      owing it), then the ordinary ``AUDIT_ACTION`` row and the by-hand row.

    The no-administrator case commits the ledger row before the tenant
    writes, so a tenant failure leaves a sent row with no by-hand audit row.
    Running ``record`` again completes it (the ledger's ``sent_on`` stands);
    a second run after both rows exist is refused (decisions §594).

    Refused (:class:`ManualDeliveryRefused`) for anything else: an entry with
    no notice, an organisation not owed it, one that now has an administrator
    (the sweep will tell them), a no-administrator organisation told only at its
    ``privacy-contact`` (as well as an administrator, never instead, §950), or a
    notice that reached everyone. ``late`` is
    measured from ``sent_on``, the day the operator actually sent it. Returns
    the notice id. The audit rows hold the channel and ``recorded_by`` — a
    category and the operator's own name, never the recipient's address.
    """
    from app.database import get_tenant_engine

    now = now or datetime.now(UTC)
    if channel not in MANUAL_CHANNELS:
        raise ManualDeliveryRefused(f"channel must be one of {', '.join(MANUAL_CHANNELS)}")
    if not recorded_by.strip():
        raise ManualDeliveryRefused("say who sent it (recorded_by)")
    if sent_on > now.date():
        raise ManualDeliveryRefused("sent_on is in the future")
    entry = next((e for e in entries if e.id == entry_id and e.notice), None)
    if entry is None or entry.effective_on is None:
        raise ManualDeliveryRefused("no notice=True change-log entry has that id")
    if sent_on < entry.published_on:
        raise ManualDeliveryRefused("sent_on is before the entry was published")
    org = await control_db.get(Organization, org_id)
    if org is None:
        raise ManualDeliveryRefused("no such organisation")
    db_name = org.db_name
    notice = (
        await control_db.execute(
            select(SubprocessorNotice).where(
                SubprocessorNotice.entry_id == entry_id,
                SubprocessorNotice.organization_id == org_id,
            )
        )
    ).scalar_one_or_none()
    no_admin_case = notice is None
    if no_admin_case:
        if channel == PRIVACY_CONTACT_CHANNEL:
            await control_db.rollback()
            raise ManualDeliveryRefused(
                "the privacy contact alone does not settle a notice; send it to the "
                "contract contact and record that"
            )
        owed = await owed_notices(control_db, now=now, entries=(entry,))
        if not owed or org_id not in owed[0].organization_ids:
            await control_db.rollback()
            raise ManualDeliveryRefused("this organisation is not owed this notice")
        if await _admins(control_db, org_id):
            await control_db.rollback()
            raise ManualDeliveryRefused(
                "the organisation has an active administrator; the sweep will notify them"
            )
        notice_id = uuid.uuid4()
        sent_at = datetime.combine(sent_on, time.min, tzinfo=UTC)
        inserted = (
            await control_db.execute(
                pg_insert(SubprocessorNotice)
                .values(
                    id=notice_id,
                    entry_id=entry_id,
                    organization_id=org_id,
                    claimed_at=now,
                    sent_at=sent_at,
                    effective_on=entry.effective_on,
                    recipients=0,
                    failed_recipients=0,
                    recipient_user_ids=[],
                    late=is_late(entry, sent_on),
                )
                .on_conflict_do_nothing(index_elements=["entry_id", "organization_id"])
                .returning(SubprocessorNotice.id)
            )
        ).scalar_one_or_none()
        if inserted is None:
            await control_db.rollback()
            raise ManualDeliveryRefused("the sweep claimed this notice meanwhile; list again")
        await control_db.commit()
    elif notice.sent_at is not None and notice.recipients == 0:
        # A by-hand no-administrator send already on the ledger: the sweep
        # never stamps ``sent_at`` with nobody reached, so only an earlier
        # ``record`` wrote this row. If its tenant write failed after the
        # ledger committed, this re-run completes it; once complete, there is
        # nothing left to record.
        no_admin_case = True
        notice_id = notice.id
        sent_on = notice.sent_at.date()  # the ledger's date is the record
        audited = notice.audited_at is not None
        await control_db.rollback()
        factory = async_sessionmaker(get_tenant_engine(db_name), expire_on_commit=False)
        async with factory() as tenant_db:
            recorded = await _manual_record_exists(tenant_db, notice_id)
            await tenant_db.rollback()
        if recorded and audited:
            raise ManualDeliveryRefused("this delivery by hand is already recorded")
    else:
        if notice.sent_at is None or notice.failed_recipients <= 0:
            await control_db.rollback()
            raise ManualDeliveryRefused("this notice reached every recipient, or is in flight")
        if sent_on < notice.sent_at.date():
            await control_db.rollback()
            raise ManualDeliveryRefused("sent_on is before the sweep's own send")
        notice_id = notice.id
        await control_db.rollback()

    details = {
        "entry_id": entry_id,
        "channel": channel,
        "recorded_by": recorded_by.strip(),
        "sent_on": sent_on.isoformat(),
        "effective_on": entry.effective_on.isoformat(),
        "notice_days": (entry.effective_on - sent_on).days,
        "late": is_late(entry, sent_on),
        "case": "no_active_administrator" if no_admin_case else "partly_delivered",
    }
    factory = async_sessionmaker(get_tenant_engine(db_name), expire_on_commit=False)
    async with factory() as tenant_db:
        try:
            await tenant_db.execute(
                select(func.pg_advisory_xact_lock(func.hashtextextended(f"manual:{notice_id}", 0)))
            )
            if not await _manual_record_exists(tenant_db, notice_id):
                await log_action(
                    tenant_db,
                    correlation_id=notice_id,
                    organization_id=org_id,
                    actor_id=None,  # a platform operator, not a tenant user
                    action=MANUAL_AUDIT_ACTION,
                    entity_type="organization",
                    entity_id=org_id,
                    details=details,
                )
            await tenant_db.commit()
        except BaseException:
            await tenant_db.rollback()
            raise
    if no_admin_case:
        # The ordinary sent-notice row; the sweep retries it if this fails.
        await _write_audit(control_db, notice_id, now=now)
    return notice_id


async def notify_organization(
    control_db: AsyncSession,
    entry: ChangelogEntry,
    org_id: uuid.UUID,
    *,
    now: datetime,
) -> int | None:
    """Notify one organisation of one entry, once (module docstring, steps 1-2).

    Returns the number of recipients emailed, or ``None`` when another run
    holds or finished this (entry, organisation). Raises
    :class:`NoNoticeDelivered` when no administrator could be told — the claim is removed
    so the next tick retries. Does not write the audit row; see
    :func:`_write_audit`.
    """
    assert entry.effective_on is not None
    try:
        claim_id = await _claim(control_db, entry, org_id, now=now)
        if claim_id is None:
            await control_db.rollback()
            return None
        # Columns, not the entity: a session that notified this organisation of
        # another entry would hand back the settings it read then.
        org = (
            await control_db.execute(
                select(Organization.name, Organization.settings).where(Organization.id == org_id)
            )
        ).first()
        recipients = await _admins(control_db, org_id) if org is not None else []
        if not recipients:
            # Not yet committed (or a re-take, released again): nothing to undo.
            await control_db.rollback()
            if org is None:
                return None
            raise NoActiveAdministrator("organisation has no active administrator")
        org_name = org.name
        contact = stored_contact(org.settings)
        if contact is not None and contact not in {normalize_email(r.email) for r in recipients}:
            recipients.append(_Recipient(user_id=None, email=contact, full_name=""))
        # The claim is durable before any email leaves; no lock is held while
        # the provider is called.
        await control_db.commit()
    except BaseException:
        await control_db.rollback()
        raise

    adapter = get_email_adapter()
    sent_on = now.date()
    delivered: list[str] = []
    failed = 0
    # The privacy contact, if any, is last.
    for person in recipients:
        is_contact = person.user_id is None
        if is_contact and not delivered:
            break  # as well as an administrator, never instead of one
        subject, body = render_notice(
            entry,
            org_name=org_name,
            recipient_name=person.full_name,
            sent_on=sent_on,
            privacy_contact=is_contact,
        )
        try:
            await adapter.send(
                EmailMessage(
                    to=person.email,
                    subject=subject,
                    body_text=body,
                    links=(register_url(), dpa_url()),
                    preheader="Advance notice of a sub-processor change, and how to object.",
                )
            )
            delivered.append(PRIVACY_CONTACT if is_contact else str(person.user_id))
        except Exception as exc:  # noqa: BLE001 — one address must not stop the rest
            failed += 1
            logger.warning(
                "[subprocessor-notices] entry=%s org=%s user=%s send failed: %s",
                entry.id,
                org_id,
                PRIVACY_CONTACT if is_contact else person.user_id,
                exc.__class__.__name__,
            )

    # Every write below matches this run's own claim time: a claim that went
    # stale mid-send and was re-taken belongs to the run that re-took it.
    still_ours = (
        (SubprocessorNotice.id == claim_id)
        & (SubprocessorNotice.claimed_at == now)
        & SubprocessorNotice.sent_at.is_(None)
    )
    try:
        if not delivered:
            await control_db.execute(delete(SubprocessorNotice).where(still_ours))
            await control_db.commit()
            raise NoNoticeDelivered("no administrator's email could be sent")
        stamped = await control_db.execute(
            update(SubprocessorNotice)
            .where(still_ours)
            .values(
                sent_at=now,
                recipients=len(delivered),
                failed_recipients=failed,
                recipient_user_ids=delivered,
                late=is_late(entry, sent_on),
            )
            .returning(SubprocessorNotice.id)
        )
        if stamped.scalar_one_or_none() is None:
            await control_db.rollback()
            raise ClaimLost("the claim was re-taken by another run while this one sent")
        await control_db.commit()
    except BaseException:
        await control_db.rollback()
        raise
    return len(delivered)


async def _unaudited(control_db: AsyncSession) -> list[uuid.UUID]:
    ids = (
        (
            await control_db.execute(
                select(SubprocessorNotice.id)
                .join(Organization, Organization.id == SubprocessorNotice.organization_id)
                .where(
                    SubprocessorNotice.sent_at.is_not(None),
                    SubprocessorNotice.audited_at.is_(None),
                )
                .order_by(SubprocessorNotice.sent_at)
            )
        )
        .scalars()
        .all()
    )
    await control_db.rollback()
    return list(ids)


async def _audit(
    control_db: AsyncSession, notice_id: uuid.UUID, *, now: datetime, result: NoticeResult
) -> None:
    try:
        if await _write_audit(control_db, notice_id, now=now):
            result.audits_written += 1
    except Exception as exc:  # noqa: BLE001 — retried next tick, never re-sent
        await control_db.rollback()
        result.failures += 1
        logger.warning(
            "[subprocessor-notices] notice=%s audit write failed: %s",
            notice_id,
            exc.__class__.__name__,
        )


async def run_notices_once(
    control_db: AsyncSession,
    *,
    now: datetime | None = None,
    entries: tuple[ChangelogEntry, ...] = CHANGELOG,
    clock: Callable[[], datetime] | None = None,
) -> NoticeResult:
    """Send every notice that is owed and write every audit row still missing.
    One organisation's failure costs one.

    Each claim is stamped with ``clock()`` read as it is taken (the wall clock
    by default; a fixed ``now`` when a caller pins one), so a long tick never
    writes a claim another replica would already treat as abandoned."""
    if clock is None:
        clock = (lambda: now) if now is not None else (lambda: datetime.now(UTC))
    now = clock()
    result = NoticeResult()
    # Notices that went out on an earlier tick whose audit row did not land.
    for notice_id in await _unaudited(control_db):
        await _audit(control_db, notice_id, now=now, result=result)

    owed = await owed_notices(control_db, now=now, entries=entries)
    # End the read transaction before the per-organisation legs begin.
    await control_db.rollback()
    for item in owed:
        if item.organization_ids:
            result.entries_due += 1
        for org_id in item.organization_ids:
            try:
                claimed_at = clock()
                sent = await notify_organization(control_db, item.entry, org_id, now=claimed_at)
            except NoActiveAdministrator:
                # Nobody to tell is not a send failure: reported apart, as an
                # attention counter rather than a failure (§594).
                result.organizations_without_admin += 1
                continue
            except Exception as exc:  # noqa: BLE001 — one organisation must not halt the tick
                result.failures += 1
                logger.warning(
                    "[subprocessor-notices] entry=%s org=%s notice failed: %s",
                    item.entry.id,
                    org_id,
                    exc.__class__.__name__,
                )
                continue
            if sent is None:
                continue
            result.organizations_notified += 1
            result.emails_sent += sent
            if is_late(item.entry, claimed_at.date()):
                result.late_notices += 1
            notice_id, failed = (
                await control_db.execute(
                    select(SubprocessorNotice.id, SubprocessorNotice.failed_recipients).where(
                        SubprocessorNotice.entry_id == item.entry.id,
                        SubprocessorNotice.organization_id == org_id,
                    )
                )
            ).one()
            await control_db.rollback()
            result.failed_recipients += failed
            await _audit(control_db, notice_id, now=now, result=result)
    try:
        result.partial_deliveries_unresolved = len(await unresolved_partial_deliveries(control_db))
    except Exception as exc:  # noqa: BLE001 — counted, retried next tick
        await control_db.rollback()
        result.failures += 1
        logger.warning(
            "[subprocessor-notices] unresolved partial delivery count failed: %s",
            exc.__class__.__name__,
        )
    return result


async def _notices_tick() -> NoticeResult:
    async with control_session_factory() as control_db:
        result = await run_notices_once(control_db)
    if (
        result.organizations_notified
        or result.failures
        or result.organizations_without_admin
        or result.partial_deliveries_unresolved
    ):
        logger.info(
            "[subprocessor-notices] notified %d organisation(s), %d email(s), late=%d, "
            "failed_recipients=%d, without_admin=%d, partial_unresolved=%d, failed=%d",
            result.organizations_notified,
            result.emails_sent,
            result.late_notices,
            result.failed_recipients,
            result.organizations_without_admin,
            result.partial_deliveries_unresolved,
            result.failures,
        )
    return result


async def run_subprocessor_notices_loop() -> None:
    """Long-lived sweep loop. Started in ``main.lifespan`` when enabled."""
    await run_sweep_loop(
        SWEEP_SUBPROCESSOR_NOTICES,
        lambda: _notices_tick(),
        interval_seconds=settings.subprocessor_notices_interval_seconds,
        log=logger,
        log_prefix="[subprocessor-notices]",
    )
