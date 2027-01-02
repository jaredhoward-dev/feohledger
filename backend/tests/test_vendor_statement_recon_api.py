"""Real-DB coverage for the vendor-statement reconciliation router
(``app/api/vendor_statement_recon.py``).

Exercises create-from-lines + CSV upload (with a 422 on a malformed CSV), the
list/filter, the detail-with-lines view, line resolution flipping a run to
``resolved``, the close-readiness materiality gate, delete-with-cascade, and
RBAC — end-to-end against the live test tenants. Reconciliation math is owned by
the (separately tested) ``services.vendor_statement_recon`` engine; here we
prove the HTTP surface wires it through correctly with exact ``Numeric`` money.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.entity import Entity
from app.models.invoice import Invoice, InvoiceStatus
from app.models.organization import Organization
from app.models.vendor import Vendor
from app.models.vendor_statement_recon import (
    VendorStatementReconciliation,
    VendorStatementReconLine,
)
from app.models.workflow import AuditLog

_TODAY = date.today()


async def _default_entity_id(s):
    return (
        await s.execute(select(Entity.id).where(Entity.is_default.is_(True)).limit(1))
    ).scalar_one()


async def _add_vendor(mk, org_id, name="Globex Industrial") -> str:
    async with mk() as s:
        v = Vendor(organization_id=org_id, name=name, entity_id=await _default_entity_id(s))
        s.add(v)
        await s.commit()
        await s.refresh(v)
        return str(v.id)


async def _add_invoice(
    mk,
    org_id,
    *,
    vendor_id,
    invoice_number,
    amount="1000.00",
    status=InvoiceStatus.approved,
    invoice_date=None,
    currency="USD",
) -> str:
    async with mk() as s:
        inv = Invoice(
            organization_id=org_id,
            entity_id=await _default_entity_id(s),
            invoice_number=invoice_number,
            vendor_name="Globex Industrial",
            vendor_id=uuid.UUID(vendor_id),
            amount=Decimal(amount),
            currency=currency,
            invoice_date=invoice_date or _TODAY,
            due_date=_TODAY + timedelta(days=30),
            status=status,
        )
        s.add(inv)
        await s.commit()
        await s.refresh(inv)
        return str(inv.id)


def _line(invoice_number, amount, *, invoice_date=None, status="open"):
    return {
        "invoice_number": invoice_number,
        "invoice_date": (invoice_date or _TODAY).isoformat(),
        "amount": amount,
        "status": status,
    }


# ---------------------------------------------------------------------------
# create from lines — classification
# ---------------------------------------------------------------------------


async def test_create_from_lines_classifies_and_audits(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    # Two of our open invoices.
    await _add_invoice(mk, org_id, vendor_id=vendor_id, invoice_number="INV-100", amount="1000.00")
    await _add_invoice(mk, org_id, vendor_id=vendor_id, invoice_number="INV-200", amount="2000.00")

    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            "/api/vendor-statements",
            json={
                "vendor_id": vendor_id,
                "statement_date": _TODAY.isoformat(),
                "currency": "USD",
                "lines": [
                    _line("INV-100", "1000.00"),  # matched
                    _line("INV-999", "500.00"),  # missing on our side
                    # INV-200 omitted → missing on their side
                ],
            },
        )
    assert resp.status_code == 201, resp.text
    body = resp.json()

    by_class = {}
    for ln in body["lines"]:
        by_class.setdefault(ln["classification"], []).append(ln)

    assert len(by_class["matched"]) == 1
    assert by_class["matched"][0]["statement_invoice_number"] == "INV-100"
    assert by_class["matched"][0]["matched_invoice_number"] == "INV-100"
    assert by_class["matched"][0]["statement_amount"] == 1000.0

    assert len(by_class["missing_on_our_side"]) == 1
    assert by_class["missing_on_our_side"][0]["statement_invoice_number"] == "INV-999"

    assert len(by_class["missing_on_their_side"]) == 1
    assert by_class["missing_on_their_side"][0]["matched_invoice_number"] == "INV-200"

    summary = body["summary"]
    assert summary["matched_count"] == 1
    assert summary["missing_our_side_count"] == 1
    assert summary["missing_their_side_count"] == 1
    assert body["status"] == "open"
    assert body["source_format"] == "manual"

    async with mk() as s:
        audit = (
            await s.execute(
                select(AuditLog).where(
                    AuditLog.action == "vendor_statement_recon.created",
                    AuditLog.entity_id == uuid.UUID(body["id"]),
                )
            )
        ).scalar_one()
        assert audit.entity_type == "vendor_statement_reconciliation"


async def test_ledger_candidates_are_scoped_to_the_statement_currency(realdb):
    """A statement is denominated in ONE currency, and the engine compares bare
    ``Decimal``s — it holds no rate and must not invent one.

    So the candidate ledger has to be filtered to the statement's currency
    before it reaches the engine. Without that filter a EUR 1 000 invoice
    amount-matches a USD 1 000 statement line and *displaces* the real USD
    invoice, which then falls out as ``missing_on_their_side``: both halves
    wrong from one mixed-currency candidate set. The EUR invoice must also not
    be reported missing — a supplier's USD statement of open items is simply
    not about it.
    """
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    # Same number so leg 1 (invoice-number) can't be what saves us, and the
    # same amount so leg 2 (amount + date) would happily take the EUR row.
    await _add_invoice(
        mk, org_id, vendor_id=vendor_id, invoice_number="INV-EUR", amount="1000.00", currency="EUR"
    )
    await _add_invoice(
        mk, org_id, vendor_id=vendor_id, invoice_number="INV-USD", amount="1000.00", currency="USD"
    )

    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            "/api/vendor-statements",
            json={
                "vendor_id": vendor_id,
                "statement_date": _TODAY.isoformat(),
                "currency": "USD",
                "lines": [_line("INV-USD", "1000.00")],
            },
        )
    assert resp.status_code == 201, resp.text
    body = resp.json()

    # Exactly one line: the USD invoice, matched. The EUR invoice is neither a
    # match candidate nor an orphan.
    assert body["summary"]["line_count"] == 1
    assert body["summary"]["matched_count"] == 1
    assert body["summary"]["missing_their_side_count"] == 0
    assert body["lines"][0]["classification"] == "matched"
    assert body["lines"][0]["matched_invoice_number"] == "INV-USD"


async def test_create_amount_mismatch_line(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    await _add_invoice(mk, org_id, vendor_id=vendor_id, invoice_number="INV-300", amount="1000.00")

    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            "/api/vendor-statements",
            json={
                "vendor_id": vendor_id,
                "statement_date": _TODAY.isoformat(),
                "currency": "USD",
                # Supplier claims 1100 vs our 1000 → mismatch of 100.
                "lines": [_line("INV-300", "1100.00")],
            },
        )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    line = body["lines"][0]
    assert line["classification"] == "amount_mismatch"
    assert line["statement_amount"] == 1100.0
    assert line["ledger_amount"] == 1000.0
    assert line["amount_difference"] == 100.0
    assert body["summary"]["amount_mismatch_count"] == 1


async def test_create_fully_matched_run_is_resolved_immediately(realdb):
    """Issue #185: a statement that reconciles cleanly (every line `matched`,
    nothing actionable) has no `resolve_line` call ahead of it — the run must
    get its final status at creation, not sit `open` forever."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    await _add_invoice(mk, org_id, vendor_id=vendor_id, invoice_number="CLEAN-1", amount="100.00")
    await _add_invoice(mk, org_id, vendor_id=vendor_id, invoice_number="CLEAN-2", amount="200.00")

    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            "/api/vendor-statements",
            json={
                "vendor_id": vendor_id,
                "statement_date": _TODAY.isoformat(),
                "currency": "USD",
                "lines": [_line("CLEAN-1", "100.00"), _line("CLEAN-2", "200.00")],
            },
        )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert {ln["classification"] for ln in body["lines"]} == {"matched"}
    assert body["summary"]["matched_count"] == 2
    assert body["status"] == "resolved"

    # And it's actually persisted that way, not just in the response shape.
    async with mk() as s:
        run = (
            await s.execute(
                select(VendorStatementReconciliation).where(
                    VendorStatementReconciliation.id == uuid.UUID(body["id"])
                )
            )
        ).scalar_one()
        assert run.status == "resolved"


