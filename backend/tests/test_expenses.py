"""Real-DB coverage for the expenses + expense-reports routers.

Covers ``backend/app/api/expenses.py`` end-to-end against the live test
tenants: expense CRUD, receipt upload + download round-trip, report
create/attach/detach with exact ``total_amount`` recompute, RBAC, tenant
isolation, audit rows, and exact ``Numeric`` money round-trips. A passing
upload/CRUD run against the ``realdb`` fixture (whose tenant tables are built
via ``Base.metadata.create_all``) is the create_all parity proof for all five
new tables incl. the circular FK; an explicit table-existence test pins it.
"""

import asyncio
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select, text, update

from app.models.expense import Expense, ExpenseReport
from app.models.workflow import AuditLog

# ---------------------------------------------------------------------------
# create_all parity
# ---------------------------------------------------------------------------


async def test_all_expense_tables_exist(realdb):
    mk = realdb.sessionmaker("a")
    async with mk() as s:
        for t in (
            "expense_reports",
            "expenses",
            "expense_policies",
            "corporate_card_transactions",
            "expense_preapprovals",
        ):
            await s.execute(text(f"SELECT 1 FROM {t} LIMIT 1"))  # raises if missing


# ---------------------------------------------------------------------------
# expense CRUD
# ---------------------------------------------------------------------------


