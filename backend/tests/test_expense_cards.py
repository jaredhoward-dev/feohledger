"""Real-DB coverage for the corporate-card-transaction router (Expense
Management WF4) — ``backend/app/api/expense_cards.py``.

Covers CSV import + dedupe-skip, virtual-card sync + dedupe, match-suggestion
amount/date windowing, match/unmatch round-trip with both-sides linkage +
``payment_method``, create-expense-from-card, ignore, already-matched
rejection, RBAC denial, and tenant isolation. Money round-trips exact through
``Numeric(15, 2)``; audit rows are asserted on the trail.
"""

import asyncio
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.entity import Entity
from app.models.expense import CorporateCardTransaction, Expense
from app.models.virtual_card import VirtualCard
from app.models.workflow import AuditLog


async def _default_entity_id(session) -> uuid.UUID:
    return (await session.execute(select(Entity.id).where(Entity.is_default))).scalar_one()


def _csv(*lines: str) -> bytes:
    return ("\n".join(lines) + "\n").encode("utf-8")


_HEADER = "external_txn_id,date,posted_date,merchant,amount,currency,card_last_four,card_ref"


# ---------------------------------------------------------------------------
# CSV import + dedupe
# ---------------------------------------------------------------------------


async def test_import_csv_creates_rows(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    csv_bytes = _csv(
        _HEADER,
        "ext-1,2026-06-01,2026-06-02,Uber,42.50,USD,1234,corp-card-a",
        "ext-2,2026-06-03,,Delta,500.00,USD,1234,corp-card-a",
    )
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            "/api/corporate-card-transactions/import-csv",
            files={"file": ("cards.csv", csv_bytes, "text/csv")},
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["imported"] == 2
    assert body["skipped"] == 0

    async with mk() as s:
        rows = (await s.execute(select(CorporateCardTransaction))).scalars().all()
        assert len(rows) == 2
        by_ext = {r.external_txn_id: r for r in rows}
        assert by_ext["ext-1"].amount == Decimal("42.50")  # exact Numeric round-trip
        assert by_ext["ext-1"].card_last_four == "1234"
        assert by_ext["ext-1"].reconciliation_status == "unmatched"
        # All rows in one upload share an import_batch stamp.
        assert by_ext["ext-1"].import_batch == by_ext["ext-2"].import_batch
        assert by_ext["ext-1"].organization_id == org_id


async def test_import_csv_rejects_oversized_file(realdb):
    """Issue #181: a multi-gigabyte "CSV" must be rejected with 413 before
    it's ever parsed — mirrors the vendors/invoices import guard."""
    from app.services.csv_import import MAX_CSV_IMPORT_SIZE

    mk = realdb.sessionmaker("a")
    oversized = _HEADER.encode() + b"\n" + b"A" * (MAX_CSV_IMPORT_SIZE + 1)
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            "/api/corporate-card-transactions/import-csv",
            files={"file": ("cards.csv", oversized, "text/csv")},
        )
    assert resp.status_code == 413

    async with mk() as s:
        rows = (await s.execute(select(CorporateCardTransaction))).scalars().all()
        assert rows == []  # nothing was parsed or persisted


async def test_import_csv_dedupes_on_reimport(realdb):
    mk = realdb.sessionmaker("a")
    csv_bytes = _csv(
        _HEADER,
        "dup-1,2026-06-01,,Uber,10.00,USD,1234,c",
        "dup-2,2026-06-02,,Lyft,20.00,USD,1234,c",
    )
    async with realdb.client(key="a", role="ap_manager") as c:
        first = await c.post(
            "/api/corporate-card-transactions/import-csv",
            files={"file": ("cards.csv", csv_bytes, "text/csv")},
        )
        assert first.json()["imported"] == 2
        # Re-import the same file — every row is a dedupe skip.
        second = await c.post(
            "/api/corporate-card-transactions/import-csv",
            files={"file": ("cards.csv", csv_bytes, "text/csv")},
        )
    body = second.json()
    assert body["imported"] == 0
    assert body["skipped"] == 2

    async with mk() as s:
        rows = (await s.execute(select(CorporateCardTransaction))).scalars().all()
        assert len(rows) == 2  # no duplicate rows landed


async def test_import_csv_dedupes_within_one_file(realdb):
    mk = realdb.sessionmaker("a")
    csv_bytes = _csv(
        _HEADER,
        "same,2026-06-01,,Uber,10.00,USD,1234,c",
        "same,2026-06-01,,Uber,10.00,USD,1234,c",
    )
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            "/api/corporate-card-transactions/import-csv",
            files={"file": ("cards.csv", csv_bytes, "text/csv")},
        )
    body = resp.json()
    assert body["imported"] == 1
    assert body["skipped"] == 1
    async with mk() as s:
        rows = (await s.execute(select(CorporateCardTransaction))).scalars().all()
        assert len(rows) == 1


# ---------------------------------------------------------------------------
# Virtual-card sync
# ---------------------------------------------------------------------------


async def _seed_invoice_id(session, org_id):
    from app.models.invoice import Invoice

    inv = Invoice(
        organization_id=org_id,
        invoice_number=f"INV-{uuid.uuid4().hex[:8]}",
        vendor_name="Acme",
        amount=Decimal("1.00"),
        currency="USD",
    )
    session.add(inv)
    await session.flush()
    return inv.id