async def test_create_run_with_actionable_line_stays_open_until_resolved(realdb):
    """Regression: a run with at least one actionable (non-matched) line must
    still start `open`, and only flip to `resolved` once a human clears the
    last actionable line via `resolve_line` — the create-time recompute must
    not short-circuit that existing behavior."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    await _add_invoice(mk, org_id, vendor_id=vendor_id, invoice_number="MIX-1", amount="100.00")

    async with realdb.client(key="a", role="ap_manager") as c:
        create_resp = await c.post(
            "/api/vendor-statements",
            json={
                "vendor_id": vendor_id,
                "statement_date": _TODAY.isoformat(),
                "currency": "USD",
                # MIX-1 matches; MIX-2 has no corresponding invoice → actionable.
                "lines": [_line("MIX-1", "100.00"), _line("MIX-2", "50.00")],
            },
        )
        assert create_resp.status_code == 201, create_resp.text
        detail = create_resp.json()
        assert detail["status"] == "open"

        actionable = next(
            ln for ln in detail["lines"] if ln["classification"] == "missing_on_our_side"
        )
        resolved = (
            await c.post(
                f"/api/vendor-statements/{detail['id']}/lines/{actionable['id']}/resolve",
                json={"resolution_status": "resolved", "resolution_note": "created the invoice"},
            )
        ).json()
    assert resolved["status"] == "resolved"


async def test_create_404_unknown_vendor(realdb):
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            "/api/vendor-statements",
            json={
                "vendor_id": str(uuid.uuid4()),
                "statement_date": _TODAY.isoformat(),
                "currency": "USD",
                "lines": [_line("INV-1", "10.00")],
            },
        )
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# CSV upload
# ---------------------------------------------------------------------------


async def test_upload_csv_happy_path(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    await _add_invoice(mk, org_id, vendor_id=vendor_id, invoice_number="INV-500", amount="750.00")

    csv_body = (
        b"invoice_number,date,amount,status\r\n"
        b"INV-500,2026-06-01,750.00,open\r\n"
        b"INV-501,2026-06-02,250.00,open\r\n"
    )
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            "/api/vendor-statements/upload",
            data={
                "vendor_id": vendor_id,
                "statement_date": _TODAY.isoformat(),
                "statement_reference": "STMT-Q2",
                "currency": "USD",
            },
            files={"file": ("statement.csv", csv_body, "text/csv")},
        )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["source_format"] == "csv"
    # The uploaded document is archived beside the run so the match can be
    # audited against the original, not only against what we parsed.
    assert body["has_source_file"] is True
    assert body["file_key"].startswith(f"{org_id}/vendor-statements/{body['id']}/")
    assert body["extraction"] is None  # no model read this — it was a CSV
    assert body["statement_reference"] == "STMT-Q2"
    classes = {ln["classification"] for ln in body["lines"]}
    assert "matched" in classes
    assert "missing_on_our_side" in classes


async def test_upload_csv_malformed_returns_422(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)

    # Header row only, no data rows → StatementParseError.
    bad = b"invoice_number,amount\r\n"
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            "/api/vendor-statements/upload",
            data={"vendor_id": vendor_id, "statement_date": _TODAY.isoformat(), "currency": "USD"},
            files={"file": ("bad.csv", bad, "text/csv")},
        )
    assert resp.status_code == 422, resp.text


@pytest.mark.parametrize(
    ("currency", "code", "params"),
    [
        (None, "statement_currency_required", {}),
        ("  ", "statement_currency_required", {}),
        ("EURO", "statement_currency_invalid", {"value": "EURO"}),
    ],
)
async def test_upload_refuses_a_blank_or_malformed_statement_currency(
    realdb, currency, code, params
):
    """An uploaded statement's currency is never defaulted to USD (decisions
    §377): the run would be matched against the USD ledger only. Refused before
    the file is read, so no run is created and no document is archived."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    data = {"vendor_id": vendor_id, "statement_date": _TODAY.isoformat()}
    if currency is not None:
        data["currency"] = currency
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            "/api/vendor-statements/upload",
            data=data,
            files={"file": ("s.csv", b"invoice_number,amount\r\nINV-1,10.00\r\n", "text/csv")},
        )
    assert resp.status_code == 422, resp.text
    detail = resp.json()["detail"]
    assert (detail["code"], detail["params"]) == (code, params)
    async with mk() as s:
        runs = await s.execute(
            select(VendorStatementReconciliation).where(
                VendorStatementReconciliation.vendor_id == uuid.UUID(vendor_id)
            )
        )
        assert runs.scalars().all() == []


@pytest.mark.parametrize(
    ("currency", "error_type"),
    [(None, "missing"), ("EURO", "value_error"), ("", "value_error")],
    ids=["omitted", "malformed", "blank"],
)
async def test_create_refuses_an_omitted_or_malformed_statement_currency(
    realdb, currency, error_type
):
    """The pasted-lines door never defaults the currency to USD either
    (decisions §402): the run matches only the ledger in its own currency, so an
    API client that leaves it out would have been reconciled against dollars.
    It is a required field of the body schema, so the refusal is FastAPI's 422
    on ``["body", "currency"]`` and no run is created."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    body = {
        "vendor_id": vendor_id,
        "statement_date": _TODAY.isoformat(),
        "lines": [_line("INV-1", "10.00")],
    }
    if currency is not None:
        body["currency"] = currency
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post("/api/vendor-statements", json=body)
    assert resp.status_code == 422, resp.text
    errors = resp.json()["detail"]
    assert [(e["loc"], e["type"]) for e in errors] == [(["body", "currency"], error_type)]
    async with mk() as s:
        runs = await s.execute(
            select(VendorStatementReconciliation).where(
                VendorStatementReconciliation.vendor_id == uuid.UUID(vendor_id)
            )
        )
        assert runs.scalars().all() == []


@pytest.mark.parametrize("currency", [None, "", "  "])
async def test_create_run_refuses_an_empty_currency_before_reading_anything(currency):
    """The shared persist path never defaults a missing currency to USD
    (decisions §402): it is the ledger filter, so an empty one is the coded
    422, and no vendor, ledger or run is read or written."""
    from unittest.mock import AsyncMock, MagicMock

    from fastapi import HTTPException

    from app.api.vendor_statement_recon import _create_run

    db = MagicMock()
    db.execute = AsyncMock()
    with pytest.raises(HTTPException) as exc:
        await _create_run(
            db,
            org_id=uuid.uuid4(),
            entity_id=uuid.uuid4(),
            actor_id=uuid.uuid4(),
            vendor_id=uuid.uuid4(),
            statement_date=_TODAY,
            statement_reference=None,
            currency=currency,
            notes=None,
            source_format="manual",
            statement_lines=[],
        )
    assert exc.value.status_code == 422
    assert exc.value.detail["code"] == "statement_currency_required"
    db.execute.assert_not_awaited()
    db.add.assert_not_called()


async def test_create_takes_the_statement_currency_it_is_given(realdb):
    """A non-USD statement is stored in its own (uppercased) currency and
    matched against that ledger, not the USD one."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    await _add_invoice(
        mk, org_id, vendor_id=vendor_id, invoice_number="INV-EUR", amount="750.00", currency="EUR"
    )
    await _add_invoice(
        mk, org_id, vendor_id=vendor_id, invoice_number="INV-USD", amount="750.00", currency="USD"
    )
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            "/api/vendor-statements",
            json={
                "vendor_id": vendor_id,
                "statement_date": _TODAY.isoformat(),
                "currency": "eur",
                "lines": [_line("INV-EUR", "750.00")],
            },
        )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["currency"] == "EUR"
    assert body["summary"]["matched_count"] == 1
    assert body["summary"]["missing_their_side_count"] == 0
    assert body["lines"][0]["matched_invoice_number"] == "INV-EUR"


