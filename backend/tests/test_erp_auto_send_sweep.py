"""The auto-send recovery sweep (decisions §411).

An approval's "send to the ERP on approval" is post-commit work (§304), so a
process that dies between the approval's commit and the push leaves the invoice
`approved` with nothing on its trail to say the automation was skipped. The
sweep finds such approvals and runs them through `erp_send.send_after_approval`.

Pinned here, on real Postgres:

* a missed approval is sent, once, marked `recovered`, with no actor;
* a refusal is recorded once and not re-recorded on the next tick;
* the window: too fresh (the approval's own job may still run) and too old (a
  pre-§304 approval nobody expected to move) are both left alone;
* "since that approval": a refusal of an EARLIER approval does not answer a
  re-approval, and a payment void back to `approved` is not an approval;
* a snapshot without the flag, or a tenant on the mock ERP, is never touched;
* two replicas at once record one refusal, and a refusal of this approval
  already on the trail is not recorded again;
* an approval made before an OAuth ERP was connected is not recovered;
* a send that raises is counted as a failure, so the health report says so;
* the per-tenant cap takes the oldest approval first;
* the sweep is off by default and registered with the health report;
* a push stranded at `sending_to_erp` (§428) is re-driven or failed, and never
  re-driven while its own job sleeps between attempts, nor when no audit row
  records its entry (round-13 amendment);
* a raise after a push adopted its outcome is unwound to the bill and retried
  or failed from there, never committed half-landed (§815).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.config import Settings, settings
from app.models.invoice import Invoice, InvoiceStatus
from app.models.organization import Organization
from app.models.workflow import AuditLog, WorkflowInstance
from app.services import erp_auto_send_sweep as sweep
from app.services.erp_send import AUTO_SEND_REFUSED_ACTION, AUTO_SEND_TRIGGER

TENANT = "a"
LIVE_ERP = {"type": "netsuite", "integration_method": "direct", "account_id": "1234567"}
MOCK_ERP = {"type": "mock", "integration_method": "direct"}

pytestmark = pytest.mark.plan("growth")


def _snapshot(*, auto_send: object = True, enabled: bool = True) -> dict:
    erp_config: dict = {"export_format": "json"}
    if auto_send is not None:
        erp_config["auto_send_on_approval"] = auto_send
    return {
        "steps": [
            {"number": 2, "type": "approval", "enabled": True, "config": {"required": True}},
            {"number": 3, "type": "erp_export", "enabled": enabled, "config": erp_config},
        ]
    }


@pytest.fixture(autouse=True)
def _enabled(monkeypatch):
    monkeypatch.setattr(settings, "erp_auto_send_sweep_enabled", True)
    monkeypatch.setattr(settings, "erp_auto_send_sweep_delay_seconds", 300)
    monkeypatch.setattr(settings, "erp_auto_send_sweep_lookback_hours", 24)
    monkeypatch.setattr(settings, "erp_auto_send_sweep_batch_size", 100)


@pytest.fixture
def dispatched(monkeypatch):
    calls: list[tuple[uuid.UUID, uuid.UUID | None]] = []

    async def _record(invoice_id, org_id, actor_id, **_kwargs):
        calls.append((invoice_id, actor_id))

    monkeypatch.setattr("app.services.erp_send.dispatch_erp", _record)
    return calls


async def _write_erp(realdb, erp: dict | None) -> None:
    from sqlalchemy.orm.attributes import flag_modified

    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, realdb.info(TENANT).org_id)
        merged = dict(org.settings or {})
        if erp is None:
            merged.pop("erp", None)
        else:
            merged["erp"] = erp
        org.settings = merged
        flag_modified(org, "settings")
        await s.commit()


def _ago(**delta) -> datetime:
    return datetime.now(UTC) - timedelta(**delta)


async def _seed_approved(
    realdb,
    *,
    approved_at: datetime | None,
    snapshot: dict | None = None,
    status: InvoiceStatus = InvoiceStatus.approved,
) -> uuid.UUID:
    """An invoice at ``status`` whose trail records an approval at
    ``approved_at`` and nothing after it — the approval's job never ran."""
    from app.services.workflow_engine import get_or_create_workflow_definition

    info = realdb.info(TENANT)
    inv_id = uuid.uuid4()
    async with realdb.sessionmaker(TENANT)() as s:
        inv = Invoice(
            id=inv_id,
            organization_id=info.org_id,
            invoice_number=f"SWEEP-{inv_id.hex[:8]}",
            vendor_name="Northwind Supplies",
            amount=Decimal("1234.56"),
            currency="USD",
            status=status,
            approved_by="Pat Manager",
            uploaded_by_id=None,
        )
        s.add(inv)
        await s.flush()
        defn = await get_or_create_workflow_definition(s, info.org_id)
        s.add(
            WorkflowInstance(
                correlation_id=inv.correlation_id,
                definition_id=defn.id,
                invoice_id=inv_id,
                current_step=2,
                state="active",
                state_data={},
                steps_config_snapshot=snapshot if snapshot is not None else _snapshot(),
            )
        )
        await s.commit()
    if approved_at is not None:
        await _trail(realdb, inv_id, "invoice.approved", approved_at, new_status="approved")
    return inv_id


async def _trail(
    realdb, inv_id, action: str, at: datetime, *, new_status: str | None = None
) -> None:
    async with realdb.sessionmaker(TENANT)() as s:
        inv = await s.get(Invoice, inv_id)
        details = {"new_status": new_status} if new_status else {}
        s.add(
            AuditLog(
                correlation_id=inv.correlation_id,
                organization_id=inv.organization_id,
                actor_id=None,
                action=action,
                entity_type="invoice",
                entity_id=inv_id,
                details=details,
                created_at=at,
            )
        )
        await s.commit()


async def _status(realdb, inv_id) -> InvoiceStatus:
    async with realdb.sessionmaker(TENANT)() as s:
        return (await s.get(Invoice, inv_id)).status


async def _audit(realdb, inv_id, action: str) -> list[AuditLog]:
    async with realdb.sessionmaker(TENANT)() as s:
        rows = await s.execute(
            select(AuditLog).where(AuditLog.entity_id == inv_id, AuditLog.action == action)
        )
        return list(rows.scalars())


async def _open_duplicate(realdb, inv_id) -> None:
    from app.services.exception_service import create_exception

    async with realdb.sessionmaker(TENANT)() as s:
        await create_exception(
            s,
            exception_type="duplicate",
            severity="warning",
            description="detector output",
            organization_id=realdb.info(TENANT).org_id,
            invoice=await s.get(Invoice, inv_id),
        )
        await s.commit()


# ---------------------------------------------------------------------------
# a missed approval is recovered, once
# ---------------------------------------------------------------------------


async def test_a_missed_auto_send_is_sent_once_and_marked_recovered(realdb, dispatched):
    await _write_erp(realdb, LIVE_ERP)
    inv_id = await _seed_approved(realdb, approved_at=_ago(minutes=10))

    result = await sweep.run_auto_send_sweep_once()

    assert result.invoices_sent == 1
    assert result.failures == 0 and result.invoice_failures == 0
    assert dispatched == [(inv_id, None)]
    assert await _status(realdb, inv_id) == InvoiceStatus.sending_to_erp
    [submitted] = await _audit(realdb, inv_id, "invoice.erp_submitted")
    assert submitted.details["trigger"] == AUTO_SEND_TRIGGER
    assert submitted.details["recovered"] is True
    # No person started it.
    assert submitted.actor_id is None

    again = await sweep.run_auto_send_sweep_once()

    assert again.invoices_sent == 0
    assert dispatched == [(inv_id, None)]
    assert len(await _audit(realdb, inv_id, "invoice.erp_submitted")) == 1


async def test_a_refusal_is_recorded_once_and_the_invoice_stays_approved(realdb, dispatched):
    await _write_erp(realdb, LIVE_ERP)
    inv_id = await _seed_approved(realdb, approved_at=_ago(minutes=10))
    await _open_duplicate(realdb, inv_id)

    result = await sweep.run_auto_send_sweep_once()

    assert result.invoices_refused == 1
    assert dispatched == []
    assert await _status(realdb, inv_id) == InvoiceStatus.approved
    [refused] = await _audit(realdb, inv_id, AUTO_SEND_REFUSED_ACTION)
    assert refused.details["refusal"]["code"] == "exception_blocks_erp_export"
    assert refused.details["recovered"] is True
    assert "Northwind" not in str(refused.details)

    # The refusal now answers the approval: the next tick leaves it alone.
    again = await sweep.run_auto_send_sweep_once()

    assert again.invoices_refused == 0
    assert len(await _audit(realdb, inv_id, AUTO_SEND_REFUSED_ACTION)) == 1


# ---------------------------------------------------------------------------
# the window, and "since that approval"
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "age",
    [timedelta(minutes=1), timedelta(hours=25)],
    ids=["too-fresh-its-own-job-may-run", "older-than-the-lookback"],
)
async def test_an_approval_outside_the_window_is_left_alone(realdb, dispatched, age):
    await _write_erp(realdb, LIVE_ERP)
    inv_id = await _seed_approved(realdb, approved_at=datetime.now(UTC) - age)

    result = await sweep.run_auto_send_sweep_once()

    assert result.invoices_sent == 0
    assert dispatched == []
    assert await _status(realdb, inv_id) == InvoiceStatus.approved


async def test_a_refusal_of_an_earlier_approval_does_not_answer_a_re_approval(realdb, dispatched):
    """Approved, refused, recalled, re-approved: the second approval's job
    never ran, and the first approval's refusal is not its answer."""
    await _write_erp(realdb, LIVE_ERP)
    inv_id = await _seed_approved(realdb, approved_at=_ago(hours=3))
    await _trail(realdb, inv_id, AUTO_SEND_REFUSED_ACTION, _ago(hours=3) + timedelta(seconds=1))
    await _trail(
        realdb, inv_id, "invoice.approval_recalled", _ago(hours=2), new_status="ready_for_review"
    )
    await _trail(realdb, inv_id, "invoice.approved", _ago(minutes=10), new_status="approved")

    result = await sweep.run_auto_send_sweep_once()

    assert result.invoices_sent == 1
    assert dispatched == [(inv_id, None)]


async def test_a_void_back_to_approved_is_not_an_approval(realdb, dispatched):
    """A payment void returns the invoice to `approved`; it may already have a
    bill in the ERP, and nothing was approved, so nothing is auto-sent."""
    await _write_erp(realdb, LIVE_ERP)
    inv_id = await _seed_approved(realdb, approved_at=_ago(hours=2))
    await _trail(
        realdb, inv_id, "invoice.payment_scheduled", _ago(hours=1), new_status="payment_scheduled"
    )
    await _trail(
        realdb,
        inv_id,
        "invoice.voided_return_to_approved",
        _ago(minutes=30),
        new_status="approved",
    )

    result = await sweep.run_auto_send_sweep_once()

    assert result.invoices_sent == 0
    assert dispatched == []


@pytest.mark.parametrize(
    "snapshot",
    [_snapshot(auto_send=False), _snapshot(auto_send=None), _snapshot(enabled=False)],
    ids=["flag-off", "flag-absent", "step-disabled"],
)
async def test_a_snapshot_that_does_not_say_so_is_never_a_candidate(realdb, dispatched, snapshot):
    await _write_erp(realdb, LIVE_ERP)
    inv_id = await _seed_approved(realdb, approved_at=_ago(minutes=10), snapshot=snapshot)

    result = await sweep.run_auto_send_sweep_once()

    assert result.invoices_sent == result.invoices_skipped == 0
    assert dispatched == []
    assert await _status(realdb, inv_id) == InvoiceStatus.approved


@pytest.mark.parametrize("enabled", [True, False])
async def test_a_snapshot_under_the_steps_old_type_name_is_swept_the_same(
    realdb, dispatched, enabled
):
    """`erp_push` is `erp_export` (decisions §883), its off switch included."""
    await _write_erp(realdb, LIVE_ERP)
    steps = _snapshot(enabled=enabled)["steps"]
    old = [{**s, "type": "erp_push"} if s["type"] == "erp_export" else s for s in steps]
    await _seed_approved(realdb, approved_at=_ago(minutes=10), snapshot={"steps": old})

    result = await sweep.run_auto_send_sweep_once()

    assert result.invoices_sent == len(dispatched) == (1 if enabled else 0)


async def test_a_tenant_on_the_mock_erp_is_not_swept(realdb, dispatched):
    await _write_erp(realdb, MOCK_ERP)
    inv_id = await _seed_approved(realdb, approved_at=_ago(minutes=10))

    result = await sweep.run_auto_send_sweep_once()

    assert result.invoices_sent == 0
    assert dispatched == []
    assert await _status(realdb, inv_id) == InvoiceStatus.approved


# ---------------------------------------------------------------------------
# bounded, idempotent across replicas, and never silent
# ---------------------------------------------------------------------------


async def test_two_replicas_at_once_record_one_refusal(realdb, dispatched):
    """No cross-request lock: the invoice row lock serialises the two runs, and
    the second finds the first's refusal of this approval and does nothing."""
    import asyncio

    await _write_erp(realdb, LIVE_ERP)
    inv_id = await _seed_approved(realdb, approved_at=_ago(minutes=10))
    await _open_duplicate(realdb, inv_id)

    first, second = await asyncio.gather(
        sweep.run_auto_send_sweep_once(), sweep.run_auto_send_sweep_once()
    )

    assert first.invoices_refused + second.invoices_refused == 1
    assert first.invoice_failures == second.invoice_failures == 0
    assert dispatched == []
    assert len(await _audit(realdb, inv_id, AUTO_SEND_REFUSED_ACTION)) == 1


