"""Real-DB coverage for the price-variance currency predicate (decisions §787).

The history query keeps only rows whose invoice records the draft's currency,
judged in SQL by ``payment_runs.payable_currency_matches`` (trim + upper-case,
the same reading ``payable_currency_code`` gives in Python). The column is
VARCHAR(3), so a stored code cannot be padded AND valid: the matching variant
here is lower case, and the padded ones are the codes that must not match. The
hermetic tests
in ``test_price_variance_warning.py`` only see that predicate against a mocked
session; these run it on Postgres, through the persisted warning path
(``refresh_warnings``). The suggestions endpoint's half is in
``test_vendor_enrichment.py``.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select, update

import app.services.vendor_enrichment as vendor_enrichment
from app.models.exception import Exception as APException
from app.models.invoice import Invoice, InvoiceLineItem, InvoiceStatus
from app.models.vendor import Vendor
from app.services.invoice_warnings import refresh_warnings

TENANT = "a"

# Price variance alone, so the assertions read nothing else.
_ONLY_PRICE_VARIANCE = {
    "fraud_rules": {
        "round_amount_enabled": False,
        "future_date_enabled": False,
        "bank_change_enabled": False,
        "stat_anomaly_enabled": False,
        "rush_payment_enabled": False,
        "new_vendor_large_enabled": False,
        "personal_email_enabled": False,
        "price_variance_enabled": True,
        "line_total_mismatch_enabled": False,
        "structuring_enabled": False,
        "new_charge_line_enabled": False,
        "fee_increase_enabled": False,
    }
}

#: Stored currencies that name no payable code: none may join a USD baseline.
_UNKNOWN = (None, "", "   ", "US", " US")


async def _vendor(mk, org_id) -> uuid.UUID:
    async with mk() as s:
        v = Vendor(organization_id=org_id, name="Widget Works", status="active")
        s.add(v)
        await s.commit()
        return v.id


async def _invoice(mk, org_id, vendor_id, *, currency, unit_price, status, created_at=None):
    async with mk() as s:
        inv = Invoice(
            organization_id=org_id,
            vendor_id=vendor_id,
            vendor_name="Widget Works",
            invoice_number=f"PV-{uuid.uuid4().hex[:8]}",
            amount=Decimal(unit_price),
            currency=currency,
            status=status,
            **({"created_at": created_at} if created_at else {}),
        )
        s.add(inv)
        await s.flush()
        s.add(
            InvoiceLineItem(
                invoice_id=inv.id,
                line_number=1,
                item_code="W-A",
                description="Widget A",
                quantity=Decimal("1"),
                unit_price=Decimal(unit_price),
                total=Decimal(unit_price),
            )
        )
        await s.commit()
        return inv.id


async def _seed_history(mk, org_id, vendor_id):
    """Three approved 'usd' lines at 10.00 (older), then one newer approved
    line at 100.00 for every unknown currency. With the window cut to three,
    the unknown rows would fill it if the predicate admitted them."""
    old = datetime.now(UTC) - timedelta(days=2)
    for i in range(3):
        await _invoice(
            mk,
            org_id,
            vendor_id,
            currency="usd",
            unit_price="10.00",
            status=InvoiceStatus.approved,
            created_at=old + timedelta(minutes=i),
        )
    new = datetime.now(UTC) - timedelta(hours=1)
    for i, cur in enumerate(_UNKNOWN):
        await _invoice(
            mk,
            org_id,
            vendor_id,
            currency=cur,
            unit_price="100.00",
            status=InvoiceStatus.approved,
            created_at=new + timedelta(minutes=i),
        )


async def _refresh(mk, invoice_id) -> list[dict]:
    async with mk() as s:
        inv = await s.get(Invoice, invoice_id)
        warnings = await refresh_warnings(s, inv, org_settings=_ONLY_PRICE_VARIANCE)
        await s.commit()
    return [w for w in warnings if w["type"] == "price_variance"]


async def _open_rows(mk, invoice_id) -> list[APException]:
    async with mk() as s:
        return list(
            (
                await s.execute(
                    select(APException).where(
                        APException.invoice_id == invoice_id,
                        APException.exception_type == "price_variance",
                        APException.status.in_(["open", "escalated"]),
                    )
                )
            )
            .scalars()
            .all()
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("draft_currency", ["USD", "usd"])
async def test_padded_lower_case_history_is_the_baseline_and_unknown_rows_are_not(
    realdb, monkeypatch, draft_currency
):
    monkeypatch.setattr(vendor_enrichment, "PRICE_HISTORY_LIMIT", 3)
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id = await _vendor(mk, org_id)
    await _seed_history(mk, org_id, vendor_id)
    draft = await _invoice(
        mk,
        org_id,
        vendor_id,
        currency=draft_currency,
        unit_price="13.00",
        status=InvoiceStatus.ready_for_review,
    )

    flags = await _refresh(mk, draft)

    # Judged on the three 'usd' prices: 13.00 vs 10.00 is +30%. Had the
    # NULL / blank / 'US' rows at 100.00 taken the window, the line would read
    # as far UNDER its baseline (or have none).
    assert [f["code"] for f in flags] == ["price_variance_over"], flags
    params = flags[0]["params"]
    assert params["deltaPct"] == "+30.0"
    assert params["baselineUnitPrice"] == "10.00"
    # The normalized code the prices were compared in, not the stored text.
    assert params["currency"] == "USD"
    assert len(await _open_rows(mk, draft)) == 1


@pytest.mark.asyncio
async def test_open_exception_raised_with_the_raw_currency_is_not_duplicated(realdb):
    """A row raised before the warning named the normalized code carries
    'usd' in its params. Price variance is keyed on its fingerprint (the
    invoice's priced lines, vendor and stored currency), not on params, so the
    next refresh leaves that one row alone rather than opening a second."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id = await _vendor(mk, org_id)
    await _seed_history(mk, org_id, vendor_id)
    draft = await _invoice(
        mk,
        org_id,
        vendor_id,
        currency="usd",
        unit_price="13.00",
        status=InvoiceStatus.ready_for_review,
    )
    await _refresh(mk, draft)
    (row,) = await _open_rows(mk, draft)

    # Rewrite the stored finding as the earlier code wrote it.
    # One flagged line, so the row's params ARE that warning's params.
    assert row.description_params["currency"] == "USD"
    legacy = {**row.description_params, "currency": "usd"}
    async with mk() as s:
        await s.execute(
            update(APException).where(APException.id == row.id).values(description_params=legacy)
        )
        await s.commit()

    flags = await _refresh(mk, draft)

    assert flags and flags[0]["params"]["currency"] == "USD"
    rows = await _open_rows(mk, draft)
    assert [r.id for r in rows] == [row.id]


async def _set_price(mk, invoice_id, unit_price: str) -> None:
    async with mk() as s:
        line = (
            await s.execute(select(InvoiceLineItem).where(InvoiceLineItem.invoice_id == invoice_id))
        ).scalar_one()
        line.unit_price = line.total = Decimal(unit_price)
        await s.commit()


async def _all_rows(mk, invoice_id) -> list[APException]:
    async with mk() as s:
        return list(
            (
                await s.execute(
                    select(APException)
                    .where(
                        APException.invoice_id == invoice_id,
                        APException.exception_type == "price_variance",
                    )
                    .order_by(APException.created_at)
                )
            )
            .scalars()
            .all()
        )


@pytest.mark.asyncio
async def test_a_corrected_price_withdraws_the_row_and_a_new_variance_raises_a_new_one(realdb):
    """Decisions §856: the refresh that no longer finds the variance resolves
    its open row, audited with no actor; a variance that comes back is a new
    row, never the withdrawn one reopened."""
    from app.models.workflow import AuditLog

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id = await _vendor(mk, org_id)
    await _seed_history(mk, org_id, vendor_id)
    draft = await _invoice(
        mk,
        org_id,
        vendor_id,
        currency="USD",
        unit_price="13.00",
        status=InvoiceStatus.ready_for_review,
    )
    await _refresh(mk, draft)
    (row,) = await _open_rows(mk, draft)

    await _set_price(mk, draft, "10.00")
    assert await _refresh(mk, draft) == []

    (closed,) = await _all_rows(mk, draft)
    assert (closed.id, closed.status, closed.resolved_by) == (row.id, "resolved", "Invoice checks")
    assert closed.finding_fingerprint is None
    async with mk() as s:
        (audit,) = (
            (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.entity_id == row.id, AuditLog.action == "exception.resolved"
                    )
                )
            )
            .scalars()
            .all()
        )
    assert audit.actor_id is None
    assert audit.details["via"] == "finding_refresh"

    await _set_price(mk, draft, "13.00")
    await _refresh(mk, draft)
    rows = await _all_rows(mk, draft)
    assert [(r.id == row.id, r.status) for r in rows] == [(True, "resolved"), (False, "open")]


