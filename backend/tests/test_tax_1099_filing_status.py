"""Checking a pending 1099 filing's status with the partner (decisions §914).

``POST /api/tax/1099/filings/{id}/check-status`` is the only thing that moves a
stored ``pending`` filing. It has to move it on an explicit final answer and
on nothing else, once, with an audit row, and hold nothing while the partner
answers. What counts as final is ``base.final_answer``, proven without a
database in ``test_tax_filing_adapters.py``.
"""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import func, select, text

from app.models.tax_filing import Tax1099Filing
from app.models.workflow import AuditLog
from app.services.tax_filing_adapters.mock_adapter import MockTaxFilingAdapter
from tests.test_tax import _make_paid_vendor

pytestmark = pytest.mark.asyncio

YEAR = 2026
_ADAPTER = "app.api.tax.get_tax_filing_adapter"


def _partner(**config) -> MockTaxFilingAdapter:
    return MockTaxFilingAdapter({"simulate": "async_ack", **config})


def _url(filing_id) -> str:
    return f"/api/tax/1099/filings/{filing_id}/check-status"


async def _file_pending(realdb, *, vendors: int = 1) -> str:
    """A batch the partner acknowledged and has not answered."""
    for i in range(vendors):
        await _make_paid_vendor(realdb, "a", name=f"Filed {i}", amount="3000.00", year=YEAR)
    with patch(_ADAPTER, return_value=_partner()):
        async with realdb.client(key="a", role="ap_manager") as c:
            filed = await c.post("/api/tax/1099/file", json={"year": YEAR})
    assert filed.status_code == 200, filed.text
    assert filed.json()["status"] == "pending"
    return filed.json()["filing_id"]


async def _check(realdb, filing_id, adapter, *, role: str = "ap_manager"):
    with patch(_ADAPTER, return_value=adapter):
        async with realdb.client(key="a", role=role) as c:
            return await c.post(_url(filing_id))


async def _row(realdb, filing_id) -> Tax1099Filing:
    async with realdb.sessionmaker("a")() as s:
        return await s.get(Tax1099Filing, uuid.UUID(filing_id))


async def _changes(realdb) -> list[AuditLog]:
    async with realdb.sessionmaker("a")() as s:
        rows = await s.execute(
            select(AuditLog)
            .where(AuditLog.action == "tax_1099.status_changed")
            .order_by(AuditLog.created_at)
        )
        return list(rows.scalars().all())


async def test_a_final_answer_is_recorded_once_with_its_audit_row(realdb):
    filing_id = await _file_pending(realdb, vendors=2)
    before = await _row(realdb, filing_id)
    # Which forms were sent comes from the filing's own rows (decisions §984),
    # not from the breakdown in `result`.
    async with realdb.sessionmaker("a")() as s:
        await s.execute(text("UPDATE tax_1099_filings SET result = result - 'form_type'"))
        await s.commit()

    first = await _check(realdb, filing_id, _partner(simulate_status="partial"))
    assert first.status_code == 200, first.text
    body = first.json()
    assert (body["status"], body["changed"], body["form_type"]) == ("partial", True, "1099-NEC")
    assert (body["submitted_count"], body["accepted_count"], body["rejected_count"]) == (2, 1, 1)

    # Final: a repeat is answered from the store, whatever the partner says now.
    async def _never(**_kwargs):
        raise AssertionError("a filing already final must not reach the partner")

    asked_again = SimpleNamespace(provider_name="mock", read_status=_never)
    repeat = await _check(realdb, filing_id, asked_again)
    assert repeat.status_code == 200, repeat.text
    assert (repeat.json()["status"], repeat.json()["changed"]) == ("partial", False)

    after = await _row(realdb, filing_id)
    assert after.status == "partial"
    assert after.confirmation_number == before.confirmation_number
    assert sorted(f["accepted"] for f in after.result["forms"]) == [False, True]
    # The record of what was sent is untouched.
    for kept in ("box_breakdown", "partner_reference"):
        assert after.result[kept] == before.result[kept]

    (audit,) = await _changes(realdb)
    assert str(audit.entity_id) == filing_id
    assert audit.actor_id == realdb.info("a").users["ap_manager"]
    assert (audit.details["previous_status"], audit.details["status"]) == ("pending", "partial")
    assert audit.details["form_type"] == "1099-NEC"
    assert audit.details["partner_reference"] == before.result["partner_reference"]

    # The vendor turned away is owed a form; the one accepted is not.
    async with realdb.client(key="a", role="cfo") as c:
        report = (await c.get("/api/tax/1099-report", params={"year": YEAR})).json()
    assert report["filing_in_force"] is True
    assert report["vendor_count_form_owed_after_filing"] == 1