async def test_a_refusal_already_recorded_for_this_approval_is_not_recorded_again(
    realdb, dispatched
):
    """The approval's own slow job (a long bulk batch) and the sweep can both
    reach one approval; whichever is second writes nothing."""
    from app.services.erp_send import AUTO_SEND_SKIPPED, send_after_approval

    await _write_erp(realdb, LIVE_ERP)
    inv_id = await _seed_approved(realdb, approved_at=_ago(minutes=10))
    await _open_duplicate(realdb, inv_id)
    await _trail(realdb, inv_id, AUTO_SEND_REFUSED_ACTION, _ago(minutes=9))

    outcome = await send_after_approval(
        realdb.sessionmaker(TENANT)().bind,
        invoice_id=inv_id,
        org_id=realdb.info(TENANT).org_id,
        org_settings={"erp": LIVE_ERP},
        actor_id=None,
        recovered=True,
    )

    assert outcome == AUTO_SEND_SKIPPED
    assert len(await _audit(realdb, inv_id, AUTO_SEND_REFUSED_ACTION)) == 1


@pytest.mark.parametrize(
    ("connected_ago", "expect_sent"),
    [(timedelta(minutes=5), False), (timedelta(hours=2), True)],
    ids=["approved-before-the-erp-was-connected", "approved-after-it"],
)
async def test_an_approval_before_the_oauth_erp_was_connected_is_not_recovered(
    realdb, dispatched, connected_ago, expect_sent
):
    """With no live ERP the approval's job writes nothing, so its trail looks
    like a crash's; the connection's moment tells them apart."""
    connected_at = (datetime.now(UTC) - connected_ago).isoformat()
    await _write_erp(realdb, {**LIVE_ERP, "oauth": {"connected_at": connected_at}})
    inv_id = await _seed_approved(realdb, approved_at=_ago(minutes=10))

    result = await sweep.run_auto_send_sweep_once()

    assert result.invoices_sent == (1 if expect_sent else 0)
    assert dispatched == ([(inv_id, None)] if expect_sent else [])


async def test_a_send_that_raises_is_counted_so_the_health_report_says_so(
    realdb, dispatched, monkeypatch
):
    from app.services.sweep_health import extract_counts, failure_count

    async def _boom(*_args, **_kwargs):
        raise RuntimeError("vendor Northwind leaked into an error string")

    await _write_erp(realdb, LIVE_ERP)
    inv_id = await _seed_approved(realdb, approved_at=_ago(minutes=10))
    monkeypatch.setattr("app.services.erp_send.start_erp_send", _boom)

    result = await sweep.run_auto_send_sweep_once()

    assert result.invoice_failures == 1
    assert failure_count(extract_counts(result)) == 1
    assert await _status(realdb, inv_id) == InvoiceStatus.approved
    assert await _audit(realdb, inv_id, AUTO_SEND_REFUSED_ACTION) == []


async def test_the_cap_takes_the_oldest_approval_first(realdb, dispatched, monkeypatch):
    await _write_erp(realdb, LIVE_ERP)
    newer = await _seed_approved(realdb, approved_at=_ago(minutes=20))
    older = await _seed_approved(realdb, approved_at=_ago(hours=2))
    monkeypatch.setattr(settings, "erp_auto_send_sweep_batch_size", 1)

    first = await sweep.run_auto_send_sweep_once()

    assert first.invoices_sent == 1
    assert dispatched == [(older, None)]
    assert await _status(realdb, newer) == InvoiceStatus.approved

    second = await sweep.run_auto_send_sweep_once()

    assert second.invoices_sent == 1
    assert dispatched == [(older, None), (newer, None)]


# ---------------------------------------------------------------------------
# off by default, and registered
# ---------------------------------------------------------------------------


async def test_the_sweep_does_nothing_when_off(monkeypatch):
    monkeypatch.setattr(settings, "erp_auto_send_sweep_enabled", False)

    result = await sweep.run_auto_send_sweep_once()

    assert result == sweep.AutoSendSweepResult()


def test_the_sweep_defaults_off_and_is_registered_with_the_health_report():
    from app.services.sweep_health import SWEEP_ENABLED_FLAGS, SWEEP_ERP_AUTO_SEND

    assert Settings.model_fields["erp_auto_send_sweep_enabled"].default is False
    assert SWEEP_ENABLED_FLAGS[SWEEP_ERP_AUTO_SEND] == "erp_auto_send_sweep_enabled"


# ---------------------------------------------------------------------------
# a directly configured ERP's `configured_at` fences the recovery (§428)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("configured_ago", "expect_sent"),
    [(timedelta(minutes=5), False), (timedelta(hours=2), True)],
    ids=["approved-before-the-erp-was-saved", "approved-after-it"],
)
async def test_an_approval_before_a_direct_erp_was_configured_is_not_recovered(
    realdb, dispatched, configured_ago, expect_sent
):
    """NetSuite and its kind record no OAuth connection; `PATCH /api/organization`
    stamps `configured_at` instead, and the sweep fences on it the same way."""
    configured_at = (datetime.now(UTC) - configured_ago).isoformat()
    await _write_erp(realdb, {**LIVE_ERP, "configured_at": configured_at})
    inv_id = await _seed_approved(realdb, approved_at=_ago(minutes=10))

    result = await sweep.run_auto_send_sweep_once()

    assert result.invoices_sent == (1 if expect_sent else 0)
    assert dispatched == ([(inv_id, None)] if expect_sent else [])


def test_the_fence_is_the_later_of_the_two_moments():
    early, late = _ago(hours=3), _ago(hours=1)
    both = {
        "erp": {"configured_at": late.isoformat(), "oauth": {"connected_at": early.isoformat()}}
    }
    assert sweep._connected_at(both) == late
    assert sweep._connected_at({"erp": {"configured_at": "not a time"}}) is None
    assert sweep._connected_at({"erp": "netsuite"}) is None
    assert sweep._connected_at(None) is None


# ---------------------------------------------------------------------------
# a push stranded at `sending_to_erp` (§428)
# ---------------------------------------------------------------------------


@pytest.fixture
def redriven(monkeypatch):
    calls: list[tuple[uuid.UUID, uuid.UUID | None, bool]] = []

    async def _record(invoice_id, org_id, actor_id, *, inline=False):
        calls.append((invoice_id, actor_id, inline))

    monkeypatch.setattr("app.services.erp_auto_send_sweep.dispatch_erp", _record)
    return calls


async def _seed_stranded(
    realdb, *, started_at: datetime, state_data: dict | None = None
) -> uuid.UUID:
    """An invoice committed at `sending_to_erp` at ``started_at`` whose job never
    ran: the transition's audit row, and nothing after it."""
    inv_id = await _seed_approved(realdb, approved_at=None, status=InvoiceStatus.sending_to_erp)
    if state_data is not None:
        async with realdb.sessionmaker(TENANT)() as s:
            inst = (
                await s.execute(
                    select(WorkflowInstance).where(WorkflowInstance.invoice_id == inv_id)
                )
            ).scalar_one()
            inst.state_data = state_data
            await s.commit()
    await _trail(realdb, inv_id, "invoice.erp_submitted", started_at, new_status="sending_to_erp")
    return inv_id


def _attempt_stamp(at: datetime) -> dict:
    from app.services.erp import (
        OUTCOME_UNKNOWN_AT_FINAL_KEY,
        OUTCOME_UNKNOWN_AT_KEY,
        OUTCOME_UNKNOWN_KEY,
    )

    return {
        "erp_retries": 0,
        OUTCOME_UNKNOWN_KEY: True,
        OUTCOME_UNKNOWN_AT_KEY: at.isoformat(),
        OUTCOME_UNKNOWN_AT_FINAL_KEY: False,
    }


async def test_a_push_stranded_before_its_dispatch_is_re_driven(realdb, redriven):
    await _write_erp(realdb, LIVE_ERP)
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))

    result = await sweep.run_auto_send_sweep_once()

    assert result.pushes_redriven == 1
    assert redriven == [(inv_id, None, True)]
    # The re-drive itself writes nothing: the push's own outcome rows do.
    assert await _status(realdb, inv_id) == InvoiceStatus.sending_to_erp
    assert await _audit(realdb, inv_id, "invoice.erp_failed") == []


async def test_a_stamp_from_an_earlier_push_is_not_an_attempt_of_this_one(realdb, redriven):
    await _write_erp(realdb, LIVE_ERP)
    inv_id = await _seed_stranded(
        realdb, started_at=_ago(minutes=10), state_data=_attempt_stamp(_ago(days=3))
    )

    result = await sweep.run_auto_send_sweep_once()

    assert result.pushes_redriven == 1
    assert redriven == [(inv_id, None, True)]


@pytest.mark.parametrize("trail", ["too-fresh", "answered"])
async def test_a_push_still_in_its_own_hands_is_left_alone(realdb, redriven, trail):
    await _write_erp(realdb, LIVE_ERP)
    if trail == "too-fresh":
        inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=2))
    else:
        inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))
        await _trail(realdb, inv_id, "invoice.erp_confirmed", _ago(minutes=9))

    result = await sweep.run_auto_send_sweep_once()

    assert (result.pushes_redriven, result.pushes_interrupted) == (0, 0)
    assert redriven == []
    assert await _status(realdb, inv_id) == InvoiceStatus.sending_to_erp


async def test_an_attempt_inside_the_lookback_is_left_to_finish(realdb, redriven):
    """An attempt began (its stamp is committed before the adapter call) and
    nothing ended it: it may still be running, or be redelivered. Never
    re-driven beside it."""
    await _write_erp(realdb, LIVE_ERP)
    inv_id = await _seed_stranded(
        realdb, started_at=_ago(minutes=30), state_data=_attempt_stamp(_ago(minutes=29))
    )

    result = await sweep.run_auto_send_sweep_once()

    assert (result.pushes_redriven, result.pushes_interrupted) == (0, 0)
    assert redriven == []
    assert await _status(realdb, inv_id) == InvoiceStatus.sending_to_erp


@pytest.mark.parametrize(
    "case",
    ["no-attempt-past-the-lookback", "attempt-past-the-lookback", "before-the-erp-was-saved"],
)
async def test_a_stranded_push_outside_the_window_fails_as_interrupted(realdb, redriven, case):
    """Never pushed on nobody's say-so: landed at `failed`, coded, where a
    person can retry it, and flagged when an attempt may have left the bill."""
    from app.services.erp import ERP_PUSH_INTERRUPTED

    if case == "before-the-erp-was-saved":
        await _write_erp(realdb, {**LIVE_ERP, "configured_at": _ago(minutes=5).isoformat()})
        inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))
    elif case == "no-attempt-past-the-lookback":
        await _write_erp(realdb, LIVE_ERP)
        inv_id = await _seed_stranded(realdb, started_at=_ago(hours=30))
    else:
        await _write_erp(realdb, LIVE_ERP)
        inv_id = await _seed_stranded(
            realdb, started_at=_ago(hours=30), state_data=_attempt_stamp(_ago(hours=29))
        )

    result = await sweep.run_auto_send_sweep_once()

    assert result.pushes_interrupted == 1
    assert redriven == []
    assert await _status(realdb, inv_id) == InvoiceStatus.failed
    (row,) = await _audit(realdb, inv_id, "invoice.erp_failed")
    assert row.actor_id is None
    assert row.details["refusal"]["code"] == ERP_PUSH_INTERRUPTED
    attempted = case == "attempt-past-the-lookback"
    assert row.details["refusal"]["params"] == ({"possibly_posted": True} if attempted else {})

    # Answered: the next tick leaves it.
    again = await sweep.run_auto_send_sweep_once()
    assert (again.pushes_redriven, again.pushes_interrupted) == (0, 0)


async def test_a_re_driven_push_lands_through_send_to_erp_internal(realdb, monkeypatch):
    """The re-drive reaches the one push path, which gates on `sending_to_erp`
    and confirms the bill once; the next tick finds nothing left to do.

    The dispatcher's hand-off is replaced by what `erp_dispatch._run_local`
    does once it has a tenant session (its own engines are built from the
    global settings, which the harness's per-slot databases are not), as
    `test_erp_export_blocking_exceptions._push` does."""
    from unittest.mock import AsyncMock

    from app.services.erp import send_to_erp_internal

    call = AsyncMock(return_value="NS-BILL-1")
    monkeypatch.setattr("app.services.erp._call_erp", call)
    handed: list[tuple] = []

    async def _run(invoice_id, org_id, actor_id, *, inline=False):
        handed.append((invoice_id, actor_id, inline))
        async with realdb.sessionmaker(TENANT)() as s:
            inv = await s.get(Invoice, invoice_id)
            await send_to_erp_internal(s, inv, actor_id=actor_id, erp_config=LIVE_ERP)

    monkeypatch.setattr("app.services.erp_auto_send_sweep.dispatch_erp", _run)
    await _write_erp(realdb, LIVE_ERP)
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))

    first = await sweep.run_auto_send_sweep_once()
    second = await sweep.run_auto_send_sweep_once()

    assert first.pushes_redriven == 1
    assert second.pushes_redriven == 0
    assert handed == [(inv_id, None, True)]
    call.assert_awaited_once()
    assert await _status(realdb, inv_id) == InvoiceStatus.done
    assert len(await _audit(realdb, inv_id, "invoice.erp_confirmed")) == 1