async def test_sync_virtual_cards_creates_and_dedupes(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    async with mk() as s:
        ent = await _default_entity_id(s)
        # One card per invoice — production issues a single live card per
        # invoice (enforced by uq_virtual_cards_one_live_per_invoice), so each
        # seeded card gets its own invoice.
        for n, amt in (("pc1", "120.00"), ("pc2", "75.50")):
            s.add(
                VirtualCard(
                    organization_id=org_id,
                    entity_id=ent,
                    invoice_id=await _seed_invoice_id(s, org_id),
                    card_provider="mock",
                    provider_card_id=n,
                    amount_limit=Decimal("500.00"),
                    amount_charged=Decimal(amt),
                    charged_at=datetime(2026, 6, 5, tzinfo=UTC),
                    merchant_name="AWS",
                    last_four="9999",
                    status="charged",
                    currency="USD",
                )
            )
        # A non-charged card must NOT be synced.
        s.add(
            VirtualCard(
                organization_id=org_id,
                entity_id=ent,
                invoice_id=await _seed_invoice_id(s, org_id),
                card_provider="mock",
                provider_card_id="pc3",
                amount_limit=Decimal("500.00"),
                status="created",
            )
        )
        await s.commit()

    async with realdb.client(key="a", role="ap_manager") as c:
        first = await c.post("/api/corporate-card-transactions/sync-virtual-cards")
        assert first.status_code == 200, first.text
        assert first.json() == {"created": 2, "skipped": 0}
        # Re-run is idempotent.
        second = await c.post("/api/corporate-card-transactions/sync-virtual-cards")
        assert second.json() == {"created": 0, "skipped": 2}

    async with mk() as s:
        rows = (await s.execute(select(CorporateCardTransaction))).scalars().all()
        assert len(rows) == 2
        by_ext = {r.external_txn_id: r for r in rows}
        assert "vc:pc1" in by_ext and "vc:pc2" in by_ext
        assert by_ext["vc:pc1"].amount == Decimal("120.00")
        assert by_ext["vc:pc1"].virtual_card_id is not None
        assert by_ext["vc:pc1"].txn_date == date(2026, 6, 5)
        assert by_ext["vc:pc1"].merchant == "AWS"


# ---------------------------------------------------------------------------
# Match suggestions
# ---------------------------------------------------------------------------


async def _make_txn(realdb, *, merchant="Uber", amount="42.50", txn_date="2026-06-01"):
    external_id = f"t-{uuid.uuid4().hex[:8]}"
    csv_bytes = _csv(
        _HEADER,
        f"{external_id},{txn_date},,{merchant},{amount},USD,1234,c",
    )
    async with realdb.client(key="a", role="ap_manager") as c:
        await c.post(
            "/api/corporate-card-transactions/import-csv",
            files={"file": ("cards.csv", csv_bytes, "text/csv")},
        )
        rows = (await c.get("/api/corporate-card-transactions")).json()["items"]
    # The row this call imported, not whichever sorts first: two identical
    # card lines in one test would otherwise both resolve to the same id.
    (row,) = [r for r in rows if r["external_txn_id"] == external_id]
    return row["id"]


async def _make_expense(realdb, *, amount="42.50", expense_date="2026-06-01", merchant="Uber"):
    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.post(
            "/api/expenses",
            json={
                "expense_date": expense_date,
                "merchant": merchant,
                "amount": amount,
                "currency": "USD",
            },
        )
    return resp.json()["id"]


async def test_match_suggestions_amount_and_date_window(realdb):
    txn_id = await _make_txn(realdb, amount="42.50", txn_date="2026-06-10")
    in_window = await _make_expense(realdb, amount="42.50", expense_date="2026-06-12")
    # Same amount but outside the ±5d window — excluded.
    await _make_expense(realdb, amount="42.50", expense_date="2026-06-30")
    # In window but wrong amount — excluded.
    await _make_expense(realdb, amount="99.00", expense_date="2026-06-10")

    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.get(f"/api/corporate-card-transactions/{txn_id}/match-suggestions")
    assert resp.status_code == 200, resp.text
    suggestions = resp.json()
    ids = [s["expense"]["id"] for s in suggestions]
    assert in_window in ids
    assert len(ids) == 1


async def _make_txn_currency(realdb, *, currency, amount="100.00", txn_date="2026-06-01"):
    csv_bytes = _csv(
        _HEADER,
        f"t-{uuid.uuid4().hex[:8]},{txn_date},,Hotel,{amount},{currency},1234,c",
    )
    async with realdb.client(key="a", role="ap_manager") as c:
        await c.post(
            "/api/corporate-card-transactions/import-csv",
            files={"file": ("cards.csv", csv_bytes, "text/csv")},
        )
        rows = (await c.get("/api/corporate-card-transactions")).json()["items"]
    return rows[0]["id"]


async def _make_expense_currency(
    realdb, *, currency, amount="100.00", expense_date="2026-06-01", merchant="Hotel"
):
    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.post(
            "/api/expenses",
            json={
                "expense_date": expense_date,
                "merchant": merchant,
                "amount": amount,
                "currency": currency,
            },
        )
    return resp.json()["id"]


async def test_match_suggestions_are_currency_scoped(realdb):
    """A €100.00 expense is not the same money as a $100.00 card line. Without
    a currency predicate the candidate query offered it as an *exact-amount*
    suggestion and one click linked them."""
    txn_id = await _make_txn_currency(realdb, currency="USD", amount="100.00")
    eur_expense = await _make_expense_currency(realdb, currency="EUR", amount="100.00")
    usd_expense = await _make_expense_currency(realdb, currency="USD", amount="100.00")

    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.get(f"/api/corporate-card-transactions/{txn_id}/match-suggestions")
    assert resp.status_code == 200, resp.text
    ids = [s["expense"]["id"] for s in resp.json()]
    assert usd_expense in ids
    assert eur_expense not in ids


async def test_match_refuses_a_cross_currency_pair(realdb):
    """The suggestion query is a convenience; the client can send any
    `expense_id`, so `/match` is the control and re-checks."""
    txn_id = await _make_txn_currency(realdb, currency="USD", amount="100.00")
    eur_expense = await _make_expense_currency(realdb, currency="EUR", amount="100.00")

    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            f"/api/corporate-card-transactions/{txn_id}/match",
            json={"expense_id": eur_expense},
        )
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == {
        "code": "card_txn_currency_mismatch",
        "message": "Currency mismatch: transaction is USD, expense is EUR.",
        "params": {"transaction_currency": "USD", "expense_currency": "EUR"},
    }


