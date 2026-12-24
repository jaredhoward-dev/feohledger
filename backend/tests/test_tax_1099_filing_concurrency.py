"""Real-Postgres concurrency test for 1099 e-filing idempotency (issue #166).

BUG: ``POST /api/tax/1099/file`` used check-then-act ordering — it called the
partner adapter's ``submit_batch`` (a real, consequential IRS e-file
submission) BEFORE inserting the ``(organization_id, idempotency_key)``
idempotency row. Two concurrent submits with the same key both read "no
existing filing yet", both called the partner (a duplicate IRS filing —
a real-world consequence, not just a DB inconsistency), and only THEN did
the loser's insert hit the unique constraint and 500 out — too late to
prevent the double-file.

FIX: reserve the idempotency row (``status="pending"``) and flush it BEFORE
calling the partner, mirroring the "claim the slot first" pattern already
used for money-moving writes elsewhere in this codebase (the payment run's
row-lock-then-flip-to-executing ordering in ``api/payments.py::execute_
payment_run``, proven by ``tests/test_payment_concurrency.py``, and the
claim-before-upload ordering in ``services/peppol_receive.py``). A concurrent
duplicate now hits the unique constraint immediately and gets the winner's
stored result instead of ever reaching the partner a second time. If the
partner call itself fails after the slot is claimed, the placeholder row is
deleted so a legitimate retry isn't permanently blocked.

This is a genuine concurrency bug a mocked-session unit test cannot prove —
a single MagicMock session can't model two real DB connections racing to
insert the same unique key. Like ``test_payment_concurrency.py``, this uses
the ``realdb`` fixture's per-key session makers: each call hands back an
independent engine/connection, so two coroutines contend for the real
Postgres unique index, not a mock.

Requires the dev Postgres (``pnpm db:up``); skips otherwise, like every
other ``realdb`` test.
"""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.tax_filing import Tax1099Filing
from app.services.tax_filing_adapters.base import FilingBatchResult

pytestmark = pytest.mark.asyncio

YEAR = 2026


def _user(uid: uuid.UUID, role: str = "ap_manager"):
    return SimpleNamespace(id=uid, full_name="Concurrency Tester", roles=[role])


def _org(org_id: uuid.UUID):
    return SimpleNamespace(id=org_id, name="PyTest", slug="pytesta", settings={})


async def _seed_filable_vendor(realdb) -> None:
    """One vendor over the year's threshold, so the batch has a form in it: an
    empty batch is refused before anything is claimed (decisions §911)."""
    from datetime import datetime
    from decimal import Decimal

    from app.models.invoice import Invoice, InvoiceStatus
    from app.models.payment import Payment
    from app.models.vendor import Vendor

    org_id = realdb.info("a").org_id
    vendor_id, invoice_id = uuid.uuid4(), uuid.uuid4()
    async with realdb.sessionmaker("a")() as s:
        s.add(
            Vendor(
                id=vendor_id,
                name="Race Contractor",
                organization_id=org_id,
                tax_id="12-3456789",
                is_1099_eligible=True,
                tax_classification="individual",
            )
        )
        s.add(
            Invoice(
                id=invoice_id,
                organization_id=org_id,
                invoice_number="RACE-1",
                vendor_name="Race Contractor",
                vendor_id=vendor_id,
                amount=Decimal("3000.00"),
                currency="USD",
                status=InvoiceStatus.paid,
            )
        )
        await s.flush()
        s.add(
            Payment(
                id=uuid.uuid4(),
                invoice_id=invoice_id,
                amount=Decimal("3000.00"),
                status="completed",
                completed_at=datetime(YEAR, 6, 1),
            )
        )
        await s.commit()