async def test_a_push_sleeping_between_attempts_is_not_re_driven(realdb, redriven, monkeypatch):
    """The first attempt ends `not_posted` with nothing earlier unknown, so
    `_call_erp` drops the outcome-unknown stamp; the job then sleeps before its
    second attempt. Run the sweep inside that sleep: the push must read as
    attempted (the never-cleared attempt stamp, and `erp_retries` = 1) and be
    left to its own job, never re-driven beside it (round-13 amendment, §428)."""
    from app.services import erp as erp_service
    from app.services.erp import (
        ATTEMPT_STARTED_AT_KEY,
        OUTCOME_UNKNOWN_AT_KEY,
        send_to_erp_internal,
    )
    from app.services.erp_adapters.base import ErpPostResult

    class _Adapter:
        calls = 0

        async def post_invoice(self, payload):
            _Adapter.calls += 1
            if _Adapter.calls == 1:
                result = ErpPostResult(success=False, message="HTTP 503", retryable=True)
                result.not_posted = True
                return result
            return ErpPostResult(success=True, erp_document_id="NS-BILL-9")

    monkeypatch.setattr(erp_service, "get_erp_adapter", lambda config: _Adapter())

    mid_backoff: list = []

    async def _sweep_during_backoff(_seconds):
        async with realdb.sessionmaker(TENANT)() as s:
            inst = (
                await s.execute(
                    select(WorkflowInstance).where(WorkflowInstance.invoice_id == inv_id)
                )
            ).scalar_one()
            mid_backoff.append(dict(inst.state_data))
        mid_backoff.append(await sweep.run_auto_send_sweep_once())

    monkeypatch.setattr(erp_service.asyncio, "sleep", _sweep_during_backoff)
    await _write_erp(realdb, LIVE_ERP)
    # The job runs late: its push entered `sending_to_erp` past the delay.
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))

    async with realdb.sessionmaker(TENANT)() as s:
        inv = await s.get(Invoice, inv_id)
        await send_to_erp_internal(s, inv, actor_id=None, erp_config=MOCK_ERP)

    state, result = mid_backoff
    # The condition the old reading mistook for "no attempt".
    assert OUTCOME_UNKNOWN_AT_KEY not in state
    assert state["erp_retries"] == 1
    assert ATTEMPT_STARTED_AT_KEY in state
    assert (result.pushes_redriven, result.pushes_interrupted) == (0, 0)
    assert redriven == []
    # The job's own second attempt lands the push, once.
    assert _Adapter.calls == 2
    assert await _status(realdb, inv_id) == InvoiceStatus.done
    assert len(await _audit(realdb, inv_id, "invoice.erp_confirmed")) == 1


def test_a_retry_count_is_an_attempt_even_with_no_stamp():
    """A row from before the attempt stamp existed, mid-backoff: `erp_retries`
    alone proves an attempt of this push ended (every push resets it to 0), and
    it is dated at the push's entry so the lookback still releases it."""
    started = _ago(minutes=10)
    assert sweep._attempt_started_at({"erp_retries": 1}, started) == started
    assert sweep._attempt_started_at({"erp_retries": "garbled"}, started) == started
    assert sweep._attempt_started_at({"erp_retries": 0}, started) is None
    assert sweep._attempt_started_at({}, started) is None


async def _seed_untrailed(realdb, *, state_data: dict | None = None) -> uuid.UUID:
    """An invoice at `sending_to_erp` with NO audit row recording that entry
    (`audit_log` is append-only, so the trail is never written rather than
    deleted: a Lambda-shipped row that never landed)."""
    inv_id = await _seed_approved(realdb, approved_at=None, status=InvoiceStatus.sending_to_erp)
    if state_data is not None:
        async with realdb.sessionmaker(TENANT)() as s:
            inst = (
                await s.execute(
                    select(WorkflowInstance).where(WorkflowInstance.invoice_id == inv_id)
                )
            ).scalar_one()
            inst.state_data = state_data
            await s.commit()
    return inv_id


async def _age_invoice_row(realdb, inv_id, at: datetime) -> None:
    from sqlalchemy import update

    async with realdb.sessionmaker(TENANT)() as s:
        await s.execute(update(Invoice).where(Invoice.id == inv_id).values(updated_at=at))
        await s.commit()


async def test_a_stranded_push_with_no_entry_row_fails_closed(realdb, redriven):
    """No audit row records the entry into `sending_to_erp`: the sweep cannot
    tell this push's attempts from an earlier one's, so it never re-drives it.
    It lands at `failed` coded `erp_push_interrupted` for a person (round-13
    amendment, §428), where it used to be dropped from the sweep for ever."""
    from app.services.erp import ERP_PUSH_INTERRUPTED

    await _write_erp(realdb, LIVE_ERP)
    inv_id = await _seed_untrailed(realdb)
    await _age_invoice_row(realdb, inv_id, _ago(minutes=10))

    result = await sweep.run_auto_send_sweep_once()

    assert (result.pushes_redriven, result.pushes_interrupted) == (0, 1)
    assert redriven == []
    assert await _status(realdb, inv_id) == InvoiceStatus.failed
    (row,) = await _audit(realdb, inv_id, "invoice.erp_failed")
    assert row.details["refusal"]["code"] == ERP_PUSH_INTERRUPTED


@pytest.mark.parametrize("case", ["row-touched-inside-the-delay", "attempt-stamped-recently"])
async def test_a_stranded_push_with_no_entry_row_is_left_while_it_may_be_live(
    realdb, redriven, case
):
    """Not failed under a push that may still be running: the invoice row was
    written inside the delay (a Lambda-shipped audit row may not have landed
    yet), or an attempt stamp inside the lookback says one began."""
    from app.services.erp import ATTEMPT_STARTED_AT_KEY

    await _write_erp(realdb, LIVE_ERP)
    if case == "row-touched-inside-the-delay":
        inv_id = await _seed_untrailed(realdb)
        await _age_invoice_row(realdb, inv_id, _ago(seconds=30))
    else:
        inv_id = await _seed_untrailed(
            realdb,
            state_data={"erp_retries": 1, ATTEMPT_STARTED_AT_KEY: _ago(minutes=9).isoformat()},
        )
        await _age_invoice_row(realdb, inv_id, _ago(minutes=10))

    result = await sweep.run_auto_send_sweep_once()

    assert (result.pushes_redriven, result.pushes_interrupted) == (0, 0)
    assert redriven == []
    assert await _status(realdb, inv_id) == InvoiceStatus.sending_to_erp


# ---------------------------------------------------------------------------
# the re-drive claim (decisions §805)
# ---------------------------------------------------------------------------


async def _wait_for_lock_waiters(realdb, n: int, *, timeout: float = 15.0) -> bool:
    """True once Postgres reports at least ``n`` other backends on the tenant
    database waiting on a lock: the server's own wait state, not a sleep."""
    import asyncio

    from sqlalchemy import text

    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        async with realdb.sessionmaker(TENANT)() as s:
            waiting = (
                await s.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE datname = current_database() "
                        "AND pid <> pg_backend_pid() "
                        "AND wait_event_type = 'Lock'"
                    )
                )
            ).scalar_one()
        if waiting >= n:
            return True
        await asyncio.sleep(0.05)
    return False


async def _state(realdb, inv_id) -> dict:
    async with realdb.sessionmaker(TENANT)() as s:
        inst = (
            await s.execute(select(WorkflowInstance).where(WorkflowInstance.invoice_id == inv_id))
        ).scalar_one()
        return dict(inst.state_data or {})


async def test_two_replicas_re_driving_one_push_dispatch_it_once(realdb, redriven):
    """Both replicas select the stranded push and queue on its row lock. The
    first decides, claims and dispatches; the second, given the lock, reads the
    claim and leaves the push. Before §805 the decision was released unclaimed
    and both reached `adapter.post_invoice`."""
    import asyncio

    await _write_erp(realdb, LIVE_ERP)
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))

    async with realdb.sessionmaker(TENANT)() as held:
        await held.execute(select(Invoice).where(Invoice.id == inv_id).with_for_update())
        first = asyncio.create_task(sweep.run_auto_send_sweep_once())
        second = asyncio.create_task(sweep.run_auto_send_sweep_once())
        assert await _wait_for_lock_waiters(realdb, 2), "both re-drives never queued on the row"
        await held.rollback()
    results = await asyncio.wait_for(asyncio.gather(first, second), timeout=30)

    assert redriven == [(inv_id, None, True)]
    assert sum(r.pushes_redriven for r in results) == 1
    assert sum(r.pushes_interrupted for r in results) == 0
    assert sweep.REDRIVE_CLAIMED_AT_KEY in await _state(realdb, inv_id)


@pytest.mark.parametrize("age", [timedelta(minutes=1), timedelta(minutes=9)])
async def test_a_claim_of_this_push_is_left_alone(realdb, redriven, age):
    """However old, inside the lookback: a dispatch can take long to reach its
    first attempt stamp (the export gate, ERP reference lookups), so no
    shorter lease could tell a slow dispatch from a dead one (§805)."""
    await _write_erp(realdb, LIVE_ERP)
    inv_id = await _seed_stranded(
        realdb,
        started_at=_ago(minutes=10),
        state_data={sweep.REDRIVE_CLAIMED_AT_KEY: (datetime.now(UTC) - age).isoformat()},
    )

    result = await sweep.run_auto_send_sweep_once()

    assert (result.pushes_redriven, result.pushes_interrupted) == (0, 0)
    assert redriven == []
    assert await _status(realdb, inv_id) == InvoiceStatus.sending_to_erp


async def test_an_earlier_push_s_claim_does_not_hold_this_one(realdb, redriven):
    """The key is never cleared: a claim from before this push's entry into
    `sending_to_erp` was an earlier push's. Re-driven, and claimed afresh."""
    await _write_erp(realdb, LIVE_ERP)
    old = _ago(hours=2)
    inv_id = await _seed_stranded(
        realdb,
        started_at=_ago(minutes=30),
        state_data={sweep.REDRIVE_CLAIMED_AT_KEY: old.isoformat()},
    )

    result = await sweep.run_auto_send_sweep_once()

    assert result.pushes_redriven == 1
    assert redriven == [(inv_id, None, True)]
    renewed = datetime.fromisoformat((await _state(realdb, inv_id))[sweep.REDRIVE_CLAIMED_AT_KEY])
    assert renewed > old


async def test_a_claimed_push_past_the_lookback_fails_not_possibly_posted(realdb, redriven):
    """A re-drive whose dispatch died before any attempt is never re-driven
    again; the lookback lands it at `failed` for a person, and since no attempt
    was stamped it is not reported possibly posted."""
    from app.services.erp import ERP_PUSH_INTERRUPTED

    await _write_erp(realdb, LIVE_ERP)
    inv_id = await _seed_stranded(
        realdb,
        started_at=_ago(hours=30),
        state_data={sweep.REDRIVE_CLAIMED_AT_KEY: _ago(hours=29).isoformat()},
    )

    result = await sweep.run_auto_send_sweep_once()

    assert (result.pushes_redriven, result.pushes_interrupted) == (0, 1)
    assert redriven == []
    (row,) = await _audit(realdb, inv_id, "invoice.erp_failed")
    assert row.details["refusal"]["code"] == ERP_PUSH_INTERRUPTED
    assert row.details["refusal"]["params"] == {}


async def test_a_dispatch_that_dies_leaves_a_claim_the_next_tick_respects(realdb, monkeypatch):
    """The claim is committed before the dispatch: a dispatch that raises
    counts as a failure, the next tick does not dispatch again, and the push
    stays at `sending_to_erp` until the lookback fails it."""
    calls: list[uuid.UUID] = []

    async def _dies(invoice_id, org_id, actor_id, *, inline=False):
        calls.append(invoice_id)
        raise RuntimeError("worker died")

    monkeypatch.setattr("app.services.erp_auto_send_sweep.dispatch_erp", _dies)
    await _write_erp(realdb, LIVE_ERP)
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))

    first = await sweep.run_auto_send_sweep_once()
    second = await sweep.run_auto_send_sweep_once()

    assert first.invoice_failures == 1
    assert (second.pushes_redriven, second.invoice_failures) == (0, 0)
    assert calls == [inv_id]
    assert await _status(realdb, inv_id) == InvoiceStatus.sending_to_erp
    assert sweep.REDRIVE_CLAIMED_AT_KEY in await _state(realdb, inv_id)


async def test_a_stranded_push_with_no_workflow_instance_is_never_re_driven(realdb, redriven):
    """Without an instance there is nowhere to record the claim (nor, in
    `_call_erp`, an attempt), so a second replica could not see the first's:
    landed at `failed` for a person instead (§805)."""
    from sqlalchemy import delete

    from app.services.erp import ERP_PUSH_INTERRUPTED

    await _write_erp(realdb, LIVE_ERP)
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))
    async with realdb.sessionmaker(TENANT)() as s:
        await s.execute(delete(WorkflowInstance).where(WorkflowInstance.invoice_id == inv_id))
        await s.commit()

    result = await sweep.run_auto_send_sweep_once()

    assert (result.pushes_redriven, result.pushes_interrupted) == (0, 1)
    assert redriven == []
    (row,) = await _audit(realdb, inv_id, "invoice.erp_failed")
    assert row.details["refusal"]["code"] == ERP_PUSH_INTERRUPTED


