"""No outside call while an invoice import holds its transaction (decisions §995).

``POST /invoices/import-csv`` writes a whole file in one transaction, and each
live row's checks can need an exchange rate and the LLM anomaly rule's answer.
Both are asked with nothing open and the file is then judged again; a row with
no answer in time is left out and reported, and the others import. Real
Postgres; the provider and the model are fakes that can look at, and change,
the database while they "think".
"""

from __future__ import annotations

import asyncio
import json
from decimal import Decimal

import pytest
from sqlalchemy import delete, event, select
from sqlalchemy.engine import Engine

from app.models.entity import Entity
from app.models.exception import Exception as APException
from app.models.invoice import Invoice, InvoiceStatus
from app.models.organization import Organization
from app.models.vendor import Vendor
from app.models.workflow import AuditLog, WorkflowInstance
from app.services import bulk_outside_answers, claude_client, csv_import, outside_answers
from tests.test_invoice_save_outside_answers import (
    CLEAN,
    FLAGGED,
    RATES,
    _assert_nothing_held,
    _holds,
    _model,
    _provider,
)

HEADER = "invoice_number,vendor_name,amount,currency,status\n"


@pytest.fixture(autouse=True)
def _platform_claude(monkeypatch):
    monkeypatch.setattr(claude_client, "platform_claude_configured", lambda: True)
    # One call at a time, so which row is asked about when is known.
    monkeypatch.setattr(bulk_outside_answers, "BATCH_ASK_CONCURRENCY", 1)


async def _setup(realdb, *, rule):
    """A vendor with one approved bill for the model to compare rows with."""
    mk, info = realdb.sessionmaker("a"), realdb.info("a")
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, info.org_id)
        org.settings = {
            **(org.settings or {}),
            "reporting_currency": "USD",
            "fraud_rules": {"llm_anomaly_enabled": rule},
        }
        await s.commit()
    async with mk() as s:
        entity_id = (
            await s.execute(select(Entity.id).where(Entity.is_default.is_(True)).limit(1))
        ).scalar_one()
        s.add(Vendor(organization_id=info.org_id, name="Known Co", entity_id=entity_id))
        await s.commit()
    await _bill(realdb, "OLD-1", status=InvoiceStatus.approved)
    return mk


async def _bill(realdb, number, *, vendor="Known Co", linked=True, **fields):
    """A bill another session commits while the import is waiting."""
    async with realdb.sessionmaker("a")() as s:
        row = (await s.execute(select(Vendor).where(Vendor.name == "Known Co"))).scalar_one()
        s.add(
            Invoice(
                organization_id=row.organization_id,
                entity_id=row.entity_id,
                vendor_id=row.id if linked else None,
                vendor_name=vendor,
                invoice_number=number,
                amount=Decimal("77.10"),
                currency="USD",
                **{"status": InvoiceStatus.new, **fields},
            )
        )
        await s.commit()


async def _import(realdb, *rows):
    text = HEADER + "".join(f"{row}\n" for row in rows)
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post("/api/invoices/import-csv", files={"file": ("i.csv", text, "text/csv")})
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _stored(mk):
    async with mk() as s:
        rows = (await s.execute(select(Invoice))).scalars().all()
    return {row.invoice_number: row for row in rows if row.invoice_number != "OLD-1"}


async def _audited(mk, action):
    async with mk() as s:
        rows = await s.execute(select(AuditLog.entity_id).where(AuditLog.action == action))
        return sorted(rows.scalars())


def _outcome(body):
    return body["imported"], body["skipped"], [(e["row"], e["code"]) for e in body["errors"]]