# ---------------------------------------------------------------------------
# list + filter
# ---------------------------------------------------------------------------


async def test_list_filters_by_vendor_and_status(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    v1 = await _add_vendor(mk, org_id, name="Vendor One")
    v2 = await _add_vendor(mk, org_id, name="Vendor Two")

    async with realdb.client(key="a", role="ap_manager") as c:
        r1 = (
            await c.post(
                "/api/vendor-statements",
                json={
                    "vendor_id": v1,
                    "statement_date": _TODAY.isoformat(),
                    "currency": "USD",
                    "lines": [_line("A-1", "10.00")],
                },
            )
        ).json()
        await c.post(
            "/api/vendor-statements",
            json={
                "vendor_id": v2,
                "statement_date": _TODAY.isoformat(),
                "currency": "USD",
                "lines": [_line("B-1", "20.00")],
            },
        )

        only_v1 = (await c.get(f"/api/vendor-statements?vendor_id={v1}")).json()
        assert [i["id"] for i in only_v1["items"]] == [r1["id"]]
        assert only_v1["total"] == 1
        # List omits lines.
        assert only_v1["items"][0]["lines"] is None

        open_runs = (await c.get("/api/vendor-statements?status=open")).json()
        assert open_runs["total"] >= 2
        resolved = (await c.get("/api/vendor-statements?status=resolved")).json()
        assert resolved["total"] == 0


async def test_summary_is_whole_set_status_counts_and_open_discrepancies(realdb):
    """`GET /api/vendor-statements/summary` counts the whole matching set by
    status and counts the still-open actionable lines across it — the figures
    the page derived from the loaded page (`openCount`, `totalDiscrepancies`).
    It honours the same vendor_id / status filters as the list."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    v1 = await _add_vendor(mk, org_id, name="Recon KPI One")
    v2 = await _add_vendor(mk, org_id, name="Recon KPI Two")
    await _add_invoice(mk, org_id, vendor_id=v1, invoice_number="RK-1", amount="1000.00")
    await _add_invoice(mk, org_id, vendor_id=v2, invoice_number="RK-2", amount="500.00")

    async with realdb.client(key="a", role="ap_manager") as c:
        # v1: supplier claims 1100 vs our 1000 → amount_mismatch, run stays open.
        await c.post(
            "/api/vendor-statements",
            json={
                "vendor_id": v1,
                "statement_date": _TODAY.isoformat(),
                "currency": "USD",
                "lines": [_line("RK-1", "1100.00")],
            },
        )
        # v2: clean match → run resolves immediately, no discrepancies.
        await c.post(
            "/api/vendor-statements",
            json={
                "vendor_id": v2,
                "statement_date": _TODAY.isoformat(),
                "currency": "USD",
                "lines": [_line("RK-2", "500.00")],
            },
        )

        allsum = (await c.get("/api/vendor-statements/summary")).json()
        assert allsum["total"] >= 2
        assert allsum["by_status"].get("open", 0) >= 1
        assert allsum["by_status"].get("resolved", 0) >= 1
        assert allsum["open_discrepancies"] >= 1

        # vendor filter narrows the rollup exactly like the list
        v1sum = (await c.get(f"/api/vendor-statements/summary?vendor_id={v1}")).json()
        assert v1sum["total"] == 1
        assert v1sum["by_status"] == {"open": 1}
        assert v1sum["open_discrepancies"] == 1

        v2sum = (await c.get(f"/api/vendor-statements/summary?vendor_id={v2}")).json()
        assert v2sum["open_discrepancies"] == 0

    async with realdb.client(key="a", role="ap_clerk") as c:
        assert (await c.get("/api/vendor-statements/summary")).status_code == 200


async def test_summary_open_discrepancies_falls_when_a_line_is_resolved(realdb):
    """Resolving (and ignoring) a line LOWERS `open_discrepancies`.

    Regression: the KPI summed the run's import-time
    `amount_mismatch_count` / `missing_our_side_count` /
    `missing_their_side_count` columns, which `resolve_line` never updates — so
    the figure was monotonically non-decreasing and a clerk who cleared every
    difference still saw the day-one number above a table of `resolved` rows.
    It now counts the LIVE lines under the same predicate `_recompute_run_status`
    and `close-readiness` use.
    """
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id, name="Recon KPI Falls")
    await _add_invoice(mk, org_id, vendor_id=vendor_id, invoice_number="RKF-1", amount="1000.00")

    async with realdb.client(key="a", role="ap_manager") as c:
        detail = (
            await c.post(
                "/api/vendor-statements",
                json={
                    "vendor_id": vendor_id,
                    "statement_date": _TODAY.isoformat(),
                    "currency": "USD",
                    # RKF-1 at the wrong amount -> amount_mismatch (actionable);
                    # RKF-9 has no invoice at all -> missing_on_our_side (actionable).
                    "lines": [_line("RKF-1", "1100.00"), _line("RKF-9", "50.00")],
                },
            )
        ).json()

        before = (await c.get(f"/api/vendor-statements/summary?vendor_id={vendor_id}")).json()
        assert before["open_discrepancies"] == 2

        mismatch = next(ln for ln in detail["lines"] if ln["classification"] == "amount_mismatch")
        missing = next(
            ln for ln in detail["lines"] if ln["classification"] == "missing_on_our_side"
        )

        await c.post(
            f"/api/vendor-statements/{detail['id']}/lines/{mismatch['id']}/resolve",
            json={"resolution_status": "resolved"},
        )
        mid = (await c.get(f"/api/vendor-statements/summary?vendor_id={vendor_id}")).json()
        assert mid["open_discrepancies"] == 1

        # `ignored` is a decision too — a known, accepted difference is not open.
        await c.post(
            f"/api/vendor-statements/{detail['id']}/lines/{missing['id']}/resolve",
            json={"resolution_status": "ignored"},
        )
        after = (await c.get(f"/api/vendor-statements/summary?vendor_id={vendor_id}")).json()
        assert after["open_discrepancies"] == 0
        assert after["by_status"] == {"resolved": 1}

        # Re-opening a line puts it back.
        await c.post(
            f"/api/vendor-statements/{detail['id']}/lines/{mismatch['id']}/resolve",
            json={"resolution_status": "unresolved"},
        )
        reopened = (await c.get(f"/api/vendor-statements/summary?vendor_id={vendor_id}")).json()
        assert reopened["open_discrepancies"] == 1


async def test_summary_open_discrepancies_excludes_missing_their_side(realdb):
    """`missing_on_their_side` is outside `_ACTIONABLE_CLASSES` and must never
    reach the KPI.

    Regression: the KPI summed `missing_their_side_count` alongside the two
    actionable counters, so an invoice on OUR ledger the supplier simply hadn't
    billed inflated a figure the rest of the feature (run status,
    close-readiness) ignores entirely — the run reads `resolved` while the card
    above it reports open discrepancies.
    """
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id, name="Recon KPI Their Side")
    await _add_invoice(mk, org_id, vendor_id=vendor_id, invoice_number="RKT-1", amount="100.00")
    # On our ledger, absent from the statement -> missing_on_their_side.
    await _add_invoice(mk, org_id, vendor_id=vendor_id, invoice_number="RKT-2", amount="200.00")

    async with realdb.client(key="a", role="ap_manager") as c:
        detail = (
            await c.post(
                "/api/vendor-statements",
                json={
                    "vendor_id": vendor_id,
                    "statement_date": _TODAY.isoformat(),
                    "currency": "USD",
                    "lines": [_line("RKT-1", "100.00")],
                },
            )
        ).json()
        assert detail["summary"]["missing_their_side_count"] == 1
        # Nothing actionable is open, so the run itself is already resolved.
        assert detail["status"] == "resolved"

        rollup = (await c.get(f"/api/vendor-statements/summary?vendor_id={vendor_id}")).json()
        assert rollup["by_status"] == {"resolved": 1}
        assert rollup["open_discrepancies"] == 0


# ---------------------------------------------------------------------------
# detail
# ---------------------------------------------------------------------------


async def test_get_detail_includes_lines(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    await _add_invoice(mk, org_id, vendor_id=vendor_id, invoice_number="D-1", amount="100.00")

    async with realdb.client(key="a", role="ap_manager") as c:
        run_id = (
            await c.post(
                "/api/vendor-statements",
                json={
                    "vendor_id": vendor_id,
                    "statement_date": _TODAY.isoformat(),
                    "currency": "USD",
                    "lines": [_line("D-1", "100.00")],
                },
            )
        ).json()["id"]
        # ap_clerk can read.
    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.get(f"/api/vendor-statements/{run_id}")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["lines"] is not None
    assert body["lines"][0]["matched_invoice_number"] == "D-1"


async def test_get_detail_404_cross_tenant(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    async with realdb.client(key="a", role="ap_manager") as c:
        run_id = (
            await c.post(
                "/api/vendor-statements",
                json={
                    "vendor_id": vendor_id,
                    "statement_date": _TODAY.isoformat(),
                    "currency": "USD",
                    "lines": [_line("X-1", "10.00")],
                },
            )
        ).json()["id"]
    async with realdb.client(key="b", role="ap_manager") as c:
        resp = await c.get(f"/api/vendor-statements/{run_id}")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# resolve a line → run flips to resolved
# ---------------------------------------------------------------------------


async def test_resolve_only_actionable_line_resolves_run(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    # One matched (non-actionable) + one missing-our-side (the only actionable).
    await _add_invoice(mk, org_id, vendor_id=vendor_id, invoice_number="R-1", amount="100.00")

    async with realdb.client(key="a", role="ap_manager") as c:
        detail = (
            await c.post(
                "/api/vendor-statements",
                json={
                    "vendor_id": vendor_id,
                    "statement_date": _TODAY.isoformat(),
                    "currency": "USD",
                    "lines": [_line("R-1", "100.00"), _line("R-2", "50.00")],
                },
            )
        ).json()
        assert detail["status"] == "open"
        actionable = next(
            ln for ln in detail["lines"] if ln["classification"] == "missing_on_our_side"
        )

        resolved = (
            await c.post(
                f"/api/vendor-statements/{detail['id']}/lines/{actionable['id']}/resolve",
                json={"resolution_status": "resolved", "resolution_note": "invoice created"},
            )
        ).json()

    assert resolved["status"] == "resolved"
    flipped = next(ln for ln in resolved["lines"] if ln["id"] == actionable["id"])
    assert flipped["resolution_status"] == "resolved"
    assert flipped["resolution_note"] == "invoice created"
    assert flipped["resolved_at"] is not None

    async with mk() as s:
        audit = (
            await s.execute(
                select(AuditLog).where(
                    AuditLog.action == "vendor_statement_recon.line_resolved",
                    AuditLog.entity_id == uuid.UUID(detail["id"]),
                )
            )
        ).scalar_one()
        assert audit.entity_type == "vendor_statement_reconciliation"


async def test_resolve_back_to_unresolved_clears_and_reopens(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)

    async with realdb.client(key="a", role="ap_manager") as c:
        detail = (
            await c.post(
                "/api/vendor-statements",
                json={
                    "vendor_id": vendor_id,
                    "statement_date": _TODAY.isoformat(),
                    "currency": "USD",
                    "lines": [_line("U-1", "75.00")],  # missing_on_our_side, actionable
                },
            )
        ).json()
        line_id = detail["lines"][0]["id"]
        # Resolve → run resolved.
        r1 = (
            await c.post(
                f"/api/vendor-statements/{detail['id']}/lines/{line_id}/resolve",
                json={"resolution_status": "ignored"},
            )
        ).json()
        assert r1["status"] == "resolved"
        # Back to unresolved → run open again + resolved_* cleared.
        r2 = (
            await c.post(
                f"/api/vendor-statements/{detail['id']}/lines/{line_id}/resolve",
                json={"resolution_status": "unresolved"},
            )
        ).json()
    assert r2["status"] == "open"
    assert r2["lines"][0]["resolution_status"] == "unresolved"
    assert r2["lines"][0]["resolved_at"] is None


# ---------------------------------------------------------------------------
# close-readiness
# ---------------------------------------------------------------------------


async def test_close_readiness_flags_over_threshold_clears_under(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id, name="Big Balance Co")

    async with realdb.client(key="a", role="ap_manager") as c:
        # A 5000 missing-our-side line → unreconciled 5000.
        await c.post(
            "/api/vendor-statements",
            json={
                "vendor_id": vendor_id,
                "statement_date": _TODAY.isoformat(),
                "currency": "USD",
                "lines": [_line("BIG-1", "5000.00")],
            },
        )

        # Materiality 1000 → vendor is blocking.
        over = (await c.get("/api/vendor-statements/close-readiness?materiality=1000")).json()
        assert over["is_close_ready"] is False
        assert over["materiality_threshold"] == 1000.0
        blocked = [v for v in over["blocking_vendors"] if v["vendor_id"] == vendor_id]
        assert len(blocked) == 1
        assert blocked[0]["unreconciled_amount"] == 5000.0
        assert blocked[0]["missing_our_side_count"] == 1
        assert blocked[0]["unknown_amount_line_count"] == 0

        # Materiality 10000 → under threshold, not blocking.
        under = (await c.get("/api/vendor-statements/close-readiness?materiality=10000")).json()
        assert all(v["vendor_id"] != vendor_id for v in under["blocking_vendors"])


async def _set_org_settings(realdb, key: str, **blocks) -> None:
    org_id = realdb.info(key).org_id
    async with realdb.control_sessionmaker()() as s:
        org = (await s.execute(select(Organization).where(Organization.id == org_id))).scalar_one()
        org.settings = {**(org.settings or {}), **blocks}
        await s.commit()


async def _open_run(c, vendor_id: str, currency: str, amount: str) -> None:
    resp = await c.post(
        "/api/vendor-statements",
        json={
            "vendor_id": vendor_id,
            "statement_date": _TODAY.isoformat(),
            "currency": currency,
            "lines": [_line(f"OPEN-{currency}", amount)],
        },
    )
    assert resp.status_code == 201, resp.text


def _blocked(res: dict, vendor_id: str) -> list[dict]:
    return [v for v in res["blocking_vendors"] if v["vendor_id"] == vendor_id]


async def test_close_readiness_names_the_threshold_currency_and_needs_no_rate_for_it(realdb):
    """The threshold is an amount of the reporting currency. A run already in
    that currency is measured against the figure as given: no rate is fetched
    (the org's FX provider here is one we have no adapter for, so any fetch
    would leave the run unjudged)."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id, name="Home Currency Co")
    await _set_org_settings(realdb, "a", reporting_currency="EUR", fx={"provider": "nope"})

    async with realdb.client(key="a", role="ap_manager") as c:
        await _open_run(c, vendor_id, "EUR", "1000.01")
        over = (await c.get("/api/vendor-statements/close-readiness?materiality=1000")).json()
        exact = (await c.get("/api/vendor-statements/close-readiness?materiality=1000.01")).json()

    assert over["materiality_currency"] == "EUR"
    assert over["materiality_threshold"] == 1000.0
    assert over["unconverted_count"] == 0
    (row,) = _blocked(over, vendor_id)
    assert row["materiality_threshold"] == 1000.0
    assert row["threshold_unconverted"] is False
    # Exactly on the threshold is not over it.
    assert _blocked(exact, vendor_id) == []


async def test_close_readiness_converts_the_threshold_into_a_yen_run(realdb):
    """USD 1,000 is JPY 154,000 at the mock rate, on the whole-yen grid. A
    JPY 5,000 balance (about USD 32) read against the bare 1,000 blocked close;
    a JPY 154,001 balance must, and JPY 154,000 must not."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    small = await _add_vendor(mk, org_id, name="Small Yen Co")
    edge = await _add_vendor(mk, org_id, name="Edge Yen Co")
    big = await _add_vendor(mk, org_id, name="Big Yen Co")

    async with realdb.client(key="a", role="ap_manager") as c:
        await _open_run(c, small, "JPY", "5000")
        await _open_run(c, edge, "JPY", "154000")
        await _open_run(c, big, "JPY", "154001")
        res = (await c.get("/api/vendor-statements/close-readiness?materiality=1000")).json()

    assert res["materiality_currency"] == "USD"
    assert res["materiality_threshold"] == 1000.0
    assert _blocked(res, small) == []
    assert _blocked(res, edge) == []
    (row,) = _blocked(res, big)
    assert row["currency"] == "JPY"
    assert row["unreconciled_amount"] == 154001.0
    assert row["materiality_threshold"] == 154000.0
    assert row["threshold_unconverted"] is False
    assert res["unconverted_count"] == 0


async def test_close_readiness_converts_the_threshold_into_a_three_decimal_run(realdb):
    """USD 1,000 at 0.30777 KWD per USD is KWD 307.770, kept to the fils. A
    KWD 900 balance (about USD 2,900) passed under the bare 1,000; it blocks.
    One fils over the converted threshold blocks, the threshold itself does
    not."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    under = await _add_vendor(mk, org_id, name="Edge Dinar Co")
    over = await _add_vendor(mk, org_id, name="Fils Over Co")
    large = await _add_vendor(mk, org_id, name="Large Dinar Co")
    await _set_org_settings(realdb, "a", fx={"provider": "mock", "mock_rates": {"KWD": "0.30777"}})

    async with realdb.client(key="a", role="ap_manager") as c:
        await _open_run(c, under, "KWD", "307.770")
        await _open_run(c, over, "KWD", "307.771")
        await _open_run(c, large, "KWD", "900.000")
        res = (await c.get("/api/vendor-statements/close-readiness?materiality=1000")).json()

    assert _blocked(res, under) == []
    (row,) = _blocked(res, over)
    assert Decimal(str(row["materiality_threshold"])) == Decimal("307.770")
    assert Decimal(str(row["unreconciled_amount"])) == Decimal("307.771")
    assert len(_blocked(res, large)) == 1
    assert res["unconverted_count"] == 0


async def test_close_readiness_applies_the_call_then_the_workspace_then_the_default(realdb):
    """`?materiality=` beats the workspace figure, which beats the platform
    default, and the answer names the one that applied (decisions §919)."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id, name="Which Figure Co")
    url = "/api/vendor-statements/close-readiness"

    async with realdb.client(key="a", role="ap_manager") as c:
        await _open_run(c, vendor_id, "USD", "600.00")
        default = (await c.get(url)).json()
        await _set_org_settings(
            realdb, "a", close_readiness={"materiality": "500.00", "currency": "USD"}
        )
        workspace = (await c.get(url)).json()
        call = (await c.get(f"{url}?materiality=700")).json()

    assert (default["materiality_source"], default["materiality_threshold"]) == (
        "platform_default",
        1000.0,
    )
    assert _blocked(default, vendor_id) == []
    assert (workspace["materiality_source"], workspace["materiality_threshold"]) == (
        "workspace",
        500.0,
    )
    assert len(_blocked(workspace, vendor_id)) == 1
    assert (call["materiality_source"], call["materiality_threshold"]) == ("request", 700.0)
    assert _blocked(call, vendor_id) == []


async def test_close_readiness_keeps_a_workspace_figure_in_the_currency_it_was_set_in(realdb):
    """USD 1,000 set while reporting in USD stays USD 1,000 (JPY 154,000) after
    the workspace moves to JPY. Read as JPY 1,000 it would block JPY 5,000."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    small = await _add_vendor(mk, org_id, name="Small Yen Set In USD Co")
    big = await _add_vendor(mk, org_id, name="Big Yen Set In USD Co")
    await _set_org_settings(
        realdb,
        "a",
        reporting_currency="JPY",
        close_readiness={"materiality": "1000.00", "currency": "USD"},
    )

    async with realdb.client(key="a", role="ap_manager") as c:
        await _open_run(c, small, "JPY", "5000")
        await _open_run(c, big, "JPY", "154001")
        res = (await c.get("/api/vendor-statements/close-readiness")).json()

    assert (res["materiality_threshold"], res["materiality_currency"]) == (1000.0, "USD")
    assert _blocked(res, small) == []
    (row,) = _blocked(res, big)
    assert row["materiality_threshold"] == 154000.0


async def test_close_readiness_blocks_when_the_stored_workspace_figure_is_unreadable(realdb):
    """Falling back to the default would loosen the gate unnoticed."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id, name="Unreadable Figure Co")
    await _set_org_settings(realdb, "a", close_readiness={"materiality": "1000.00"})

    async with realdb.client(key="a", role="ap_manager") as c:
        await _open_run(c, vendor_id, "USD", "1.00")
        res = (await c.get("/api/vendor-statements/close-readiness")).json()

    assert res["materiality_currency"] == ""
    (row,) = _blocked(res, vendor_id)
    assert row["threshold_unconverted"] is True


async def test_close_readiness_does_not_judge_a_run_it_has_no_rate_for(realdb):
    """The mock provider quotes no KWD. A KWD run with an open balance is then
    neither passed nor compared against the bare figure: it blocks, marked
    unconverted with no threshold, even under a threshold no balance could
    reach. An open run with a zero balance needs no rate and does not block."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    open_vendor = await _add_vendor(mk, org_id, name="No Rate Co")
    zero_vendor = await _add_vendor(mk, org_id, name="Zero Dinar Co")

    async with realdb.client(key="a", role="ap_manager") as c:
        await _open_run(c, open_vendor, "KWD", "1.000")
        res = (await c.get("/api/vendor-statements/close-readiness?materiality=1000000000")).json()
        assert res["is_close_ready"] is False
        (row,) = _blocked(res, open_vendor)
        assert row["threshold_unconverted"] is True
        assert row["materiality_threshold"] is None
        assert Decimal(str(row["unreconciled_amount"])) == Decimal("1.000")
        assert res["unconverted_count"] == 1

        # An open run whose one line is for nothing: zero is under every
        # threshold in every currency, so it passes without a rate.
        await _open_run(c, zero_vendor, "KWD", "0")
        listed = (await c.get(f"/api/vendor-statements?vendor_id={zero_vendor}")).json()
        assert [r["status"] for r in listed["items"]] == ["open"]
        res = (await c.get("/api/vendor-statements/close-readiness")).json()
    assert _blocked(res, zero_vendor) == []
    assert res["unconverted_count"] == 1


async def test_close_readiness_blocks_foreign_runs_when_the_fx_provider_is_unusable(realdb):
    """A configured FX provider we have no adapter for is no rate source (it is
    never swapped for the mock table), so a run outside the reporting currency
    is not judged and blocks."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id, name="Euro Co")
    await _set_org_settings(realdb, "a", fx={"provider": "nope"})

    async with realdb.client(key="a", role="ap_manager") as c:
        await _open_run(c, vendor_id, "EUR", "1.00")
        res = (await c.get("/api/vendor-statements/close-readiness")).json()

    (row,) = _blocked(res, vendor_id)
    assert row["threshold_unconverted"] is True
    assert row["materiality_threshold"] is None
    assert res["unconverted_count"] == 1


async def test_close_readiness_still_judges_home_runs_when_fx_config_cannot_be_read(
    realdb, monkeypatch
):
    """The FX provider's stored credential cannot be opened: the read still
    answers. A run in the reporting currency is judged with no rate, and only
    the foreign run goes unjudged and blocks (decisions §899)."""
    from app.api import vendor_statement_recon as api

    async def unopenable(*_a, **_k):
        raise RuntimeError("credential cannot be opened")

    monkeypatch.setattr(api, "org_adapter_config", unopenable)
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    home = await _add_vendor(mk, org_id, name="Home Co")
    foreign = await _add_vendor(mk, org_id, name="Euro Co")

    async with realdb.client(key="a", role="ap_manager") as c:
        await _open_run(c, home, "USD", "1.00")
        await _open_run(c, foreign, "EUR", "1.00")
        r = await c.get("/api/vendor-statements/close-readiness")

    assert r.status_code == 200, r.text
    res = r.json()
    assert _blocked(res, home) == []
    (row,) = _blocked(res, foreign)
    assert row["threshold_unconverted"] is True
    assert res["unconverted_count"] == 1


async def test_close_readiness_blocks_on_a_line_in_another_currency(realdb):
    """A `£50,000.00` line on a EUR statement, naming no invoice we hold, has
    no amount the EUR close gate can read. Counted as 0 it would let close
    pass under any threshold; its size is unknown, so it blocks."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id, name="Sterling Supplier")
    csv_body = 'Invoice,Amount\n,"£50,000.00"\nGBP-9,"£1,000.00"\n'.encode()

    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            "/api/vendor-statements/upload",
            data={"vendor_id": vendor_id, "statement_date": _TODAY.isoformat(), "currency": "EUR"},
            files={"file": ("statement.csv", csv_body, "text/csv")},
        )
        assert resp.status_code == 201, resp.text
        lines = resp.json()["lines"]
        assert len(lines) == 2
        assert all(ln["statement_amount"] is None for ln in lines)

        res = (await c.get("/api/vendor-statements/close-readiness?materiality=1000000")).json()
    assert res["is_close_ready"] is False
    blocked = [v for v in res["blocking_vendors"] if v["vendor_id"] == vendor_id]
    assert len(blocked) == 1