# ---------------------------------------------------------------------------
# The push's own claim (decisions §812): a re-drive beside a living job.
# ---------------------------------------------------------------------------


class _GatedAdapter:
    """An ERP adapter whose FIRST ``post_invoice`` waits on ``release``, so a
    second job can run while the first is mid-call; later calls answer at once.
    Each success says the adapter created that bill (``own``), unless told it
    adopted one it found."""

    def __init__(self, *, own: bool = True) -> None:
        import asyncio

        self.calls = 0
        self.own = own
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def post_invoice(self, payload):
        from app.services.erp_adapters.base import ErpPostResult

        self.calls += 1
        if self.calls == 1:
            self.entered.set()
            await self.release.wait()
        return ErpPostResult(
            success=True,
            erp_document_id=f"NS-BILL-{self.calls}",
            erp_document_is_own=self.own,
            erp_document_fingerprint="fp-1" if self.own else None,
        )


async def _push(realdb, inv_id) -> None:
    """What `erp_dispatch._run_local` does once it has a tenant session."""
    from app.services.erp import send_to_erp_internal

    async with realdb.sessionmaker(TENANT)() as s:
        inv = await s.get(Invoice, inv_id)
        await send_to_erp_internal(s, inv, actor_id=None, erp_config=MOCK_ERP)


async def test_two_jobs_of_one_push_with_a_slow_pre_adapter_step_post_it_once(realdb, monkeypatch):
    """The first job passes its gate and sits in a slow step before the adapter
    (the export gate here), holding the row lock; the second queues on that
    lock. The first then commits its attempt and enters the adapter; the
    second, given the lock, finds the invoice still at `sending_to_erp`.
    Before §812 it passed the gate on that status alone and posted a second
    time; now it reads the first job's claim and leaves the push."""
    import asyncio

    from app.services import erp as erp_service

    adapter = _GatedAdapter()
    monkeypatch.setattr(erp_service, "get_erp_adapter", lambda config: adapter)
    slow = asyncio.Event()
    real_gate = erp_service.erp_export_refusal
    gate_calls = 0

    async def _slow_gate(db, invoice, **kwargs):
        nonlocal gate_calls
        gate_calls += 1
        if gate_calls == 1:
            await slow.wait()
        return await real_gate(db, invoice, **kwargs)

    monkeypatch.setattr(erp_service, "erp_export_refusal", _slow_gate)
    await _write_erp(realdb, MOCK_ERP)
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))

    first = asyncio.create_task(_push(realdb, inv_id))
    while gate_calls == 0:
        await asyncio.sleep(0.01)
    second = asyncio.create_task(_push(realdb, inv_id))
    assert await _wait_for_lock_waiters(realdb, 1), "the second job never queued on the row"
    slow.set()
    await asyncio.wait_for(adapter.entered.wait(), timeout=15)
    # The second job finishes while the first is still inside the adapter.
    await asyncio.wait_for(second, timeout=15)
    adapter.release.set()
    await asyncio.wait_for(first, timeout=15)

    assert adapter.calls == 1
    assert await _status(realdb, inv_id) == InvoiceStatus.done
    assert len(await _audit(realdb, inv_id, "invoice.erp_confirmed")) == 1
    assert erp_service.PUSH_OWNER_KEY in await _state(realdb, inv_id)


async def test_a_re_drive_beside_a_job_slow_to_start_posts_once(realdb, monkeypatch):
    """The local job of a push has not reached its gate after the whole delay
    (a busy loop, a slow credential unseal), so the sweep re-drives the push.
    The re-drive claims it and is mid-call when the original job arrives: the
    original reads the claim and leaves, and the bill is posted once (§812)."""
    import asyncio

    from app.services import erp as erp_service

    adapter = _GatedAdapter()
    monkeypatch.setattr(erp_service, "get_erp_adapter", lambda config: adapter)

    async def _run(invoice_id, org_id, actor_id, *, inline=False):
        await _push(realdb, invoice_id)

    monkeypatch.setattr("app.services.erp_auto_send_sweep.dispatch_erp", _run)
    await _write_erp(realdb, LIVE_ERP)
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))

    tick = asyncio.create_task(sweep.run_auto_send_sweep_once())
    await asyncio.wait_for(adapter.entered.wait(), timeout=15)
    await asyncio.wait_for(_push(realdb, inv_id), timeout=15)  # the original, late
    adapter.release.set()
    result = await asyncio.wait_for(tick, timeout=15)

    assert result.pushes_redriven == 1
    assert adapter.calls == 1
    assert len(await _audit(realdb, inv_id, "invoice.erp_confirmed")) == 1


async def test_a_job_that_dies_before_its_first_commit_is_still_re_driven(
    realdb, redriven, monkeypatch
):
    """A job that passed its gate and died before anything committed (here,
    cancelled in its pre-adapter step) leaves no claim: it was written in the
    transaction that died. The push reads as never attempted and the sweep
    re-drives it as before, rather than stranding it until the lookback (§812)."""
    import asyncio

    from app.services import erp as erp_service

    async def _dies(db, invoice, **kwargs):
        raise asyncio.CancelledError

    monkeypatch.setattr(erp_service, "erp_export_refusal", _dies)
    await _write_erp(realdb, LIVE_ERP)
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))
    with pytest.raises(asyncio.CancelledError):
        await _push(realdb, inv_id)
    assert erp_service.PUSH_OWNER_KEY not in await _state(realdb, inv_id)

    result = await sweep.run_auto_send_sweep_once()

    assert result.pushes_redriven == 1
    assert redriven == [(inv_id, None, True)]


async def test_a_new_push_drops_the_last_push_s_owner(realdb):
    """Every new push resets the budget and the owner with it: a claim names a
    job of one push, and the next push's job must not read it as another
    job's (§812)."""
    from app.services.erp import PUSH_CLAIMED_AT_KEY, PUSH_OWNER_KEY, reset_erp_push_budget

    await _write_erp(realdb, MOCK_ERP)
    inv_id = await _seed_stranded(
        realdb,
        started_at=_ago(minutes=10),
        state_data={
            "erp_retries": 3,
            PUSH_OWNER_KEY: "an-earlier-job",
            PUSH_CLAIMED_AT_KEY: _ago(days=1).isoformat(),
        },
    )
    async with realdb.sessionmaker(TENANT)() as s:
        await reset_erp_push_budget(s, inv_id)
        await s.commit()

    state = await _state(realdb, inv_id)
    assert PUSH_OWNER_KEY not in state and PUSH_CLAIMED_AT_KEY not in state
    assert state["erp_retries"] == 0


def test_a_claim_alone_reads_as_an_attempt():
    """A claim is committed only with an attempt today; read on its own it
    still keeps a second sender away, and an earlier push's is ignored (§812)."""
    from app.services.erp import PUSH_CLAIMED_AT_KEY

    started = _ago(minutes=10)
    claimed = _ago(minutes=5)
    assert sweep._attempt_started_at({PUSH_CLAIMED_AT_KEY: claimed.isoformat()}, started) == claimed
    assert (
        sweep._attempt_started_at({PUSH_CLAIMED_AT_KEY: _ago(hours=1).isoformat()}, started) is None
    )


async def _fail_unsealed(realdb, inv_id, owner=None) -> None:
    """What a dispatcher does when the org's ERP credentials cannot be opened."""
    from app.services.erp import fail_erp_send_without_credentials

    async with realdb.sessionmaker(TENANT)() as s:
        inv = await s.get(Invoice, inv_id)
        await fail_erp_send_without_credentials(s, inv, actor_id=None, owner=owner)


async def test_a_credentials_failure_beside_a_re_drive_leaves_the_claimed_push(realdb, monkeypatch):
    """The local job is slow unsealing credentials, so the sweep re-drives the
    push; the re-drive claims it and is inside the adapter when the original's
    unseal fails. Failing the push then let a person retry the `failed`
    invoice and a second job post a second bill while the first was still
    posting. The failure is the original's own only: it leaves a push another
    job claimed, and the re-drive lands it once (§812)."""
    import asyncio

    from app.services import erp as erp_service

    adapter = _GatedAdapter()
    monkeypatch.setattr(erp_service, "get_erp_adapter", lambda config: adapter)

    async def _run(invoice_id, org_id, actor_id, *, inline=False):
        await _push(realdb, invoice_id)

    monkeypatch.setattr("app.services.erp_auto_send_sweep.dispatch_erp", _run)
    await _write_erp(realdb, LIVE_ERP)
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))

    tick = asyncio.create_task(sweep.run_auto_send_sweep_once())
    await asyncio.wait_for(adapter.entered.wait(), timeout=15)
    await asyncio.wait_for(_fail_unsealed(realdb, inv_id), timeout=15)  # the original
    assert await _status(realdb, inv_id) == InvoiceStatus.sending_to_erp
    assert await _audit(realdb, inv_id, "invoice.erp_failed") == []
    adapter.release.set()
    await asyncio.wait_for(tick, timeout=15)

    assert adapter.calls == 1
    assert len(await _audit(realdb, inv_id, "invoice.erp_confirmed")) == 1


@pytest.mark.parametrize("claim", [None, "this-message"])
async def test_a_credentials_failure_fails_its_own_push(realdb, claim):
    """Unclaimed, or claimed by this same message (a redelivery), the push is
    the failing job's own and lands at `failed` as before (§812)."""
    from app.services.erp import PUSH_OWNER_KEY

    await _write_erp(realdb, MOCK_ERP)
    state = {"erp_retries": 1, PUSH_OWNER_KEY: claim} if claim else None
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10), state_data=state)

    await _fail_unsealed(realdb, inv_id, owner="this-message")

    assert await _status(realdb, inv_id) == InvoiceStatus.failed
    assert len(await _audit(realdb, inv_id, "invoice.erp_failed")) == 1


async def test_a_post_after_the_push_was_taken_away_writes_no_status(realdb, monkeypatch):
    """If a writer ever moves a claimed push while its job is inside the
    adapter, the job's outcome is written from the re-locked row, not its
    memory: the status that writer left stays, and the bill the ERP now holds
    is recorded on the trail rather than lost (§812)."""
    import asyncio

    from sqlalchemy import update

    from app.services import erp as erp_service

    adapter = _GatedAdapter()
    monkeypatch.setattr(erp_service, "get_erp_adapter", lambda config: adapter)
    await _write_erp(realdb, MOCK_ERP)
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))

    job = asyncio.create_task(_push(realdb, inv_id))
    await asyncio.wait_for(adapter.entered.wait(), timeout=15)
    async with realdb.sessionmaker(TENANT)() as s:
        await s.execute(
            update(Invoice).where(Invoice.id == inv_id).values(status=InvoiceStatus.failed)
        )
        await s.commit()
    adapter.release.set()
    await asyncio.wait_for(job, timeout=15)

    assert await _status(realdb, inv_id) == InvoiceStatus.failed
    assert await _audit(realdb, inv_id, "invoice.erp_confirmed") == []
    [row] = await _audit(realdb, inv_id, "invoice.erp_posted_after_lost_claim")
    assert row.details["erp_reference"] == "NS-BILL-1"
    # The bill is named to a person before anyone pays or retries (§812).
    [flag] = await _open_exceptions(realdb, inv_id)
    assert flag.exception_type == "payment_reconciliation"
    assert "NS-BILL-1" in flag.description
    # ...and recorded as this invoice's own, so the next attempt adopts it.
    state = await _state(realdb, inv_id)
    assert state[erp_service.ORPHAN_DOCUMENT_ID_KEY] == "NS-BILL-1"
    assert state[erp_service.ORPHAN_DOCUMENT_OWN_KEY] is True
    assert erp_service.possibly_posted(state)


async def _open_exceptions(realdb, inv_id) -> list:
    from app.models.exception import Exception as APException

    async with realdb.sessionmaker(TENANT)() as s:
        return list(
            (await s.execute(select(APException).where(APException.invoice_id == inv_id)))
            .scalars()
            .all()
        )


async def _invoice_row(realdb, inv_id) -> Invoice | None:
    async with realdb.sessionmaker(TENANT)() as s:
        return await s.get(Invoice, inv_id)


