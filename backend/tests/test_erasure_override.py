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

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pyotp
import pytest
from sqlalchemy import select, update

from app.models.data_subject_request import STATUS_COMPLETED, DataSubjectRequest
from app.models.invoice import Invoice, InvoiceStatus
from app.models.payment import Payment, PaymentRun
from app.models.user import User
from tests.test_erasure_open_records import (  # noqa: F401
    AMOUNT,
    _admin_erase,
    _assigned,
    _audit,
    _deferrals,
    _drop,
    _invoice,
    _person,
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
    assert r.json()["override_recorded"] is True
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
    # The history shows why: the reason is the completed request's note.
    async with realdb.sessionmaker("a")() as s:
        done = await s.get(DataSubjectRequest, uuid.UUID(r.json()["request_id"]))
        assert done.status == STATUS_COMPLETED
        assert done.note == REASON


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


@pytest.mark.parametrize("reason", ["", " " * 40, "  too short  "])
async def test_a_reason_is_required(realdb, pat, admin_with_totp, reason):
    # Spaces pad past the length floor and say nothing, so the reason is
    # judged trimmed: a blank or padded-short reason is refused, and nothing
    # is erased or audited.
    await _invoice(realdb, uploaded_by_id=pat["user_id"])
    deferred = await _deferred(realdb, pat["user_id"])

    r = await _override(realdb, deferred.id, reason=reason)

    assert r.status_code == 422, r.text
    assert [d.id for d in await _deferrals(realdb, pat["user_id"])] == [deferred.id]
    assert await _audit(realdb, "privacy.erasure.override", entity_id=deferred.id) == []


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


@pytest.mark.parametrize(
    ("status", "payments"), [("partial", ["completed", "failed"]), ("failed", ["failed"])]
)
async def test_a_stopped_run_with_no_cancel_route_does_not_refuse_it(
    realdb, pat, admin_with_totp, status, payments
):
    # Stopped by what its payments say, not by the stored column alone: a run
    # with no payments derives `draft` and can still be executed.
    run_id = await _run_with(realdb, pat["user_id"], status, payments)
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


async def _run_with(realdb, uid, stored: str, statuses: list[str]) -> uuid.UUID:
    """A run of ``uid``'s stored as ``stored``, one payment per status, each
    on an invoice of its own (one live payment per invoice) entered by
    someone else, so only the run holds ``uid``."""
    invoices = [
        await _invoice(realdb, status=InvoiceStatus.payment_scheduled, uploaded_by_id=uuid.uuid4())
        for _ in statuses
    ]
    async with realdb.sessionmaker("a")() as s:
        run = PaymentRun(
            organization_id=realdb.info("a").org_id,
            status=stored,
            total_amount=AMOUNT,
            initiated_by=uid,
            requires_cfo_approval=False,
        )
        s.add(run)
        await s.flush()
        for invoice_id, status in zip(invoices, statuses, strict=True):
            s.add(
                Payment(
                    invoice_id=invoice_id,
                    payment_run_id=run.id,
                    amount=AMOUNT,
                    method="ach",
                    status=status,
                    correlation_id=uuid.uuid4(),
                )
            )
        await s.commit()
        return run.id


async def test_a_partial_run_with_a_held_payment_can_still_move_money_and_refuses_it(
    realdb, pat, admin_with_totp
):
    # Derived `partial`, but a release of the held payment would pay it: the
    # run is read from its payments, never the stored column (decisions §859).
    await _run_with(
        realdb, pat["user_id"], "partial", ["completed", "failed", "pending_compliance"]
    )
    deferred = await _deferred(realdb, pat["user_id"])

    r = await _override(realdb, deferred.id)

    assert r.status_code == 409, r.text
    assert r.json()["detail"]["params"]["blockers"] == {"live_payment_runs": 1}


async def test_a_run_stored_submitted_whose_payments_all_failed_does_not_refuse_it(
    realdb, pat, admin_with_totp
):
    # The stored column still says `submitted`; its payments say `failed`.
    await _run_with(realdb, pat["user_id"], "submitted", ["failed", "failed"])
    deferred = await _deferred(realdb, pat["user_id"])

    r = await _override(realdb, deferred.id)

    assert r.status_code == 200, r.text


async def test_two_overrides_of_one_deferral_make_one_erasure(realdb, pat, admin_with_totp):
    await _invoice(realdb, uploaded_by_id=pat["user_id"])
    deferred = await _deferred(realdb, pat["user_id"])

    first, second = await asyncio.gather(
        _override(realdb, deferred.id), _override(realdb, deferred.id)
    )

    assert sorted([first.status_code, second.status_code]) == [200, 409]
    refused = first if first.status_code == 409 else second
    assert refused.json()["detail"]["code"] == "erasure_override_not_deferred"
    assert len(await _audit(realdb, "privacy.erasure.override", entity_id=deferred.id)) == 1
    erasures = [
        a
        for a in await _audit(realdb, "privacy.erasure")
        if a.details.get("override_of") == str(deferred.id)
    ]
    assert len(erasures) == 1


async def test_the_override_holds_the_account_before_the_request(
    realdb, pat, admin_with_totp, monkeypatch
):
    """The order every erasure takes them in (decisions §872): reversed, an
    erasure of the same person and this one wait on each other in two
    databases, which neither server sees."""
    from app.api import privacy

    await _invoice(realdb, uploaded_by_id=pat["user_id"])
    deferred = await _deferred(realdb, pat["user_id"])
    real = privacy._lock_deferred_erasure
    held: list[bool] = []

    async def _watch(*args, lock=True, **kwargs):
        if lock:
            async with realdb.control_sessionmaker()() as s:
                free = await s.execute(
                    select(User.id)
                    .where(User.id == pat["user_id"])
                    .with_for_update(skip_locked=True)
                )
                held.append(free.first() is None)
        return await real(*args, lock=lock, **kwargs)

    monkeypatch.setattr(privacy, "_lock_deferred_erasure", _watch)
    assert (await _override(realdb, deferred.id)).status_code == 200
    assert held == [True]


async def _account_erased_elsewhere(realdb, user_id: uuid.UUID) -> None:
    """The person deleted their own account from another workspace, and the
    best-effort close of the deferral here did not happen."""
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(User)
            .where(User.id == user_id)
            .values(erased_at=datetime.now(UTC) - timedelta(days=1), is_active=False)
        )
        await s.commit()