# ---------------------------------------------------------------------------
# Match / unmatch round-trip + both-sides linkage + payment_method
# ---------------------------------------------------------------------------


async def test_match_unmatch_roundtrip(realdb):
    mk = realdb.sessionmaker("a")
    txn_id = await _make_txn(realdb)
    expense_id = await _make_expense(realdb)

    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            f"/api/corporate-card-transactions/{txn_id}/match",
            json={"expense_id": expense_id},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["reconciliation_status"] == "matched"
        assert resp.json()["matched_expense_id"] == expense_id

    async with mk() as s:
        txn = (
            await s.execute(
                select(CorporateCardTransaction).where(
                    CorporateCardTransaction.id == uuid.UUID(txn_id)
                )
            )
        ).scalar_one()
        exp = (
            await s.execute(select(Expense).where(Expense.id == uuid.UUID(expense_id)))
        ).scalar_one()
        assert str(txn.matched_expense_id) == expense_id
        assert str(exp.card_transaction_id) == txn_id
        assert exp.payment_method == "corporate_card"  # no virtual_card_id on txn
        actions = (
            (
                await s.execute(
                    select(AuditLog.action).where(
                        AuditLog.entity_type == "corporate_card_transaction"
                    )
                )
            )
            .scalars()
            .all()
        )
        assert "card_txn.matched" in actions

    # Unmatch — both sides cleared.
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(f"/api/corporate-card-transactions/{txn_id}/unmatch")
        assert resp.status_code == 200, resp.text
        assert resp.json()["reconciliation_status"] == "unmatched"
        assert resp.json()["matched_expense_id"] is None

    async with mk() as s:
        exp = (
            await s.execute(select(Expense).where(Expense.id == uuid.UUID(expense_id)))
        ).scalar_one()
        assert exp.card_transaction_id is None


async def test_match_virtual_card_sets_virtual_payment_method(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    async with mk() as s:
        ent = await _default_entity_id(s)
        inv_id = await _seed_invoice_id(s, org_id)
        s.add(
            VirtualCard(
                organization_id=org_id,
                entity_id=ent,
                invoice_id=inv_id,
                card_provider="mock",
                provider_card_id="pcvm",
                amount_limit=Decimal("500.00"),
                amount_charged=Decimal("60.00"),
                charged_at=datetime(2026, 6, 1, tzinfo=UTC),
                merchant_name="Slack",
                status="charged",
            )
        )
        await s.commit()
    async with realdb.client(key="a", role="ap_manager") as c:
        await c.post("/api/corporate-card-transactions/sync-virtual-cards")
        txn_id = (await c.get("/api/corporate-card-transactions")).json()["items"][0]["id"]
    expense_id = await _make_expense(realdb, amount="60.00", expense_date="2026-06-01")
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            f"/api/corporate-card-transactions/{txn_id}/match",
            json={"expense_id": expense_id},
        )
        assert resp.status_code == 200, resp.text
    async with mk() as s:
        exp = (
            await s.execute(select(Expense).where(Expense.id == uuid.UUID(expense_id)))
        ).scalar_one()
        assert exp.payment_method == "virtual_card"


async def test_match_already_matched_rejected(realdb):
    txn_id = await _make_txn(realdb)
    e1 = await _make_expense(realdb)
    e2 = await _make_expense(realdb)
    async with realdb.client(key="a", role="ap_manager") as c:
        ok = await c.post(
            f"/api/corporate-card-transactions/{txn_id}/match", json={"expense_id": e1}
        )
        assert ok.status_code == 200
        dup = await c.post(
            f"/api/corporate-card-transactions/{txn_id}/match", json={"expense_id": e2}
        )
        # Every refusal on this router is coded, with the English it answered
        # with as a plain string kept as `message` (decisions §361).
        assert dup.status_code == 409
        assert dup.json()["detail"] == {
            "code": "card_txn_already_matched",
            "message": "Transaction is already matched",
            "params": {},
        }
        again = await c.post(f"/api/corporate-card-transactions/{txn_id}/create-expense")
        assert again.status_code == 409
        assert again.json()["detail"]["code"] == "card_txn_already_matched"


async def test_match_refuses_an_expense_already_matched_elsewhere(realdb):
    """The expense side: an expense reconciled to one card line cannot be
    matched to a second."""
    first = await _make_txn(realdb)
    second = await _make_txn(realdb)
    expense_id = await _make_expense(realdb)
    async with realdb.client(key="a", role="ap_manager") as c:
        ok = await c.post(
            f"/api/corporate-card-transactions/{first}/match", json={"expense_id": expense_id}
        )
        assert ok.status_code == 200, ok.text
        dup = await c.post(
            f"/api/corporate-card-transactions/{second}/match", json={"expense_id": expense_id}
        )
    assert dup.status_code == 409, dup.text
    assert dup.json()["detail"] == {
        "code": "card_txn_expense_already_matched",
        "message": "Expense is already matched",
        "params": {},
    }


async def test_unmatch_on_unmatched_rejected(realdb):
    # Unmatching a never-matched txn is a 409 (no spurious audit row).
    mk = realdb.sessionmaker("a")
    txn_id = await _make_txn(realdb)
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(f"/api/corporate-card-transactions/{txn_id}/unmatch")
    assert resp.status_code == 409
    assert resp.json()["detail"] == {
        "code": "card_txn_not_matched",
        "message": "Transaction is not matched",
        "params": {},
    }

    async with mk() as s:
        actions = (
            (
                await s.execute(
                    select(AuditLog.action).where(
                        AuditLog.entity_type == "corporate_card_transaction"
                    )
                )
            )
            .scalars()
            .all()
        )
        assert "card_txn.unmatched" not in actions