async def test_close_readiness_blocks_a_number_matched_line_of_unknown_size(realdb):
    """`INV-1,"£5,000.00"` on a EUR statement names our EUR 200 invoice. Read
    as 0, its gap was -200 (our own total) and, under materiality 500, the
    vendor read close-ready on a £5,000 open item. The line's gap is unknown,
    so it blocks whatever the threshold, and the vendor row says how many lines
    are of unknown size rather than leaving "unreconciled 0.00" unexplained."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id, name="Sterling Match Co")
    await _add_invoice(
        mk, org_id, vendor_id=vendor_id, invoice_number="INV-1", amount="200.00", currency="EUR"
    )
    csv_body = 'Invoice,Amount\nINV-1,"£5,000.00"\n'.encode()

    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            "/api/vendor-statements/upload",
            data={"vendor_id": vendor_id, "statement_date": _TODAY.isoformat(), "currency": "EUR"},
            files={"file": ("statement.csv", csv_body, "text/csv")},
        )
        assert resp.status_code == 201, resp.text
        (line,) = resp.json()["lines"]
        assert line["classification"] == "amount_mismatch"
        assert line["matched_invoice_id"] is not None
        assert line["amount_difference"] is None

        res = (await c.get("/api/vendor-statements/close-readiness?materiality=500")).json()
    assert res["is_close_ready"] is False
    (blocked,) = [v for v in res["blocking_vendors"] if v["vendor_id"] == vendor_id]
    assert blocked["unreconciled_amount"] == 0.0
    assert blocked["unknown_amount_line_count"] == 1
    assert blocked["amount_mismatch_count"] == 1


async def _add_open_run(
    mk, org_id, *, vendor_id, amount, currency="USD", entity_id=None, statement_date=None
) -> str:
    """An open run with one line of ``amount`` missing on our side."""
    async with mk() as s:
        entity_id = entity_id or await _default_entity_id(s)
        run = VendorStatementReconciliation(
            organization_id=org_id,
            entity_id=entity_id,
            vendor_id=uuid.UUID(vendor_id) if vendor_id else None,
            vendor_name="Superseded Co",
            statement_date=statement_date or _TODAY,
            currency=currency,
            source_format="manual",
            status="open",
        )
        s.add(run)
        await s.flush()
        s.add(
            VendorStatementReconLine(
                reconciliation_id=run.id,
                organization_id=org_id,
                entity_id=entity_id,
                statement_invoice_number="GAP-1",
                statement_amount=Decimal(amount),
                classification="missing_on_our_side",
            )
        )
        await s.commit()
        return str(run.id)


async def _blocking_runs(realdb, vendor_id: str | None) -> list[tuple[str, float]]:
    async with realdb.client(key="a", role="ap_manager") as c:
        res = (await c.get("/api/vendor-statements/close-readiness?materiality=1000")).json()
    return [
        (v["reconciliation_id"], v["unreconciled_amount"])
        for v in res["blocking_vendors"]
        if v["vendor_id"] == vendor_id
    ]


async def test_close_readiness_a_statement_in_another_currency_supersedes_nothing(realdb):
    """A supplier that bills in two currencies sends two statements. The later
    EUR one says nothing about the USD balance, so that still blocks."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id, name="Two Currency Co")
    usd = await _add_open_run(mk, org_id, vendor_id=vendor_id, amount="50000.00")
    await _add_open_run(mk, org_id, vendor_id=vendor_id, amount="1.00", currency="EUR")

    assert await _blocking_runs(realdb, vendor_id) == [(usd, 50000.0)]


