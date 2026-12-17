"""The procurement, budget, discount, recurring and expense-policy bodies take
their currency's own minor units (decisions §836).

§824 moved the invoice-adjacent bodies off ``decimal_places=2``; these are the
ones it left: catalog items, budgets, intake requests, requisition lines,
discount offers, recurring templates and expense-policy thresholds. Each field
takes up to three places; a model validator (a create body names its currency)
or the handler (a PATCH is judged by the code the record will have after the
edit) then holds the figure to ``minor_units.input_places``: a KWD value keeps
its fils, a USD one with a third place is still a 422, and so is a yen one
(``input_places`` allows a zero-decimal currency the two places it always had).

An expense policy whose ``threshold_currency`` is unset is held to two places.

The pure halves run without a database; the ``realdb`` tests drive the routes
and read back what was stored.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select

from app.api.refusals import refuse_places_after_edit
from app.api.requisitions import _refuse_places_beyond_requisition_currency
from app.models.discount import DiscountOffer
from app.models.expense import ExpensePolicy
from app.models.procurement import Budget
from app.models.recurring_invoice import RecurringInvoiceTemplate
from app.models.vendor import Vendor
from app.schemas.budget import BudgetCreate, BudgetUpdate
from app.schemas.catalog import CatalogItemCreate, CatalogItemUpdate
from app.schemas.discount import DiscountOfferCreate
from app.schemas.expense import (
    POLICY_THRESHOLD_FIELDS,
    ExpensePolicyCreate,
    ExpensePolicyUpdate,
)
from app.schemas.intake import IntakeRequestCreate, IntakeRequestUpdate
from app.schemas.recurring_invoice import RecurringTemplateCreate, RecurringTemplateUpdate
from app.schemas.requisition import RequisitionCreate, RequisitionUpdate

THREE_DECIMAL = ("KWD", "BHD", "OMR", "JOD", "TND")
TWO_PLACE_ONLY = ("USD", "EUR", "JPY")

# --- create bodies name their currency: the schema judges -------------------

#: ``(model, the rest of a valid body, the money field)``.
CREATE_BODIES = [
    (CatalogItemCreate, {"name": "Cable"}, "unit_price"),
    (BudgetCreate, {"name": "Ops", "dimension_value": "ops"}, "amount"),
    (IntakeRequestCreate, {"title": "Laptops"}, "estimated_amount"),
    (RecurringTemplateCreate, {"name": "Rent", "start_date": "2026-01-01"}, "amount"),
]


@pytest.mark.parametrize(
    "model,rest,field", CREATE_BODIES, ids=lambda v: getattr(v, "__name__", None)
)
def test_a_create_body_keeps_fils_and_refuses_a_third_cent(model, rest, field):
    for code in THREE_DECIMAL:
        body = model(**rest, **{field: "12.345"}, currency=code)
        assert getattr(body, field) == Decimal("12.345")
    for code in TWO_PLACE_ONLY:
        with pytest.raises(ValidationError, match="more decimal places"):
            model(**rest, **{field: "12.345"}, currency=code)
        assert getattr(model(**rest, **{field: "12.34"}, currency=code), field) == Decimal("12.34")
    with pytest.raises(ValidationError, match="more decimal places"):
        model(**rest, **{field: "12.345"})  # the USD default
    # Four places are refused for every currency, at the field.
    with pytest.raises(ValidationError, match="decimal"):
        model(**rest, **{field: "12.3456"}, currency="KWD")
    # A trailing zero is not a third place.
    assert getattr(model(**rest, **{field: "12.340"}, currency="USD"), field) == Decimal("12.34")


def test_a_requisition_line_follows_the_requisition_currency():
    lines = [{"quantity": "2", "unit_price": "1.00"}, {"quantity": "1", "unit_price": "0.125"}]
    body = RequisitionCreate(requisition_number="PR-1", currency="KWD", line_items=lines)
    assert body.line_items[1].unit_price == Decimal("0.125")
    with pytest.raises(ValidationError, match=r"line_items\.1\.unit_price has more decimal places"):
        RequisitionCreate(requisition_number="PR-1", currency="USD", line_items=lines)
    with pytest.raises(ValidationError, match=r"line_items\.1\.unit_price"):
        RequisitionCreate(requisition_number="PR-1", line_items=lines)  # the USD default
    with pytest.raises(ValidationError, match="decimal"):
        RequisitionCreate(
            requisition_number="PR-1", currency="KWD", line_items=[{"unit_price": "0.1234"}]
        )


def test_a_discount_base_takes_three_places_at_the_field():
    """The offer's currency is the handler's to resolve (the invoice's, the
    body's, or the vendor's open invoices'), so the body only caps the field;
    ``create_offer`` then refuses a base finer than that currency's unit."""
    tiers = [{"days": 10, "percent": "2"}]
    body = DiscountOfferCreate(scope="vendor", tiers=tiers, base_amount="1000.125")
    assert body.base_amount == Decimal("1000.125")
    with pytest.raises(ValidationError, match="decimal"):
        DiscountOfferCreate(scope="vendor", tiers=tiers, base_amount="1000.1255")


# --- expense policy: thresholds are in `threshold_currency` -----------------


@pytest.mark.parametrize("field", POLICY_THRESHOLD_FIELDS)
def test_a_policy_threshold_follows_its_threshold_currency(field):
    kept = ExpensePolicyCreate(name="Travel", threshold_currency="KWD", **{field: "25.125"})
    assert getattr(kept, field) == Decimal("25.125")
    with pytest.raises(ValidationError, match=f"{field} has more decimal places"):
        ExpensePolicyCreate(name="Travel", threshold_currency="USD", **{field: "25.125"})


@pytest.mark.parametrize("field", POLICY_THRESHOLD_FIELDS)
@pytest.mark.parametrize("unset", [{}, {"threshold_currency": None}, {"threshold_currency": ""}])
def test_a_policy_with_no_threshold_currency_is_held_to_two_places(field, unset):
    """Unset means the reporting currency, read at evaluation and free to
    change, so a third place is refused whatever the workspace reports in."""
    with pytest.raises(ValidationError, match=f"{field} has more decimal places"):
        ExpensePolicyCreate(name="Travel", **unset, **{field: "25.125"})
    assert getattr(
        ExpensePolicyCreate(name="Travel", **unset, **{field: "25.12"}), field
    ) == Decimal("25.12")


def test_a_policy_per_diem_follows_the_code_its_column_takes():
    # Kept in step with the threshold currency unless the caller names it.
    kept = ExpensePolicyCreate(name="P", threshold_currency="BHD", per_diem_amount="40.125")
    assert kept.effective_per_diem_currency() == "BHD"
    assert kept.per_diem_amount == Decimal("40.125")
    named = ExpensePolicyCreate(name="P", per_diem_currency="OMR", per_diem_amount="40.125")
    assert named.effective_per_diem_currency() == "OMR"
    with pytest.raises(ValidationError, match="per_diem_amount has more decimal places"):
        ExpensePolicyCreate(
            name="P", threshold_currency="BHD", per_diem_currency="USD", per_diem_amount="40.125"
        )
    with pytest.raises(ValidationError, match="per_diem_amount has more decimal places"):
        ExpensePolicyCreate(name="P", per_diem_amount="40.125")  # USD default, nothing named
    # The mileage rate is a rate, not an amount: four places for every code.
    assert ExpensePolicyCreate(name="P", mileage_rate="0.6755").mileage_rate == Decimal("0.6755")


# --- a PATCH is judged by the code the record will have after it ------------


def _refused_field(exc: pytest.ExceptionInfo) -> list:
    assert exc.value.status_code == 422
    return exc.value.detail[0]["loc"]


UPDATE_BODIES = [
    (CatalogItemUpdate, "unit_price"),
    (BudgetUpdate, "amount"),
    (IntakeRequestUpdate, "estimated_amount"),
    (RecurringTemplateUpdate, "amount"),
]


@pytest.mark.parametrize("model,field", UPDATE_BODIES, ids=lambda v: getattr(v, "__name__", None))
def test_an_edit_is_held_to_the_record_currency_after_the_edit(model, field):
    def judge(record, **body):
        payload = model(**body).model_dump(exclude_unset=True)
        refuse_places_after_edit(record, payload, (field,))

    usd = SimpleNamespace(currency="USD", **{field: Decimal("10.00")})
    kwd = SimpleNamespace(currency="KWD", **{field: Decimal("12.345")})

    # The stored code judges a figure sent alone.
    judge(kwd, **{field: "1.005"})
    with pytest.raises(HTTPException) as exc:
        judge(usd, **{field: "1.005"})
    assert _refused_field(exc) == ["body", field]
    # The body's code wins when it names one.
    judge(usd, **{field: "1.005"}, currency="KWD")
    with pytest.raises(HTTPException):
        judge(kwd, **{field: "1.005"}, currency="USD")
    # A re-code alone re-judges the stored figure: refused, not rounded.
    with pytest.raises(HTTPException) as exc:
        judge(kwd, currency="USD")
    assert _refused_field(exc) == ["body", field]
    judge(kwd, **{field: "12.35"}, currency="USD")  # restated on the new grid
    judge(usd, currency="KWD")
    # No money and no re-code: nothing is judged, the stored fils stand.
    judge(kwd, currency="KWD")
    judge(kwd)


def test_a_requisition_edit_judges_its_lines_by_the_currency_it_ends_in():
    stored = [
        SimpleNamespace(unit_price=Decimal("1.00")),
        SimpleNamespace(unit_price=Decimal("0.125")),
    ]
    kwd = SimpleNamespace(currency="KWD", line_items=stored)
    usd = SimpleNamespace(currency="USD", line_items=[])
    fils = RequisitionUpdate(line_items=[{"unit_price": "1"}, {"unit_price": "0.125"}])

    _refuse_places_beyond_requisition_currency(kwd, fils, "KWD")
    with pytest.raises(HTTPException) as exc:
        _refuse_places_beyond_requisition_currency(usd, fils, "USD")
    assert _refused_field(exc) == ["body", "line_items.1.unit_price"]
    # A re-code that leaves the lines alone re-judges the stored ones.
    with pytest.raises(HTTPException) as exc:
        _refuse_places_beyond_requisition_currency(kwd, RequisitionUpdate(currency="USD"), "USD")
    assert _refused_field(exc) == ["body", "line_items.1.unit_price"]
    # The same re-code restating its lines on the cent goes through.
    _refuse_places_beyond_requisition_currency(
        kwd, RequisitionUpdate(currency="USD", line_items=[{"unit_price": "0.13"}]), "USD"
    )
    # No lines and no re-code: the stored fils are not judged.
    _refuse_places_beyond_requisition_currency(kwd, RequisitionUpdate(title="x"), "KWD")


def _judge_policy(policy, **body) -> None:
    """The two calls ``api/expense_policies.update_policy`` makes."""
    payload = ExpensePolicyUpdate(**body).model_dump(exclude_unset=True)
    if payload.get("threshold_currency") and "per_diem_currency" not in payload:
        payload["per_diem_currency"] = payload["threshold_currency"]
    refuse_places_after_edit(
        policy, payload, POLICY_THRESHOLD_FIELDS, currency_attr="threshold_currency", clearable=True
    )
    refuse_places_after_edit(
        policy, payload, ("per_diem_amount",), currency_attr="per_diem_currency"
    )


def _policy(threshold_currency, *, limit="25.00", per_diem=None, per_diem_currency="USD"):
    return SimpleNamespace(
        threshold_currency=threshold_currency,
        per_diem_currency=per_diem_currency,
        per_diem_amount=None if per_diem is None else Decimal(per_diem),
        category_limit=Decimal(limit),
        requires_preapproval_above=None,
        requires_receipt_above=None,
    )


def test_a_policy_edit_is_held_to_the_threshold_currency_after_the_edit():
    _judge_policy(_policy("KWD"), category_limit="25.125")
    with pytest.raises(HTTPException) as exc:
        _judge_policy(_policy("USD"), category_limit="25.125")
    assert _refused_field(exc) == ["body", "category_limit"]
    # Unset on the stored row: two places, whatever the reporting currency.
    with pytest.raises(HTTPException):
        _judge_policy(_policy(None), requires_receipt_above="25.125")
    _judge_policy(_policy(None), requires_receipt_above="25.12")
    # Naming a three-decimal code in the same edit admits the fils.
    _judge_policy(_policy(None), threshold_currency="KWD", requires_receipt_above="25.125")


def test_clearing_or_recoding_a_policy_currency_rejudges_its_stored_thresholds():
    fils = dict(limit="25.125", per_diem="40.125", per_diem_currency="KWD")
    # Clearing the code leaves a fils threshold with no three-decimal currency.
    with pytest.raises(HTTPException) as exc:
        _judge_policy(_policy("KWD", **fils), threshold_currency=None)
    assert _refused_field(exc) == ["body", "category_limit"]
    with pytest.raises(HTTPException) as exc:
        _judge_policy(_policy("KWD", **fils), threshold_currency="USD")
    assert _refused_field(exc) == ["body", "category_limit"]
    # The re-code carries the legacy per-diem code with it, so a stored fils
    # per-diem is refused once the thresholds are restated.
    with pytest.raises(HTTPException) as exc:
        _judge_policy(_policy("KWD", **fils), threshold_currency="USD", category_limit="25.13")
    assert _refused_field(exc) == ["body", "per_diem_amount"]
    _judge_policy(
        _policy("KWD", **fils),
        threshold_currency="USD",
        category_limit="25.13",
        per_diem_amount="40.13",
    )
    # Another three-decimal code keeps every figure.
    _judge_policy(_policy("KWD", **fils), threshold_currency="BHD")
    # An edit that touches no money and no code judges nothing.
    _judge_policy(_policy("KWD", **fils), name="Renamed")


# --- through the routes ------------------------------------------------------


@pytest.mark.asyncio
async def test_a_budget_stores_fils_and_refuses_a_recode_that_would_round_them(realdb):
    mk = realdb.sessionmaker("a")
    body = {"name": "Gulf ops", "dimension_value": "gulf-ops", "amount": "5000.125"}
    async with realdb.client(key="a", role="admin") as c:
        refused = await c.post("/api/budgets", json={**body, "currency": "USD"})
        assert refused.status_code == 422, refused.text
        made = await c.post("/api/budgets", json={**body, "currency": "KWD"})
        assert made.status_code == 201, made.text
        budget_id = made.json()["id"]
        recode = await c.patch(f"/api/budgets/{budget_id}", json={"currency": "USD"})
        assert recode.status_code == 422, recode.text
        assert recode.json()["detail"][0]["loc"] == ["body", "amount"]
        third_cent = await c.patch(f"/api/budgets/{budget_id}", json={"amount": "1.0005"})
        assert third_cent.status_code == 422, third_cent.text
        edited = await c.patch(f"/api/budgets/{budget_id}", json={"amount": "6000.005"})
        assert edited.status_code == 200, edited.text
    async with mk() as s:
        stored = (await s.execute(select(Budget.amount, Budget.currency))).all()
    assert stored == [(Decimal("6000.005"), "KWD")]


@pytest.mark.asyncio
async def test_a_recurring_template_stores_fils_and_refuses_a_usd_third_place(realdb):
    mk = realdb.sessionmaker("a")
    body = {"name": "Kuwait office rent", "start_date": "2026-01-01", "amount": "750.125"}
    async with realdb.client(key="a", role="admin") as c:
        refused = await c.post("/api/recurring", json={**body, "currency": "USD"})
        assert refused.status_code == 422, refused.text
        made = await c.post("/api/recurring", json={**body, "currency": "KWD"})
        assert made.status_code == 201, made.text
        template_id = made.json()["id"]
        recode = await c.patch(f"/api/recurring/{template_id}", json={"currency": "USD"})
        assert recode.status_code == 422, recode.text
        assert recode.json()["detail"][0]["loc"] == ["body", "amount"]
    async with mk() as s:
        stored = (
            await s.execute(
                select(RecurringInvoiceTemplate.amount, RecurringInvoiceTemplate.currency)
            )
        ).all()
    assert stored == [(Decimal("750.125"), "KWD")]


@pytest.mark.asyncio
async def test_an_expense_policy_stores_fils_only_under_a_named_three_decimal_code(realdb):
    mk = realdb.sessionmaker("a")
    async with realdb.client(key="a", role="admin") as c:
        unset = await c.post(
            "/api/expense-policies", json={"name": "Unset", "category_limit": "25.125"}
        )
        assert unset.status_code == 422, unset.text
        made = await c.post(
            "/api/expense-policies",
            json={"name": "Gulf travel", "threshold_currency": "KWD", "category_limit": "25.125"},
        )
        assert made.status_code == 201, made.text
        policy_id = made.json()["id"]
        cleared = await c.patch(
            f"/api/expense-policies/{policy_id}", json={"threshold_currency": None}
        )
        assert cleared.status_code == 422, cleared.text
        assert cleared.json()["detail"][0]["loc"] == ["body", "category_limit"]
    async with mk() as s:
        stored = (
            await s.execute(select(ExpensePolicy.category_limit, ExpensePolicy.threshold_currency))
        ).all()
    assert stored == [(Decimal("25.125"), "KWD")]


@pytest.mark.asyncio
async def test_a_vendor_offer_base_keeps_fils_and_refuses_a_usd_third_place(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    async with mk() as s:
        vendor = Vendor(organization_id=org_id, name="Gulf Supplies")
        s.add(vendor)
        await s.commit()
        await s.refresh(vendor)
        vendor_id = str(vendor.id)
    body = {
        "scope": "vendor",
        "vendor_id": vendor_id,
        "tiers": [{"days": 10, "percent": "2"}],
        "base_amount": "1000.125",
    }
    async with realdb.client(key="a", role="admin") as c:
        refused = await c.post("/api/discounts/offers", json={**body, "currency": "USD"})
        assert refused.status_code == 422, refused.text
        made = await c.post("/api/discounts/offers", json={**body, "currency": "KWD"})
        assert made.status_code == 201, made.text
    async with mk() as s:
        stored = (await s.execute(select(DiscountOffer.base_amount, DiscountOffer.currency))).all()
    assert stored == [(Decimal("1000.125"), "KWD")]
