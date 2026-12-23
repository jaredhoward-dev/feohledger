"""A stated US-dollar figure is checked against the FX provider's rate for its
date, and the payment keeps who stated it (decisions §908).

The first half is the comparison itself, with no database. The second half
drives ``PUT /api/payments/{id}/usd-reported-amount`` against real Postgres
with the mock provider given rates for one day: CAD 3,000.00 at 1.37 CAD to the
dollar comes to $2,189.78.
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import select, text, update

from app.api.payments import RecordUsdFigureRequest
from app.models.organization import Organization
from app.models.payment import Payment
from app.services.fx_adapters import FXRate
from app.services.fx_adapters.mock_adapter import MockFXAdapter
from app.services.payment_usd_figure import (
    UsdFigure,
    compare_usd_figure,
    dated_usd_rate,
    tax_year_lock_sql,
)
from tests.test_tax import _make_paid_vendor, _only_payment_id, _usd_figure_audit_rows

RATE_DAY = date(2026, 7, 1)
DATED_FX = {"provider": "mock", "mock_rates_by_date": {"2026-07-01": {"CAD": "1.37"}}}
GOOD = {"usd_amount": "2190.00", "rate_source": "Bank of Canada", "rate_as_of": "2026-07-01"}
#: A slipped decimal point.
BAD = {**GOOD, "usd_amount": "219.00"}


# --- the comparison -------------------------------------------------------------


def _rate(rate: str = "0.8", source: str = "CAD", as_of: datetime | None = None) -> FXRate:
    return FXRate(
        source=source,
        target="USD",
        rate=Decimal(rate),
        as_of=as_of or datetime(2026, 7, 1, tzinfo=UTC),
        provider="test",
    )


def _compare(stated: str, *, amount="1000.00", currency="CAD", rate: FXRate | None = None):
    return compare_usd_figure(
        SimpleNamespace(amount=Decimal(amount)),
        SimpleNamespace(currency=currency),
        UsdFigure(amount=Decimal(stated), rate_source="x", as_of=RATE_DAY),
        rate or _rate(),
    )


@pytest.mark.parametrize(
    ("stated", "plausible"),
    [
        ("800.00", True),
        ("720.00", True),  # exactly ten percent under
        ("719.99", False),
        ("880.00", True),  # exactly ten percent over
        ("880.01", False),
        ("80.00", False),  # a slipped decimal point
        ("8000.00", False),
        ("1000.00", False),  # left in its own currency
        ("1250.00", False),  # the rate applied upside down
    ],
)
def test_the_band_is_ten_percent_either_way_both_ends_included(stated, plausible):
    comparison = _compare(stated)
    assert comparison.expected == Decimal("800.00")
    assert comparison.plausible is plausible


def test_a_cent_either_way_is_plausible_on_a_payment_of_a_few_cents():
    assert _compare("0.03", amount="0.05").plausible is True  # comes to $0.04
    assert _compare("0.02", amount="0.05").plausible is False


def test_no_rate_for_the_payments_own_currency_is_no_comparison():
    figure = UsdFigure(amount=Decimal("800"), rate_source="x", as_of=RATE_DAY)
    payment = SimpleNamespace(amount=Decimal("1000"))
    assert compare_usd_figure(payment, SimpleNamespace(currency="CAD"), figure, None) is None
    assert compare_usd_figure(payment, None, figure, _rate()) is None
    assert _compare("800.00", currency=None) is None
    assert _compare("800.00", currency="EUR") is None


# --- asking the provider ----------------------------------------------------------


def _org(fx: dict | None) -> SimpleNamespace:
    return SimpleNamespace(id=None, settings={"fx": fx} if fx is not None else {})


async def test_the_mock_answers_only_for_a_day_it_was_given():
    rate = await dated_usd_rate(_org(DATED_FX), "CAD", RATE_DAY)
    assert rate is not None
    assert (rate.rate, rate.as_of.date()) == (Decimal("0.72992701"), RATE_DAY)
    assert await dated_usd_rate(_org(DATED_FX), "CAD", RATE_DAY + timedelta(days=1)) is None
    # Its static table is of no day, so it never stands in for one.
    assert await dated_usd_rate(_org(None), "CAD", RATE_DAY) is None


@pytest.mark.parametrize(
    ("fx", "currency"),
    [
        (DATED_FX, "XAF"),  # a currency the provider does not carry
        (DATED_FX, None),  # an invoice with no known currency
        ({"provider": "no-such-provider"}, "CAD"),
    ],
)
async def test_no_answer_is_none_and_never_an_error(fx, currency):
    assert await dated_usd_rate(_org(fx), currency, RATE_DAY) is None


@pytest.mark.parametrize(
    "answer",
    [
        _rate(as_of=datetime(2026, 7, 9, tzinfo=UTC)),  # another day's rate
        _rate("0"),
    ],
)
async def test_an_answer_that_says_nothing_about_the_day_is_none(monkeypatch, answer):
    async def _get(self, source, target, on):
        return answer

    monkeypatch.setattr(MockFXAdapter, "get_rate_on", _get)
    assert await dated_usd_rate(_org(DATED_FX), "CAD", RATE_DAY) is None


async def test_a_provider_failure_is_logged_without_its_request_url(monkeypatch, caplog):
    async def _get(self, source, target, on):
        raise httpx.ConnectError("https://fx.example/historical?app_id=the-key")

    monkeypatch.setattr(MockFXAdapter, "get_rate_on", _get)
    with caplog.at_level(logging.WARNING):
        assert await dated_usd_rate(_org(DATED_FX), "CAD", RATE_DAY) is None
    assert "ConnectError" in caplog.text
    assert "the-key" not in caplog.text


# --- the request --------------------------------------------------------------------


@pytest.mark.parametrize("value", ["true", 1, "yes", None])
def test_the_acknowledgement_is_a_json_boolean_only(value):
    assert RecordUsdFigureRequest.model_validate(GOOD).acknowledge_implausible is False
    with pytest.raises(ValidationError):
        RecordUsdFigureRequest.model_validate({**GOOD, "acknowledge_implausible": value})


# --- the route ----------------------------------------------------------------------


@pytest.fixture
async def set_fx(realdb):
    """Set the workspace's ``settings.fx``; the stored settings come back after."""
    org_id = realdb.info("a").org_id

    async def _write(change) -> dict:
        async with realdb.control_sessionmaker()() as s:
            org = await s.get(Organization, org_id)
            before = dict(org.settings or {})
            org.settings = change(before)
            await s.commit()
            return before

    original = await _write(dict)

    async def _set(fx: dict | None) -> None:
        await _write(lambda settings: {**settings, "fx": fx})

    yield _set
    await _write(lambda _: original)


