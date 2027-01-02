"""What a corporate-card line may and may not become on the expense side
(decisions §1014).

* A refund (a negative card line, which the feed import keeps on purpose) is
  never an expense: ``/create-expense`` copied its amount onto a new line, the
  one path past the schemas' ``amount > 0`` rule, and a negative line on a
  report nets its total under the CFO approval threshold.
* An expense matched to a card line keeps the currency and payment method the
  match checked and stamped, until it is unmatched.
"""

import asyncio
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.models.expense import CorporateCardTransaction, Expense
from app.models.workflow import AuditLog
from tests.test_expense_approval import _wait_for_lock_waiter

_HEADER = "external_txn_id,date,posted_date,merchant,amount,currency,card_last_four,card_ref"


async def _card_line(realdb, amount: str, *, currency: str = "USD") -> str:
    """Import one card line and return its id."""
    ext = f"t-{uuid.uuid4().hex[:8]}"
    body = f"{_HEADER}\n{ext},2026-06-01,,Hotel,{amount},{currency},1234,c\n".encode()
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            "/api/corporate-card-transactions/import-csv",
            files={"file": ("cards.csv", body, "text/csv")},
        )
        assert resp.json()["imported"] == 1, resp.text
    async with realdb.sessionmaker("a")() as s:
        return str(
            (
                await s.execute(
                    select(CorporateCardTransaction.id).where(
                        CorporateCardTransaction.external_txn_id == ext
                    )
                )
            ).scalar_one()
        )


async def _expense(c, amount: str = "100.00", **extra) -> str:
    resp = await c.post(
        "/api/expenses",
        json={"expense_date": "2026-06-01", "merchant": "Hotel", "amount": amount, **extra},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _matched_expense(realdb) -> tuple[str, str]:
    """A clerk's 100.00 USD out-of-pocket line, matched to a card charge."""
    txn_id = await _card_line(realdb, "100.00")
    async with realdb.client(key="a", role="ap_clerk") as c:
        expense_id = await _expense(c)
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            f"/api/corporate-card-transactions/{txn_id}/match", json={"expense_id": expense_id}
        )
        assert resp.status_code == 200, resp.text
    return txn_id, expense_id


@pytest.mark.parametrize("amount", ["-3000.00", "0.00"])
async def test_a_refund_or_zero_card_line_cannot_become_an_expense(realdb, amount):
    txn_id = await _card_line(realdb, amount)
    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.post(f"/api/corporate-card-transactions/{txn_id}/create-expense")
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "card_txn_not_a_charge"
    async with realdb.sessionmaker("a")() as s:
        assert (await s.execute(select(func.count()).select_from(Expense))).scalar_one() == 0
        txn = await s.get(CorporateCardTransaction, uuid.UUID(txn_id))
        assert txn.matched_expense_id is None
        assert txn.reconciliation_status == "unmatched"


async def test_a_refund_cannot_net_a_report_under_the_cfo_threshold(realdb):
    """The harm: a 7,000.00 report needs the CFO (threshold 5,000.00). With a
    minted -3,000.00 line it totalled 4,000.00 and an AP manager approved it."""
    refund = await _card_line(realdb, "-3000.00")
    async with realdb.client(key="a", role="ap_clerk") as c:
        charge = await _expense(c, "7000.00")
        minted = await c.post(f"/api/corporate-card-transactions/{refund}/create-expense")
        lines = [charge]
        if minted.status_code == 200:
            lines.append(minted.json()["matched_expense_id"])
        rid = (
            await c.post("/api/expense-reports", json={"report_number": "R-1", "currency": "USD"})
        ).json()["id"]
        attached = await c.post(f"/api/expense-reports/{rid}/expenses", json={"expense_ids": lines})
        assert attached.status_code == 200, attached.text
        assert Decimal(attached.json()["total_amount_exact"]) == Decimal("7000.00")
        assert (await c.post(f"/api/expense-reports/{rid}/submit")).status_code == 200
    async with realdb.client(key="a", role="ap_manager") as c:
        approved = await c.post(f"/api/expense-reports/{rid}/approve")
    assert approved.status_code == 403, approved.text
    assert approved.json()["detail"]["code"] == "expense_cfo_required"