# ---------------------------------------------------------------------------
# create-expense + ignore
# ---------------------------------------------------------------------------


async def test_create_expense_from_card(realdb):
    mk = realdb.sessionmaker("a")
    txn_id = await _make_txn(realdb, merchant="Hilton", amount="310.00", txn_date="2026-06-04")
    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.post(f"/api/corporate-card-transactions/{txn_id}/create-expense")
    assert resp.status_code == 200, resp.text
    assert resp.json()["reconciliation_status"] == "matched"

    async with mk() as s:
        exp = (await s.execute(select(Expense))).scalar_one()
        assert exp.amount == Decimal("310.00")
        assert exp.merchant == "Hilton"
        assert exp.expense_date == date(2026, 6, 4)
        assert exp.payment_method == "corporate_card"
        assert str(exp.card_transaction_id) == txn_id


async def test_ignore_card_transaction(realdb):
    txn_id = await _make_txn(realdb)
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(f"/api/corporate-card-transactions/{txn_id}/ignore")
    assert resp.status_code == 200, resp.text
    assert resp.json()["reconciliation_status"] == "ignored"


async def test_ignore_refuses_a_matched_transaction(realdb):
    """`ignore` used to flip the status unconditionally while leaving both FK
    legs set, stranding the pair: `/unmatch` 409s ("not matched") and `/match`
    / `/create-expense` 409 ("already matched"). Every other mutation on this
    router declares its legal source state."""
    txn_id = await _make_txn(realdb)
    expense_id = await _make_expense(realdb)
    async with realdb.client(key="a", role="ap_manager") as c:
        matched = await c.post(
            f"/api/corporate-card-transactions/{txn_id}/match",
            json={"expense_id": expense_id},
        )
        assert matched.status_code == 200, matched.text

        ignored = await c.post(f"/api/corporate-card-transactions/{txn_id}/ignore")
        assert ignored.status_code == 409, ignored.text
        assert ignored.json()["detail"] == {
            "code": "card_txn_matched_not_ignorable",
            "message": "Transaction is matched — unmatch it before ignoring.",
            "params": {},
        }

        # Still matched, and still reversible.
        unmatched = await c.post(f"/api/corporate-card-transactions/{txn_id}/unmatch")
        assert unmatched.status_code == 200, unmatched.text
        after = await c.post(f"/api/corporate-card-transactions/{txn_id}/ignore")
        assert after.status_code == 200, after.text
        assert after.json()["reconciliation_status"] == "ignored"


async def test_import_csv_keeps_negative_refund_rows(realdb):
    """`CorporateCardTransactionBase.amount` deliberately omits `ge=0` — a card
    refund / merchant credit is a real negative line on the feed. `import-csv`
    is the only route that creates feed rows, so rejecting `amount < 0` made
    the documented allowance unreachable and dropped every refund line."""
    mk = realdb.sessionmaker("a")
    ext = f"refund-{uuid.uuid4().hex[:8]}"
    csv_bytes = _csv(_HEADER, f"{ext},2026-06-05,,Delta,-125.00,USD,1234,corp-card-a")
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            "/api/corporate-card-transactions/import-csv",
            files={"file": ("cards.csv", csv_bytes, "text/csv")},
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["imported"] == 1
    assert body["errors"] == []

    async with mk() as s:
        row = (
            await s.execute(
                select(CorporateCardTransaction).where(
                    CorporateCardTransaction.external_txn_id == ext
                )
            )
        ).scalar_one()
        assert row.amount == Decimal("-125.00")  # exact Numeric, never float


async def test_import_csv_still_rejects_an_unparseable_amount(realdb):
    csv_bytes = _csv(_HEADER, "bad-amt,2026-06-05,,Delta,not-a-number,USD,1234,c")
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            "/api/corporate-card-transactions/import-csv",
            files={"file": ("cards.csv", csv_bytes, "text/csv")},
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["imported"] == 0
    assert body["errors"]


async def test_import_csv_reports_each_refused_currency_row_with_code_and_params(realdb):
    """A blank currency is refused per row, never stored as USD, and the
    response carries each refused row's `{code, params}` beside its English
    message so the Cards tab can state it in the reader's language (§377)."""
    csv_bytes = _csv(
        _HEADER,
        "ccy-ok,2026-06-05,,Pret,12.40,gbp,1234,c",
        "ccy-blank,2026-06-05,,Pret,8.00,,1234,c",
        "ccy-bad,2026-06-05,,Pret,9.00,EURO,1234,c",
    )
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            "/api/corporate-card-transactions/import-csv",
            files={"file": ("cards.csv", csv_bytes, "text/csv")},
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert (body["imported"], body["skipped"]) == (1, 2)
    assert [{k: e[k] for k in ("row", "code", "params")} for e in body["errors"]] == [
        {"row": 3, "code": "csv_currency_required", "params": {}},
        {"row": 4, "code": "csv_currency_invalid", "params": {"value": "EURO"}},
    ]
    assert all(e["message"] for e in body["errors"])

    async with realdb.sessionmaker("a")() as s:
        rows = (
            await s.execute(
                select(
                    CorporateCardTransaction.external_txn_id, CorporateCardTransaction.currency
                ).where(CorporateCardTransaction.external_txn_id.like("ccy-%"))
            )
        ).all()
    assert [tuple(r) for r in rows] == [("ccy-ok", "GBP")]


# ---------------------------------------------------------------------------
# List filters
# ---------------------------------------------------------------------------