async def _one_invoice(realdb, uid) -> None:
    await _invoice(realdb, uploaded_by_id=uid)


@pytest.mark.parametrize("make", [_assigned, _live_run, _one_invoice])
async def test_overriding_for_an_account_already_erased_completes_and_records_no_override(
    realdb, pat, admin_with_totp, make
):
    """Nothing is left to proceed past (decisions §867): neither work once
    waiting on them nor an open record refuses it, and the trail does not say
    an admin set a hold aside."""
    await make(realdb, pat["user_id"])
    deferred = await _deferred(realdb, pat["user_id"])
    await _account_erased_elsewhere(realdb, pat["user_id"])

    r = await _override(realdb, deferred.id)

    assert r.status_code == 200, r.text
    assert r.json()["override_recorded"] is False
    assert await _deferrals(realdb, pat["user_id"]) == []
    assert await _audit(realdb, "privacy.erasure.override", entity_id=deferred.id) == []
    (erasure,) = await _audit(
        realdb, "privacy.erasure", entity_id=uuid.UUID(r.json()["request_id"])
    )
    assert "override_of" not in erasure.details
    assert erasure.details["deferred_requests_closed"] == 1
    async with realdb.sessionmaker("a")() as s:
        done = await s.get(DataSubjectRequest, uuid.UUID(r.json()["request_id"]))
        assert done.note is None