async def test_close_readiness_one_entitys_statement_does_not_supersede_anothers(realdb):
    """Each run is matched against its own entity's ledger, so in the
    consolidated view a small open balance in one subsidiary must not hide a
    material one in another."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id, name="Shared Supplier Co")
    async with mk() as s:
        other = Entity(
            organization_id=org_id,
            name="Second Sub",
            slug=f"sub-{uuid.uuid4().hex[:8]}",
            is_default=False,
        )
        s.add(other)
        await s.commit()
        other_id = other.id
    material = await _add_open_run(mk, org_id, vendor_id=vendor_id, amount="50000.00")
    await _add_open_run(mk, org_id, vendor_id=vendor_id, amount="1.00", entity_id=other_id)

    assert await _blocking_runs(realdb, vendor_id) == [(material, 50000.0)]


async def test_close_readiness_judges_the_latest_statement_not_the_latest_upload(realdb):
    """Loading an older statement afterwards does not make it the latest one."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id, name="Backfilled Co")
    latest = await _add_open_run(mk, org_id, vendor_id=vendor_id, amount="50000.00")
    await _add_open_run(
        mk,
        org_id,
        vendor_id=vendor_id,
        amount="1.00",
        statement_date=_TODAY - timedelta(days=31),
    )
    assert await _blocking_runs(realdb, vendor_id) == [(latest, 50000.0)]

    # Two runs of one statement date: the re-run is the one judged.
    rerun = await _add_open_run(mk, org_id, vendor_id=vendor_id, amount="7000.00")
    assert await _blocking_runs(realdb, vendor_id) == [(rerun, 7000.0)]