async def test_list_filters_by_status(realdb):
    txn_id = await _make_txn(realdb)
    await _make_txn(realdb, merchant="Other", amount="5.00", txn_date="2026-06-02")
    async with realdb.client(key="a", role="ap_manager") as c:
        await c.post(f"/api/corporate-card-transactions/{txn_id}/ignore")
        ignored = (
            await c.get("/api/corporate-card-transactions?reconciliation_status=ignored")
        ).json()
        unmatched = (
            await c.get("/api/corporate-card-transactions?reconciliation_status=unmatched")
        ).json()
    assert ignored["total"] == 1
    assert unmatched["total"] == 1


# ---------------------------------------------------------------------------
# GET /counts — the Cards tab's KPI row
# ---------------------------------------------------------------------------


async def _add_card_row(
    realdb, *, status: str, txn_date: date, entity_id=None, virtual_card_id=None, key="a"
) -> None:
    org_id = realdb.info(key).org_id
    async with realdb.sessionmaker(key)() as s:
        s.add(
            CorporateCardTransaction(
                organization_id=org_id,
                entity_id=entity_id or await _default_entity_id(s),
                txn_date=txn_date,
                merchant="Stub",
                amount=Decimal("10.00"),
                currency="USD",
                external_txn_id=f"cnt-{uuid.uuid4().hex[:10]}",
                reconciliation_status=status,
                virtual_card_id=virtual_card_id,
            )
        )
        await s.commit()


async def test_counts_match_the_list_and_zero_fill(realdb):
    for _ in range(3):
        await _add_card_row(realdb, status="unmatched", txn_date=date(2026, 6, 1))
    await _add_card_row(realdb, status="ignored", txn_date=date(2026, 6, 2))
    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.get("/api/corporate-card-transactions/counts")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        # Every status is present — `matched` as an explicit zero.
        assert body == {"total": 4, "by_status": {"unmatched": 3, "matched": 0, "ignored": 1}}
        for status, n in body["by_status"].items():
            listed = await c.get(
                f"/api/corporate-card-transactions?reconciliation_status={status}&page_size=1"
            )
            assert listed.json()["total"] == n, status
        assert (await c.get("/api/corporate-card-transactions?page_size=1")).json()[
            "total"
        ] == body["total"]


async def test_counts_apply_population_filters_but_not_status(realdb):
    await _add_card_row(realdb, status="unmatched", txn_date=date(2026, 5, 31))
    await _add_card_row(realdb, status="unmatched", txn_date=date(2026, 6, 10))
    await _add_card_row(realdb, status="matched", txn_date=date(2026, 6, 11))
    await _add_card_row(realdb, status="matched", txn_date=date(2026, 7, 1))
    async with realdb.client(key="a", role="cfo") as c:
        window = "date_from=2026-06-01&date_to=2026-06-30"
        body = (await c.get(f"/api/corporate-card-transactions/counts?{window}")).json()
        assert body == {"total": 2, "by_status": {"unmatched": 1, "matched": 1, "ignored": 0}}
        # A status filter is the tallied dimension: ignored, never applied.
        filtered = (
            await c.get(
                f"/api/corporate-card-transactions/counts?{window}&reconciliation_status=matched"
            )
        ).json()
        assert filtered == body
        listed = (await c.get(f"/api/corporate-card-transactions?{window}")).json()
        assert listed["total"] == body["total"]
        # virtual_card_id narrows exactly as the list's does.
        none = (
            await c.get(f"/api/corporate-card-transactions/counts?virtual_card_id={uuid.uuid4()}")
        ).json()
        assert none["total"] == 0


async def test_counts_rbac_and_tenant_isolation(realdb):
    await _add_card_row(realdb, status="unmatched", txn_date=date(2026, 6, 1))
    async with realdb.client(key="a", role=None) as c:
        assert (await c.get("/api/corporate-card-transactions/counts")).status_code == 401
    for role in ("admin", "ap_manager", "ap_clerk", "cfo"):
        async with realdb.client(key="a", role=role) as c:
            assert (await c.get("/api/corporate-card-transactions/counts")).status_code == 200
    async with realdb.client(key="b", role="admin") as c:
        assert (await c.get("/api/corporate-card-transactions/counts")).json()["total"] == 0


@pytest.mark.plan("scale")
async def test_counts_are_entity_scoped_like_the_list(realdb):
    async with realdb.client(key="a", role="admin") as c:
        r = await c.post("/api/entities", json={"name": "Card Sub", "slug": "card-sub"})
        assert r.status_code == 201, r.text
        other_id = r.json()["id"]
        default_id = next(e["id"] for e in (await c.get("/api/entities")).json() if e["is_default"])
    await _add_card_row(realdb, status="unmatched", txn_date=date(2026, 6, 1))
    await _add_card_row(
        realdb, status="matched", txn_date=date(2026, 6, 1), entity_id=uuid.UUID(other_id)
    )
    async with realdb.client(key="a", role="admin") as c:
        c.headers["X-Entity-ID"] = default_id
        own = (await c.get("/api/corporate-card-transactions/counts")).json()
        assert own == {"total": 1, "by_status": {"unmatched": 1, "matched": 0, "ignored": 0}}
        assert (await c.get("/api/corporate-card-transactions")).json()["total"] == 1
        c.headers["X-Entity-ID"] = other_id
        sub = (await c.get("/api/corporate-card-transactions/counts")).json()
        assert sub == {"total": 1, "by_status": {"unmatched": 0, "matched": 1, "ignored": 0}}
        del c.headers["X-Entity-ID"]
        assert (await c.get("/api/corporate-card-transactions/counts")).json()["total"] == 2


# ---------------------------------------------------------------------------
# RBAC + tenant isolation
# ---------------------------------------------------------------------------