async def _cad_payment(realdb):
    vendor_id = await _make_paid_vendor(
        realdb, "a", name="Contractor", amount="3000.00", year=2026, currency="CAD"
    )
    return await _only_payment_id(realdb, "a", vendor_id, currency="CAD")


async def _row(realdb, payment_id) -> Payment:
    async with realdb.sessionmaker("a")() as s:
        return (await s.execute(select(Payment).where(Payment.id == payment_id))).scalar_one()


async def test_a_figure_far_from_the_rate_is_refused_until_acknowledged(realdb, set_fx):
    await set_fx(DATED_FX)
    payment_id = await _cad_payment(realdb)
    url = f"/api/payments/{payment_id}/usd-reported-amount"

    async with realdb.client(key="a", role="ap_manager") as c:
        refused = await c.put(url, json=BAD)
        assert refused.status_code == 409, refused.text
        detail = refused.json()["detail"]
        assert detail["code"] == "payment_usd_figure_implausible"
        assert detail["params"] == {
            "expected_amount": "2189.78",
            "rate": "0.72992701",
            "rate_as_of": "2026-07-01",
        }
        assert (await _row(realdb, payment_id)).usd_reported_amount is None
        assert await _usd_figure_audit_rows(realdb, "a", payment_id) == []

        accepted = await c.put(url, json={**BAD, "acknowledge_implausible": True})
        # On record already: the same figure again needs no second word.
        repeat = await c.put(url, json=BAD)

    assert accepted.status_code == 200, accepted.text
    assert repeat.status_code == 200, repeat.text
    # The person's figure is what is stored, never the provider's.
    assert (await _row(realdb, payment_id)).usd_reported_amount == Decimal("219.00")
    (row,) = await _usd_figure_audit_rows(realdb, "a", payment_id)
    assert row.details["plausibility"] == {
        "compared": True,
        "expected_amount": "2189.78",
        "rate": "0.72992701",
        "rate_as_of": "2026-07-01",
        "rate_provider": "mock",
        "acknowledged_implausible": True,
    }