async def test_no_final_answer_writes_nothing(realdb):
    """Still pending at the partner, or a word this code does not know."""
    filing_id = await _file_pending(realdb)
    before = await _row(realdb, filing_id)
    for word in ("pending", "transmitted"):
        answer = await _check(realdb, filing_id, _partner(simulate_status=word))
        assert answer.status_code == 200, answer.text
        assert (answer.json()["status"], answer.json()["changed"]) == ("pending", False)
    after = await _row(realdb, filing_id)
    assert (after.status, after.result, after.updated_at) == (
        "pending",
        before.result,
        before.updated_at,
    )
    assert await _changes(realdb) == []


async def test_a_rejection_frees_the_key_and_the_resend_names_what_it_replaces(realdb):
    filing_id = await _file_pending(realdb)
    checked = await _check(realdb, filing_id, _partner(simulate_status="rejected"))
    assert checked.status_code == 200, checked.text
    assert (checked.json()["status"], checked.json()["changed"]) == ("rejected", True)

    async with realdb.client(key="a", role="ap_manager") as c:
        resent = await c.post("/api/tax/1099/file", json={"year": YEAR})
    assert resent.status_code == 200, resent.text
    assert resent.json()["already_filed"] is False
    assert resent.json()["replaces_filing_id"] == filing_id

    async with realdb.client(key="a", role="cfo") as c:
        report = (await c.get("/api/tax/1099-report", params={"year": YEAR})).json()
        other_year = (await c.get("/api/tax/1099-report", params={"year": YEAR - 1})).json()
    first, second = report["filings"]
    assert (first["filing_id"], first["status"], first["attempt"]) == (filing_id, "rejected", 1)
    assert first["replaces_filing_id"] is None
    assert (second["status"], second["attempt"]) == ("accepted", 2)
    assert second["replaces_filing_id"] == filing_id
    assert second["replaces_submitted_at"] == first["submitted_at"]
    assert other_year["filings"] == []


async def test_a_status_that_cannot_be_read_is_refused_and_changes_nothing(realdb):
    """No confirmed way to ask (the real `tax1099` adapter), another provider
    configured since, or a partner that fails: coded, and still pending."""
    from app.services.tax_filing_adapters.tax1099_adapter import Tax1099FilingAdapter

    filing_id = await _file_pending(realdb)

    async def _down(**_kwargs):
        raise RuntimeError("https://partner.example/?key=secret")

    failing = SimpleNamespace(provider_name="mock", read_status=_down)
    failed = await _check(realdb, filing_id, failing)
    assert failed.status_code == 502, failed.text
    assert failed.json()["detail"]["code"] == "tax_1099_status_unavailable"
    assert "secret" not in failed.text

    # A filing `mock` holds is never asked of `tax1099`.
    moved = await _check(realdb, filing_id, Tax1099FilingAdapter({"api_key": "k"}))
    assert moved.status_code == 409, moved.text
    assert moved.json()["detail"]["code"] == "tax_1099_filing_provider_changed"
    assert moved.json()["detail"]["params"] == {"provider": "mock"}

    async with realdb.sessionmaker("a")() as s:
        (await s.get(Tax1099Filing, uuid.UUID(filing_id))).provider = "tax1099"
        await s.commit()
    unsupported = await _check(realdb, filing_id, Tax1099FilingAdapter({"api_key": "k"}))
    assert unsupported.status_code == 409, unsupported.text
    assert unsupported.json()["detail"]["code"] == "tax_1099_status_unsupported"

    assert (await _row(realdb, filing_id)).status == "pending"
    assert await _changes(realdb) == []