async def test_a_claim_taken_while_the_invoice_stays_sending_is_not_overwritten(
    realdb, monkeypatch
):
    """Another job takes the claim while this one is inside the adapter, and
    the invoice stays at `sending_to_erp`. This job's in-memory state still
    carries its own claim: flushed before the ownership check, it would write
    itself back as the owner, pass the check, confirm, and leave the other
    job to post a second bill (§812, amended in review). It confirms nothing,
    and the other job's claim survives."""
    import asyncio

    from app.services import erp as erp_service

    adapter = _GatedAdapter()
    monkeypatch.setattr(erp_service, "get_erp_adapter", lambda config: adapter)
    await _write_erp(realdb, MOCK_ERP)
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))

    job = asyncio.create_task(_push(realdb, inv_id))
    await asyncio.wait_for(adapter.entered.wait(), timeout=15)
    async with realdb.sessionmaker(TENANT)() as s:
        inst = (
            await s.execute(select(WorkflowInstance).where(WorkflowInstance.invoice_id == inv_id))
        ).scalar_one()
        inst.state_data = {**(inst.state_data or {}), erp_service.PUSH_OWNER_KEY: "job-b"}
        await s.commit()
    adapter.release.set()
    await asyncio.wait_for(job, timeout=15)

    assert await _status(realdb, inv_id) == InvoiceStatus.sending_to_erp
    assert await _audit(realdb, inv_id, "invoice.erp_confirmed") == []
    state = await _state(realdb, inv_id)
    assert state[erp_service.PUSH_OWNER_KEY] == "job-b"
    assert state[erp_service.ORPHAN_DOCUMENT_ID_KEY] == "NS-BILL-1"
    assert state[erp_service.ORPHAN_DOCUMENT_OWN_KEY] is True
    assert (await _invoice_row(realdb, inv_id)).erp_document_id is None
    assert len(await _audit(realdb, inv_id, "invoice.erp_posted_after_lost_claim")) == 1


async def test_a_lost_claim_keeps_the_failure_s_outcome_unknown(realdb, monkeypatch):
    """The push is failed under the job (as the recovery sweep fails an
    interrupted one), leaving the outcome unknown and a refusal code. The bill
    the job then gets back is merged in as the invoice's own orphan; nothing
    of the failure's state is replaced by the job's stale copy, so the invoice
    still reads as possibly posted and the bill is not posted twice (§405)."""
    import asyncio

    from app.services import erp as erp_service

    adapter = _GatedAdapter()
    monkeypatch.setattr(erp_service, "get_erp_adapter", lambda config: adapter)
    await _write_erp(realdb, MOCK_ERP)
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))

    job = asyncio.create_task(_push(realdb, inv_id))
    await asyncio.wait_for(adapter.entered.wait(), timeout=15)
    async with realdb.sessionmaker(TENANT)() as s:
        inv = await s.get(Invoice, inv_id)
        inv.status = InvoiceStatus.failed
        inst = (
            await s.execute(select(WorkflowInstance).where(WorkflowInstance.invoice_id == inv_id))
        ).scalar_one()
        inst.state_data = {
            **(inst.state_data or {}),
            erp_service.OUTCOME_UNKNOWN_KEY: True,
            erp_service.LAST_REFUSAL_CODE_KEY: "erp_push_interrupted",
        }
        await s.commit()
    adapter.release.set()
    await asyncio.wait_for(job, timeout=15)

    assert await _status(realdb, inv_id) == InvoiceStatus.failed
    state = await _state(realdb, inv_id)
    assert state[erp_service.OUTCOME_UNKNOWN_KEY] is True
    assert state[erp_service.LAST_REFUSAL_CODE_KEY] == "erp_push_interrupted"
    assert state[erp_service.ORPHAN_DOCUMENT_ID_KEY] == "NS-BILL-1"
    assert state[erp_service.ORPHAN_DOCUMENT_OWN_KEY] is True
    assert "erp_reference" not in state
    assert (await _invoice_row(realdb, inv_id)).erp_document_id is None
    [flag] = await _open_exceptions(realdb, inv_id)
    assert flag.exception_type == "payment_reconciliation"


async def test_a_bill_posted_for_an_invoice_deleted_meanwhile_is_still_on_the_trail(
    realdb, monkeypatch, caplog
):
    """The invoice is deleted while its job is inside the adapter. Nothing of
    the job's reaches a row that is gone (no StaleDataError on a flush, no
    broken session): the bill is on an audit row and an error log naming the
    reference, the only places left to find it (§812)."""
    import asyncio
    import logging

    from sqlalchemy import delete

    from app.models.workflow import WorkflowStep
    from app.services import erp as erp_service

    adapter = _GatedAdapter()
    monkeypatch.setattr(erp_service, "get_erp_adapter", lambda config: adapter)
    await _write_erp(realdb, MOCK_ERP)
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))

    job = asyncio.create_task(_push(realdb, inv_id))
    await asyncio.wait_for(adapter.entered.wait(), timeout=15)
    async with realdb.sessionmaker(TENANT)() as s:
        inst_ids = select(WorkflowInstance.id).where(WorkflowInstance.invoice_id == inv_id)
        await s.execute(delete(WorkflowStep).where(WorkflowStep.instance_id.in_(inst_ids)))
        await s.execute(delete(WorkflowInstance).where(WorkflowInstance.invoice_id == inv_id))
        await s.execute(delete(Invoice).where(Invoice.id == inv_id))
        await s.commit()
    with caplog.at_level(logging.ERROR, logger=erp_service.logger.name):
        adapter.release.set()
        await asyncio.wait_for(job, timeout=15)

    assert await _invoice_row(realdb, inv_id) is None
    [row] = await _audit(realdb, inv_id, "invoice.erp_posted_after_lost_claim")
    assert row.details["erp_reference"] == "NS-BILL-1"
    assert row.details["invoice_deleted"] is True
    assert any("NS-BILL-1" in r.getMessage() for r in caplog.records)


class _GatedFailingAdapter:
    """An ERP adapter whose first ``post_invoice`` waits on ``release`` and
    then fails with ``result``; any later call is counted and fails the same."""

    def __init__(self, result) -> None:
        import asyncio

        self.calls = 0
        self.result = result
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def post_invoice(self, payload):
        self.calls += 1
        if self.calls == 1:
            self.entered.set()
            await self.release.wait()
        return self.result


async def _take_claim(realdb, inv_id, owner: str, **extra) -> None:
    from app.services import erp as erp_service

    async with realdb.sessionmaker(TENANT)() as s:
        inst = (
            await s.execute(select(WorkflowInstance).where(WorkflowInstance.invoice_id == inv_id))
        ).scalar_one()
        inst.state_data = {**(inst.state_data or {}), erp_service.PUSH_OWNER_KEY: owner, **extra}
        await s.commit()


@pytest.mark.parametrize("retryable", [True, False])
async def test_a_failure_after_the_claim_was_taken_writes_only_its_bill(
    realdb, monkeypatch, retryable
):
    """Another job takes the claim while this one is inside the adapter, and
    the adapter then fails, retryably or finally, naming a bill it left. The
    failure was written from the job's memory: its counter and error over the
    other job's state (its claim included), and a final one moved the invoice
    to `failed` under the other job. Now nothing of the failure is written but
    the bill, merged in as the orphan; no transition, and no further attempt
    (§812, amended again in review)."""
    import asyncio

    from app.services import erp as erp_service
    from app.services.erp_adapters.base import ErpPostResult

    monkeypatch.setattr(erp_service, "BASE_DELAY_SECONDS", 0)
    adapter = _GatedFailingAdapter(
        ErpPostResult(
            success=False,
            retryable=retryable,
            message="ERP post failed",
            erp_document_id="NS-ORPHAN-1",
            erp_document_is_own=True,
        )
    )
    monkeypatch.setattr(erp_service, "get_erp_adapter", lambda config: adapter)
    await _write_erp(realdb, MOCK_ERP)
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))

    job = asyncio.create_task(_push(realdb, inv_id))
    await asyncio.wait_for(adapter.entered.wait(), timeout=15)
    await _take_claim(realdb, inv_id, "job-b", other_writer_key="kept")
    adapter.release.set()
    await asyncio.wait_for(job, timeout=15)

    assert adapter.calls == 1
    assert await _status(realdb, inv_id) == InvoiceStatus.sending_to_erp
    assert await _audit(realdb, inv_id, "invoice.erp_failed") == []
    state = await _state(realdb, inv_id)
    assert state[erp_service.PUSH_OWNER_KEY] == "job-b"
    assert state["other_writer_key"] == "kept"
    assert "last_error" not in state
    assert state.get("erp_retries", 0) == 0
    assert state[erp_service.ORPHAN_DOCUMENT_ID_KEY] == "NS-ORPHAN-1"
    assert state[erp_service.ORPHAN_DOCUMENT_OWN_KEY] is True
    assert erp_service.possibly_posted(state)
    # The bill is in front of a person too, not only in the orphan slot an
    # owner's later failure naming another bill can replace (§812).
    [flag] = await _open_exceptions(realdb, inv_id)
    assert flag.exception_type == "payment_reconciliation"
    assert flag.description_code == "exception.erp_posted_after_lost_claim"
    assert flag.description_params == {"erpRef": "NS-ORPHAN-1"}


async def test_a_failure_before_the_attempt_is_committed_still_fails_the_push(realdb):
    """A refusal before ``_call_erp``'s pre-call commit (a due date before the
    invoice date) still holds the gate's lock and an uncommitted claim; it is
    the job's own failure and lands at `failed` as before (§812)."""
    from datetime import date

    await _write_erp(realdb, MOCK_ERP)
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))
    async with realdb.sessionmaker(TENANT)() as s:
        inv = await s.get(Invoice, inv_id)
        inv.invoice_date = date(2026, 6, 10)
        inv.due_date = date(2026, 6, 1)
        await s.commit()

    await _push(realdb, inv_id)

    assert await _status(realdb, inv_id) == InvoiceStatus.failed
    [row] = await _audit(realdb, inv_id, "invoice.erp_failed")
    assert row.details["refusal"]["code"] == "invoice_due_before_date"


async def test_a_lost_claim_on_a_success_writes_no_confirmation_withdrawal(realdb, monkeypatch):
    """A person confirmed another bill as this invoice's; the push posts a
    different one, which withdraws the confirmation, but the claim was taken
    meanwhile. The held state that dropped the confirmation is discarded, and
    so is its withdrawal row: the confirmation still stands (§812, §588)."""
    import asyncio

    from app.services import erp as erp_service
    from app.services.erp_bill_confirm import (
        ACTION_INVOICE_ERP_BILL_CONFIRMATION_WITHDRAWN,
        CONFIRMED_BILL_KEY,
        confirmed_bill_id,
    )

    adapter = _GatedAdapter()
    monkeypatch.setattr(erp_service, "get_erp_adapter", lambda config: adapter)
    await _write_erp(realdb, MOCK_ERP)
    inv_id = await _seed_stranded(
        realdb,
        started_at=_ago(minutes=10),
        state_data={CONFIRMED_BILL_KEY: {"document_id": "CONFIRMED-1"}},
    )

    job = asyncio.create_task(_push(realdb, inv_id))
    await asyncio.wait_for(adapter.entered.wait(), timeout=15)
    await _take_claim(realdb, inv_id, "job-b")
    adapter.release.set()
    await asyncio.wait_for(job, timeout=15)

    assert await _audit(realdb, inv_id, ACTION_INVOICE_ERP_BILL_CONFIRMATION_WITHDRAWN) == []
    assert len(await _audit(realdb, inv_id, "invoice.erp_posted_after_lost_claim")) == 1
    state = await _state(realdb, inv_id)
    assert confirmed_bill_id(state) == "CONFIRMED-1"
    assert state[erp_service.PUSH_OWNER_KEY] == "job-b"


async def test_a_success_that_keeps_its_claim_writes_the_withdrawal(realdb, monkeypatch):
    """The same success with the claim still the job's: the held state is
    applied, and its withdrawal row with it (§588)."""
    from app.services import erp as erp_service
    from app.services.erp_bill_confirm import (
        ACTION_INVOICE_ERP_BILL_CONFIRMATION_WITHDRAWN,
        CONFIRMED_BILL_KEY,
        confirmed_bill_id,
    )

    adapter = _GatedAdapter()
    adapter.release.set()
    monkeypatch.setattr(erp_service, "get_erp_adapter", lambda config: adapter)
    await _write_erp(realdb, MOCK_ERP)
    inv_id = await _seed_stranded(
        realdb,
        started_at=_ago(minutes=10),
        state_data={CONFIRMED_BILL_KEY: {"document_id": "CONFIRMED-1"}},
    )

    await _push(realdb, inv_id)

    [row] = await _audit(realdb, inv_id, ACTION_INVOICE_ERP_BILL_CONFIRMATION_WITHDRAWN)
    assert row.details["erp_document_id"] == "CONFIRMED-1"
    assert confirmed_bill_id(await _state(realdb, inv_id)) is None


async def test_a_lost_success_that_adopted_a_found_bill_is_not_recorded_as_ours(
    realdb, monkeypatch
):
    """The adapter's success adopted a bill it found (Business Central's look-up,
    or a person's confirmation) rather than creating one, and the claim was
    lost meanwhile. The bill is merged in as the orphan but NOT as this
    invoice's own: marked ours, the next push would skip the shared-key
    refusal and adopt a bill a person never confirmed (§572, §587, §812)."""
    import asyncio

    from app.services import erp as erp_service

    adapter = _GatedAdapter(own=False)
    monkeypatch.setattr(erp_service, "get_erp_adapter", lambda config: adapter)
    await _write_erp(realdb, MOCK_ERP)
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))

    job = asyncio.create_task(_push(realdb, inv_id))
    await asyncio.wait_for(adapter.entered.wait(), timeout=15)
    await _take_claim(realdb, inv_id, "job-b")
    adapter.release.set()
    await asyncio.wait_for(job, timeout=15)

    state = await _state(realdb, inv_id)
    assert state[erp_service.ORPHAN_DOCUMENT_ID_KEY] == "NS-BILL-1"
    assert erp_service.ORPHAN_DOCUMENT_OWN_KEY not in state
    assert erp_service.ORPHAN_DOCUMENT_FINGERPRINT_KEY not in state
    assert erp_service.possibly_posted(state)
    [flag] = await _open_exceptions(realdb, inv_id)
    assert flag.exception_type == "payment_reconciliation"