async def test_no_transaction_is_open_while_the_file_asks(realdb, monkeypatch):
    mk = await _setup(realdb, rule=True)
    free: list[str] = []

    async def while_rate(_n):
        await _assert_nothing_held(mk)
        free.append("rate")

    async def while_model(_n):
        await _assert_nothing_held(mk)
        free.append("model")

    asked = _provider(monkeypatch, during=while_rate)
    fake = _model(monkeypatch, FLAGGED, FLAGGED, FLAGGED, during=while_model)
    # In lambda mode this sends the rows at once, so an attempt that is rolled
    # back must not have reached it.
    batches: list[list[str]] = []
    dispatch = csv_import.dispatch_audit_batch

    async def _dispatch(db, *, organization_id, events):
        batches.append([e.action for e in events])
        return await dispatch(db, organization_id=organization_id, events=events)

    monkeypatch.setattr(csv_import, "dispatch_audit_batch", _dispatch)

    body = await _import(
        realdb,
        "A-1,Known Co,512.34,EUR,new",
        "A-2,Known Co,612.34,EUR,rejected",
        "A-3,Known Co,712.34,GBP,new",
        "A-4,Fresh Co,812.34,USD,new",
        # History is not checked, so it is not asked about.
        "A-5,Known Co,912.34,JPY,paid",
    )
    assert _outcome(body) == (5, 0, [])
    # Both callers swallow errors, so the probes must be seen to have passed.
    assert sorted(free) == ["model"] * 3 + ["rate"] * 2
    assert sorted(asked) == [("EUR", "USD"), ("GBP", "USD")]  # a pair is read once
    assert len(fake.calls) == 3  # Fresh Co has no approved history
    # One call for the file, with one row for each thing created.
    assert batches == [["vendor.imported_csv", *["invoice.imported_csv"] * 5]]

    stored = await _stored(mk)
    assert await _audited(mk, "invoice.imported_csv") == sorted(i.id for i in stored.values())
    for number in ("A-1", "A-2", "A-3"):
        row = stored[number]
        expected = (row.amount * RATES[row.currency]).quantize(Decimal("0.01"))
        assert row.reporting_amount == expected
        assert len(await _holds(mk, row.id)) == 1
    importer = realdb.info("a").users["ap_manager"]
    assert {row.uploaded_by_id for row in stored.values()} == {importer}
    async with mk() as s:
        instances = (await s.execute(select(WorkflowInstance.invoice_id))).scalars().all()
    assert sorted(instances) == sorted(i.id for i in stored.values())


async def test_a_duplicate_that_lands_during_the_ask_is_judged(realdb, monkeypatch):
    """The same number is skipped, the same number formatted differently is a
    row error, and one only the duplicate gate can see is flagged."""
    mk = await _setup(realdb, rule=False)

    async def during(_n):
        await _bill(realdb, "DUP-1")
        await _bill(realdb, "DUP-002")
        await _bill(realdb, "DUP-3", linked=False)

    _provider(monkeypatch, during=during)
    body = await _import(
        realdb,
        "DUP-1,Known Co,10.10,EUR,new",
        "DUP-2,Known Co,20.20,EUR,new",
        "DUP-3,Known Co,30.30,EUR,new",
    )
    assert _outcome(body) == (1, 2, [(3, "csv_invoice_number_matches_existing")])
    async with mk() as s:
        [landed] = (await s.execute(select(Invoice).where(Invoice.currency == "EUR"))).scalars()
        [hold] = (
            await s.execute(select(APException).where(APException.invoice_id == landed.id))
        ).scalars()
    assert landed.invoice_number == "DUP-3"
    assert (hold.exception_type, hold.status) == ("duplicate", "open")


async def test_a_rate_first_needed_after_the_ask_is_asked_for(realdb, monkeypatch):
    """The second row was a repeat until the bill it repeated was deleted."""
    mk = await _setup(realdb, rule=False)
    await _bill(realdb, "R-2")

    async def during(n):
        if n == 1:
            async with mk() as s:
                await s.execute(delete(Invoice).where(Invoice.invoice_number == "R-2"))
                await s.commit()

    asked = _provider(monkeypatch, during=during)
    body = await _import(realdb, "R-1,Known Co,100.10,EUR,new", "R-2,Known Co,100.10,GBP,new")
    assert _outcome(body) == (2, 0, [])
    assert asked == [("EUR", "USD"), ("GBP", "USD")]
    assert (await _stored(mk))["R-2"].reporting_amount == Decimal("130.13")


async def test_history_that_changes_during_the_ask_is_asked_about_again(realdb, monkeypatch):
    mk = await _setup(realdb, rule=True)

    async def during(n):
        if n == 1:
            await _bill(realdb, "MEANWHILE-9", status=InvoiceStatus.approved)

    fake = _model(monkeypatch, FLAGGED, CLEAN, during=during)
    body = await _import(realdb, "H-1,Known Co,512.34,USD,new")
    assert _outcome(body) == (1, 0, [])
    assert len(fake.calls) == 2
    assert "MEANWHILE-9" in json.dumps(fake.calls[1]["messages"])
    # The finding about the older history did not survive it.
    assert await _holds(mk, (await _stored(mk))["H-1"].id) == []