async def test_close_readiness_keeps_every_run_whose_vendor_is_gone(realdb):
    """`vendor_id` is nullable so a run survives its vendor's delete. Two such
    runs may be two suppliers, so neither supersedes the other."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    first = await _add_open_run(mk, org_id, vendor_id=None, amount="50000.00")
    second = await _add_open_run(mk, org_id, vendor_id=None, amount="2000.00")

    assert set(await _blocking_runs(realdb, None)) >= {(first, 50000.0), (second, 2000.0)}


async def test_close_readiness_ignores_resolved_lines(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id, name="Cleared Co")

    async with realdb.client(key="a", role="ap_manager") as c:
        detail = (
            await c.post(
                "/api/vendor-statements",
                json={
                    "vendor_id": vendor_id,
                    "statement_date": _TODAY.isoformat(),
                    "currency": "USD",
                    "lines": [_line("CL-1", "5000.00")],
                },
            )
        ).json()
        line_id = detail["lines"][0]["id"]
        await c.post(
            f"/api/vendor-statements/{detail['id']}/lines/{line_id}/resolve",
            json={"resolution_status": "resolved"},
        )
        # The run flipped to resolved, so close-readiness (which only looks at
        # OPEN runs) no longer considers this vendor.
        res = (await c.get("/api/vendor-statements/close-readiness?materiality=1000")).json()
    assert all(v["vendor_id"] != vendor_id for v in res["blocking_vendors"])


# ---------------------------------------------------------------------------
# delete
# ---------------------------------------------------------------------------


async def test_delete_cascades_lines(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)

    async with realdb.client(key="a", role="ap_manager") as c:
        run_id = (
            await c.post(
                "/api/vendor-statements",
                json={
                    "vendor_id": vendor_id,
                    "statement_date": _TODAY.isoformat(),
                    "currency": "USD",
                    "lines": [_line("DEL-1", "10.00"), _line("DEL-2", "20.00")],
                },
            )
        ).json()["id"]
        resp = await c.delete(f"/api/vendor-statements/{run_id}")
    assert resp.status_code == 204

    async with mk() as s:
        run = (
            await s.execute(
                select(VendorStatementReconciliation).where(
                    VendorStatementReconciliation.id == uuid.UUID(run_id)
                )
            )
        ).scalar_one_or_none()
        assert run is None
        remaining = (
            (
                await s.execute(
                    select(VendorStatementReconLine).where(
                        VendorStatementReconLine.reconciliation_id == uuid.UUID(run_id)
                    )
                )
            )
            .scalars()
            .all()
        )
        assert remaining == []


# ---------------------------------------------------------------------------
# RBAC
# ---------------------------------------------------------------------------


async def test_clerk_cannot_create(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.post(
            "/api/vendor-statements",
            json={
                "vendor_id": vendor_id,
                "statement_date": _TODAY.isoformat(),
                "currency": "USD",
                "lines": [_line("RB-1", "10.00")],
            },
        )
    assert resp.status_code == 403


async def test_clerk_cannot_upload_a_statement(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.post(
            "/api/vendor-statements/upload",
            data={"vendor_id": vendor_id, "statement_date": _TODAY.isoformat(), "currency": "USD"},
            files={"file": ("s.csv", b"invoice,amount\nX,1\n", "text/csv")},
        )
    assert resp.status_code == 403


# ---------------------------------------------------------------------------
# PDF upload — routed through the extraction pipeline
# ---------------------------------------------------------------------------


def _statement_pdf(rows: list[str]) -> bytes:
    """A real PDF carrying a text layer, so the `mock` adapter's offline reader
    is exercised end to end rather than stubbed out."""
    pymupdf = pytest.importorskip("pymupdf")
    doc = pymupdf.open()
    page = doc.new_page()
    text = "Statement of Account\nInvoice     Date          Amount\n" + "\n".join(rows)
    page.insert_text((40, 60), text, fontsize=9, fontname="cour")
    return doc.tobytes()


async def _set_extraction_provider(realdb, key: str, provider: str) -> None:
    """Point the tenant's org at a specific extraction provider — `mock` is the
    offline, credential-free reader, which is what makes this whole path
    testable (and locally runnable) with no cloud account."""
    org_id = realdb.info(key).org_id
    async with realdb.control_sessionmaker()() as s:
        org = (await s.execute(select(Organization).where(Organization.id == org_id))).scalar_one()
        org.settings = {
            **(org.settings or {}),
            "extraction": {"program_type": "byok", "provider": provider},
        }
        await s.commit()


async def test_upload_pdf_routes_through_extraction_and_reconciles(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    await _set_extraction_provider(realdb, "a", "mock")
    vendor_id = await _add_vendor(mk, org_id)
    await _add_invoice(mk, org_id, vendor_id=vendor_id, invoice_number="PDF-100", amount="1200.00")
    await _add_invoice(mk, org_id, vendor_id=vendor_id, invoice_number="PDF-200", amount="2000.00")

    pdf = _statement_pdf(
        [
            "PDF-100    2026-01-15    1,200.00",  # matches our ledger
            "PDF-900    2026-01-20    500.00",  # supplier billed it, we have nothing
            # PDF-200 omitted → missing on their side
        ]
    )
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            "/api/vendor-statements/upload",
            data={"vendor_id": vendor_id, "statement_date": _TODAY.isoformat(), "currency": "USD"},
            files={"file": ("statement.pdf", pdf, "application/pdf")},
        )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["source_format"] == "pdf"

    by_class: dict[str, list] = {}
    for ln in body["lines"]:
        by_class.setdefault(ln["classification"], []).append(ln)
    assert [ln["statement_invoice_number"] for ln in by_class["matched"]] == ["PDF-100"]
    # Exact money survived the extractor → Decimal boundary (a "1,200.00" read
    # off the page is 1200.00, not 1.0).
    assert by_class["matched"][0]["statement_amount"] == 1200.0
    assert [ln["statement_invoice_number"] for ln in by_class["missing_on_our_side"]] == ["PDF-900"]
    assert [ln["matched_invoice_number"] for ln in by_class["missing_on_their_side"]] == ["PDF-200"]

    # Provenance: a reviewer can see these lines were machine-read, and by what.
    assert body["extraction"]["method"] == "ai_extraction"
    assert body["extraction"]["provider"] == "mock"
    assert body["extraction"]["line_count"] == 2
    assert body["has_source_file"] is True

    async with mk() as s:
        audit = (
            await s.execute(
                select(AuditLog).where(
                    AuditLog.action == "vendor_statement_recon.created",
                    AuditLog.entity_id == uuid.UUID(body["id"]),
                )
            )
        ).scalar_one()
        assert audit.details["source_format"] == "pdf"


async def test_upload_pdf_archives_the_source_document_for_download(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    await _set_extraction_provider(realdb, "a", "mock")
    vendor_id = await _add_vendor(mk, org_id)
    pdf = _statement_pdf(["ARCH-1    2026-01-15    100.00"])

    async with realdb.client(key="a", role="ap_manager") as c:
        run_id = (
            await c.post(
                "/api/vendor-statements/upload",
                data={
                    "vendor_id": vendor_id,
                    "statement_date": _TODAY.isoformat(),
                    "currency": "USD",
                },
                files={"file": ("statement.pdf", pdf, "application/pdf")},
            )
        ).json()["id"]
        got = await c.get(f"/api/vendor-statements/{run_id}/file")

    assert got.status_code == 200, got.text
    assert got.content == pdf
    assert "attachment" in got.headers["content-disposition"]


async def test_storage_failure_does_not_cost_the_clerk_the_reconciliation(realdb, monkeypatch):
    """Archiving the document is best-effort. A storage outage must not fail an
    upload that already reconciled — but it must be visible, not swallowed."""
    from app.services import storage as storage_mod

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    csv_body = b"invoice_number,date,amount\r\nSTORE-1,2026-06-01,750.00\r\n"

    async def _explode(*args, **kwargs):
        raise RuntimeError("minio is down")

    monkeypatch.setattr(storage_mod, "upload_vendor_statement_file", _explode)

    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            "/api/vendor-statements/upload",
            data={"vendor_id": vendor_id, "statement_date": _TODAY.isoformat(), "currency": "USD"},
            files={"file": ("statement.csv", csv_body, "text/csv")},
        )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["summary"]["line_count"] == 1
    # The run stands; the client is told there is no document to fetch.
    assert body["file_key"] is None
    assert body["has_source_file"] is False

    async with mk() as s:
        run = (
            await s.execute(
                select(VendorStatementReconciliation).where(
                    VendorStatementReconciliation.id == uuid.UUID(body["id"])
                )
            )
        ).scalar_one()
        assert run.meta["raw_file_stored"] is False

    async with realdb.client(key="a", role="ap_manager") as c:
        assert (await c.get(f"/api/vendor-statements/{body['id']}/file")).status_code == 404


async def test_source_download_404s_when_nothing_was_archived(realdb):
    """A pasted-lines run has no document — the same opaque 404 as an unknown
    run, so the endpoint never enumerates."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    async with realdb.client(key="a", role="ap_manager") as c:
        run_id = (
            await c.post(
                "/api/vendor-statements",
                json={
                    "vendor_id": vendor_id,
                    "statement_date": _TODAY.isoformat(),
                    "currency": "USD",
                    "lines": [_line("NOFILE-1", "10.00")],
                },
            )
        ).json()["id"]
        resp = await c.get(f"/api/vendor-statements/{run_id}/file")
    assert resp.status_code == 404