async def test_a_raise_opening_the_lost_claim_exception_keeps_the_bill_and_its_trail(
    realdb, monkeypatch
):
    """Opening the exception raises after a lost claim. That is not the push's
    failure: the failure path would roll back the merged bill and its audit
    row. Both are committed, no failure is written over the other writer, and
    the raise reaches the job's caller (§812)."""
    import asyncio

    from app.services import erp as erp_service
    from app.services import exception_service

    async def _raising_create_exception(*args, **kwargs):
        raise RuntimeError("exception store down")

    monkeypatch.setattr(exception_service, "create_exception", _raising_create_exception)
    adapter = _GatedAdapter()
    monkeypatch.setattr(erp_service, "get_erp_adapter", lambda config: adapter)
    await _write_erp(realdb, MOCK_ERP)
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))

    job = asyncio.create_task(_push(realdb, inv_id))
    await asyncio.wait_for(adapter.entered.wait(), timeout=15)
    await _take_claim(realdb, inv_id, "job-b")
    adapter.release.set()
    with pytest.raises(RuntimeError, match="exception store down"):
        await asyncio.wait_for(job, timeout=15)

    assert adapter.calls == 1
    assert await _status(realdb, inv_id) == InvoiceStatus.sending_to_erp
    assert await _audit(realdb, inv_id, "invoice.erp_failed") == []
    assert len(await _audit(realdb, inv_id, "invoice.erp_posted_after_lost_claim")) == 1
    state = await _state(realdb, inv_id)
    assert state[erp_service.PUSH_OWNER_KEY] == "job-b"
    assert state[erp_service.ORPHAN_DOCUMENT_ID_KEY] == "NS-BILL-1"
    assert state[erp_service.ORPHAN_DOCUMENT_OWN_KEY] is True
    assert "last_error" not in state


class _TwoHolderAdapter:
    """Call 1 (job A) waits on ``release_a`` and posts ``NS-BILL-A``; call 2
    (job B) waits on ``release_b`` and fails retryably naming no bill; any later
    call records the orphan it was handed as its own and answers at once."""

    def __init__(self) -> None:
        import asyncio

        self.calls = 0
        self.entered_a = asyncio.Event()
        self.release_a = asyncio.Event()
        self.entered_b = asyncio.Event()
        self.release_b = asyncio.Event()
        self.handed_own_orphan: list[str | None] = []

    async def post_invoice(self, payload):
        from app.services.erp_adapters.base import ErpPostResult

        self.calls += 1
        if self.calls == 1:
            self.entered_a.set()
            await self.release_a.wait()
            return ErpPostResult(
                success=True,
                erp_document_id="NS-BILL-A",
                erp_document_is_own=True,
                erp_document_fingerprint="fp-a",
            )
        if self.calls == 2:
            self.entered_b.set()
            await self.release_b.wait()
            return ErpPostResult(success=False, retryable=True, message="ERP timed out")
        self.handed_own_orphan.append(payload.own_orphan_document_id)
        return ErpPostResult(
            success=True,
            erp_document_id=payload.own_orphan_document_id or "NS-BILL-NEW",
            erp_document_is_own=True,
        )


async def test_the_owner_s_write_back_keeps_a_bill_a_losing_job_merged_meanwhile(
    realdb, monkeypatch
):
    """Two holders of one push in turn. Job A is inside the adapter when the
    push is failed under it and a person retries; job B claims and commits
    its pre-call state. A then posts, loses the claim and merges its bill in as
    the invoice's own orphan. B's call then fails: it still owns the push, and
    wrote back the state it built before A's bill existed, dropping the orphan,
    so the next attempt found that bill as someone else's (or posted again).
    B's write-back is rebased onto the committed row: the orphan stays, and
    B's retry adopts it (§812, amended a fourth time)."""
    import asyncio

    from app.services import erp as erp_service

    monkeypatch.setattr(erp_service, "BASE_DELAY_SECONDS", 0)
    adapter = _TwoHolderAdapter()
    monkeypatch.setattr(erp_service, "get_erp_adapter", lambda config: adapter)
    await _write_erp(realdb, MOCK_ERP)
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))

    job_a = asyncio.create_task(_push(realdb, inv_id))
    await asyncio.wait_for(adapter.entered_a.wait(), timeout=15)
    # The sweep fails the push past its lookback; a person retries it, which
    # drops A's claim with the budget (as `retry_erp` does).
    async with realdb.sessionmaker(TENANT)() as s:
        inv = await s.get(Invoice, inv_id)
        inv.status = InvoiceStatus.sending_to_erp
        await erp_service.reset_erp_push_budget(s, inv_id)
        await s.commit()
    job_b = asyncio.create_task(_push(realdb, inv_id))
    await asyncio.wait_for(adapter.entered_b.wait(), timeout=15)

    adapter.release_a.set()
    await asyncio.wait_for(job_a, timeout=15)
    merged = await _state(realdb, inv_id)
    assert merged[erp_service.ORPHAN_DOCUMENT_ID_KEY] == "NS-BILL-A"
    assert merged[erp_service.ORPHAN_DOCUMENT_OWN_KEY] is True

    adapter.release_b.set()
    await asyncio.wait_for(job_b, timeout=15)

    assert adapter.calls == 3
    assert adapter.handed_own_orphan == ["NS-BILL-A"]
    assert await _status(realdb, inv_id) == InvoiceStatus.done
    state = await _state(realdb, inv_id)
    assert state["erp_reference"] == "NS-BILL-A"
    assert erp_service.ORPHAN_DOCUMENT_ID_KEY not in state
    assert len(await _audit(realdb, inv_id, "invoice.erp_posted_after_lost_claim")) == 1


# ---------------------------------------------------------------------------
# A raise after the push adopted its outcome (decisions §815).
# ---------------------------------------------------------------------------


class _AdoptingAdapter:
    """Posts ``NS-BILL-1`` (made by this push) on the first call; any later
    call records the own orphan it was handed and adopts it, as an adapter's
    idempotency lookup does."""

    def __init__(
        self, *, own: bool = True, number_only: bool = False, unnamed: bool = False
    ) -> None:
        self.calls = 0
        self.own = own
        self.number_only = number_only
        self.unnamed = unnamed
        self.handed_own_orphan: list[str | None] = []
        self.handed_confirmed: list[str | None] = []

    async def post_invoice(self, payload):
        from app.services.erp_adapters.base import ErpPostResult

        self.calls += 1
        self.handed_confirmed.append(payload.confirmed_bill_id)
        if self.calls > 1:
            self.handed_own_orphan.append(payload.own_orphan_document_id)
        if self.number_only:
            # A success naming the bill by its number alone (no id the ERP
            # can be addressed by).
            return ErpPostResult(success=True, erp_document_number="BILL-42")
        if self.unnamed:
            # A success naming no bill at all: its reference is "UNKNOWN".
            return ErpPostResult(success=True)
        return ErpPostResult(
            success=True,
            erp_document_id=payload.own_orphan_document_id or "NS-BILL-1",
            erp_document_is_own=self.own,
            erp_document_fingerprint="fp-1" if self.own else None,
        )


def _raise_once_on_call(monkeypatch, name: str, nth: int) -> list[int]:
    """Make ``services.erp.<name>`` raise on its ``nth`` call (once), and
    delegate every other call to the real one."""
    from app.services import erp as erp_service

    real = getattr(erp_service, name)
    calls = [0]

    async def _wrapped(*args, **kwargs):
        calls[0] += 1
        if calls[0] == nth:
            raise RuntimeError(f"{name} broke")
        return await real(*args, **kwargs)

    monkeypatch.setattr(erp_service, name, _wrapped)
    return calls


async def _instance(realdb, inv_id) -> WorkflowInstance:
    async with realdb.sessionmaker(TENANT)() as s:
        return (
            await s.execute(select(WorkflowInstance).where(WorkflowInstance.invoice_id == inv_id))
        ).scalar_one()


@pytest.mark.parametrize(
    "raising, nth",
    [("transition_invoice", 2), ("complete_workflow", 1)],
    ids=["second_transition", "complete_workflow"],
)
async def test_a_raise_after_the_outcome_was_adopted_is_retried_into_the_bill(
    realdb, monkeypatch, raising, nth
):
    """The adapter posts and the job adopts the outcome; then the second
    transition (`sent_to_erp` → `done`) or `complete_workflow` raises. That
    fell into the retry branch, which committed `sent_to_erp`, the bill and
    the error together, and the next attempt's gate found the invoice off
    `sending_to_erp`: a half-landed success, its workflow never completed.
    Now it is rolled back with only the bill kept as the invoice's own orphan,
    the retry adopts that bill (no second post), and the transitions run once
    (§815)."""
    from app.services import erp as erp_service

    monkeypatch.setattr(erp_service, "BASE_DELAY_SECONDS", 0)
    monkeypatch.setattr(settings, "erp_status_sync_enabled", False)
    adapter = _AdoptingAdapter()
    monkeypatch.setattr(erp_service, "get_erp_adapter", lambda config: adapter)
    _raise_once_on_call(monkeypatch, raising, nth)
    await _write_erp(realdb, MOCK_ERP)
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))

    await _push(realdb, inv_id)

    assert adapter.calls == 2
    assert adapter.handed_own_orphan == ["NS-BILL-1"]
    assert await _status(realdb, inv_id) == InvoiceStatus.done
    # The rolled-back attempt's transitions left no trail: one confirmation.
    assert len(await _audit(realdb, inv_id, "invoice.erp_confirmed")) == 1
    assert len(await _audit(realdb, inv_id, "invoice.completed")) == 1
    assert await _audit(realdb, inv_id, "invoice.erp_failed") == []
    inst = await _instance(realdb, inv_id)
    assert inst.state == "completed"
    state = dict(inst.state_data or {})
    assert state["erp_reference"] == "NS-BILL-1"
    assert state["erp_retries"] == 2
    # The raise is named by its type alone: its text never reaches the state.
    assert state["last_error"] == "ERP push posted but did not land: RuntimeError"
    assert erp_service.ORPHAN_DOCUMENT_ID_KEY not in state
    assert (await _invoice_row(realdb, inv_id)).erp_document_id == "NS-BILL-1"
    # The job kept its claim: nothing for a person to reconcile.
    assert await _open_exceptions(realdb, inv_id) == []


async def test_a_raise_after_adoption_on_the_last_attempt_fails_holding_the_bill(
    realdb, monkeypatch
):
    """On the push's last attempt the same raise is a final failure. It was
    written as `sent_to_erp → failed` over the adopted bill; now the push
    fails from `sending_to_erp` with the bill as its own orphan (possibly
    posted), and a person's retry adopts that bill instead of posting another
    (§815)."""
    from app.services import erp as erp_service

    monkeypatch.setattr(settings, "erp_status_sync_enabled", False)
    adapter = _AdoptingAdapter()
    monkeypatch.setattr(erp_service, "get_erp_adapter", lambda config: adapter)
    _raise_once_on_call(monkeypatch, "transition_invoice", 2)
    await _write_erp(realdb, MOCK_ERP)
    inv_id = await _seed_stranded(
        realdb,
        started_at=_ago(minutes=10),
        state_data={"erp_retries": erp_service.MAX_RETRIES - 1},
    )

    await _push(realdb, inv_id)

    assert adapter.calls == 1
    assert await _status(realdb, inv_id) == InvoiceStatus.failed
    assert await _audit(realdb, inv_id, "invoice.erp_confirmed") == []
    [failed] = await _audit(realdb, inv_id, "invoice.erp_failed")
    # The raise's type, never its text (a DBAPIError's carries SQL and
    # parameters) on the append-only row.
    assert failed.details["error"] == "ERP push posted but did not land: RuntimeError"
    assert "broke" not in str(failed.details)
    inst = await _instance(realdb, inv_id)
    assert inst.state == "failed"
    state = dict(inst.state_data or {})
    assert "erp_reference" not in state
    assert state[erp_service.ORPHAN_DOCUMENT_ID_KEY] == "NS-BILL-1"
    assert state[erp_service.ORPHAN_DOCUMENT_OWN_KEY] is True
    assert state[erp_service.ORPHAN_DOCUMENT_FINGERPRINT_KEY] == "fp-1"
    # The attempt ended with the bill sent: the unknown-outcome stamp is final.
    assert state[erp_service.OUTCOME_UNKNOWN_AT_FINAL_KEY] is True
    assert erp_service.possibly_posted(state)
    assert failed.details["erp_document_id"] == "NS-BILL-1"
    assert failed.details["possibly_posted"] is True
    assert (await _invoice_row(realdb, inv_id)).erp_document_id is None

    # A person retries: the push adopts the bill it left and lands once.
    async with realdb.sessionmaker(TENANT)() as s:
        inv = await s.get(Invoice, inv_id)
        inv.status = InvoiceStatus.sending_to_erp
        await erp_service.reset_erp_push_budget(s, inv_id)
        await s.commit()
    await _push(realdb, inv_id)

    assert adapter.handed_own_orphan == ["NS-BILL-1"]
    assert await _status(realdb, inv_id) == InvoiceStatus.done
    assert len(await _audit(realdb, inv_id, "invoice.erp_confirmed")) == 1