async def test_concurrent_1099_file_calls_partner_exactly_once(realdb):
    """Two concurrent /1099/file submits with the SAME idempotency key must
    result in the partner adapter's submit_batch being called exactly ONCE.
    The loser gets the winner's stored (idempotent) result — never a second
    partner call, never a raw 500.
    """
    from app.api.tax import FileBatchRequest, file_1099_batch

    await _seed_filable_vendor(realdb)
    info = realdb.info("a")
    org_id = info.org_id
    admin_id = info.users["admin"]

    call_count = 0

    async def _counting_submit_batch(*, tax_year, forms, idempotency_key):
        nonlocal call_count
        call_count += 1
        # Yield control so both racers are genuinely in flight — the DB's
        # unique-constraint contention, not timing, is what serializes them.
        await asyncio.sleep(0)
        return FilingBatchResult(
            status="accepted",
            provider="mock",
            confirmation_number=f"CONF-{call_count}",
            tax_year=tax_year,
            submitted_count=len(forms),
            accepted_count=len(forms),
            rejected_count=0,
            forms=[],
        )

    adapter = SimpleNamespace(provider_name="mock", submit_batch=_counting_submit_batch)

    body = FileBatchRequest(year=YEAR, idempotency_key="race-key-166")

    async def _file_once():
        session_mk = realdb.sessionmaker("a")
        async with session_mk() as db:
            try:
                res = await file_1099_batch(
                    body=body,
                    db=db,
                    org=_org(org_id),
                    user=_user(admin_id),
                    org_id=org_id,
                )
                return ("ok", res)
            except HTTPException as exc:
                return ("http", exc.status_code)

    with patch("app.api.tax.get_tax_filing_adapter", return_value=adapter):
        results = await asyncio.gather(_file_once(), _file_once())

    assert call_count == 1, f"adapter.submit_batch called {call_count}x (double-filed!)"

    # Neither racer should ever see a raw 500 — the loser gets a clean
    # idempotent response (or, in the vanishingly rare case its own re-query
    # races again, an explicit 409 — but never an unhandled DB error).
    kinds = [kind for kind, _ in results]
    assert all(k in ("ok", "http") for k in kinds), results
    http_results = [r for kind, r in results if kind == "http"]
    assert all(code == 409 for code in http_results), (
        f"expected only clean 409s on the http path, got {http_results}"
    )

    oks = [r for kind, r in results if kind == "ok"]
    already_filed_flags = sorted(r["already_filed"] for r in oks)
    # Exactly one racer actually filed (already_filed=False); any other racer
    # that didn't 409 got the winner's stored, idempotent result.
    assert already_filed_flags.count(False) == 1, results
    confirmations = {r["confirmation_number"] for r in oks}
    assert len(confirmations) == 1, f"racers disagree on confirmation: {results}"

    # Exactly one filing row persisted for the key, in its final (non-pending)
    # state — no dangling reservation left behind.
    mk = realdb.sessionmaker("a")
    async with mk() as s:
        rows = (
            (
                await s.execute(
                    select(Tax1099Filing).where(Tax1099Filing.idempotency_key == "race-key-166")
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 1, f"expected exactly 1 filing row, got {len(rows)}"
        assert rows[0].status == "accepted"


async def test_a_send_in_flight_does_not_follow_a_concurrent_rejection_with_its_own(realdb):
    """Decisions §911. A batch rejected whole may be sent again, by a request
    made after the rejection. An identical send that was already waiting on
    the tax-year lock when the partner refused the first is answered 409 and
    never reaches the partner: one rejected row, one partner call.

    Ordered by events, not timing: the first send's partner call returns only
    once the second has read the key's state and is about to take the lock.
    """
    from app.api import tax as tax_api
    from app.api.tax import FileBatchRequest, file_1099_batch

    await _seed_filable_vendor(realdb)
    info = realdb.info("a")
    org_id = info.org_id
    admin_id = info.users["admin"]

    second_at_the_lock = asyncio.Event()
    lock_calls = 0
    real_lock_sql = tax_api.tax_year_lock_sql

    def _counting_lock_sql(*args, **kwargs):
        nonlocal lock_calls
        lock_calls += 1
        if lock_calls == 2:
            second_at_the_lock.set()
        return real_lock_sql(*args, **kwargs)

    partner_calls = 0

    async def _reject_whole(*, tax_year, forms, idempotency_key):
        nonlocal partner_calls
        partner_calls += 1
        await second_at_the_lock.wait()
        return FilingBatchResult(
            status="rejected",
            provider="mock",
            confirmation_number=None,
            tax_year=tax_year,
            submitted_count=len(forms),
            accepted_count=0,
            rejected_count=len(forms),
            forms=[],
        )

    adapter = SimpleNamespace(provider_name="mock", submit_batch=_reject_whole)
    body = FileBatchRequest(year=YEAR, idempotency_key="race-rejected-911")

    async def _file_once():
        async with realdb.sessionmaker("a")() as db:
            try:
                res = await file_1099_batch(
                    body=body, db=db, org=_org(org_id), user=_user(admin_id), org_id=org_id
                )
                return ("ok", res)
            except HTTPException as exc:
                return ("http", exc.status_code)

    with (
        patch("app.api.tax.get_tax_filing_adapter", return_value=adapter),
        patch("app.api.tax.tax_year_lock_sql", _counting_lock_sql),
    ):
        results = await asyncio.gather(_file_once(), _file_once())

    assert partner_calls == 1, f"partner called {partner_calls}x"
    assert sorted(kind for kind, _ in results) == ["http", "ok"], results
    assert [r for kind, r in results if kind == "http"] == [409]
    sent = next(r for kind, r in results if kind == "ok")
    assert sent["status"] == "rejected"
    assert sent["already_filed"] is False
    assert sent["attempt"] == 1

    async with realdb.sessionmaker("a")() as s:
        rows = (
            (
                await s.execute(
                    select(Tax1099Filing).where(
                        Tax1099Filing.idempotency_key == "race-rejected-911"
                    )
                )
            )
            .scalars()
            .all()
        )
    assert [r.status for r in rows] == ["rejected"]
