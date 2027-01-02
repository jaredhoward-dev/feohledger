"""When a disconnected QuickBooks company's data is deleted (decisions §1040).

Intuit's developer terms require everything read from a company, and anything
derived from it, to be deleted on request or within 30 days of a disconnect,
except what the law requires to be kept. This module owns the clock
(``erp_data_deletions``, control plane); ``services/erp_data_purge`` owns what
one deletion does to a tenant's records.

**What starts the clock:** a disconnect here, a consent to another company, and
the provider saying the grant is gone (``needs_reconnect``, which only an
``invalid_grant`` answer sets: a timeout or a 5xx never does). **What stops
it:** connecting the SAME company again. Both commit in the transaction that
writes ``settings.erp``, so neither can be lost without the other.

**One deletion at a time, and never of a connected company.** A run holds the
organisation row lock from its check that the company is not connected until
the tenant has committed, which is the lock every connect and disconnect takes.
A sync already reading the ERP cannot put rows back either: it takes the
company's ``link_lock`` and re-reads the connection before each commit
(:func:`refuse_if_disconnected`), and the run holds the same lock.

**A failed run changes nothing but its own record.** The tenant transaction
rolls back whole, the row stays ``scheduled`` with its dates, and the next tick
tries again. The tenant commits before the control row is marked, so a crash
between the two repeats a deletion that finds nothing left. A record something
in flight still needs is held, counted, and keeps the row scheduled.

Only :data:`DELETION_PROVIDERS`: no other ERP's terms ask for this, so no other
ERP's data is touched.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import func, literal_column, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm.attributes import flag_modified

from app.api.refusals import coded_refusal
from app.config import settings
from app.database import control_session_factory, get_tenant_engine
from app.models.erp_data_deletion import (
    DELETION_CANCELLED,
    DELETION_COMPLETED,
    DELETION_SCHEDULED,
    ErpDataDeletion,
)
from app.models.invoice import Invoice
from app.models.organization import Organization
from app.models.webhook import DELIVERY_DEAD, DELIVERY_DELIVERED, WebhookDelivery
from app.services import erp_oauth, provider_credentials
from app.services.audit_dispatch import dispatch_audit
from app.services.erp_data_purge import companies_with_data, purge_company
from app.services.erp_link_realm import LEGACY_REALM_KEY, connection_realm
from app.services.vendor_erp_manual_link import link_lock
from app.tenant import lock_organization

logger = logging.getLogger(__name__)

#: ERPs whose terms require the deletion.
DELETION_PROVIDERS = frozenset({"quickbooks_online"})
#: The sweep deletes this long after the disconnect…
DELETE_AFTER = timedelta(days=25)
#: …which leaves five daily retries before the provider's deadline.
DEADLINE = timedelta(days=30)

SOURCE_DISCONNECT = "disconnect"
SOURCE_REVOKED = "provider_revoked"
SOURCE_REPLACED = "company_replaced"
SOURCE_REQUEST = "request"

#: A sync found its company disconnected (or replaced) before it could commit.
ERP_DISCONNECTED_DURING_SYNC = "erp_disconnected_during_sync"


def covered(realm: str | None) -> bool:
    return bool(realm) and realm.split(":", 1)[0] in DELETION_PROVIDERS


def oauth_realm(oauth: object) -> str | None:
    """The company an OAuth block names, whatever ``settings.erp.type`` says:
    the block outlives a change of ERP type until it is disconnected."""
    if not isinstance(oauth, dict):
        return None
    provider = str(oauth.get("provider") or "")
    company = str(oauth.get("external_tenant_id") or "").strip()
    return f"{provider}:{company}" if provider and company else None


def _oauth_of(org_settings: dict | None) -> dict | None:
    erp = (org_settings or {}).get("erp")
    oauth = erp.get("oauth") if isinstance(erp, dict) else None
    return oauth if isinstance(oauth, dict) else None


def connected_realm(org_settings: dict | None) -> str | None:
    """The company the organisation is connected to now; None for a grant the
    provider says is gone."""
    oauth = _oauth_of(org_settings)
    if oauth is None or oauth.get("needs_reconnect"):
        return None
    return oauth_realm(oauth)


# ---------------------------------------------------------------------------
# The clock
# ---------------------------------------------------------------------------


async def start_clock(
    db: AsyncSession, org_id: uuid.UUID, realm: str | None, source: str, *, now: datetime
) -> bool:
    """Owe ``realm``'s deletion, in the caller's transaction and under its
    organisation row lock. A clock already running keeps its earlier date.
    Whether this call started one."""
    if not covered(realm):
        return False
    started = await db.execute(
        pg_insert(ErpDataDeletion)
        .values(
            id=uuid.uuid4(),
            organization_id=org_id,
            provider=realm.split(":", 1)[0],
            realm=realm,
            source=source,
            status=DELETION_SCHEDULED,
            disconnected_at=now,
            due_at=now + DELETE_AFTER,
        )
        .on_conflict_do_nothing(
            index_elements=["organization_id", "realm"],
            index_where=ErpDataDeletion.status == DELETION_SCHEDULED,
        )
        .returning(ErpDataDeletion.id)
    )
    return started.scalar_one_or_none() is not None


async def cancel_clock(db: AsyncSession, org_id: uuid.UUID, realm: str | None) -> bool:
    """``realm`` is connected again: nothing is owed for it. Same transaction
    and lock as :func:`start_clock`."""
    if not covered(realm):
        return False
    cancelled = await db.execute(
        update(ErpDataDeletion)
        .where(
            ErpDataDeletion.organization_id == org_id,
            ErpDataDeletion.realm == realm,
            ErpDataDeletion.status == DELETION_SCHEDULED,
        )
        .values(status=DELETION_CANCELLED)
    )
    return bool(cancelled.rowcount)


async def start_clock_for_lost_grant(org_id: uuid.UUID, *, now: datetime | None = None) -> bool:
    """The provider answered that the grant is gone: the same disconnect, made
    on its side. Re-read under the lock, since a reconnect may have won."""
    async with control_session_factory() as db:
        org = await db.get(Organization, org_id)
        if org is None:
            return False
        org = await lock_organization(db, org)
        oauth = _oauth_of(org.settings)
        if oauth is None or not oauth.get("needs_reconnect"):
            return False
        started = await start_clock(
            db, org_id, oauth_realm(oauth), SOURCE_REVOKED, now=now or datetime.now(UTC)
        )
        await db.commit()
        return started


async def refuse_if_disconnected(
    db: AsyncSession, control_db: AsyncSession, org_id: uuid.UUID, realm: str | None
) -> None:
    """Call right before a sync commits. Takes the lock a deletion of this
    company holds and re-reads the connection under it, so what the sync read
    before a disconnect is never stored after the deletion."""
    if not covered(realm):
        return
    await link_lock(db, org_id, realm)
    current = (
        await control_db.execute(
            select(Organization.settings)
            .where(Organization.id == org_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    # Both: the second is None for a grant the provider says is gone, whose
    # data may already have been deleted on request.
    if connection_realm((current or {}).get("erp")) == realm == connected_realm(current):
        return
    await db.rollback()
    raise HTTPException(
        status_code=409,
        detail=coded_refusal(
            ERP_DISCONNECTED_DURING_SYNC,
            "The accounting system was disconnected while this sync was running, so "
            "nothing more was saved from it.",
        ),
    )


# ---------------------------------------------------------------------------
# A run
# ---------------------------------------------------------------------------


@dataclass
class RunOutcome:
    status: str
    held: int = 0
    unknown: int = 0


class CompanyStillConnected(Exception):
    """The company is connected: its data is in use, not owed for deletion."""


async def run_deletion(
    deletion_id: uuid.UUID,
    *,
    include_unknown: bool = False,
    actor_id: uuid.UUID | None = None,
    now: datetime | None = None,
) -> RunOutcome:
    """Run one owed deletion (module docstring). Raises what stopped it, after
    recording the failure's class on the row."""
    now = now or datetime.now(UTC)
    try:
        return await _run_locked(deletion_id, include_unknown, actor_id, now)
    except CompanyStillConnected:
        raise
    except Exception as exc:
        async with control_session_factory() as db:
            await db.execute(
                update(ErpDataDeletion)
                .where(ErpDataDeletion.id == deletion_id)
                .values(
                    attempts=ErpDataDeletion.attempts + 1,
                    last_attempt_at=now,
                    last_error=exc.__class__.__name__[:100],
                )
            )
            await db.commit()
        raise