async def test_cfo_cannot_mutate(realdb):
    txn_id = await _make_txn(realdb)
    async with realdb.client(key="a", role="cfo") as c:
        # CFO can read.
        assert (await c.get("/api/corporate-card-transactions")).status_code == 200
        # But not import / sync / ignore.
        imp = await c.post(
            "/api/corporate-card-transactions/import-csv",
            files={"file": ("cards.csv", _csv(_HEADER), "text/csv")},
        )
        assert imp.status_code == 403
        assert (
            await c.post("/api/corporate-card-transactions/sync-virtual-cards")
        ).status_code == 403
        assert (
            await c.post(f"/api/corporate-card-transactions/{txn_id}/ignore")
        ).status_code == 403


async def test_tenant_isolation(realdb):
    txn_id = await _make_txn(realdb)
    async with realdb.client(key="b", role="ap_manager") as c:
        assert (
            await c.get(f"/api/corporate-card-transactions/{txn_id}/match-suggestions")
        ).status_code == 404
        assert (
            await c.post(f"/api/corporate-card-transactions/{txn_id}/ignore")
        ).status_code == 404


async def test_concurrent_create_expense_mints_one_expense(realdb):
    """Two concurrent create-expense calls must mint ONE expense.

    The already-matched 409 is a read-then-write check, not a constraint: both
    requests read `matched_expense_id IS NULL` and both proceeded, so one card
    charge produced TWO expenses and two `expense.created` audit rows — a
    duplicate that then flows into an expense-report total. The txn row is now
    taken FOR UPDATE, so the loser sees the winner's write and 409s.

    Reachable from the UI as a plain double-click: the row's own `{#if
    unmatched}` only re-renders once the refetch lands, and the button did not
    bind the in-flight flag its handler was already setting.
    """
    mk = realdb.sessionmaker("a")
    txn_id = await _make_txn(realdb, merchant="Hilton", amount="310.00", txn_date="2026-06-04")

    async with realdb.client(key="a", role="ap_clerk") as c:
        first, second = await asyncio.gather(
            c.post(f"/api/corporate-card-transactions/{txn_id}/create-expense"),
            c.post(f"/api/corporate-card-transactions/{txn_id}/create-expense"),
        )

    assert sorted([first.status_code, second.status_code]) == [200, 409], (
        first.status_code,
        second.status_code,
        first.text,
        second.text,
    )

    async with mk() as s:
        expenses = (await s.execute(select(Expense))).scalars().all()
        assert len(expenses) == 1
        actions = (
            (await s.execute(select(AuditLog.action).where(AuditLog.entity_type == "expense")))
            .scalars()
            .all()
        )
        assert list(actions).count("expense.created") == 1


async def test_sequential_create_expense_is_refused_the_second_time(realdb):
    """The same invariant without the race — one expense, and the second call
    is an explicit 409 rather than a silent no-op."""
    mk = realdb.sessionmaker("a")
    txn_id = await _make_txn(realdb, merchant="Hilton", amount="310.00")

    async with realdb.client(key="a", role="ap_clerk") as c:
        first = await c.post(f"/api/corporate-card-transactions/{txn_id}/create-expense")
        second = await c.post(f"/api/corporate-card-transactions/{txn_id}/create-expense")

    assert first.status_code == 200, first.text
    assert second.status_code == 409, second.text

    async with mk() as s:
        assert len((await s.execute(select(Expense))).scalars().all()) == 1


def test_every_reconciliation_write_locks_the_transaction_row():
    """Drift guard: a mutating handler that reads the reconciliation state and
    then writes it MUST take the row lock, or the 409 above is decorative.

    A source scan rather than four more concurrency tests — the property is
    "no unlocked read on a write path", which is a statement about the file.
    """
    import inspect

    from app.api import expense_cards

    source = inspect.getsource(expense_cards)
    for handler in (
        "async def match_card_transaction",
        "async def unmatch_card_transaction",
        "async def ignore_card_transaction",
        "async def create_expense_from_card",
    ):
        start = source.index(handler)
        # Up to the first re-read of the fresh row, which is deliberately unlocked.
        body = source[start : source.index("fresh = await _get_txn_or_404", start)]
        assert "_get_txn_or_404(db, txn_id, entity_id, for_update=True)" in body, handler
    # `/match` reads the chosen EXPENSE's reconciliation state too, so it locks
    # that row as well (two different card lines onto one expense).
    start = source.index("async def match_card_transaction")
    body = source[start : source.index("fresh = await _get_txn_or_404", start)]
    assert "_get_expense_or_404(db, expense_uuid, entity_id, for_update=True)" in body


async def test_match_suggestions_compare_currency_case_insensitively(realdb):
    """The candidate query and the control it stands in for must agree.

    `/match` uppercases both codes before comparing, and the card CSV importer
    uppercases on write — but `suggest_matches` compared `Expense.currency ==
    txn.currency` in raw SQL, so a row written before the expense schema
    normalized (`usd`) was excluded from the suggestions for a transaction it
    exactly matched, while `/match` would happily link the same pair.
    """
    mk = realdb.sessionmaker("a")
    txn_id = await _make_txn(realdb, merchant="Shell", amount="61.00", txn_date="2026-06-04")
    expense_id = await _make_expense(
        realdb, merchant="Shell", amount="61.00", expense_date="2026-06-04"
    )

    # Simulate a legacy row that predates the write-side normalization.
    async with mk() as s:
        row = (
            await s.execute(select(Expense).where(Expense.id == uuid.UUID(expense_id)))
        ).scalar_one()
        row.currency = "usd"
        await s.commit()

    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.get(f"/api/corporate-card-transactions/{txn_id}/match-suggestions")
    assert resp.status_code == 200, resp.text
    assert [s["expense"]["id"] for s in resp.json()] == [expense_id]