async def test_a_raise_after_adoption_that_then_finds_its_claim_lost_records_only_the_bill(
    realdb, monkeypatch
):
    """The second transition raises after adoption, and another job takes the
    claim between the rollback and the re-lock. Nothing of this job's is
    written over the new owner's state: the bill is merged as the orphan, the
    lost-claim exception names it, and the job makes no further attempt
    (§815, §812)."""
    from app.services import erp as erp_service

    monkeypatch.setattr(erp_service, "BASE_DELAY_SECONDS", 0)
    monkeypatch.setattr(settings, "erp_status_sync_enabled", False)
    adapter = _AdoptingAdapter()
    monkeypatch.setattr(erp_service, "get_erp_adapter", lambda config: adapter)
    _raise_once_on_call(monkeypatch, "transition_invoice", 2)
    await _write_erp(realdb, MOCK_ERP)
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))

    real_still_own = erp_service._still_own_push
    checks = [0]

    async def _taken_before_the_second_check(db, invoice, instance, owner):
        checks[0] += 1
        if checks[0] == 2:
            # After the unwind's rollback: this job holds no lock now.
            await _take_claim(realdb, inv_id, "job-b", other_writer_key="kept")
        return await real_still_own(db, invoice, instance, owner)

    monkeypatch.setattr(erp_service, "_still_own_push", _taken_before_the_second_check)

    await _push(realdb, inv_id)

    assert checks[0] == 2
    assert adapter.calls == 1
    assert await _status(realdb, inv_id) == InvoiceStatus.sending_to_erp
    assert await _audit(realdb, inv_id, "invoice.erp_confirmed") == []
    assert await _audit(realdb, inv_id, "invoice.erp_failed") == []
    state = await _state(realdb, inv_id)
    assert state[erp_service.PUSH_OWNER_KEY] == "job-b"
    assert state["other_writer_key"] == "kept"
    assert "last_error" not in state
    assert "erp_reference" not in state
    assert state.get("erp_retries", 0) == 0
    assert state[erp_service.ORPHAN_DOCUMENT_ID_KEY] == "NS-BILL-1"
    assert state[erp_service.ORPHAN_DOCUMENT_OWN_KEY] is True
    assert (await _invoice_row(realdb, inv_id)).erp_document_id is None
    [flag] = await _open_exceptions(realdb, inv_id)
    assert flag.exception_type == "payment_reconciliation"
    assert flag.description_params == {"erpRef": "NS-BILL-1"}
    # Recorded as the success it was, posted after a lost claim.
    [row] = await _audit(realdb, inv_id, "invoice.erp_posted_after_lost_claim")
    assert row.details["erp_reference"] == "NS-BILL-1"


async def test_a_found_bill_unwound_after_adoption_is_not_recorded_as_ours(realdb, monkeypatch):
    """The adopted success was a bill the adapter found, not made. Unwound on
    the last attempt, it is the orphan but not this invoice's own: marked
    ours, the next push would skip the shared-key refusal (§572, §587, §815)."""
    from app.services import erp as erp_service

    monkeypatch.setattr(settings, "erp_status_sync_enabled", False)
    adapter = _AdoptingAdapter(own=False)
    monkeypatch.setattr(erp_service, "get_erp_adapter", lambda config: adapter)
    _raise_once_on_call(monkeypatch, "transition_invoice", 2)
    await _write_erp(realdb, MOCK_ERP)
    inv_id = await _seed_stranded(
        realdb,
        started_at=_ago(minutes=10),
        state_data={"erp_retries": erp_service.MAX_RETRIES - 1},
    )

    await _push(realdb, inv_id)

    assert await _status(realdb, inv_id) == InvoiceStatus.failed
    state = await _state(realdb, inv_id)
    assert state[erp_service.ORPHAN_DOCUMENT_ID_KEY] == "NS-BILL-1"
    assert erp_service.ORPHAN_DOCUMENT_OWN_KEY not in state
    assert erp_service.ORPHAN_DOCUMENT_FINGERPRINT_KEY not in state
    assert erp_service.possibly_posted(state)


async def test_a_commit_that_raises_after_adoption_is_unwound_too(realdb, monkeypatch):
    """The transitions and `complete_workflow` succeed and the commit itself
    raises (the session then needs a rollback before anything else). It is
    unwound like the others: the retry adopts the bill and lands once (§815)."""
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.services import erp as erp_service

    monkeypatch.setattr(erp_service, "BASE_DELAY_SECONDS", 0)
    monkeypatch.setattr(settings, "erp_status_sync_enabled", False)
    adapter = _AdoptingAdapter()
    monkeypatch.setattr(erp_service, "get_erp_adapter", lambda config: adapter)
    await _write_erp(realdb, MOCK_ERP)
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))

    armed = [False]
    real_complete = erp_service.complete_workflow
    real_commit = AsyncSession.commit

    async def _arming_complete(*args, **kwargs):
        await real_complete(*args, **kwargs)
        armed[0] = not armed[0] and adapter.calls == 1

    async def _commit(self):
        if armed[0]:
            armed[0] = False
            await self.flush()
            raise RuntimeError("commit broke")
        return await real_commit(self)

    monkeypatch.setattr(erp_service, "complete_workflow", _arming_complete)
    monkeypatch.setattr(AsyncSession, "commit", _commit)

    await _push(realdb, inv_id)

    assert adapter.calls == 2
    assert adapter.handed_own_orphan == ["NS-BILL-1"]
    assert await _status(realdb, inv_id) == InvoiceStatus.done
    assert len(await _audit(realdb, inv_id, "invoice.erp_confirmed")) == 1
    inst = await _instance(realdb, inv_id)
    assert inst.state == "completed"
    assert dict(inst.state_data)["erp_reference"] == "NS-BILL-1"


async def test_a_push_with_no_instance_unwound_on_failure_keeps_the_bill_on_the_invoice(
    realdb, monkeypatch
):
    """With no workflow instance there is nowhere to hold the orphan. A push
    whose transition keeps raising after adoption ends at `failed`, and the
    bill stays named: on the invoice row (so the recall is refused while the
    ERP may hold a payable bill) and on the `invoice.erp_failed` row (§815)."""
    from sqlalchemy import delete

    from app.services import erp as erp_service

    monkeypatch.setattr(erp_service, "BASE_DELAY_SECONDS", 0)
    monkeypatch.setattr(settings, "erp_status_sync_enabled", False)
    adapter = _AdoptingAdapter()
    monkeypatch.setattr(erp_service, "get_erp_adapter", lambda config: adapter)
    real = erp_service.transition_invoice

    async def _done_never_lands(db, invoice, target, **kwargs):
        if target is InvoiceStatus.done:
            raise RuntimeError("transition_invoice broke")
        return await real(db, invoice, target, **kwargs)

    monkeypatch.setattr(erp_service, "transition_invoice", _done_never_lands)
    monkeypatch.setattr(
        erp_service, "erp_document_url", lambda config, doc, **_: f"https://erp.example/{doc}"
    )
    await _write_erp(realdb, MOCK_ERP)
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))
    async with realdb.sessionmaker(TENANT)() as s:
        await s.execute(delete(WorkflowInstance).where(WorkflowInstance.invoice_id == inv_id))
        await s.commit()

    await _push(realdb, inv_id)

    assert adapter.calls == erp_service.MAX_RETRIES
    assert await _status(realdb, inv_id) == InvoiceStatus.failed
    assert await _audit(realdb, inv_id, "invoice.erp_confirmed") == []
    [failed] = await _audit(realdb, inv_id, "invoice.erp_failed")
    assert failed.details["erp_document_id"] == "NS-BILL-1"
    assert failed.details["possibly_posted"] is True
    row = await _invoice_row(realdb, inv_id)
    assert row.erp_document_id == "NS-BILL-1"
    # The link goes back with the id, so the invoice still opens the bill.
    assert row.erp_document_url == "https://erp.example/NS-BILL-1"


def _claim_taken_after_the_unwind_s_rollback(monkeypatch, take) -> list[int]:
    """Run ``take()`` (another writer) just before the unwind's claim check:
    its rollback has released every lock this job held. The check is the
    first ``_still_own_push`` call of a push with no instance, the second of
    one with an instance (the success path's own comes first)."""
    from app.services import erp as erp_service

    real = erp_service._still_own_push
    checks = [0]

    async def _wrapped(db, invoice, instance, owner):
        checks[0] += 1
        if checks[0] == (1 if instance is None else 2):
            await take()
        return await real(db, invoice, instance, owner)

    monkeypatch.setattr(erp_service, "_still_own_push", _wrapped)
    return checks


async def test_a_push_with_no_instance_unwound_after_a_lost_claim_still_records_the_bill(
    realdb, monkeypatch
):
    """No workflow instance: the push holds the gate's lock through the
    attempt, and the unwind's rollback releases it. The recovery sweep then
    fails the push (`failed`, no bill on the row) before the re-lock. The
    unwind found the claim gone and only rolled back, so the bill lived in a
    log line alone and a recall could reopen the figures under a payable bill
    in the ERP. Now it is recorded as a success posted after a lost claim: the
    bill on the invoice row (the recall's refusal reads it), the audit row and
    the payment-blocking exception (§815, §812)."""
    from sqlalchemy import delete

    from app.services import erp as erp_service

    monkeypatch.setattr(erp_service, "BASE_DELAY_SECONDS", 0)
    monkeypatch.setattr(settings, "erp_status_sync_enabled", False)
    adapter = _AdoptingAdapter()
    monkeypatch.setattr(erp_service, "get_erp_adapter", lambda config: adapter)
    _raise_once_on_call(monkeypatch, "transition_invoice", 2)
    await _write_erp(realdb, MOCK_ERP)
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))
    async with realdb.sessionmaker(TENANT)() as s:
        await s.execute(delete(WorkflowInstance).where(WorkflowInstance.invoice_id == inv_id))
        await s.commit()

    async def _sweep_fails_it():
        async with realdb.sessionmaker(TENANT)() as s:
            inv = await s.get(Invoice, inv_id)
            inv.status = InvoiceStatus.failed
            await s.commit()

    checks = _claim_taken_after_the_unwind_s_rollback(monkeypatch, _sweep_fails_it)

    await _push(realdb, inv_id)

    assert checks[0] == 1
    assert adapter.calls == 1
    assert await _status(realdb, inv_id) == InvoiceStatus.failed
    assert await _audit(realdb, inv_id, "invoice.erp_confirmed") == []
    assert await _audit(realdb, inv_id, "invoice.erp_failed") == []
    assert (await _invoice_row(realdb, inv_id)).erp_document_id == "NS-BILL-1"
    [row] = await _audit(realdb, inv_id, "invoice.erp_posted_after_lost_claim")
    assert row.details["erp_reference"] == "NS-BILL-1"
    assert row.details["status"] == "failed"
    [flag] = await _open_exceptions(realdb, inv_id)
    assert flag.exception_type == "payment_reconciliation"
    assert flag.description_params == {"erpRef": "NS-BILL-1"}


async def test_a_number_only_success_unwound_after_a_lost_claim_opens_the_exception(
    realdb, monkeypatch
):
    """The adopted success named its bill by number alone, and the unwind
    found the claim taken. Recorded through the failure path, a number opened
    no exception and wrote no audit row, so nothing in front of a person said
    a bill was posted. It is recorded as the success it was (§815, §812)."""
    from app.services import erp as erp_service

    monkeypatch.setattr(erp_service, "BASE_DELAY_SECONDS", 0)
    monkeypatch.setattr(settings, "erp_status_sync_enabled", False)
    adapter = _AdoptingAdapter(number_only=True)
    monkeypatch.setattr(erp_service, "get_erp_adapter", lambda config: adapter)
    _raise_once_on_call(monkeypatch, "transition_invoice", 2)
    await _write_erp(realdb, MOCK_ERP)
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))
    _claim_taken_after_the_unwind_s_rollback(
        monkeypatch, lambda: _take_claim(realdb, inv_id, "job-b")
    )

    await _push(realdb, inv_id)

    assert adapter.calls == 1
    assert await _status(realdb, inv_id) == InvoiceStatus.sending_to_erp
    state = await _state(realdb, inv_id)
    assert state[erp_service.PUSH_OWNER_KEY] == "job-b"
    assert state[erp_service.ORPHAN_DOCUMENT_NUMBER_KEY] == "BILL-42"
    assert erp_service.possibly_posted(state)
    [row] = await _audit(realdb, inv_id, "invoice.erp_posted_after_lost_claim")
    assert row.details["erp_reference"] == "BILL-42"
    [flag] = await _open_exceptions(realdb, inv_id)
    assert flag.exception_type == "payment_reconciliation"
    assert flag.description_params == {"erpRef": "BILL-42"}