async def test_a_new_vendors_own_history_in_the_file_settles(realdb, monkeypatch):
    """The vendor and its paid bills are created by this file, so they are made
    again on each attempt; the answer must still be about them."""
    mk = await _setup(realdb, rule=True)
    fake = _model(monkeypatch, FLAGGED)
    body = await _import(
        realdb,
        "P-1,Brand New Co,10.10,USD,paid",
        "P-2,Brand New Co,11.10,USD,done",
        "P-3,Brand New Co,999.10,USD,new",
    )
    assert _outcome(body) == (3, 0, [])
    assert len(fake.calls) == 1
    assert len(await _holds(mk, (await _stored(mk))["P-3"].id)) == 1
    assert len(await _audited(mk, "vendor.imported_csv")) == 1


async def test_a_row_out_of_time_is_left_out_and_lands_on_the_next_import(realdb, monkeypatch):
    mk = await _setup(realdb, rule=True)
    monkeypatch.setattr(bulk_outside_answers, "BATCH_ASK_SECONDS", 1.0)

    async def during(n):
        if n == 2:
            await asyncio.Event().wait()  # never answers; the time bound ends it

    file = (
        "T-1,Known Co,512.34,USD,new",
        "T-9,Slow Co,5.10,USD,paid",
        "T-02,Known Co,612.34,USD,new",
        # The same number as the row left out: it must not land in its place.
        "T-2,Known Co,613.34,USD,new",
        ",Known Co,1.00,USD,new",
    )
    fake = _model(monkeypatch, CLEAN, CLEAN, during=during)
    body = await _import(realdb, *file)
    assert _outcome(body) == (
        2,
        3,
        [
            (4, "invoice_checks_unsettled"),
            (5, "csv_invoice_number_matches_row"),
            (6, "csv_invoice_number_required"),
        ],
    )
    assert len(fake.calls) == 1  # no second round once the time is spent
    stored = await _stored(mk)
    assert set(stored) == {"T-1", "T-9"}
    assert await _audited(mk, "invoice.imported_csv") == sorted(i.id for i in stored.values())

    # The same file again: what is in is skipped and asks nothing.
    fake = _model(monkeypatch, CLEAN)
    body = await _import(realdb, *file)
    assert body["imported"] == 1
    assert len(fake.calls) == 1
    assert set(await _stored(mk)) == {"T-1", "T-9", "T-02"}


async def test_a_row_that_never_settles_leaves_no_vendor_behind(realdb, monkeypatch):
    """A stub only a left-out row names goes with it; one another row still
    names stays."""
    mk = await _setup(realdb, rule=False)
    monkeypatch.setattr(bulk_outside_answers, "BATCH_ASK_SECONDS", 0.5)

    async def during(_n):
        await asyncio.Event().wait()

    _provider(monkeypatch, during=during)
    body = await _import(
        realdb,
        "V-1,Only Co,10.10,EUR,new",
        "V-2,Shared Co,20.10,EUR,new",
        "V-3,Shared Co,30.10,USD,new",
    )
    assert _outcome(body) == (
        1,
        2,
        [(2, "invoice_checks_unsettled"), (3, "invoice_checks_unsettled")],
    )
    assert set(await _stored(mk)) == {"V-3"}
    async with mk() as s:
        vendors = {v.name: v.id for v in (await s.execute(select(Vendor))).scalars()}
    assert set(vendors) == {"Known Co", "Shared Co"}
    assert await _audited(mk, "vendor.imported_csv") == [vendors["Shared Co"]]


async def test_asking_stops_after_the_last_round(realdb, monkeypatch):
    mk = await _setup(realdb, rule=True)

    async def during(n):
        await _bill(realdb, f"MOVING-{n}", status=InvoiceStatus.approved)

    fake = _model(monkeypatch, *[CLEAN] * 9, during=during)
    body = await _import(realdb, "N-1,Known Co,512.34,USD,new", "N-2,Fresh Co,5.10,USD,new")
    assert _outcome(body) == (1, 1, [(2, "invoice_checks_unsettled")])
    assert len(fake.calls) == outside_answers.OUTSIDE_ASK_ATTEMPTS
    assert "N-1" not in await _stored(mk)


async def test_a_file_with_nothing_to_ask_is_written_once(realdb, monkeypatch):
    await _setup(realdb, rule=False)
    asked = _provider(monkeypatch)
    inserts: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO vendors"):
            inserts.append(statement)

    event.listen(Engine, "before_cursor_execute", record)
    try:
        body = await _import(realdb, "O-1,Once Co,10.10,USD,new", "O-2,Once Co,20.10,EUR,paid")
    finally:
        event.remove(Engine, "before_cursor_execute", record)
    assert _outcome(body) == (2, 0, [])
    assert (len(inserts), asked) == (1, [])
