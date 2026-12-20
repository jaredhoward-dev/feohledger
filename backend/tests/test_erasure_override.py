# ruff: noqa: F811 -- shared fixtures imported from the erasure and step-up tests
"""An admin's override of an erasure deferred by open records
(``POST /api/privacy/requests/{id}/override``, ``docs/decisions.md`` §859).

P, an ``ap_manager``, enters an invoice for USD 48,500.00 that nobody pays.
The workspace's erasure of P is deferred (§754). The admin overrides it,
behind a second factor, with a reason: P is erased, the deferral is closed,
the audit row carries the reason and what was still open, and the invoice
keeps P's id, so P's re-added address could never approve it. Work still
waiting on P, and a run of P's that can still move money, refuse the
override with a code of their own.
"""

from __future__ import annotations

import uuid

import pyotp
import pytest
from sqlalchemy import select

from app.models.data_subject_request import DataSubjectRequest
from app.models.invoice import Invoice
from app.models.payment import PaymentRun
from app.models.user import User
from tests.test_erasure_open_records import (  # noqa: F401
    AMOUNT,
    _admin_erase,
    _assigned,
    _audit,
    _deferrals,
    _invoice,
    _run_row,
    pat,
)
from tests.test_privacy_unmasked_step_up import SECRET, admin_with_totp  # noqa: F401

pytestmark = pytest.mark.asyncio

REASON = "Ticket DSR-118: one month is up and the invoice was abandoned by the vendor"


async def _deferred(realdb, user_id: uuid.UUID) -> DataSubjectRequest:
    erase = await _admin_erase(realdb, await _email(realdb, user_id))
    assert erase.status_code == 409, erase.text
    assert erase.json()["detail"]["code"] == "erasure_open_records"
    (row,) = await _deferrals(realdb, user_id)
    return row


async def _email(realdb, user_id: uuid.UUID) -> str:
    async with realdb.control_sessionmaker()() as s:
        return (await s.execute(select(User.email).where(User.id == user_id))).scalar_one()


async def _override(realdb, request_id, *, role="admin", step_up=True, reason=REASON):
    body: dict = {"reason": reason}
    if step_up:
        body["step_up"] = {"code": pyotp.TOTP(SECRET).now()}
    async with realdb.client(key="a", role=role) as c:
        return await c.post(f"/api/privacy/requests/{request_id}/override", json=body)


async def test_the_override_erases_closes_the_deferral_audits_and_keeps_the_money_trail(
    realdb, pat, admin_with_totp
):
    invoice_id = await _invoice(realdb, uploaded_by_id=pat["user_id"])
    deferred = await _deferred(realdb, pat["user_id"])

    r = await _override(realdb, deferred.id)

    assert r.status_code == 200, r.text
    assert r.json()["status"] == "completed"
    # Nothing waits any more: the deferral was answered by this erasure.
    assert await _deferrals(realdb, pat["user_id"]) == []
    async with realdb.control_sessionmaker()() as s:
        erased = await s.get(User, pat["user_id"])
        assert erased.erased_at is not None
    # The open invoice keeps the id, exactly as a settled one does: the
    # segregation set still names the erased account.
    async with realdb.sessionmaker("a")() as s:
        inv = await s.get(Invoice, invoice_id)
        assert inv.uploaded_by_id == pat["user_id"]
        assert inv.amount == AMOUNT
    (row,) = await _audit(realdb, "privacy.erasure.override", entity_id=deferred.id)
    assert row.actor_id == realdb.info("a").users["admin"]
    assert row.details["reason"] == REASON
    assert row.details["held_by"] == {"open_invoices": 1}
    assert row.details["step_up"] == "totp"
    assert row.details["erasure_request_id"] == r.json()["request_id"]
    (erasure,) = [
        a
        for a in await _audit(realdb, "privacy.erasure")
        if a.details.get("override_of") == str(deferred.id)
    ]
    assert erasure.details["subject_id"] == str(pat["user_id"])


async def test_a_non_admin_cannot_override(realdb, pat, admin_with_totp):
    await _invoice(realdb, uploaded_by_id=pat["user_id"])
    deferred = await _deferred(realdb, pat["user_id"])

    r = await _override(realdb, deferred.id, role="ap_manager")

    assert r.status_code == 403, r.text
    assert len(await _deferrals(realdb, pat["user_id"])) == 1


async def test_without_a_second_factor_the_override_is_refused_and_nothing_changes(
    realdb, pat, admin_with_totp
):
    await _invoice(realdb, uploaded_by_id=pat["user_id"])
    deferred = await _deferred(realdb, pat["user_id"])

    r = await _override(realdb, deferred.id, step_up=False)

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["code"] == "sensitive_step_up_required"
    assert [d.id for d in await _deferrals(realdb, pat["user_id"])] == [deferred.id]
    assert await _audit(realdb, "privacy.erasure.override", entity_id=deferred.id) == []


async def test_a_reason_is_required(realdb, pat, admin_with_totp):
    await _invoice(realdb, uploaded_by_id=pat["user_id"])
    deferred = await _deferred(realdb, pat["user_id"])

    r = await _override(realdb, deferred.id, reason="")

    assert r.status_code == 422, r.text


async def _live_run(realdb, uid) -> None:
    await _run_row(realdb, "a", uid, "approved")


@pytest.mark.parametrize(
    ("make", "blocker"),
    [(_assigned, "open_approvals"), (_live_run, "live_payment_runs")],
)
async def test_work_waiting_on_the_person_or_a_live_run_refuses_the_override(
    realdb, pat, admin_with_totp, make, blocker
):
    await make(realdb, pat["user_id"])
    deferred = await _deferred(realdb, pat["user_id"])

    r = await _override(realdb, deferred.id)

    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["code"] == "erasure_override_blocked"
    assert detail["params"]["blockers"] == {blocker: 1}
    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(User, pat["user_id"])).erased_at is None
    assert [d.id for d in await _deferrals(realdb, pat["user_id"])] == [deferred.id]


@pytest.mark.parametrize("status", ["partial", "failed"])
async def test_a_stopped_run_with_no_cancel_route_does_not_refuse_it(
    realdb, pat, admin_with_totp, status
):
    run_id = await _run_row(realdb, "a", pat["user_id"], status)
    deferred = await _deferred(realdb, pat["user_id"])

    r = await _override(realdb, deferred.id)

    assert r.status_code == 200, r.text
    async with realdb.sessionmaker("a")() as s:
        # The run keeps its creator: a retry is still refused to them.
        assert (await s.get(PaymentRun, run_id)).initiated_by == pat["user_id"]
    (row,) = await _audit(realdb, "privacy.erasure.override", entity_id=deferred.id)
    assert row.details["held_by"] == {"open_payment_runs": 1}


async def test_only_a_deferred_erasure_can_be_overridden(realdb, pat, admin_with_totp):
    async with realdb.sessionmaker("a")() as s:
        answered = DataSubjectRequest(
            id=uuid.uuid4(),
            organization_id=realdb.info("a").org_id,
            request_type="erasure",
            subject_type="user",
            subject_id=pat["user_id"],
            status="completed",
            requested_by=realdb.info("a").users["admin"],
            record_counts={},
            fields_redacted=0,
        )
        s.add(answered)
        await s.commit()

    r = await _override(realdb, answered.id)
    missing = await _override(realdb, uuid.uuid4())

    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "erasure_override_not_deferred"
    assert missing.status_code == 404