async def test_deleting_a_reconciled_expense_is_refused_not_a_500(realdb):
    """``corporate_card_transactions.matched_expense_id`` is a real FK onto
    ``expenses.id``, so deleting a reconciled expense was refused by Postgres and
    surfaced as an unhandled ``ForeignKeyViolationError`` — a bare 500 on an
    ordinary user action, with the card line left pointing at a row the caller
    believed was gone.

    It is now a 409 naming the transaction to unmatch (the posture ``/ignore``
    already takes on a matched transaction), and the expense survives.
    """
    mk = realdb.sessionmaker("a")
    txn_id = await _make_txn(realdb, merchant="Delta", amount="88.00")
    expense_id = await _make_expense(realdb, merchant="Delta", amount="88.00")

    async with realdb.client(key="a", role="ap_manager") as c:
        matched = await c.post(
            f"/api/corporate-card-transactions/{txn_id}/match",
            json={"expense_id": expense_id},
        )
        assert matched.status_code == 200, matched.text

    # The delete is the line's creator's (a loose line is its creator's —
    # decisions §434), so the clerk who created it is the one refused here.
    async with realdb.client(key="a", role="ap_clerk") as c:
        refused = await c.delete(f"/api/expenses/{expense_id}")
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"] == {
            "code": "expense_card_reconciled",
            "message": (
                f"Expense is reconciled to card transaction {txn_id}; unmatch it before deleting."
            ),
            "params": {"card_transaction_id": txn_id},
        }

    # Nothing was destroyed, and both legs of the link still hold.
    async with mk() as s:
        expense = (
            await s.execute(select(Expense).where(Expense.id == uuid.UUID(expense_id)))
        ).scalar_one()
        assert str(expense.card_transaction_id) == txn_id

    # Unmatch first, then the delete goes through.
    async with realdb.client(key="a", role="ap_manager") as c:
        unmatched = await c.post(f"/api/corporate-card-transactions/{txn_id}/unmatch")
        assert unmatched.status_code == 200, unmatched.text
    async with realdb.client(key="a", role="ap_clerk") as c:
        assert (await c.delete(f"/api/expenses/{expense_id}")).status_code == 204

    async with mk() as s:
        assert (
            await s.execute(select(Expense).where(Expense.id == uuid.UUID(expense_id)))
        ).scalar_one_or_none() is None


async def _wait_for_lock_waiter(realdb, key="a", timeout_s: float = 15.0) -> None:
    """Wait on Postgres's own lock-wait state (never a sleep-and-hope)."""
    from sqlalchemy import text

    db_name = realdb.info(key).db_name
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    async with realdb.sessionmaker(key)() as probe:
        while True:
            waiting = (
                await probe.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE datname = :d AND wait_event_type = 'Lock'"
                    ),
                    {"d": db_name},
                )
            ).scalar()
            await probe.rollback()
            if waiting:
                return
            assert loop.time() < deadline, "the match never blocked on the expense row"
            await asyncio.sleep(0.02)