async def _run_locked(
    deletion_id: uuid.UUID, include_unknown: bool, actor_id: uuid.UUID | None, now: datetime
) -> RunOutcome:
    async with control_session_factory() as ctrl:
        org_id = await ctrl.scalar(
            select(ErpDataDeletion.organization_id).where(ErpDataDeletion.id == deletion_id)
        )
        org = await ctrl.get(Organization, org_id) if org_id is not None else None
        if org is None:
            return RunOutcome(DELETION_CANCELLED)
        org = await lock_organization(ctrl, org)
        row = (
            await ctrl.execute(
                select(ErpDataDeletion).where(ErpDataDeletion.id == deletion_id).with_for_update()
            )
        ).scalar_one()
        include_unknown = include_unknown or row.include_unknown_origin
        # A finished run is run again only for the records it left undecided.
        again = row.status == DELETION_COMPLETED and include_unknown and row.unknown_count > 0
        if row.status != DELETION_SCHEDULED and not again:
            return RunOutcome(row.status, row.held_count, row.unknown_count)
        realm = row.realm
        if realm is not None and connected_realm(org.settings) == realm:
            raise CompanyStillConnected
        if include_unknown:
            row.include_unknown_origin = True

        factory = async_sessionmaker(get_tenant_engine(org.db_name), expire_on_commit=False)
        async with factory() as tenant:
            if realm is not None:
                await link_lock(tenant, org.id, realm)
            result = await purge_company(
                tenant,
                organization_id=org.id,
                realm=realm,
                deletion_id=row.id,
                org_settings=org.settings,
                include_unknown=include_unknown,
                now=now,
            )
            await dispatch_audit(
                tenant,
                correlation_id=row.id,
                organization_id=org.id,
                actor_id=actor_id or row.requested_by_user_id,
                action="organization.erp_data_deleted",
                entity_type="organization",
                entity_id=org.id,
                # Counts only: no company id, no name, no record id.
                details={
                    "provider": row.provider,
                    "source": row.source,
                    **result.counts,
                    "held": result.held,
                    "unknown_origin": result.unknown,
                },
            )
            await tenant.commit()
            await _forget_sent_names(ctrl, tenant, org.id)

        row.attempts += 1
        row.last_attempt_at = now
        row.last_error = None
        row.held_count = result.held
        row.unknown_count = result.unknown
        row.counts = {k: (row.counts or {}).get(k, 0) + v for k, v in result.counts.items()}
        if result.held:
            # A second pass over the undecided can be held too: retried daily.
            row.status = DELETION_SCHEDULED
        else:
            row.status = DELETION_COMPLETED
            row.completed_at = now
            row.realm = None
            if realm is not None:
                await _forget_connection(ctrl, org, realm)
        outcome = RunOutcome(row.status, result.held, result.unknown)
        await ctrl.commit()
        return outcome