async def test_a_commit_that_landed_but_answered_an_error_writes_nothing_more(realdb, monkeypatch):
    """The commit of a number-only success reached the database, and the
    client still saw an error. The unwind finds the invoice off
    `sending_to_erp` and took it for a lost claim, writing the orphan number
    (or the outcome-unknown flag) onto a landed, completed instance. The
    committed `erp_reference` is this attempt's: it landed, and nothing more
    is written (§815)."""
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.services import erp as erp_service

    monkeypatch.setattr(erp_service, "BASE_DELAY_SECONDS", 0)
    monkeypatch.setattr(settings, "erp_status_sync_enabled", False)
    adapter = _AdoptingAdapter(number_only=True)
    monkeypatch.setattr(erp_service, "get_erp_adapter", lambda config: adapter)
    await _write_erp(realdb, MOCK_ERP)
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))

    armed = [False]
    real_complete = erp_service.complete_workflow
    real_commit = AsyncSession.commit

    async def _arming_complete(*args, **kwargs):
        await real_complete(*args, **kwargs)
        armed[0] = True

    async def _commit(self):
        if armed[0]:
            armed[0] = False
            await real_commit(self)
            raise RuntimeError("connection lost after commit")
        return await real_commit(self)

    monkeypatch.setattr(erp_service, "complete_workflow", _arming_complete)
    monkeypatch.setattr(AsyncSession, "commit", _commit)

    await _push(realdb, inv_id)

    assert adapter.calls == 1
    assert await _status(realdb, inv_id) == InvoiceStatus.done
    assert len(await _audit(realdb, inv_id, "invoice.erp_confirmed")) == 1
    assert await _audit(realdb, inv_id, "invoice.erp_posted_after_lost_claim") == []
    assert await _open_exceptions(realdb, inv_id) == []
    inst = await _instance(realdb, inv_id)
    assert inst.state == "completed"
    state = dict(inst.state_data or {})
    assert state["erp_reference"] == "BILL-42"
    assert erp_service.ORPHAN_DOCUMENT_NUMBER_KEY not in state
    assert state.get(erp_service.OUTCOME_UNKNOWN_KEY) is not True


async def test_an_unwound_success_keeps_the_withdrawal_of_a_confirmed_other_bill(
    realdb, monkeypatch
):
    """A person confirmed CONFIRMED-1 as this invoice's bill; the push posts
    NS-BILL-1, which withdraws the confirmation, then a transition raises on
    the push's last attempt. The rollback restored the confirmation and lost
    its withdrawal row, so the failed push kept both bills and a person's
    retry was handed the confirmation beside the orphan. The withdrawal is
    re-applied to the committed state, with its audit row (§815, §588)."""
    from app.services import erp as erp_service
    from app.services.erp_bill_confirm import (
        ACTION_INVOICE_ERP_BILL_CONFIRMATION_WITHDRAWN,
        CONFIRMED_BILL_KEY,
        WITHDRAWN_OTHER_BILL,
        confirmed_bill_id,
    )

    monkeypatch.setattr(settings, "erp_status_sync_enabled", False)
    adapter = _AdoptingAdapter()
    monkeypatch.setattr(erp_service, "get_erp_adapter", lambda config: adapter)
    _raise_once_on_call(monkeypatch, "transition_invoice", 2)
    await _write_erp(realdb, MOCK_ERP)
    inv_id = await _seed_stranded(
        realdb,
        started_at=_ago(minutes=10),
        state_data={
            "erp_retries": erp_service.MAX_RETRIES - 1,
            CONFIRMED_BILL_KEY: {"document_id": "CONFIRMED-1"},
        },
    )

    await _push(realdb, inv_id)

    assert adapter.handed_confirmed == ["CONFIRMED-1"]
    assert await _status(realdb, inv_id) == InvoiceStatus.failed
    state = await _state(realdb, inv_id)
    assert confirmed_bill_id(state) is None
    assert CONFIRMED_BILL_KEY not in state
    assert state[erp_service.ORPHAN_DOCUMENT_ID_KEY] == "NS-BILL-1"
    [row] = await _audit(realdb, inv_id, ACTION_INVOICE_ERP_BILL_CONFIRMATION_WITHDRAWN)
    assert row.details["erp_document_id"] == "CONFIRMED-1"
    assert row.details["reason"] == WITHDRAWN_OTHER_BILL

    # A person retries: the push is handed the orphan alone and adopts it.
    async with realdb.sessionmaker(TENANT)() as s:
        inv = await s.get(Invoice, inv_id)
        inv.status = InvoiceStatus.sending_to_erp
        await erp_service.reset_erp_push_budget(s, inv_id)
        await s.commit()
    await _push(realdb, inv_id)

    assert adapter.handed_confirmed == ["CONFIRMED-1", None]
    assert adapter.handed_own_orphan == ["NS-BILL-1"]
    assert await _status(realdb, inv_id) == InvoiceStatus.done
    assert len(await _audit(realdb, inv_id, ACTION_INVOICE_ERP_BILL_CONFIRMATION_WITHDRAWN)) == 1


def _commit_lands_then_raises_after(monkeypatch, name: str, when) -> None:
    """Once ``services.erp.<name>`` has run with arguments ``when`` accepts,
    the next commit reaches the database and then raises, as a connection
    lost after the server committed does."""
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.services import erp as erp_service

    armed = [False]
    real = getattr(erp_service, name)
    real_commit = AsyncSession.commit

    async def _arming(*args, **kwargs):
        result = await real(*args, **kwargs)
        if when(*args, **kwargs):
            armed[0] = True
        return result

    async def _commit(self):
        if armed[0]:
            armed[0] = False
            await real_commit(self)
            raise RuntimeError("connection lost after commit")
        return await real_commit(self)

    monkeypatch.setattr(erp_service, name, _arming)
    monkeypatch.setattr(AsyncSession, "commit", _commit)


async def test_a_landed_number_only_success_whose_invoice_moved_on_is_not_flagged(
    realdb, monkeypatch
):
    """The commit of a number-only success landed and answered an error, and
    the invoice moved on to payment before the unwind re-locked it. Off a
    landed status the unwind records a lost claim's success, and that record
    read only a bill id as already recorded: the invoice's own bill was filed
    as an orphan number and a blocking exception opened on it. A committed
    ``erp_reference`` naming this bill is this bill recorded (§815)."""
    from sqlalchemy import update

    from app.services import erp as erp_service

    monkeypatch.setattr(erp_service, "BASE_DELAY_SECONDS", 0)
    monkeypatch.setattr(settings, "erp_status_sync_enabled", False)
    adapter = _AdoptingAdapter(number_only=True)
    monkeypatch.setattr(erp_service, "get_erp_adapter", lambda config: adapter)
    await _write_erp(realdb, MOCK_ERP)
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))
    _commit_lands_then_raises_after(monkeypatch, "complete_workflow", lambda *a, **k: True)

    async def _moved_on() -> None:
        async with realdb.sessionmaker(TENANT)() as s:
            await s.execute(
                update(Invoice)
                .where(Invoice.id == inv_id)
                .values(status=InvoiceStatus.payment_scheduled)
            )
            await s.commit()

    _claim_taken_after_the_unwind_s_rollback(monkeypatch, _moved_on)

    await _push(realdb, inv_id)

    assert adapter.calls == 1
    assert await _status(realdb, inv_id) == InvoiceStatus.payment_scheduled
    state = await _state(realdb, inv_id)
    assert state["erp_reference"] == "BILL-42"
    assert erp_service.ORPHAN_DOCUMENT_NUMBER_KEY not in state
    assert state.get(erp_service.OUTCOME_UNKNOWN_KEY) is not True
    assert await _open_exceptions(realdb, inv_id) == []
    # The lost claim's audit row still names the reference.
    [row] = await _audit(realdb, inv_id, "invoice.erp_posted_after_lost_claim")
    assert row.details["erp_reference"] == "BILL-42"


async def test_an_unwound_success_leaves_a_confirmation_made_meanwhile_of_another_bill(
    realdb, monkeypatch
):
    """The push's success withdrew a person's confirmation of CONFIRMED-1,
    then a transition raised. Between the unwind's rollback and its re-lock a
    person confirmed CONFIRMED-2. The re-applied withdrawal is CONFIRMED-1's
    alone: CONFIRMED-2 was never refuted, so it stands and no withdrawal row
    names it (§815, §588)."""
    from app.services import erp as erp_service
    from app.services.erp_bill_confirm import (
        ACTION_INVOICE_ERP_BILL_CONFIRMATION_WITHDRAWN,
        CONFIRMED_BILL_KEY,
        confirmed_bill_id,
    )

    monkeypatch.setattr(settings, "erp_status_sync_enabled", False)
    adapter = _AdoptingAdapter()
    monkeypatch.setattr(erp_service, "get_erp_adapter", lambda config: adapter)
    _raise_once_on_call(monkeypatch, "transition_invoice", 2)
    await _write_erp(realdb, MOCK_ERP)
    inv_id = await _seed_stranded(
        realdb,
        started_at=_ago(minutes=10),
        state_data={
            "erp_retries": erp_service.MAX_RETRIES - 1,
            CONFIRMED_BILL_KEY: {"document_id": "CONFIRMED-1"},
        },
    )

    async def _confirm_another() -> None:
        async with realdb.sessionmaker(TENANT)() as s:
            inst = (
                await s.execute(
                    select(WorkflowInstance).where(WorkflowInstance.invoice_id == inv_id)
                )
            ).scalar_one()
            inst.state_data = {
                **(inst.state_data or {}),
                CONFIRMED_BILL_KEY: {"document_id": "CONFIRMED-2"},
            }
            await s.commit()

    real = erp_service._still_own_push
    checks = [0]

    async def _wrapped(db, invoice, instance, owner):
        # The unwind's claim check is the second (the success path's first).
        checks[0] += 1
        if checks[0] == 2:
            await _confirm_another()
        return await real(db, invoice, instance, owner)

    monkeypatch.setattr(erp_service, "_still_own_push", _wrapped)

    await _push(realdb, inv_id)

    assert checks[0] >= 2
    assert await _status(realdb, inv_id) == InvoiceStatus.failed
    state = await _state(realdb, inv_id)
    assert confirmed_bill_id(state) == "CONFIRMED-2"
    assert state[erp_service.ORPHAN_DOCUMENT_ID_KEY] == "NS-BILL-1"
    assert await _audit(realdb, inv_id, ACTION_INVOICE_ERP_BILL_CONFIRMATION_WITHDRAWN) == []


async def test_an_unnamed_success_whose_commit_landed_is_still_flagged(realdb, monkeypatch):
    """The same landed commit, for a success that named no bill: its
    reference is ``UNKNOWN``, which says nothing of which bill, so a committed
    ``UNKNOWN`` (this push's or another writer's) is never taken as this bill
    recorded. It is recorded as a lost claim's: the audit row, the
    outcome-unknown flag and the payment-blocking exception (§815)."""
    from app.services import erp as erp_service

    monkeypatch.setattr(erp_service, "BASE_DELAY_SECONDS", 0)
    monkeypatch.setattr(settings, "erp_status_sync_enabled", False)
    adapter = _AdoptingAdapter(unnamed=True)
    monkeypatch.setattr(erp_service, "get_erp_adapter", lambda config: adapter)
    await _write_erp(realdb, MOCK_ERP)
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))
    _commit_lands_then_raises_after(monkeypatch, "complete_workflow", lambda *a, **k: True)

    await _push(realdb, inv_id)

    assert adapter.calls == 1
    assert await _status(realdb, inv_id) == InvoiceStatus.done
    state = await _state(realdb, inv_id)
    assert state["erp_reference"] == "UNKNOWN"
    assert state[erp_service.OUTCOME_UNKNOWN_KEY] is True
    [row] = await _audit(realdb, inv_id, "invoice.erp_posted_after_lost_claim")
    assert row.details["erp_reference"] == "UNKNOWN"
    [flag] = await _open_exceptions(realdb, inv_id)
    assert flag.exception_type == "payment_reconciliation"
    assert flag.description_params == {"erpRef": "UNKNOWN"}


async def test_a_push_with_no_instance_whose_commit_landed_writes_nothing_more(realdb, monkeypatch):
    """No workflow instance, and the commit of the push's success reached the
    database before it raised. The invoice row carries this bill's id at
    `done`: the push landed, and nothing more is written (§815)."""
    from sqlalchemy import delete

    from app.services import erp as erp_service

    monkeypatch.setattr(erp_service, "BASE_DELAY_SECONDS", 0)
    monkeypatch.setattr(settings, "erp_status_sync_enabled", False)
    adapter = _AdoptingAdapter()
    monkeypatch.setattr(erp_service, "get_erp_adapter", lambda config: adapter)
    await _write_erp(realdb, MOCK_ERP)
    inv_id = await _seed_stranded(realdb, started_at=_ago(minutes=10))
    async with realdb.sessionmaker(TENANT)() as s:
        await s.execute(delete(WorkflowInstance).where(WorkflowInstance.invoice_id == inv_id))
        await s.commit()
    _commit_lands_then_raises_after(
        monkeypatch,
        "transition_invoice",
        lambda db, invoice, target, **kwargs: target is InvoiceStatus.done,
    )

    await _push(realdb, inv_id)

    assert adapter.calls == 1
    assert await _status(realdb, inv_id) == InvoiceStatus.done
    assert (await _invoice_row(realdb, inv_id)).erp_document_id == "NS-BILL-1"
    assert len(await _audit(realdb, inv_id, "invoice.erp_confirmed")) == 1
    assert len(await _audit(realdb, inv_id, "invoice.completed")) == 1
    assert await _audit(realdb, inv_id, "invoice.erp_posted_after_lost_claim") == []
    assert await _audit(realdb, inv_id, "invoice.erp_failed") == []
    assert await _open_exceptions(realdb, inv_id) == []