async def test_source_download_is_tenant_scoped(realdb):
    """Tenant B may not fetch tenant A's statement document — the run lookup is
    tenant/entity-scoped, so a cross-tenant id is an ordinary 404."""
    mk_a = realdb.sessionmaker("a")
    org_a = realdb.info("a").org_id
    await _set_extraction_provider(realdb, "a", "mock")
    vendor_id = await _add_vendor(mk_a, org_a)
    pdf = _statement_pdf(["XT-1    2026-01-15    100.00"])
    async with realdb.client(key="a", role="ap_manager") as c:
        run_id = (
            await c.post(
                "/api/vendor-statements/upload",
                data={
                    "vendor_id": vendor_id,
                    "statement_date": _TODAY.isoformat(),
                    "currency": "USD",
                },
                files={"file": ("statement.pdf", pdf, "application/pdf")},
            )
        ).json()["id"]

    async with realdb.client(key="b", role="ap_manager") as c:
        resp = await c.get(f"/api/vendor-statements/{run_id}/file")
    assert resp.status_code == 404


async def test_deleting_a_run_removes_its_archived_document(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    await _set_extraction_provider(realdb, "a", "mock")
    vendor_id = await _add_vendor(mk, org_id)
    pdf = _statement_pdf(["DELF-1    2026-01-15    100.00"])

    async with realdb.client(key="a", role="ap_manager") as c:
        created = (
            await c.post(
                "/api/vendor-statements/upload",
                data={
                    "vendor_id": vendor_id,
                    "statement_date": _TODAY.isoformat(),
                    "currency": "USD",
                },
                files={"file": ("statement.pdf", pdf, "application/pdf")},
            )
        ).json()
        assert (await c.delete(f"/api/vendor-statements/{created['id']}")).status_code == 204

    from botocore.exceptions import ClientError

    from app.services import storage

    with pytest.raises(ClientError):
        await storage.get_file(created["file_key"])


async def test_upload_unreadable_pdf_refuses_instead_of_inventing_lines(realdb):
    """A document the configured provider can't read must 422 — never a run
    with fabricated open items, and never a run asserting the supplier listed
    nothing (which reads as "we owe them nothing")."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    await _set_extraction_provider(realdb, "a", "mock")
    vendor_id = await _add_vendor(mk, org_id)
    unreadable = _statement_pdf([])  # header furniture only → no open-item rows

    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            "/api/vendor-statements/upload",
            data={"vendor_id": vendor_id, "statement_date": _TODAY.isoformat(), "currency": "USD"},
            files={"file": ("scan.pdf", unreadable, "application/pdf")},
        )
    assert resp.status_code == 422, resp.text
    assert "CSV" in resp.json()["detail"]

    async with mk() as s:
        runs = (await s.execute(select(VendorStatementReconciliation))).scalars().all()
        assert runs == []


async def test_upload_pdf_refused_when_provider_cannot_read_statements(realdb):
    """openai_vision hasn't implemented the capability — the upload is refused
    with an actionable message rather than silently mis-read."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    await _set_extraction_provider(realdb, "a", "openai_vision")
    vendor_id = await _add_vendor(mk, org_id)
    pdf = _statement_pdf(["NOPE-1    2026-01-15    100.00"])

    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            "/api/vendor-statements/upload",
            data={"vendor_id": vendor_id, "statement_date": _TODAY.isoformat(), "currency": "USD"},
            files={"file": ("statement.pdf", pdf, "application/pdf")},
        )
    assert resp.status_code == 422, resp.text
    assert "CSV" in resp.json()["detail"]