async def test_a_plausible_figure_is_not_marked_acknowledged_even_when_the_flag_is_sent(
    realdb, set_fx
):
    await set_fx(DATED_FX)
    payment_id = await _cad_payment(realdb)
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.put(
            f"/api/payments/{payment_id}/usd-reported-amount",
            json={**GOOD, "acknowledge_implausible": True},
        )
    assert resp.status_code == 200, resp.text
    (row,) = await _usd_figure_audit_rows(realdb, "a", payment_id)
    assert row.details["plausibility"]["compared"] is True
    assert row.details["plausibility"]["acknowledged_implausible"] is False
    assert row.details["plausibility"]["expected_amount"] == "2189.78"


async def test_with_no_rate_for_the_date_the_figure_is_recorded_and_the_trail_says_so(
    realdb, set_fx
):
    await set_fx(None)
    payment_id = await _cad_payment(realdb)
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.put(f"/api/payments/{payment_id}/usd-reported-amount", json=BAD)
    assert resp.status_code == 200, resp.text
    (row,) = await _usd_figure_audit_rows(realdb, "a", payment_id)
    assert row.details["plausibility"] == {"compared": False, "acknowledged_implausible": False}


async def test_the_payment_keeps_who_stated_the_figure_it_holds(realdb, set_fx):
    await set_fx(DATED_FX)
    payment_id = await _cad_payment(realdb)
    url = f"/api/payments/{payment_id}/usd-reported-amount"
    async with realdb.client(key="a", role="ap_manager") as c:
        first = await c.put(url, json=GOOD)
    async with realdb.client(key="a", role="cfo") as c:
        # The same figure again records nothing, so it names nobody new.
        repeat = await c.put(url, json=GOOD)
        corrected = await c.put(url, json={**GOOD, "usd_amount": "2205.50"})
    assert corrected.status_code == 200, corrected.text

    recorded, correction = await _usd_figure_audit_rows(realdb, "a", payment_id)
    assert recorded.actor_id != correction.actor_id
    assert first.json()["usd_reported_by_user_id"] == str(recorded.actor_id)
    assert repeat.json()["usd_reported_by_user_id"] == str(recorded.actor_id)
    assert corrected.json()["usd_reported_by_user_id"] == str(correction.actor_id)
    assert (await _row(realdb, payment_id)).usd_reported_by_user_id == correction.actor_id
    assert correction.details["previous"]["recorded_by_user_id"] == str(recorded.actor_id)


async def test_nothing_is_locked_while_the_provider_answers_and_the_row_is_judged_again(
    realdb, set_fx, monkeypatch
):
    """While the provider is asked, another session takes the payment's row lock
    and the tax year's lock without waiting, then changes the payment. The
    writer then judges the payment as it is, not as it first read it."""
    await set_fx(DATED_FX)
    payment_id = await _cad_payment(realdb)
    org_id = realdb.info("a").org_id
    real = MockFXAdapter.get_rate_on
    asked = []

    async def _get(self, source, target, on):
        async with realdb.sessionmaker("a")() as other:
            await other.execute(text("SET LOCAL lock_timeout = '2s'"))
            await other.execute(tax_year_lock_sql(org_id, 2026))
            changed = {"amount": Decimal("300.00")} if not asked else {"status": "voided"}
            await other.execute(update(Payment).where(Payment.id == payment_id).values(**changed))
            await other.commit()
        asked.append((source, target, on))
        return await real(self, source, target, on)

    monkeypatch.setattr(MockFXAdapter, "get_rate_on", _get)
    url = f"/api/payments/{payment_id}/usd-reported-amount"
    async with realdb.client(key="a", role="ap_manager") as c:
        stale = await c.put(url, json=GOOD)
        voided = await c.put(url, json=BAD)

    assert asked == [("CAD", "USD", RATE_DAY)] * 2
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"]["params"]["expected_amount"] == "218.98"
    assert voided.status_code == 409, voided.text
    assert voided.json()["detail"]["code"] == "payment_usd_figure_not_completed"
    assert await _usd_figure_audit_rows(realdb, "a", payment_id) == []


async def test_a_refused_payment_never_reaches_the_provider(realdb, set_fx, monkeypatch):
    await set_fx(DATED_FX)

    async def _never(*args, **kwargs):
        raise AssertionError("the provider was asked")

    monkeypatch.setattr("app.api.payments.dated_usd_rate", _never)
    vendor_id = await _make_paid_vendor(realdb, "a", name="Dollars", amount="900.00", year=2026)
    payment_id = await _only_payment_id(realdb, "a", vendor_id, currency="USD")
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.put(f"/api/payments/{payment_id}/usd-reported-amount", json=GOOD)
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "payment_usd_figure_established"