async def test_an_account_erased_while_the_override_runs_records_no_override(
    realdb, pat, admin_with_totp, monkeypatch
):
    """The person's own deletion lands between the route's first read of the
    request and its lock on the account."""
    from app.api import privacy

    await _invoice(realdb, uploaded_by_id=pat["user_id"])
    deferred = await _deferred(realdb, pat["user_id"])
    real = privacy._lock_deferred_erasure

    async def _then_erased(*args, lock=True, **kwargs):
        answer = await real(*args, lock=lock, **kwargs)
        if not lock:
            await _account_erased_elsewhere(realdb, pat["user_id"])
        return answer

    monkeypatch.setattr(privacy, "_lock_deferred_erasure", _then_erased)
    r = await _override(realdb, deferred.id)

    assert r.status_code == 200, r.text
    assert r.json()["override_recorded"] is False
    assert await _audit(realdb, "privacy.erasure.override", entity_id=deferred.id) == []


# --- The admin's delete past open records (decisions §864) -----------------
#
# The same rule as the erasure override, read by the same function: the
# delete proceeds past a record that only rests on P's id, and is refused by
# work waiting on P or a run of P's that can still move money.


async def _delete_override(realdb, user_id, *, role="admin", step_up=True, reason=REASON):
    body: dict = {"reason": reason}
    if step_up:
        body["step_up"] = {"code": pyotp.TOTP(SECRET).now()}
    async with realdb.client(key="a", role=role) as c:
        return await c.post(f"/api/admin/users/{user_id}/delete-override", json=body)


async def _exists(realdb, user_id) -> bool:
    async with realdb.control_sessionmaker()() as s:
        return await s.get(User, user_id) is not None


async def test_the_delete_override_deletes_audits_and_keeps_the_money_trail(
    realdb, pat, admin_with_totp
):
    invoice_id = await _invoice(realdb, uploaded_by_id=pat["user_id"])
    async with realdb.client(key="a", role="admin") as c:
        plain = await c.delete(f"/api/admin/users/{pat['user_id']}")
    assert plain.status_code == 409, plain.text
    assert plain.json()["detail"]["code"] == "user_delete_open_records"

    r = await _delete_override(realdb, pat["user_id"])

    assert r.status_code == 204, r.text
    assert not await _exists(realdb, pat["user_id"])
    async with realdb.sessionmaker("a")() as s:
        # The open invoice keeps the id: its segregation set still names it.
        assert (await s.get(Invoice, invoice_id)).uploaded_by_id == pat["user_id"]
    (row,) = await _audit(realdb, "user.delete_override", entity_id=pat["user_id"])
    assert row.actor_id == realdb.info("a").users["admin"]
    assert row.details == {"reason": REASON, "held_by": {"open_invoices": 1}, "step_up": "totp"}
    assert len(await _audit(realdb, "user.deleted", entity_id=pat["user_id"])) == 1


async def test_a_delete_override_needs_an_admin_a_second_factor_and_a_reason(
    realdb, pat, admin_with_totp
):
    await _invoice(realdb, uploaded_by_id=pat["user_id"])

    manager = await _delete_override(realdb, pat["user_id"], role="ap_manager")
    no_factor = await _delete_override(realdb, pat["user_id"], step_up=False)
    padded = await _delete_override(realdb, pat["user_id"], reason="  too short  ")

    assert manager.status_code == 403, manager.text
    assert no_factor.status_code == 403, no_factor.text
    assert no_factor.json()["detail"]["code"] == "sensitive_step_up_required"
    assert padded.status_code == 422, padded.text
    assert await _exists(realdb, pat["user_id"])
    assert await _audit(realdb, "user.delete_override", entity_id=pat["user_id"]) == []