async def _forget_sent_names(db: AsyncSession, tenant: AsyncSession, org_id: uuid.UUID) -> None:
    """The vendor name kept in the log of webhooks already sent, where the
    invoice now copies another from its vendor record. Read from what the
    tenant holds, so a repeat after a crash finds the same. A delivery still
    to be retried keeps its payload: its bytes are signed as they were emitted.
    """
    data = WebhookDelivery.payload["data"]
    sent = (
        await db.execute(
            select(WebhookDelivery.id, data["invoice_id"].astext, data["vendor_name"].astext).where(
                WebhookDelivery.organization_id == org_id,
                WebhookDelivery.status.in_((DELIVERY_DELIVERED, DELIVERY_DEAD)),
                data["invoice_id"].astext.is_not(None),
                data["vendor_name"].astext.is_not(None),
            )
        )
    ).all()
    if not sent:
        return
    names = {
        str(invoice_id): name
        for invoice_id, name in await tenant.execute(
            select(Invoice.id, Invoice.vendor_name).where(
                Invoice.id.in_({uuid.UUID(s[1]) for s in sent}),
                Invoice.vendor_name_origin == "record",
            )
        )
    }
    stale = [d for d, invoice_id, name in sent if names.get(invoice_id, name) != name]
    if stale:
        await db.execute(
            update(WebhookDelivery)
            .where(WebhookDelivery.id.in_(stale))
            .values(
                payload=func.jsonb_set(
                    WebhookDelivery.payload,
                    literal_column("'{data,vendor_name}'"),
                    literal_column("'null'::jsonb"),
                )
            )
            .execution_options(synchronize_session=False)
        )


async def _forget_connection(db: AsyncSession, org: Organization, realm: str) -> None:
    """Drop what ``settings.erp`` still says about the deleted company: a dead
    grant's metadata and tokens, and the pre-0115 link realm."""
    current = dict(org.settings or {})
    erp = current.get("erp")
    if not isinstance(erp, dict):
        return
    erp = dict(erp)
    dead_grant = oauth_realm(erp.get("oauth")) == realm
    if dead_grant:
        erp.pop("oauth", None)
        await provider_credentials.update_secrets(
            db, org.id, "erp", {}, list(erp_oauth.TOKEN_PATHS)
        )
    if erp.get(LEGACY_REALM_KEY) == realm:
        erp.pop(LEGACY_REALM_KEY)
    if erp != current["erp"]:
        current["erp"] = erp
        org.settings = current
        flag_modified(org, "settings")