async def test_a_refund_cannot_be_matched_to_a_claim(realdb):
    """A refund matched to a claim marks it card-funded by money the card gave
    back, and takes the claim's one match."""
    refund = await _card_line(realdb, "-100.00")
    async with realdb.client(key="a", role="ap_clerk") as c:
        expense_id = await _expense(c)
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            f"/api/corporate-card-transactions/{refund}/match", json={"expense_id": expense_id}
        )
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"]["code"] == "card_txn_not_a_charge"
        # The page offers what the endpoints would accept: ignore, only.
        row = (await c.get("/api/corporate-card-transactions")).json()["items"][0]
        assert row["actions"]["match"]["code"] == "card_txn_not_a_charge"
        assert row["actions"]["create_expense"]["code"] == "card_txn_not_a_charge"
        assert row["actions"]["ignore"] is None
        ignored = await c.post(f"/api/corporate-card-transactions/{refund}/ignore")
        assert ignored.status_code == 200, ignored.text


@pytest.mark.parametrize(
    "change", [{"payment_method": "out_of_pocket"}, {"currency": "EUR"}], ids=["method", "currency"]
)
async def test_a_matched_expense_keeps_what_the_match_checked(realdb, change):
    """One PATCH turned a reconciled company-card charge back into an
    out-of-pocket claim, or into another currency than the charge it is matched
    to, which ``/match`` refuses."""
    txn_id, expense_id = await _matched_expense(realdb)
    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.patch(f"/api/expenses/{expense_id}", json=change)
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"]["code"] == "expense_card_matched_field"
        assert resp.json()["detail"]["params"] == {"card_transaction_id": txn_id}
    async with realdb.sessionmaker("a")() as s:
        line = await s.get(Expense, uuid.UUID(expense_id))
        assert (line.payment_method, line.currency) == ("corporate_card", "USD")
        assert (
            await s.execute(
                select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.action == "expense.updated", AuditLog.entity_id == line.id)
            )
        ).scalar_one() == 0


async def test_a_matched_expense_still_takes_its_other_edits(realdb):
    """The edit form sends every field; unchanged ones are not a change. Once
    unmatched, the line's own method is back and is the owner's to edit."""
    txn_id, expense_id = await _matched_expense(realdb)
    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.patch(
            f"/api/expenses/{expense_id}",
            json={"payment_method": "corporate_card", "currency": "USD", "category": "travel"},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["category"] == "travel"
    async with realdb.client(key="a", role="ap_manager") as c:
        unmatched = await c.post(f"/api/corporate-card-transactions/{txn_id}/unmatch")
        assert unmatched.status_code == 200, unmatched.text
    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.patch(f"/api/expenses/{expense_id}", json={"currency": "EUR"})
        assert resp.status_code == 200, resp.text
        assert resp.json()["payment_method"] == "out_of_pocket"


async def test_an_edit_waits_for_a_match_in_flight_and_is_refused(realdb):
    """The link is read under the line's lock: an edit that loaded the line
    before the match committed must not change the currency behind it."""
    mk = realdb.sessionmaker("a")
    txn_id = uuid.UUID(await _card_line(realdb, "100.00"))
    async with realdb.client(key="a", role="ap_clerk") as c:
        expense_id = uuid.UUID(await _expense(c))
        async with mk() as match:
            line = await match.get(Expense, expense_id, with_for_update=True)
            txn = await match.get(CorporateCardTransaction, txn_id)
            line.card_transaction_id = txn_id
            line.payment_method = "corporate_card"
            txn.matched_expense_id = expense_id
            txn.reconciliation_status = "matched"
            await match.flush()
            edit = asyncio.create_task(
                c.patch(f"/api/expenses/{expense_id}", json={"currency": "EUR"})
            )
            assert await _wait_for_lock_waiter(mk), "the edit never queued behind the match"
            await match.commit()
            resp = await edit
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "expense_card_matched_field"
    async with mk() as s:
        assert (await s.get(Expense, expense_id)).currency == "USD"