async def test_create_expense(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id

    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.post(
            "/api/expenses",
            json={
                "expense_date": "2026-06-01",
                "merchant": "Uber",
                "category": "travel",
                "amount": "42.50",
                "currency": "USD",
            },
        )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["merchant"] == "Uber"
    assert body["amount"] == 42.5
    assert body["status"] == "draft"
    assert body["payment_method"] == "out_of_pocket"

    # Exact Decimal round-trip through Numeric(15, 2).
    async with mk() as s:
        e = (await s.execute(select(Expense))).scalar_one()
        assert e.amount == Decimal("42.50")
        assert e.organization_id == org_id
        actions = (
            (await s.execute(select(AuditLog.action).where(AuditLog.entity_type == "expense")))
            .scalars()
            .all()
        )
        assert "expense.created" in actions


async def test_create_expense_rejects_nonpositive_amount(realdb):
    """A negative / zero expense is a 422 — it must never net a report under the
    CFO approval threshold while hiding a genuinely large line (issue #156)."""
    async with realdb.client(key="a", role="ap_clerk") as c:
        for bad in ("-5001.00", "0", "0.00"):
            resp = await c.post(
                "/api/expenses",
                json={"expense_date": "2026-06-01", "amount": bad},
            )
            assert resp.status_code == 422, f"{bad}: {resp.text}"

        # And a PATCH cannot flip a valid expense negative afterwards.
        eid = (
            await c.post("/api/expenses", json={"expense_date": "2026-06-01", "amount": "10.00"})
        ).json()["id"]
        patched = await c.patch(f"/api/expenses/{eid}", json={"amount": "-1.00"})
        assert patched.status_code == 422, patched.text


async def test_expense_date_cannot_be_cleared_or_omitted(realdb):
    """``expenses.expense_date`` is NOT NULL, so neither create nor update may
    end up writing a null there.

    Create already required it. The PATCH schema, however, typed it
    ``date | None``: an explicit ``null`` passed validation, reached ``setattr``
    in the handler and raised ``NotNullViolationError`` — a bare 500 on what is
    plainly a client error. (The frontend's expense modal sent exactly that when
    the date field was left blank.) It is now a 422; OMITTING the key still
    leaves the stored date untouched, which is what makes the PATCH partial.
    """
    async with realdb.client(key="a", role="ap_clerk") as c:
        # Create without a date is a 422 (unchanged — the field is required).
        assert (await c.post("/api/expenses", json={"amount": "10.00"})).status_code == 422
        # …and an explicit null on create is too.
        assert (
            await c.post("/api/expenses", json={"expense_date": None, "amount": "10.00"})
        ).status_code == 422

        eid = (
            await c.post("/api/expenses", json={"expense_date": "2026-06-01", "amount": "10.00"})
        ).json()["id"]

        # Explicitly clearing it: a 422, NOT a 500 from the DB constraint.
        cleared = await c.patch(f"/api/expenses/{eid}", json={"expense_date": None})
        assert cleared.status_code == 422, cleared.text

        # Omitting it leaves the stored date alone — partial PATCH still works.
        untouched = await c.patch(f"/api/expenses/{eid}", json={"merchant": "Lyft"})
        assert untouched.status_code == 200, untouched.text
        assert untouched.json()["expense_date"] == "2026-06-01"

        # And a real date still updates.
        moved = await c.patch(f"/api/expenses/{eid}", json={"expense_date": "2026-06-09"})
        assert moved.status_code == 200, moved.text
        assert moved.json()["expense_date"] == "2026-06-09"


async def test_not_null_columns_cannot_be_cleared_by_an_explicit_patch_null(realdb):
    """The sibling NOT NULL columns get the same treatment ``expense_date`` does.

    ``expense_date`` was fixed; ``amount``, ``currency``, ``payment_method`` and
    ``reimbursable`` were left typed ``| None`` on ``ExpenseUpdate``, and the
    same PATCH-``null`` reached ``setattr`` and raised ``NotNullViolationError``
    — a bare 500 each. ``amount`` was the sharpest: the handler also re-locks the
    line's FX conversion off ``expense.amount or 0``, so a ``null`` re-priced the
    owning report's line at zero on its way to the DB error.

    The same rule holds on a report (``report_number`` / ``currency``) and on a
    policy (``name`` / ``active`` / ``per_diem_currency``). Genuinely nullable
    columns are unaffected — ``null`` still clears them.
    """
    async with realdb.client(key="a", role="ap_manager") as c:
        eid = (
            await c.post(
                "/api/expenses",
                json={"expense_date": "2026-06-01", "amount": "10.00", "currency": "USD"},
            )
        ).json()["id"]
        for field in ("amount", "currency", "payment_method", "reimbursable"):
            cleared = await c.patch(f"/api/expenses/{eid}", json={field: None})
            assert cleared.status_code == 422, f"{field}: {cleared.status_code} {cleared.text}"

        # The row is untouched by all that, and a real edit still lands.
        after = await c.get(f"/api/expenses/{eid}")
        assert after.json()["amount"] == 10.0
        assert after.json()["currency"] == "USD"
        assert (await c.patch(f"/api/expenses/{eid}", json={"amount": "12.50"})).json()[
            "amount"
        ] == 12.5
        # A nullable column still clears on an explicit null.
        assert (await c.patch(f"/api/expenses/{eid}", json={"merchant": None})).status_code == 200

        rid = (
            await c.post(
                "/api/expense-reports", json={"report_number": "R-NULLS", "currency": "USD"}
            )
        ).json()["id"]
        for field in ("report_number", "currency"):
            cleared = await c.patch(f"/api/expense-reports/{rid}", json={field: None})
            assert cleared.status_code == 422, f"{field}: {cleared.status_code} {cleared.text}"
        assert (
            await c.patch(f"/api/expense-reports/{rid}", json={"notes": None})
        ).status_code == 200

        pid = (await c.post("/api/expense-policies", json={"name": "Nulls"})).json()["id"]
        for field in ("name", "active", "per_diem_currency"):
            cleared = await c.patch(f"/api/expense-policies/{pid}", json={field: None})
            assert cleared.status_code == 422, f"{field}: {cleared.status_code} {cleared.text}"
        assert (
            await c.patch(f"/api/expense-policies/{pid}", json={"category_limit": None})
        ).status_code == 200


async def test_list_filter_and_get(realdb):
    async with realdb.client(key="a", role="ap_clerk") as c:
        await c.post("/api/expenses", json={"expense_date": "2026-06-01", "amount": "10.00"})
        eid = (
            await c.post("/api/expenses", json={"expense_date": "2026-06-02", "amount": "20.00"})
        ).json()["id"]

        listing = await c.get("/api/expenses")
        assert listing.status_code == 200
        assert listing.json()["total"] >= 2

        one = await c.get(f"/api/expenses/{eid}")
        assert one.status_code == 200
        assert one.json()["amount"] == 20.0


async def test_list_search_matches_merchant_description_and_category(realdb):
    """The list had NO `search` param, so the page could only filter the rows it
    had already loaded — a term matching an expense past the first page read as
    "nothing matched". The three free-text columns the row renders are the ones
    a user expects to search."""
    async with realdb.client(key="a", role="ap_clerk") as c:
        await c.post(
            "/api/expenses",
            json={
                "expense_date": "2026-06-01",
                "merchant": "Hilton Garden Inn",
                "category": "lodging",
                "description": "Two nights, client visit",
                "amount": "310.00",
            },
        )
        await c.post(
            "/api/expenses",
            json={
                "expense_date": "2026-06-02",
                "merchant": "Uber",
                "category": "travel",
                "description": "Airport transfer",
                "amount": "42.50",
            },
        )

        # merchant
        by_merchant = await c.get("/api/expenses", params={"search": "hilton"})
        assert by_merchant.status_code == 200
        assert by_merchant.json()["total"] == 1
        assert by_merchant.json()["items"][0]["merchant"] == "Hilton Garden Inn"

        # category
        by_category = await c.get("/api/expenses", params={"search": "TRAVEL"})
        assert by_category.json()["total"] == 1
        assert by_category.json()["items"][0]["merchant"] == "Uber"

        # description
        by_description = await c.get("/api/expenses", params={"search": "client visit"})
        assert by_description.json()["total"] == 1
        assert by_description.json()["items"][0]["merchant"] == "Hilton Garden Inn"

        # no match is an empty page, not an error
        none_found = await c.get("/api/expenses", params={"search": "zzz-no-such-thing"})
        assert none_found.status_code == 200
        assert none_found.json()["total"] == 0


async def test_list_search_composes_with_the_status_filter(realdb):
    mk = realdb.sessionmaker("a")
    async with realdb.client(key="a", role="ap_clerk") as c:
        keep = (
            await c.post(
                "/api/expenses",
                json={"expense_date": "2026-06-01", "merchant": "Delta Air", "amount": "500.00"},
            )
        ).json()["id"]
        await c.post(
            "/api/expenses",
            json={"expense_date": "2026-06-02", "merchant": "Delta Air", "amount": "600.00"},
        )

        # Flip one row's status directly — the point is the two predicates AND
        # together, not how the status got there.
        async with mk() as s:
            row = (
                await s.execute(select(Expense).where(Expense.id == uuid.UUID(keep)))
            ).scalar_one()
            row.status = "submitted"
            await s.commit()

        resp = await c.get("/api/expenses", params={"search": "delta", "status": "submitted"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 1
        assert body["items"][0]["id"] == keep


async def test_list_search_is_tenant_scoped(realdb):
    async with realdb.client(key="a", role="ap_clerk") as c:
        await c.post(
            "/api/expenses",
            json={"expense_date": "2026-06-01", "merchant": "Secret Merchant", "amount": "10.00"},
        )

    async with realdb.client(key="b", role="ap_clerk") as c:
        resp = await c.get("/api/expenses", params={"search": "secret"})
    assert resp.status_code == 200
    assert resp.json()["total"] == 0


async def test_update_expense(realdb):
    mk = realdb.sessionmaker("a")
    async with realdb.client(key="a", role="ap_clerk") as c:
        eid = (
            await c.post("/api/expenses", json={"expense_date": "2026-06-01", "amount": "10.00"})
        ).json()["id"]
        resp = await c.patch(f"/api/expenses/{eid}", json={"amount": "55.00", "merchant": "Lyft"})
    assert resp.status_code == 200
    assert resp.json()["amount"] == 55.0
    assert resp.json()["merchant"] == "Lyft"

    async with mk() as s:
        e = (await s.execute(select(Expense).where(Expense.id == uuid.UUID(eid)))).scalar_one()
        assert e.amount == Decimal("55.00")
        actions = (
            (await s.execute(select(AuditLog.action).where(AuditLog.action == "expense.updated")))
            .scalars()
            .all()
        )
        assert len(actions) >= 1


async def test_update_expense_audit_names_exactly_what_changed(realdb):
    """`expense.updated` names every field that moved and nothing else (#575):
    a GL recode alone used to write no row, a report move beside a field edit
    dropped `report_id`, and a resent unchanged value is not a change."""
    from app.models.gl_account import GLAccount

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    async with mk() as s:
        gl = GLAccount(
            organization_id=org_id,
            code=f"6{uuid.uuid4().int % 100000:05d}",
            name="Travel",
            account_type="expense",
        )
        s.add(gl)
        await s.commit()
        gl_id = str(gl.id)

    async with realdb.client(key="a", role="ap_clerk") as c:
        eid = (
            await c.post(
                "/api/expenses",
                json={"expense_date": "2026-06-01", "amount": "10.00", "merchant": "Uber"},
            )
        ).json()["id"]
        rid = (
            await c.post("/api/expense-reports", json={"report_number": f"AUD-{eid[:6]}"})
        ).json()["id"]
        steps = [
            {"amount": "10.00", "merchant": "Uber"},  # resent, nothing changed
            {"gl_account_id": gl_id},  # GL recode alone
            {"report_id": rid, "merchant": "Lyft", "amount": "10.00"},  # move + edit
        ]
        for body in steps:
            resp = await c.patch(f"/api/expenses/{eid}", json=body)
            assert resp.status_code == 200, resp.text

    async with mk() as s:
        rows = (
            (
                await s.execute(
                    select(AuditLog)
                    .where(
                        AuditLog.action == "expense.updated",
                        AuditLog.entity_id == uuid.UUID(eid),
                    )
                    .order_by(AuditLog.created_at)
                )
            )
            .scalars()
            .all()
        )
    assert [sorted(r.details["fields"]) for r in rows] == [
        ["gl_account_id"],
        ["merchant", "report_id"],
    ]


async def test_delete_expense(realdb):
    async with realdb.client(key="a", role="ap_clerk") as c:
        eid = (
            await c.post("/api/expenses", json={"expense_date": "2026-06-01", "amount": "10.00"})
        ).json()["id"]
        gone = await c.delete(f"/api/expenses/{eid}")
        assert gone.status_code == 204
        missing = await c.get(f"/api/expenses/{eid}")
        assert missing.status_code == 404


# ---------------------------------------------------------------------------
# receipt upload + download proxy
# ---------------------------------------------------------------------------


async def test_receipt_upload_roundtrip(realdb):
    org_id = realdb.info("a").org_id
    async with realdb.client(key="a", role="ap_clerk") as c:
        eid = (
            await c.post("/api/expenses", json={"expense_date": "2026-06-01", "amount": "10.00"})
        ).json()["id"]
        resp = await c.post(
            f"/api/expenses/{eid}/receipt",
            files={"file": ("receipt.pdf", b"%PDF-1.4 fake", "application/pdf")},
        )
        assert resp.status_code == 200, resp.text
        key = resp.json()["receipt_file_key"]
        assert key.startswith(f"{org_id}/expenses/{eid}/")
        assert resp.json()["receipt_url"] == f"/api/expenses/receipt/{key}"

        got = await c.get(f"/api/expenses/receipt/{key}")
        assert got.status_code == 200
        assert got.content == b"%PDF-1.4 fake"


async def test_receipt_cross_tenant_404(realdb):
    org_a = realdb.info("a").org_id
    async with realdb.client(key="a", role="ap_clerk") as c:
        eid = (
            await c.post("/api/expenses", json={"expense_date": "2026-06-01", "amount": "10.00"})
        ).json()["id"]
        key = (
            await c.post(
                f"/api/expenses/{eid}/receipt",
                files={"file": ("r.pdf", b"%PDF-1.4 fake", "application/pdf")},
            )
        ).json()["receipt_file_key"]

    # Tenant B (different org_id prefix) cannot read tenant A's receipt key.
    assert key.startswith(f"{org_a}/")
    async with realdb.client(key="b", role="ap_clerk") as c:
        denied = await c.get(f"/api/expenses/receipt/{key}")
        assert denied.status_code == 404


# ---------------------------------------------------------------------------
# expense reports — create + attach/detach + total recompute
# ---------------------------------------------------------------------------


async def test_report_attach_recomputes_total(realdb):
    mk = realdb.sessionmaker("a")
    async with realdb.client(key="a", role="ap_clerk") as c:
        e1 = (
            await c.post("/api/expenses", json={"expense_date": "2026-06-01", "amount": "100.00"})
        ).json()["id"]
        e2 = (
            await c.post("/api/expenses", json={"expense_date": "2026-06-02", "amount": "250.50"})
        ).json()["id"]

        report = (
            await c.post(
                "/api/expense-reports",
                json={"report_number": "EXP-2026-001", "title": "June travel"},
            )
        ).json()
        rid = report["id"]
        assert report["total_amount"] == 0.0
        assert report["employee_user_id"]  # defaulted to the caller

        attached = await c.post(
            f"/api/expense-reports/{rid}/expenses", json={"expense_ids": [e1, e2]}
        )
        assert attached.status_code == 200, attached.text
        assert attached.json()["total_amount"] == 350.5
        assert len(attached.json()["expenses"]) == 2

        # Detach one → total recomputes.
        detached = await c.post(
            f"/api/expense-reports/{rid}/expenses",
            json={"expense_ids": [e1], "detach": True},
        )
        assert detached.json()["total_amount"] == 250.5
        assert len(detached.json()["expenses"]) == 1

    async with mk() as s:
        r = (
            await s.execute(select(ExpenseReport).where(ExpenseReport.id == uuid.UUID(rid)))
        ).scalar_one()
        assert r.total_amount == Decimal("250.50")  # exact, not float
        actions = (
            (
                await s.execute(
                    select(AuditLog.action).where(AuditLog.entity_type == "expense_report")
                )
            )
            .scalars()
            .all()
        )
        assert "expense_report.created" in actions
        assert "expense_report.expenses_attached" in actions


async def test_attach_moves_expense_recomputes_source_report(realdb):
    """Reassigning an expense from report A to report B must recompute A's
    total too — not just B's — or A's Numeric total goes stale."""
    mk = realdb.sessionmaker("a")
    async with realdb.client(key="a", role="ap_clerk") as c:
        e1 = (
            await c.post("/api/expenses", json={"expense_date": "2026-06-01", "amount": "100.00"})
        ).json()["id"]
        e2 = (
            await c.post("/api/expenses", json={"expense_date": "2026-06-02", "amount": "40.00"})
        ).json()["id"]

        ra = (await c.post("/api/expense-reports", json={"report_number": "MOVE-A"})).json()["id"]
        rb = (await c.post("/api/expense-reports", json={"report_number": "MOVE-B"})).json()["id"]

        # Both expenses start on report A → total 140.00.
        attached = await c.post(
            f"/api/expense-reports/{ra}/expenses", json={"expense_ids": [e1, e2]}
        )
        assert attached.json()["total_amount"] == 140.0

        # Move e1 onto report B. B gains 100; A must drop to 40 (not stay 140).
        moved = await c.post(f"/api/expense-reports/{rb}/expenses", json={"expense_ids": [e1]})
        assert moved.status_code == 200, moved.text
        assert moved.json()["total_amount"] == 100.0

        report_a = (await c.get(f"/api/expense-reports/{ra}")).json()
        assert report_a["total_amount"] == 40.0
        assert len(report_a["expenses"]) == 1

    async with mk() as s:
        a = (
            await s.execute(select(ExpenseReport).where(ExpenseReport.id == uuid.UUID(ra)))
        ).scalar_one()
        assert a.total_amount == Decimal("40.00")  # exact, recomputed


async def test_create_expense_under_report_updates_total(realdb):
    async with realdb.client(key="a", role="ap_clerk") as c:
        rid = (await c.post("/api/expense-reports", json={"report_number": "EXP-2026-002"})).json()[
            "id"
        ]
        # Creating an expense already pointed at the report bumps the total.
        await c.post(
            "/api/expenses",
            json={"expense_date": "2026-06-01", "amount": "75.00", "report_id": rid},
        )
        report = (await c.get(f"/api/expense-reports/{rid}")).json()
    assert report["total_amount"] == 75.0


# ---------------------------------------------------------------------------
# RBAC + tenant isolation
# ---------------------------------------------------------------------------


async def test_cfo_cannot_create_expense(realdb):
    # CFO is read-only on mutations.
    async with realdb.client(key="a", role="cfo") as c:
        resp = await c.post("/api/expenses", json={"expense_date": "2026-06-01", "amount": "5.00"})
    assert resp.status_code == 403


async def test_cfo_can_read_expenses(realdb):
    async with realdb.client(key="a", role="ap_clerk") as c:
        await c.post("/api/expenses", json={"expense_date": "2026-06-01", "amount": "5.00"})
    async with realdb.client(key="a", role="cfo") as c:
        resp = await c.get("/api/expenses")
    assert resp.status_code == 200


async def test_tenant_isolation(realdb):
    async with realdb.client(key="a", role="ap_manager") as c:
        eid = (
            await c.post("/api/expenses", json={"expense_date": "2026-06-01", "amount": "5.00"})
        ).json()["id"]
    async with realdb.client(key="b", role="ap_manager") as c:
        assert (await c.get(f"/api/expenses/{eid}")).status_code == 404


# ---------------------------------------------------------------------------
# whole-set summary (KPI rollup)
# ---------------------------------------------------------------------------


async def test_summary_covers_the_whole_set_not_one_page(realdb):
    """The KPI row summed the LOADED page.

    `/expenses` fetches 20 rows at a time, so "Period total" and "Pending" were
    tallies of the first page rendered beside a whole-set "Expenses" count that
    contradicted them. The summary is computed in SQL over every matching row.
    """
    async with realdb.client(key="a", role="ap_clerk") as c:
        for i in range(25):
            resp = await c.post(
                "/api/expenses",
                json={
                    "expense_date": "2026-06-01",
                    "merchant": f"Vendor {i}",
                    "amount": "10.00",
                    "currency": "USD",
                },
            )
            assert resp.status_code == 201, resp.text

        page = await c.get("/api/expenses", params={"page_size": 20})
        assert len(page.json()["items"]) == 20  # the page the KPI used to sum

        summary = await c.get("/api/expenses/summary")
        assert summary.status_code == 200, summary.text
        body = summary.json()
        assert body["total"] == 25
        assert body["by_status"]["draft"] == 25
        assert body["by_currency"] == [{"currency": "USD", "total": "250.00", "count": 25}]


async def test_summary_never_adds_across_currencies(realdb):
    """EUR + USD is not a total; it is a figure denominated in nothing.

    Each currency keeps its own exact subtotal, and the totals are exact decimal
    strings — 10.10 + 20.20 is "30.30", not a float 30.299999999999997.
    """
    async with realdb.client(key="a", role="ap_clerk") as c:
        for amount, currency in (("10.10", "USD"), ("20.20", "USD"), ("5.05", "EUR")):
            await c.post(
                "/api/expenses",
                json={
                    "expense_date": "2026-06-01",
                    "merchant": "Mixed",
                    "amount": amount,
                    "currency": currency,
                },
            )

        body = (await c.get("/api/expenses/summary")).json()

    assert body["by_currency"] == [
        {"currency": "EUR", "total": "5.05", "count": 1},
        {"currency": "USD", "total": "30.30", "count": 2},
    ]


async def test_currency_codes_are_normalized_on_write(realdb):
    """A currency code is only a *label* until something groups or compares on it.

    ``max_length=3`` alone accepted ``""``, ``"us"`` and ``"usd"`` on every
    expense / report / pre-approval write (``ExpensePolicy.threshold_currency``
    was shape-checked from the start; its older siblings were not). Two
    consequences were live:

    * ``""`` is read by ``expense_currency.normalize_currency(code, default=…)``
      as "whatever the target is" — the silent assume-the-default that locked-FX
      exists to eliminate; and
    * ``"usd"`` and ``"USD"`` are two ``GROUP BY`` keys, so
      ``GET /api/expenses/summary`` returned two ``by_currency`` entries the
      response then relabelled identically, splitting one currency's money
      across two rows both reading ``USD``.

    The code is now uppercased + shape-checked at the boundary, and the summary
    groups on the uppercased column so a row written before that still rolls up
    into one bucket.
    """
    async with realdb.client(key="a", role="ap_clerk") as c:
        for bad in ("", "us", "usdd", "12$"):
            refused = await c.post(
                "/api/expenses",
                json={"expense_date": "2026-06-01", "amount": "1.00", "currency": bad},
            )
            assert refused.status_code == 422, f"{bad!r}: {refused.status_code}"

        created = await c.post(
            "/api/expenses",
            json={"expense_date": "2026-06-01", "amount": "10.00", "currency": " eur "},
        )
        assert created.status_code == 201, created.text
        assert created.json()["currency"] == "EUR"

        report = await c.post(
            "/api/expense-reports", json={"report_number": "R-CUR", "currency": "gbp"}
        )
        assert report.status_code == 201, report.text
        assert report.json()["currency"] == "GBP"

        preapproval = await c.post(
            "/api/expense-preapprovals",
            json={"title": "Trip", "estimated_amount": "50.00", "currency": "jpy"},
        )
        assert preapproval.status_code == 201, preapproval.text
        assert preapproval.json()["currency"] == "JPY"

    # A row that predates the validator still rolls into ONE bucket.
    mk = realdb.sessionmaker("a")
    async with mk() as s:
        await s.execute(update(Expense).where(Expense.currency == "EUR").values(currency="eur"))
        await s.commit()

    async with realdb.client(key="a", role="ap_clerk") as c:
        await c.post(
            "/api/expenses",
            json={"expense_date": "2026-06-02", "amount": "5.00", "currency": "EUR"},
        )
        body = (await c.get("/api/expenses/summary")).json()

    eur = [row for row in body["by_currency"] if row["currency"] == "EUR"]
    assert eur == [{"currency": "EUR", "total": "15.00", "count": 2}], body["by_currency"]


async def test_summary_applies_the_same_filters_as_the_list(realdb):
    """The rollup and the table must describe ONE set — they share
    `_expense_list_filters`, and this pins that they can't drift apart."""
    mk = realdb.sessionmaker("a")
    async with realdb.client(key="a", role="ap_clerk") as c:
        keep = (
            await c.post(
                "/api/expenses",
                json={"expense_date": "2026-06-01", "merchant": "Delta Air", "amount": "500.00"},
            )
        ).json()["id"]
        await c.post(
            "/api/expenses",
            json={"expense_date": "2026-06-02", "merchant": "Delta Air", "amount": "600.00"},
        )
        await c.post(
            "/api/expenses",
            json={"expense_date": "2026-06-03", "merchant": "Hilton", "amount": "700.00"},
        )

        async with mk() as s:
            row = (
                await s.execute(select(Expense).where(Expense.id == uuid.UUID(keep)))
            ).scalar_one()
            row.status = "submitted"
            await s.commit()

        for params in (
            {},
            {"search": "delta"},
            {"status": "submitted"},
            {"search": "delta", "status": "submitted"},
        ):
            listed = (await c.get("/api/expenses", params=params)).json()
            rolled = (await c.get("/api/expenses/summary", params=params)).json()
            assert rolled["total"] == listed["total"], params


async def test_summary_is_tenant_scoped(realdb):
    async with realdb.client(key="a", role="ap_clerk") as c:
        await c.post(
            "/api/expenses",
            json={"expense_date": "2026-06-01", "merchant": "Only Tenant A", "amount": "99.00"},
        )

    async with realdb.client(key="b", role="ap_clerk") as c:
        body = (await c.get("/api/expenses/summary")).json()
    assert body["total"] == 0
    assert body["by_currency"] == []


async def test_policy_refresh_failure_fails_the_write_not_stales_the_flags(monkeypatch):
    """A policy-engine failure propagates instead of leaving the stored
    violations describing the expense as it was before the edit (an approver
    would see no badge on a line that now breaks policy)."""
    from types import SimpleNamespace

    import app.api.expenses as expenses_api

    async def _no_policies(_db, _entity_id):
        return []

    async def _no_cover(_db, _expense):
        return None

    def _boom(*_a, **_k):
        raise RuntimeError("policy engine failed")

    monkeypatch.setattr(expenses_api, "_active_policies", _no_policies)
    monkeypatch.setattr(expenses_api, "_approved_preapproval_amount", _no_cover)
    monkeypatch.setattr(expenses_api, "evaluate_expense", _boom)

    stale = [{"code": "category_limit"}]
    expense = SimpleNamespace(entity_id=None, policy_violations=stale)
    org = SimpleNamespace(settings={})
    with pytest.raises(RuntimeError):
        await expenses_api._refresh_policy_violations(None, expense, org)


# ---------------------------------------------------------------------------
# GL coding resolves against the line's OWN chart (shared ∪ its entity)
# ---------------------------------------------------------------------------


# Multi-entity is plan-gated (docs/decisions.md §258): a second entity needs Scale.
@pytest.mark.plan("scale")
async def test_gl_coding_refuses_another_entitys_account_and_an_unknown_id(realdb):
    """An expense's `gl_account_id` must name an account of the line's own
    chart — the shared accounts plus its entity's — on every write that sets
    it: create, PATCH and `/bulk-gl-code`.

    Create and PATCH stored any uuid they were given. Another subsidiary's
    account was accepted silently, so a US line was coded to a UK-only account
    (two subsidiaries may each hold their own `6000`, `docs/multi-entity.md`),
    and an id naming no account at all reached the FK at commit as an
    unhandled IntegrityError — a bare 500. `/bulk-gl-code` checked the org
    only, so it took the other entity's account too. The catalog item writer
    (`api/catalogs.py`) already held its GL to this rule, and since §800 calls
    the same `services/gl_chart.resolve_gl_account_id`.
    """
    from app.models.gl_account import GLAccount
    from tests.entity_scope_probe import two_entities

    org_id = realdb.info("a").org_id
    mk = realdb.sessionmaker("a")
    tag = uuid.uuid4().hex[:6]
    async with realdb.client(key="a", role="admin") as admin:
        default_id, other_id = await two_entities(admin, slug=f"gl-{tag}")

    async with mk() as s:
        foreign = GLAccount(
            code=f"9{tag[:4]}",
            name="UK only",
            organization_id=org_id,
            entity_id=uuid.UUID(other_id),
        )
        own = GLAccount(
            code=f"7{tag[:4]}",
            name="US only",
            organization_id=org_id,
            entity_id=uuid.UUID(default_id),
        )
        shared = GLAccount(code=f"8{tag[:4]}", name="Shared", organization_id=org_id)
        s.add_all([foreign, own, shared])
        await s.commit()
        foreign_id, own_id, shared_id = str(foreign.id), str(own.id), str(shared.id)
    unknown_id = str(uuid.uuid4())

    async with realdb.client(key="a", role="ap_clerk") as c:
        base = {"expense_date": "2026-06-01", "amount": "10.00", "merchant": "Uber"}
        for bad in (foreign_id, unknown_id):
            r = await c.post("/api/expenses", json={**base, "gl_account_id": bad})
            assert r.status_code == 404, r.text
            assert r.json()["detail"] == "GL account not found"

        r = await c.post("/api/expenses", json={**base, "gl_account_id": own_id})
        assert r.status_code == 201, r.text
        eid = r.json()["id"]

        for bad in (foreign_id, unknown_id):
            r = await c.patch(f"/api/expenses/{eid}", json={"gl_account_id": bad})
            assert r.status_code == 404, r.text
            assert r.json()["detail"] == "GL account not found"
        r = await c.patch(f"/api/expenses/{eid}", json={"gl_account_id": shared_id})
        assert r.status_code == 200, r.text
        assert r.json()["gl_account_id"] == shared_id

        r = await c.post(
            "/api/expenses/bulk-gl-code",
            json={"expense_ids": [eid], "gl_account_id": foreign_id},
        )
        assert r.status_code == 200, r.text
        assert r.json()["updated"] == 0
        assert [s["id"] for s in r.json()["skipped"]] == [eid]
        r = await c.post(
            "/api/expenses/bulk-gl-code",
            json={"expense_ids": [eid], "gl_account_id": unknown_id},
        )
        assert r.status_code == 404, r.text

    async with mk() as s:
        assert str((await s.get(Expense, uuid.UUID(eid))).gl_account_id) == shared_id


@pytest.mark.plan("scale")
async def test_consolidated_create_onto_a_report_takes_the_reports_entity_and_chart(realdb):
    """With no entity selected, `POST /expenses {report_id: <B's report>}`
    stamped the line with the write default (entity A) and judged its GL
    against A's chart: B's report carried an A line coded to an A-only account.
    A line created onto a report belongs to the report's entity, and its GL is
    judged against that entity's chart."""
    from app.models.gl_account import GLAccount
    from tests.entity_scope_probe import two_entities

    org_id = realdb.info("a").org_id
    mk = realdb.sessionmaker("a")
    tag = uuid.uuid4().hex[:6]
    async with realdb.client(key="a", role="admin") as admin:
        default_id, other_id = await two_entities(admin, slug=f"cr-{tag}")

    async with mk() as s:
        a_only = GLAccount(
            code=f"7{tag[:4]}",
            name="A only",
            organization_id=org_id,
            entity_id=uuid.UUID(default_id),
        )
        b_only = GLAccount(
            code=f"9{tag[:4]}",
            name="B only",
            organization_id=org_id,
            entity_id=uuid.UUID(other_id),
        )
        s.add_all([a_only, b_only])
        await s.commit()
        a_gl, b_gl = str(a_only.id), str(b_only.id)

    line = {"expense_date": "2026-06-01", "amount": "10.00", "merchant": "Uber"}
    async with realdb.client(key="a", role="ap_clerk") as c:
        report_b = (
            await c.post(
                "/api/expense-reports",
                json={"report_number": f"B-{tag}"},
                headers={"X-Entity-ID": other_id},
            )
        ).json()["id"]

        # Consolidated (no X-Entity-ID): A's account is not of B's chart.
        r = await c.post(
            "/api/expenses", json={**line, "report_id": report_b, "gl_account_id": a_gl}
        )
        assert r.status_code == 404, r.text
        assert r.json()["detail"] == "GL account not found"

        r = await c.post(
            "/api/expenses", json={**line, "report_id": report_b, "gl_account_id": b_gl}
        )
        assert r.status_code == 201, r.text
        eid = r.json()["id"]

        # A selected entity that disagrees with the report's is the scope 404.
        r = await c.post(
            "/api/expenses",
            json={**line, "report_id": report_b},
            headers={"X-Entity-ID": default_id},
        )
        assert r.status_code == 404, r.text
        assert r.json()["detail"] == "Expense report not found"

    async with mk() as s:
        row = await s.get(Expense, uuid.UUID(eid))
        assert str(row.entity_id) == other_id
        assert str(row.report_id) == report_b
        assert str(row.gl_account_id) == b_gl


@pytest.mark.plan("scale")
async def test_report_composition_ids_resolve_within_the_selected_entity(realdb):
    """With subsidiary A selected, a body id naming B's row is the same 404 as
    an unknown id — on every path that composes a report.

    The report itself was scoped (`ensure_in_entity_scope`), but the ids
    carried in the BODY were not: `POST /expense-reports/{id}/expenses`
    looked each expense up on the primary key alone, and `POST /expenses` /
    `PATCH /expenses/{id}` loaded `report_id` the same way — so the selector
    was advisory exactly where a row was written (`docs/multi-entity.md` §
    By-id routes resolve within the selected entity).
    """
    from tests.entity_scope_probe import two_entities

    tag = uuid.uuid4().hex[:6]
    async with realdb.client(key="a", role="admin") as admin:
        default_id, other_id = await two_entities(admin, slug=f"rc-{tag}")
    in_a = {"X-Entity-ID": default_id}
    in_b = {"X-Entity-ID": other_id}
    line = {"expense_date": "2026-06-01", "amount": "10.00", "merchant": "Uber"}

    async with realdb.client(key="a", role="ap_clerk") as c:
        report_a = (
            await c.post("/api/expense-reports", json={"report_number": f"A-{tag}"}, headers=in_a)
        ).json()["id"]
        report_b = (
            await c.post("/api/expense-reports", json={"report_number": f"B-{tag}"}, headers=in_b)
        ).json()["id"]
        expense_b = (await c.post("/api/expenses", json=line, headers=in_b)).json()["id"]
        expense_a = (await c.post("/api/expenses", json=line, headers=in_a)).json()["id"]

        # Attach B's line onto A's report while A is selected.
        r = await c.post(
            f"/api/expense-reports/{report_a}/expenses",
            json={"expense_ids": [expense_b]},
            headers=in_a,
        )
        unknown = await c.post(
            f"/api/expense-reports/{report_a}/expenses",
            json={"expense_ids": [str(uuid.uuid4())]},
            headers=in_a,
        )
        assert unknown.status_code == 404, unknown.text
        assert (r.status_code, r.json()) == (404, unknown.json())

        # Create a line under A straight onto B's report.
        r = await c.post("/api/expenses", json={**line, "report_id": report_b}, headers=in_a)
        assert r.status_code == 404, r.text
        assert r.json()["detail"] == "Expense report not found"

        # Move A's line onto B's report while A is selected.
        r = await c.patch(f"/api/expenses/{expense_a}", json={"report_id": report_b}, headers=in_a)
        assert r.status_code == 404, r.text
        assert r.json()["detail"] == "Expense report not found"

        # Positive control: in-scope composition still works.
        r = await c.post(
            f"/api/expense-reports/{report_a}/expenses",
            json={"expense_ids": [expense_a]},
            headers=in_a,
        )
        assert r.status_code == 200, r.text

    mk = realdb.sessionmaker("a")
    async with mk() as s:
        assert (await s.get(Expense, uuid.UUID(expense_b))).report_id is None
        assert (await s.get(Expense, uuid.UUID(expense_a))).report_id == uuid.UUID(report_a)
        rows = (
            (await s.execute(select(Expense).where(Expense.report_id == uuid.UUID(report_b))))
            .scalars()
            .all()
        )
        assert rows == []


# ---------------------------------------------------------------------------
# Receipt replacement never overwrites the evidence the approver saw
# ---------------------------------------------------------------------------


async def test_receipt_replacement_refused_at_the_locked_recheck_keeps_the_original(
    realdb, monkeypatch
):
    """A replacement refused because the report locked mid-upload must leave
    the original receipt's bytes exactly as they were, and leave no new object.

    The key was `{org}/expenses/{id}/{filename}`, so a replacement with the same
    filename overwrote the stored receipt in the upload itself — BEFORE the
    locked re-check refused it with 409. The row still named the key, now
    holding bytes nobody approved. Every upload now gets its own folder; a
    refusal removes the new object, and a successful replacement keeps the old
    one (it may be what a reviewer saw).
    """
    from app.api import expenses as expenses_api
    from app.models.expense import ExpenseReportStatus
    from app.services import storage

    mk = realdb.sessionmaker("a")
    async with realdb.client(key="a", role="ap_clerk") as c:
        rid = (await c.post("/api/expense-reports", json={"report_number": "R-RCPT"})).json()["id"]
        eid = (
            await c.post(
                "/api/expenses",
                json={"expense_date": "2026-06-01", "amount": "10.00", "report_id": rid},
            )
        ).json()["id"]
        first = await c.post(
            f"/api/expenses/{eid}/receipt",
            files={"file": ("receipt.pdf", b"%PDF-1.4 ORIGINAL", "application/pdf")},
        )
        assert first.status_code == 200, first.text
        original_key = first.json()["receipt_file_key"]

        real_upload = expenses_api.upload_expense_receipt
        uploaded: list[str] = []

        async def upload_then_lock(org_id, expense_id, file):
            key, url = await real_upload(org_id, expense_id, file)
            uploaded.append(key)
            # A submit commits between the pre-check and the locked re-check.
            async with mk() as other:
                await other.execute(
                    update(ExpenseReport)
                    .where(ExpenseReport.id == uuid.UUID(rid))
                    .values(status=ExpenseReportStatus.submitted)
                )
                await other.commit()
            return key, url

        monkeypatch.setattr(expenses_api, "upload_expense_receipt", upload_then_lock)
        refused = await c.post(
            f"/api/expenses/{eid}/receipt",
            files={"file": ("receipt.pdf", b"%PDF-1.4 SWAPPED", "application/pdf")},
        )

    assert refused.status_code == 409, refused.text
    content, _ = await storage._get_object(original_key)
    assert content == b"%PDF-1.4 ORIGINAL"
    (new_key,) = uploaded
    assert new_key != original_key
    with pytest.raises(Exception):  # noqa: B017 — the store's not-found, whatever its class
        await storage._get_object(new_key)
    async with mk() as s:
        assert (await s.get(Expense, uuid.UUID(eid))).receipt_file_key == original_key


async def _receipt_audit_details(mk, eid: str) -> list[dict]:
    """The `expense.receipt_uploaded` rows of one line, oldest first."""
    async with mk() as s:
        return list(
            (
                await s.execute(
                    select(AuditLog.details)
                    .where(
                        AuditLog.action == "expense.receipt_uploaded",
                        AuditLog.entity_id == uuid.UUID(eid),
                    )
                    .order_by(AuditLog.created_at)
                )
            )
            .scalars()
            .all()
        )


async def test_receipt_replacement_on_a_rejected_report_keeps_what_the_reviewer_saw(realdb):
    """A line on a rejected report is back in draft and unlocked, so its
    receipt can be replaced, and the replacement queued the old upload on the
    deletion outbox: the receipt the rejecting reviewer looked at was gone.
    Nothing on the line records whether a reviewer saw its receipt (a line
    detached from a rejected report keeps no trace of it), so a replaced
    receipt is always kept and the audit row names it as `previous_file_key`,
    as an invoice document replace does (decisions §363)."""
    from app.models.expense import ExpenseReportStatus
    from app.models.pending_object_deletion import PendingObjectDeletion
    from app.services import storage
    from app.services.post_commit import drain_post_commit

    mk = realdb.sessionmaker("a")
    async with realdb.client(key="a", role="ap_clerk") as c:
        rid = (await c.post("/api/expense-reports", json={"report_number": "R-SEEN"})).json()["id"]
        eid = (
            await c.post(
                "/api/expenses",
                json={"expense_date": "2026-06-01", "amount": "10.00", "report_id": rid},
            )
        ).json()["id"]
        old_key = (
            await c.post(
                f"/api/expenses/{eid}/receipt",
                files={"file": ("receipt.pdf", b"%PDF-1.4 SEEN", "application/pdf")},
            )
        ).json()["receipt_file_key"]
        # Submitted, reviewed and rejected: the report is unlocked again.
        async with mk() as other:
            await other.execute(
                update(ExpenseReport)
                .where(ExpenseReport.id == uuid.UUID(rid))
                .values(status=ExpenseReportStatus.rejected)
            )
            await other.commit()

        r = await c.post(
            f"/api/expenses/{eid}/receipt",
            files={"file": ("receipt.pdf", b"%PDF-1.4 NEW", "application/pdf")},
        )
        assert r.status_code == 200, r.text
        new_key = r.json()["receipt_file_key"]
        assert new_key != old_key
        got = await c.get(f"/api/expenses/receipt/{new_key}")
        assert got.content == b"%PDF-1.4 NEW"

    await drain_post_commit()
    content, _ = await storage._get_object(old_key)
    assert content == b"%PDF-1.4 SEEN"
    async with mk() as s:
        assert (await s.execute(select(PendingObjectDeletion))).scalars().all() == []
    *_, replaced = await _receipt_audit_details(mk, eid)
    assert replaced == {"file_key": new_key, "previous_file_key": old_key}


async def test_deleting_an_expense_removes_every_receipt_it_owns_after_commit(realdb):
    """Deleting a line left its receipts in object storage forever: the current
    one, every replaced upload §652 kept, and a receipt written before the
    per-upload folder (`{org}/expenses/{id}/{name}`). The delete now queues the
    line's whole folder on the deletion outbox, emptied only once the delete
    has committed (decisions §793); another line's receipt is untouched, and
    the purge's audit row says whose folder it was, counts only."""
    from app.models.pending_object_deletion import PendingObjectDeletion
    from app.services import invoice_objects, storage
    from app.services.post_commit import drain_post_commit

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    line = {"expense_date": "2026-06-01", "amount": "10.00"}
    async with realdb.client(key="a", role="ap_clerk") as c:
        eid = (await c.post("/api/expenses", json=line)).json()["id"]
        keep_eid = (await c.post("/api/expenses", json=line)).json()["id"]
        keys = []
        for body in (b"%PDF-1.4 ONE", b"%PDF-1.4 TWO"):
            r = await c.post(
                f"/api/expenses/{eid}/receipt",
                files={"file": ("receipt.pdf", body, "application/pdf")},
            )
            assert r.status_code == 200, r.text
            keys.append(r.json()["receipt_file_key"])
        legacy_key = f"{org_id}/expenses/{eid}/old-receipt.pdf"
        await storage._put_object(legacy_key, b"%PDF-1.4 LEGACY", "application/pdf")
        other_key = (
            await c.post(
                f"/api/expenses/{keep_eid}/receipt",
                files={"file": ("receipt.pdf", b"%PDF-1.4 OTHER", "application/pdf")},
            )
        ).json()["receipt_file_key"]

        r = await c.delete(f"/api/expenses/{eid}")
        assert r.status_code == 204, r.text
    await drain_post_commit()

    for key in (*keys, legacy_key):
        with pytest.raises(Exception):  # noqa: B017 — the store's not-found, whatever its class
            await storage._get_object(key)
    content, _ = await storage._get_object(other_key)
    assert content == b"%PDF-1.4 OTHER"
    async with mk() as s:
        assert (await s.execute(select(PendingObjectDeletion))).scalars().all() == []
        audit = (
            (
                await s.execute(
                    select(AuditLog).where(AuditLog.action == invoice_objects.AUDIT_ACTION)
                )
            )
            .scalars()
            .one()
        )
    assert audit.details["owner_type"] == "expense"
    assert audit.details["trigger"] == "expense_deleted"
    assert audit.details["folders_purged"] == 1 and audit.details["objects_deleted"] == 3
    assert eid not in str(audit.details)


async def test_deleting_a_line_a_reviewer_saw_keeps_its_receipts(realdb):
    """A rejected report is unlocked, so its owner can delete a line from it,
    or detach the line and delete it loose; and the delete purged the folder
    the rejecting reviewer had looked at, the replaced uploads §652 keeps as
    that evidence included. `submit_report` now marks every line it submits
    (`keep_receipts_on_delete`, never cleared), and a marked line's delete
    queues nothing (decisions §793). The `expense.deleted` row records it, and
    the owner's DSAR export keeps listing the kept receipts."""
    from app.models.expense import Expense
    from app.models.pending_object_deletion import PendingObjectDeletion
    from app.services import storage
    from app.services.post_commit import drain_post_commit
    from app.services.privacy_documents import RETAIN, collect_subject_documents

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    line = {"expense_date": "2026-06-01", "amount": "10.00"}
    async with realdb.client(key="a", role="ap_clerk") as c:
        rid = (await c.post("/api/expense-reports", json={"report_number": "R-SAW"})).json()["id"]
        on_report = (await c.post("/api/expenses", json={**line, "report_id": rid})).json()["id"]
        detached = (await c.post("/api/expenses", json={**line, "report_id": rid})).json()["id"]
        keys: dict[str, list[str]] = {on_report: [], detached: []}
        for eid in keys:
            for body in (b"%PDF-1.4 FIRST", b"%PDF-1.4 SECOND"):
                r = await c.post(
                    f"/api/expenses/{eid}/receipt",
                    files={"file": ("receipt.pdf", body, "application/pdf")},
                )
                assert r.status_code == 200, r.text
                keys[eid].append(r.json()["receipt_file_key"])
        r = await c.post(f"/api/expense-reports/{rid}/submit")
        assert r.status_code == 200, r.text
    async with realdb.client(key="a", role="ap_manager") as m:
        r = await m.post(f"/api/expense-reports/{rid}/reject", json={"reason": "wrong trip"})
        assert r.status_code == 200, r.text
    async with realdb.client(key="a", role="ap_clerk") as c:
        r = await c.patch(f"/api/expenses/{detached}", json={"report_id": None})
        assert r.status_code == 200, r.text
        assert r.json()["report_id"] is None
        for eid in (on_report, detached):
            r = await c.delete(f"/api/expenses/{eid}")
            assert r.status_code == 204, r.text
        subject_id = (await c.get("/api/auth/me")).json()["id"]
    await drain_post_commit()

    for eid, (replaced, current) in keys.items():
        assert (await storage._get_object(replaced))[0] == b"%PDF-1.4 FIRST"
        assert (await storage._get_object(current))[0] == b"%PDF-1.4 SECOND"
    async with mk() as s:
        assert (await s.execute(select(PendingObjectDeletion))).scalars().all() == []
        deleted = (
            (await s.execute(select(AuditLog).where(AuditLog.action == "expense.deleted")))
            .scalars()
            .all()
        )
        assert {str(a.entity_id): a.details["receipts_kept"] for a in deleted} == {
            on_report: True,
            detached: True,
        }
        assert (await s.execute(select(Expense))).scalars().all() == []
        docs = await collect_subject_documents(
            subject_type="user",
            subject_id=uuid.UUID(subject_id),
            organization_id=org_id,
            tenant_db=s,
        )
    listed = {d.file_key: d for d in docs}
    for eid, eid_keys in keys.items():
        for key in eid_keys:
            assert listed[key].disposition == RETAIN
            assert "kept because the line was on a submitted claim" in listed[key].reason


async def test_a_never_submitted_line_on_a_draft_report_still_takes_its_receipts(realdb):
    """The mark is set by a submit and nothing else: a line that only ever sat
    on a draft report is deleted with its receipts, as a loose one is."""
    from app.services import storage
    from app.services.post_commit import drain_post_commit

    async with realdb.client(key="a", role="ap_clerk") as c:
        rid = (await c.post("/api/expense-reports", json={"report_number": "R-DRAFT"})).json()["id"]
        eid = (
            await c.post(
                "/api/expenses",
                json={"expense_date": "2026-06-01", "amount": "10.00", "report_id": rid},
            )
        ).json()["id"]
        key = (
            await c.post(
                f"/api/expenses/{eid}/receipt",
                files={"file": ("receipt.pdf", b"%PDF-1.4 DRAFT", "application/pdf")},
            )
        ).json()["receipt_file_key"]
        r = await c.delete(f"/api/expenses/{eid}")
        assert r.status_code == 204, r.text
    await drain_post_commit()
    with pytest.raises(Exception):  # noqa: B017 — the store's not-found, whatever its class
        await storage._get_object(key)


async def test_a_refused_expense_delete_queues_no_receipt(realdb):
    """A delete refused (here: the line is reconciled to a card charge, 409)
    leaves the line's receipt in place and queues nothing on the outbox."""
    from datetime import date

    from app.models.expense import CorporateCardTransaction
    from app.models.pending_object_deletion import PendingObjectDeletion
    from app.services import storage
    from app.services.post_commit import drain_post_commit

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    async with realdb.client(key="a", role="ap_clerk") as c:
        eid = (
            await c.post("/api/expenses", json={"expense_date": "2026-06-01", "amount": "10.00"})
        ).json()["id"]
        key = (
            await c.post(
                f"/api/expenses/{eid}/receipt",
                files={"file": ("receipt.pdf", b"%PDF-1.4 KEEP", "application/pdf")},
            )
        ).json()["receipt_file_key"]
        async with mk() as s:
            s.add(
                CorporateCardTransaction(
                    organization_id=org_id,
                    txn_date=date(2026, 6, 1),
                    amount=Decimal("10.00"),
                    matched_expense_id=uuid.UUID(eid),
                )
            )
            await s.commit()
        r = await c.delete(f"/api/expenses/{eid}")
        assert r.status_code == 409, r.text
    await drain_post_commit()

    content, _ = await storage._get_object(key)
    assert content == b"%PDF-1.4 KEEP"
    async with mk() as s:
        assert (await s.execute(select(PendingObjectDeletion))).scalars().all() == []


async def test_a_receipt_upload_racing_the_lines_delete_is_discarded(realdb, monkeypatch):
    """A line deleted while its receipt upload was in flight 500'd at the locked
    re-read and left the new object behind, after the delete's purge of the
    line's folder may already have run. It is a 404 now, and the request removes
    the object it wrote."""
    from app.api import expenses as expenses_api
    from app.services import storage
    from app.services.post_commit import drain_post_commit

    mk = realdb.sessionmaker("a")
    async with realdb.client(key="a", role="ap_clerk") as c:
        eid = (
            await c.post("/api/expenses", json={"expense_date": "2026-06-01", "amount": "10.00"})
        ).json()["id"]
        real_upload = expenses_api.upload_expense_receipt
        uploaded: list[str] = []

        async def upload_then_delete(org_id, expense_id, file):
            key, url = await real_upload(org_id, expense_id, file)
            uploaded.append(key)
            async with mk() as other:
                await other.execute(
                    text("DELETE FROM expenses WHERE id = :id"), {"id": uuid.UUID(eid)}
                )
                await other.commit()
            return key, url

        monkeypatch.setattr(expenses_api, "upload_expense_receipt", upload_then_delete)
        r = await c.post(
            f"/api/expenses/{eid}/receipt",
            files={"file": ("receipt.pdf", b"%PDF-1.4 LATE", "application/pdf")},
        )
    await drain_post_commit()

    assert r.status_code == 404, r.text
    (key,) = uploaded
    with pytest.raises(Exception):  # noqa: B017 — the store's not-found, whatever its class
        await storage._get_object(key)


async def test_concurrent_receipt_replacements_name_the_upload_each_replaced(realdb):
    """Two replacements of one receipt at once must each record the upload it
    actually replaced.

    The handler read the row's current key without a lock, so two overlapping
    replacements both read the ORIGINAL key, and the winner's own upload,
    replaced by the loser, was named by no row and no audit entry. The holder
    plays the winning replacement: it holds the line's lock, points the row at
    its own freshly stored upload and commits; the request must then replace
    THAT, and keep it.
    """
    from app.services import storage
    from app.services.post_commit import drain_post_commit
    from tests.test_expense_cards import _wait_for_lock_waiter

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    async with realdb.client(key="a", role="ap_clerk") as c:
        eid = (
            await c.post("/api/expenses", json={"expense_date": "2026-06-01", "amount": "10.00"})
        ).json()["id"]
        await c.post(
            f"/api/expenses/{eid}/receipt",
            files={"file": ("r.pdf", b"%PDF-1.4 ZERO", "application/pdf")},
        )
        winner_key = f"{org_id}/expenses/{eid}/{uuid.uuid4().hex}/r.pdf"
        await storage._put_object(winner_key, b"%PDF-1.4 WINNER", "application/pdf")

        async with mk() as holder:
            await holder.execute(
                select(Expense).where(Expense.id == uuid.UUID(eid)).with_for_update()
            )
            task = asyncio.create_task(
                c.post(
                    f"/api/expenses/{eid}/receipt",
                    files={"file": ("r.pdf", b"%PDF-1.4 LOSER", "application/pdf")},
                )
            )
            await _wait_for_lock_waiter(realdb)
            await holder.execute(
                update(Expense)
                .where(Expense.id == uuid.UUID(eid))
                .values(receipt_file_key=winner_key)
            )
            await holder.commit()
            resp = await task

    assert resp.status_code == 200, resp.text
    final_key = resp.json()["receipt_file_key"]
    assert final_key != winner_key
    await drain_post_commit()
    content, _ = await storage._get_object(winner_key)
    assert content == b"%PDF-1.4 WINNER"
    content, _ = await storage._get_object(final_key)
    assert content == b"%PDF-1.4 LOSER"
    *_, last = await _receipt_audit_details(mk, eid)
    assert last == {"file_key": final_key, "previous_file_key": winner_key}


async def test_receipt_upload_refuses_a_line_that_moved_report_before_its_lock(realdb):
    """The upload read `report_id` unlocked, locked that report, then the line;
    if the line had moved in between, it went on to lock the NEW report after
    the line, the reverse of the report-then-line order every other path
    takes. It now refuses with a 409 (retry) and removes its own upload."""
    from app.services import storage
    from tests.test_expense_cards import _wait_for_lock_waiter

    mk = realdb.sessionmaker("a")
    async with realdb.client(key="a", role="ap_clerk") as c:
        r1 = (await c.post("/api/expense-reports", json={"report_number": "R-MV1"})).json()["id"]
        r2 = (await c.post("/api/expense-reports", json={"report_number": "R-MV2"})).json()["id"]
        eid = (
            await c.post(
                "/api/expenses",
                json={"expense_date": "2026-06-01", "amount": "10.00", "report_id": r1},
            )
        ).json()["id"]

        async with mk() as holder:
            # Holds the line, so the request reads `report_id = r1`, locks r1,
            # then waits on the line while the holder moves it to r2.
            await holder.execute(
                select(Expense).where(Expense.id == uuid.UUID(eid)).with_for_update()
            )
            task = asyncio.create_task(
                c.post(
                    f"/api/expenses/{eid}/receipt",
                    files={"file": ("r.pdf", b"%PDF-1.4 MOVED", "application/pdf")},
                )
            )
            await _wait_for_lock_waiter(realdb)
            await holder.execute(
                update(Expense).where(Expense.id == uuid.UUID(eid)).values(report_id=r2)
            )
            await holder.commit()
            resp = await task

    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "expense_moved_during_upload"
    async with mk() as s:
        row = await s.get(Expense, uuid.UUID(eid))
        assert row.receipt_file_key is None
        assert str(row.report_id) == r2
    # Nothing the refused request uploaded is left behind.
    org_id = realdb.info("a").org_id
    folders, _ = await storage.list_child_prefixes(f"{org_id}/expenses/{eid}/")
    assert folders == []


async def test_a_legacy_receipt_key_still_downloads_and_is_kept_on_replacement(realdb):
    """Receipts stored before uploads had their own folder keep the four-part
    key `{org}/expenses/{id}/{name}`: the download proxy still serves it, and a
    replacement neither queues that key nor the line's folder (which would
    reach every upload of the line) for deletion."""
    from app.models.pending_object_deletion import PendingObjectDeletion
    from app.services import storage
    from app.services.post_commit import drain_post_commit

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    async with realdb.client(key="a", role="ap_clerk") as c:
        eid = (
            await c.post("/api/expenses", json={"expense_date": "2026-06-01", "amount": "10.00"})
        ).json()["id"]
        legacy_key = f"{org_id}/expenses/{eid}/legacy.pdf"
        await storage._put_object(legacy_key, b"%PDF-1.4 LEGACY", "application/pdf")
        async with mk() as s:
            await s.execute(
                update(Expense)
                .where(Expense.id == uuid.UUID(eid))
                .values(receipt_file_key=legacy_key)
            )
            await s.commit()

        got = await c.get(f"/api/expenses/receipt/{legacy_key}")
        assert got.status_code == 200, got.text
        assert got.content == b"%PDF-1.4 LEGACY"

        r = await c.post(
            f"/api/expenses/{eid}/receipt",
            files={"file": ("new.pdf", b"%PDF-1.4 NEW", "application/pdf")},
        )
        assert r.status_code == 200, r.text
        new_key = r.json()["receipt_file_key"]

    await drain_post_commit()
    async with mk() as s:
        assert (await s.execute(select(PendingObjectDeletion))).scalars().all() == []
    content, _ = await storage._get_object(legacy_key)
    assert content == b"%PDF-1.4 LEGACY"
    content, _ = await storage._get_object(new_key)
    assert content == b"%PDF-1.4 NEW"