async def request_deletion(
    db: AsyncSession,
    org: Organization,
    *,
    realm: str,
    actor_id: uuid.UUID,
    include_unknown: bool,
    now: datetime | None = None,
) -> uuid.UUID:
    """An administrator asks for ``realm``'s data to go now: the row the run
    works from, in the caller's transaction (organisation row locked)."""
    await start_clock(db, org.id, realm, SOURCE_REQUEST, now=now or datetime.now(UTC))
    row = (
        await db.execute(
            select(ErpDataDeletion).where(
                ErpDataDeletion.organization_id == org.id,
                ErpDataDeletion.realm == realm,
                ErpDataDeletion.status == DELETION_SCHEDULED,
            )
        )
    ).scalar_one()
    row.requested_by_user_id = actor_id
    row.include_unknown_origin = row.include_unknown_origin or include_unknown
    return row.id


async def companies_without_a_clock(
    org: Organization, tenant_db: AsyncSession, scheduled: set[str | None]
) -> list[str]:
    """QuickBooks companies that are not connected, whose data is still here
    and that no clock covers: disconnected before clocks were kept. Reported
    for an administrator to decide, never scheduled by guesswork."""
    live = oauth_realm(_oauth_of(org.settings))
    return sorted(
        realm
        for realm in await companies_with_data(tenant_db, org.id, org.settings)
        if covered(realm) and realm != live and realm not in scheduled
    )


# ---------------------------------------------------------------------------
# The sweep
# ---------------------------------------------------------------------------


@dataclass
class DataDeletionResult:
    clocks_started: int = 0
    deletions_run: int = 0
    deletions_completed: int = 0
    deletions_held: int = 0
    #: Still here after the provider's deadline (``SWEEP_ATTENTION_COUNTERS``).
    deletions_overdue: int = 0
    failures: int = 0


async def run_data_deletion_once(*, now: datetime | None = None) -> DataDeletionResult:
    """One pass: start the clock of every lost grant the health sweep has not
    (it may be switched off), then run what is due."""
    now = now or datetime.now(UTC)
    result = DataDeletionResult()
    oauth = Organization.settings["erp"]["oauth"]
    async with control_session_factory() as db:
        lost = (
            await db.scalars(
                select(Organization.id).where(
                    oauth["provider"].astext.in_(DELETION_PROVIDERS),
                    oauth["needs_reconnect"].astext == "true",
                )
            )
        ).all()
        due = (
            await db.scalars(
                select(ErpDataDeletion.id)
                .where(ErpDataDeletion.status == DELETION_SCHEDULED, ErpDataDeletion.due_at <= now)
                .order_by(ErpDataDeletion.due_at)
            )
        ).all()
    for org_id in lost:
        try:
            result.clocks_started += await start_clock_for_lost_grant(org_id, now=now)
        except Exception as exc:  # noqa: BLE001 — one org must not halt the sweep
            result.failures += 1
            logger.warning("[erp-data-deletion] org %s: %s", org_id, exc.__class__.__name__)
    for deletion_id in due:
        try:
            outcome = await run_deletion(deletion_id, now=now)
        except Exception as exc:  # noqa: BLE001 — retried on the next tick
            result.failures += 1
            logger.warning("[erp-data-deletion] %s: %s", deletion_id, exc.__class__.__name__)
            continue
        result.deletions_run += 1
        result.deletions_completed += outcome.status == DELETION_COMPLETED
        result.deletions_held += bool(outcome.held)
    async with control_session_factory() as db:
        result.deletions_overdue = (
            await db.scalar(
                select(func.count())
                .select_from(ErpDataDeletion)
                .where(
                    ErpDataDeletion.status == DELETION_SCHEDULED,
                    ErpDataDeletion.disconnected_at <= now - DEADLINE,
                )
            )
        ) or 0
    return result


async def run_data_deletion_loop() -> None:
    """Long-lived loop started in ``main.lifespan``; body is the shared runner."""
    from app.services.sweep_health import SWEEP_ERP_DATA_DELETION, run_sweep_loop

    await run_sweep_loop(
        SWEEP_ERP_DATA_DELETION,
        lambda: run_data_deletion_once(),
        interval_seconds=settings.erp_data_deletion_interval_seconds,
        log=logger,
        log_prefix="[erp-data-deletion]",
    )