async def test_only_the_roles_that_file_may_check_and_only_their_own_filing(realdb):
    filing_id = await _file_pending(realdb)
    for role in ("cfo", "ap_clerk"):
        assert (await _check(realdb, filing_id, _partner(), role=role)).status_code == 403
    assert (await _check(realdb, uuid.uuid4(), _partner())).status_code == 404
    async with realdb.client(key="b", role="admin") as c:
        assert (await c.post(_url(filing_id))).status_code == 404
    assert (await _row(realdb, filing_id)).status == "pending"
    assert (await _check(realdb, filing_id, _partner(), role="admin")).status_code == 200


async def test_two_checks_at_once_hold_nothing_and_record_one_change(realdb):
    """Both ask the partner before either records, which is only possible when
    neither holds the row across the call; a third session locks the row in
    that window. The first to lock records its answer; the other, holding a
    DIFFERENT final answer, finds the filing settled and leaves it."""
    filing_id = await _file_pending(realdb)
    both_asked = asyncio.Event()
    answers = iter(("accepted", "rejected"))
    asked = 0
    row_was_free = False

    async def _read(**kwargs):
        nonlocal asked, row_was_free
        asked += 1
        word = next(answers)
        if asked == 2:
            async with realdb.sessionmaker("a")() as s:
                await s.execute(
                    text("SELECT 1 FROM tax_1099_filings WHERE id = :i FOR UPDATE NOWAIT"),
                    {"i": filing_id},
                )
                await s.rollback()
            row_was_free = True
            both_asked.set()
        await asyncio.wait_for(both_asked.wait(), timeout=30)
        return await _partner(simulate_status=word).read_status(**kwargs)

    adapter = SimpleNamespace(provider_name="mock", read_status=_read)
    with patch(_ADAPTER, return_value=adapter):
        async with realdb.client(key="a", role="ap_manager") as c:
            results = await asyncio.gather(c.post(_url(filing_id)), c.post(_url(filing_id)))

    assert [r.status_code for r in results] == [200, 200], [r.text for r in results]
    assert asked == 2
    assert row_was_free
    assert sorted(r.json()["changed"] for r in results) == [False, True]
    winner = next(r.json() for r in results if r.json()["changed"])
    assert {r.json()["status"] for r in results} == {winner["status"]}
    assert (await _row(realdb, filing_id)).status == winner["status"]
    (audit,) = await _changes(realdb)
    assert audit.details["status"] == winner["status"]
    async with realdb.sessionmaker("a")() as s:
        assert await s.scalar(select(func.count()).select_from(Tax1099Filing)) == 1


async def test_no_transaction_is_open_on_either_database_while_the_partner_answers(realdb):
    filing_id = await _file_pending(realdb)
    left_open: dict[str, int] = {}

    async def _read(**kwargs):
        makers = {"tenant": realdb.sessionmaker("a"), "control": realdb.control_sessionmaker()}
        for name, maker in makers.items():
            async with maker() as s:
                left_open[name] = await s.scalar(
                    text(
                        "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                        "AND state LIKE 'idle in transaction%' AND pid <> pg_backend_pid()"
                    )
                )
        return await _partner().read_status(**kwargs)

    checked = await _check(
        realdb, filing_id, SimpleNamespace(provider_name="mock", read_status=_read)
    )
    assert checked.status_code == 200, checked.text
    assert left_open == {"tenant": 0, "control": 0}