async def test_oversized_upload_is_refused_before_any_extraction_call(realdb, monkeypatch):
    """The cap is enforced ahead of the provider call, so an oversized post
    never becomes a paid extraction (or a 25 MB provider request)."""
    from app.services import storage as storage_mod
    from app.services import vendor_statement_extraction as vse

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    monkeypatch.setattr(storage_mod, "MAX_FILE_SIZE", 64)

    async def _boom(**kwargs):  # pragma: no cover - must never run
        raise AssertionError("extraction must not be reached for an oversized upload")

    monkeypatch.setattr(vse, "extract_statement_lines", _boom)

    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            "/api/vendor-statements/upload",
            data={"vendor_id": vendor_id, "statement_date": _TODAY.isoformat(), "currency": "USD"},
            files={"file": ("big.pdf", b"%PDF-1.4" + b"x" * 512, "application/pdf")},
        )
    assert resp.status_code == 413, resp.text


async def test_pdf_posted_as_octet_stream_is_still_routed_to_extraction(realdb):
    """A browser posting a PDF as application/octet-stream must not be fed to
    the CSV parser — magic bytes decide."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    await _set_extraction_provider(realdb, "a", "mock")
    vendor_id = await _add_vendor(mk, org_id)
    pdf = _statement_pdf(["OCT-1    2026-01-15    100.00"])

    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            "/api/vendor-statements/upload",
            data={"vendor_id": vendor_id, "statement_date": _TODAY.isoformat(), "currency": "USD"},
            files={"file": ("statement.bin", pdf, "application/octet-stream")},
        )
    assert resp.status_code == 201, resp.text
    assert resp.json()["source_format"] == "pdf"