async def test_match_waits_for_a_concurrent_match_of_the_same_expense_and_409s(realdb):
    """Two card lines matched to ONE expense at the same time must not both win.

    `/match` locked only the transaction row, and the expense-side "already
    matched" 409 was an unlocked read. Two overlapping matches of different
    transactions onto the same expense each held their own txn lock, both read
    `expense.card_transaction_id IS NULL`, and both committed: two `matched`
    card lines pointing at one expense, whose own back-pointer named only the
    last writer — one claim reconciled against two charges. The holder below
    plays the winning match (it locks the expense and links it to `first`); the
    request for `second` must wait for it and then refuse.
    """
    mk = realdb.sessionmaker("a")
    first = uuid.UUID(await _make_txn(realdb))
    second = await _make_txn(realdb)
    expense_id = uuid.UUID(await _make_expense(realdb))

    async with mk() as holder:
        expense = (
            await holder.execute(select(Expense).where(Expense.id == expense_id).with_for_update())
        ).scalar_one()
        txn = (
            await holder.execute(
                select(CorporateCardTransaction).where(CorporateCardTransaction.id == first)
            )
        ).scalar_one()
        async with realdb.client(key="a", role="ap_manager") as c:
            task = asyncio.create_task(
                c.post(
                    f"/api/corporate-card-transactions/{second}/match",
                    json={"expense_id": str(expense_id)},
                )
            )
            await _wait_for_lock_waiter(realdb)
            expense.card_transaction_id = first
            txn.matched_expense_id = expense_id
            txn.reconciliation_status = "matched"
            await holder.commit()
            resp = await task

    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "card_txn_expense_already_matched"
    async with mk() as s:
        linked = (
            (
                await s.execute(
                    select(CorporateCardTransaction.id).where(
                        CorporateCardTransaction.matched_expense_id == expense_id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert linked == [first]
        assert (await s.get(Expense, expense_id)).card_transaction_id == first


@pytest.mark.plan("scale")
async def test_match_refuses_and_never_suggests_another_entitys_expense(realdb):
    """A card line reconciles only against an expense of its OWN subsidiary.

    In the consolidated view (no `X-Entity-ID`) both the suggestion query and
    `/match` reached every entity, so subsidiary A's card charge was offered
    as an exact match for subsidiary B's out-of-pocket claim and one click
    linked them: B's line stamped card-funded by A's card. `/create-expense`
    already carries the transaction's entity onto the line it mints; `/match`
    now holds the pair to the same rule.
    """
    from tests.entity_scope_probe import two_entities

    async with realdb.client(key="a", role="admin") as admin:
        _default_id, other_id = await two_entities(admin, slug=f"cm-{uuid.uuid4().hex[:6]}")
    txn_id = await _make_txn(realdb)  # lands under the default entity
    async with realdb.client(key="a", role="ap_clerk") as c:
        r = await c.post(
            "/api/expenses",
            json={
                "expense_date": "2026-06-01",
                "merchant": "Uber",
                "amount": "42.50",
                "currency": "USD",
            },
            headers={"X-Entity-ID": other_id},
        )
        assert r.status_code == 201, r.text
        foreign_expense = r.json()["id"]

    async with realdb.client(key="a", role="ap_manager") as c:
        suggestions = (
            await c.get(f"/api/corporate-card-transactions/{txn_id}/match-suggestions")
        ).json()
        assert foreign_expense not in [s["expense"]["id"] for s in suggestions]
        r = await c.post(
            f"/api/corporate-card-transactions/{txn_id}/match",
            json={"expense_id": foreign_expense},
        )
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "card_txn_entity_mismatch"
    async with realdb.sessionmaker("a")() as s:
        assert (await s.get(Expense, uuid.UUID(foreign_expense))).card_transaction_id is None


# ---------------------------------------------------------------------------
# Feed inserts are idempotent against `uq_corporate_card_txn_external` even
# when a concurrent run lands the same external id first.
# ---------------------------------------------------------------------------


async def test_csv_import_racing_a_concurrent_insert_skips_instead_of_500(realdb):
    """Two imports of the same feed at once used to 500 the loser.

    The importer's "already imported" check is an unlocked SELECT: both runs
    read nothing, both inserted, and the second hit the partial-unique index as
    an unhandled IntegrityError. The holder below is the winning run — its row
    is inserted but not committed, so the import's SELECT cannot see it and its
    INSERT has to wait on the index entry; the holder then commits. The import
    must count that row as skipped and still land the rest of the file.
    """
    org_id = realdb.info("a").org_id
    mk = realdb.sessionmaker("a")
    ext = f"race-{uuid.uuid4().hex[:8]}"
    other = f"ok-{uuid.uuid4().hex[:8]}"
    csv_bytes = _csv(
        _HEADER,
        f"{ext},2026-06-01,,Uber,42.50,USD,1234,c",
        f"{other},2026-06-02,,Lyft,10.00,USD,1234,c",
    )
    async with mk() as holder:
        holder.add(
            CorporateCardTransaction(
                organization_id=org_id,
                entity_id=await _default_entity_id(holder),
                external_txn_id=ext,
                txn_date=date(2026, 6, 1),
                amount=Decimal("42.50"),
                currency="USD",
            )
        )
        await holder.flush()
        async with realdb.client(key="a", role="ap_manager") as c:
            task = asyncio.create_task(
                c.post(
                    "/api/corporate-card-transactions/import-csv",
                    files={"file": ("cards.csv", csv_bytes, "text/csv")},
                )
            )
            await _wait_for_lock_waiter(realdb)
            await holder.commit()
            resp = await task

    assert resp.status_code == 200, resp.text
    assert resp.json()["imported"] == 1
    assert resp.json()["skipped"] == 1
    async with mk() as s:
        exts = (await s.execute(select(CorporateCardTransaction.external_txn_id))).scalars().all()
        assert sorted(exts) == sorted([ext, other])


async def test_virtual_card_sync_racing_a_concurrent_sync_skips_instead_of_500(realdb):
    """The same race on `/sync-virtual-cards`: a second sync that lands the
    card's `vc:<provider_card_id>` row first must turn this one's insert into
    a skip, not a 500."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    async with mk() as s:
        ent = await _default_entity_id(s)
        s.add(
            VirtualCard(
                organization_id=org_id,
                entity_id=ent,
                invoice_id=await _seed_invoice_id(s, org_id),
                card_provider="mock",
                provider_card_id="race1",
                amount_limit=Decimal("500.00"),
                amount_charged=Decimal("120.00"),
                charged_at=datetime(2026, 6, 5, tzinfo=UTC),
                merchant_name="AWS",
                last_four="9999",
                status="charged",
                currency="USD",
            )
        )
        await s.commit()

    async with mk() as holder:
        holder.add(
            CorporateCardTransaction(
                organization_id=org_id,
                entity_id=ent,
                external_txn_id="vc:race1",
                txn_date=date(2026, 6, 5),
                amount=Decimal("120.00"),
                currency="USD",
            )
        )
        await holder.flush()
        async with realdb.client(key="a", role="ap_manager") as c:
            task = asyncio.create_task(
                c.post("/api/corporate-card-transactions/sync-virtual-cards")
            )
            await _wait_for_lock_waiter(realdb)
            await holder.commit()
            resp = await task

    assert resp.status_code == 200, resp.text
    assert resp.json() == {"created": 0, "skipped": 1}
    async with mk() as s:
        rows = (await s.execute(select(CorporateCardTransaction))).scalars().all()
        assert [r.external_txn_id for r in rows] == ["vc:race1"]


async def test_insert_card_txn_once_never_turns_an_explicit_none_into_a_default(realdb):
    """The on-conflict insert writes what the ORM would. An explicit `None`
    is sent as NULL — a Core `values()` that left it out fired the column
    default and recorded an unknown currency as `USD` — so the database's own
    NOT NULL refuses it, exactly as an ORM flush of the same row is refused.
    An attribute never set still gets its default (`reconciliation_status`)."""
    from sqlalchemy.exc import IntegrityError

    from app.services.expense_card_reconciliation import insert_card_txn_once

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id

    def _txn(ext, entity_id, **kw):
        return CorporateCardTransaction(
            organization_id=org_id,
            entity_id=entity_id,
            external_txn_id=ext,
            txn_date=date(2026, 6, 1),
            amount=Decimal("1.00"),
            **kw,
        )

    async with mk() as s:
        ent = await _default_entity_id(s)
        with pytest.raises(IntegrityError):
            await insert_card_txn_once(s, _txn("none-ccy", ent, currency=None))
        await s.rollback()
        assert await insert_card_txn_once(s, _txn("eur-ccy", ent, currency="EUR"))
        await s.commit()
    async with mk() as s:
        rows = (await s.execute(select(CorporateCardTransaction))).scalars().all()
        assert [(r.external_txn_id, r.currency) for r in rows] == [("eur-ccy", "EUR")]
        assert str(rows[0].reconciliation_status) == "unmatched"