@pytest.mark.asyncio
async def test_an_escalated_variance_row_is_left_for_its_person(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id = await _vendor(mk, org_id)
    await _seed_history(mk, org_id, vendor_id)
    draft = await _invoice(
        mk,
        org_id,
        vendor_id,
        currency="USD",
        unit_price="13.00",
        status=InvoiceStatus.ready_for_review,
    )
    await _refresh(mk, draft)
    (row,) = await _open_rows(mk, draft)
    async with mk() as s:
        await s.execute(
            update(APException).where(APException.id == row.id).values(status="escalated")
        )
        await s.commit()

    await _set_price(mk, draft, "10.00")
    await _refresh(mk, draft)
    assert [r.status for r in await _all_rows(mk, draft)] == ["escalated"]


@pytest.mark.asyncio
async def test_a_switched_off_rule_withdraws_nothing(realdb):
    """With the rule off the check does not run, so nothing was judged and the
    open row stays for a person."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id = await _vendor(mk, org_id)
    await _seed_history(mk, org_id, vendor_id)
    draft = await _invoice(
        mk,
        org_id,
        vendor_id,
        currency="USD",
        unit_price="13.00",
        status=InvoiceStatus.ready_for_review,
    )
    await _refresh(mk, draft)
    await _set_price(mk, draft, "10.00")
    off = {"fraud_rules": {**_ONLY_PRICE_VARIANCE["fraud_rules"], "price_variance_enabled": False}}
    async with mk() as s:
        inv = await s.get(Invoice, draft)
        await refresh_warnings(s, inv, org_settings=off)
        await s.commit()
    assert [r.status for r in await _all_rows(mk, draft)] == ["open"]


async def _flagged_then_corrected(mk, org_id) -> uuid.UUID:
    vendor_id = await _vendor(mk, org_id)
    await _seed_history(mk, org_id, vendor_id)
    draft = await _invoice(
        mk,
        org_id,
        vendor_id,
        currency="USD",
        unit_price="13.00",
        status=InvoiceStatus.ready_for_review,
    )
    await _refresh(mk, draft)
    assert [r.status for r in await _all_rows(mk, draft)] == ["open"]
    await _set_price(mk, draft, "10.00")
    return draft


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "gate",
    [
        {"vendor_id": None},
        {"status": InvoiceStatus.new},
        {"currency": None},
        {"currency": "US"},
    ],
    ids=["no-vendor", "status-new", "no-currency", "invalid-currency"],
)
async def test_a_gate_that_stops_the_check_withdraws_nothing(realdb, gate):
    """One rule (§856): a row is withdrawn only when its check ran over the
    invoice and found nothing. A gate that stops the check never judged it."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    draft = await _flagged_then_corrected(mk, org_id)
    async with mk() as s:
        await s.execute(update(Invoice).where(Invoice.id == draft).values(**gate))
        await s.commit()
    await _refresh(mk, draft)
    assert [r.status for r in await _all_rows(mk, draft)] == ["open"]


@pytest.mark.asyncio
async def test_no_priced_line_left_is_judged_and_empty(realdb):
    from sqlalchemy import delete

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    draft = await _flagged_then_corrected(mk, org_id)
    async with mk() as s:
        await s.execute(delete(InvoiceLineItem).where(InvoiceLineItem.invoice_id == draft))
        await s.commit()
    await _refresh(mk, draft)
    assert [r.status for r in await _all_rows(mk, draft)] == ["resolved"]


@pytest.mark.asyncio
async def test_a_failed_check_withdraws_nothing(realdb, monkeypatch):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    draft = await _flagged_then_corrected(mk, org_id)

    def _boom(*_args, **_kwargs):
        raise RuntimeError("check failed")

    monkeypatch.setattr(vendor_enrichment, "detect_price_variance", _boom)
    await _refresh(mk, draft)
    assert [r.status for r in await _all_rows(mk, draft)] == ["open"]