async def test_a_custom_role_holding_user_manage_may_delete_but_not_override(
    realdb, admin_with_totp
):
    # `user.manage` lets a custom role delete members; the override is
    # admin only (`require_roles(ROLE_ADMIN)`), so a custom role cannot set a
    # segregation hold aside (decisions §864).
    from sqlalchemy import delete

    from app.models.user import Role, UserRole
    from app.services.memberships import load_member

    # A clerk target: a `user.manage`-only caller may act on no one holding a
    # role it could not grant (`_authorize_target_mutation`).
    target = await _person(realdb, role="ap_clerk")
    await _invoice(realdb, uploaded_by_id=target["user_id"])
    info = realdb.info("a")
    clerk = info.users["ap_clerk"]
    async with realdb.control_sessionmaker()() as s:
        role = Role(
            name=f"people-{uuid.uuid4().hex[:6]}",
            organization_id=info.org_id,
            permissions=["user.manage"],
        )
        s.add(role)
        await s.flush()
        mid = (await load_member(s, clerk, info.org_id)).membership.id
        s.add(UserRole(membership_id=mid, role_id=role.id))
        await s.commit()
        role_id = role.id
    try:
        async with realdb.client(key="a", role="ap_clerk") as c:
            plain = await c.delete(f"/api/admin/users/{target['user_id']}")
        override = await _delete_override(realdb, target["user_id"], role="ap_clerk")

        # The permission gets the plain delete as far as the open records.
        assert plain.status_code == 409, plain.text
        assert plain.json()["detail"]["code"] == "user_delete_open_records"
        assert override.status_code == 403, override.text
        assert await _exists(realdb, target["user_id"])
        assert await _audit(realdb, "user.delete_override", entity_id=target["user_id"]) == []
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(delete(UserRole).where(UserRole.role_id == role_id))
            await s.execute(delete(Role).where(Role.id == role_id))
            await s.commit()
        await _drop(realdb, target["user_id"])


@pytest.mark.parametrize(
    ("make", "blocker"),
    [(_assigned, "open_approvals"), (_live_run, "live_payment_runs")],
)
async def test_what_refuses_the_erasure_override_refuses_the_delete_override(
    realdb, pat, admin_with_totp, make, blocker
):
    await make(realdb, pat["user_id"])

    r = await _delete_override(realdb, pat["user_id"])

    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["code"] == "user_delete_override_blocked"
    assert detail["params"]["blockers"] == {blocker: 1}
    assert await _exists(realdb, pat["user_id"])
    assert await _audit(realdb, "user.delete_override", entity_id=pat["user_id"]) == []


async def test_a_stopped_run_does_not_refuse_the_delete_override(realdb, pat, admin_with_totp):
    run_id = await _run_with(realdb, pat["user_id"], "failed", ["failed"])

    r = await _delete_override(realdb, pat["user_id"])

    assert r.status_code == 204, r.text
    async with realdb.sessionmaker("a")() as s:
        assert (await s.get(PaymentRun, run_id)).initiated_by == pat["user_id"]
    (row,) = await _audit(realdb, "user.delete_override", entity_id=pat["user_id"])
    assert row.details["held_by"] == {"open_payment_runs": 1}


async def test_a_delete_racing_the_override_removes_the_person_once(realdb, pat, admin_with_totp):
    # Two overrides cannot race here: the second reuses the first's TOTP code
    # and its step-up is refused before any lock. A plain delete racing the
    # override takes the same account row lock: whichever waits re-reads the
    # member under it, so it finds them gone (404) or, going first, is
    # refused by the open records (409). One delete, one override row.
    await _invoice(realdb, uploaded_by_id=pat["user_id"])

    async def plain():
        async with realdb.client(key="a", role="admin") as c:
            return await c.delete(f"/api/admin/users/{pat['user_id']}")

    override, deleted = await asyncio.gather(_delete_override(realdb, pat["user_id"]), plain())

    assert override.status_code == 204, override.text
    assert deleted.status_code in (404, 409), deleted.text
    assert not await _exists(realdb, pat["user_id"])
    assert len(await _audit(realdb, "user.deleted", entity_id=pat["user_id"])) == 1
    assert len(await _audit(realdb, "user.delete_override", entity_id=pat["user_id"])) == 1
