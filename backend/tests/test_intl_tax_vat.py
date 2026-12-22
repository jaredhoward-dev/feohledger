"""VAT computation tests — standard, domestic, and EU reverse charge."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.services.international_tax.vat import compute_vat, validate_vat_number


def test_standard_vat_uk():
    r = compute_vat(
        net_amount=Decimal("1000"), rate=Decimal("20"), supplier_country="GB", currency="GBP"
    )
    assert r.vat_amount == Decimal("200.00")
    assert r.vat_payable == Decimal("200.00")
    assert r.gross_amount == Decimal("1200.00")
    assert r.reverse_charge is False
    # money is exact — Decimal throughout
    assert isinstance(r.vat_amount, Decimal)


def test_reduced_rate_rounds_half_up():
    # 5.5% of 999.99 = 54.99945 -> 55.00 (ROUND_HALF_UP)
    r = compute_vat(
        net_amount=Decimal("999.99"), rate=Decimal("5.5"), supplier_country="FR", currency="EUR"
    )
    assert r.vat_amount == Decimal("55.00")


def test_domestic_supply_is_not_reverse_charge():
    # Supplier and buyer both DE -> domestic, VAT charged normally.
    r = compute_vat(
        net_amount=Decimal("500"),
        rate=Decimal("19"),
        supplier_country="DE",
        currency="EUR",
        buyer_country="DE",
        buyer_vat_registered=True,
    )
    assert r.reverse_charge is False
    assert r.vat_payable == Decimal("95.00")


def test_intra_eu_b2b_reverse_charge():
    # DE supplier -> FR VAT-registered buyer: reverse charge applies.
    r = compute_vat(
        net_amount=Decimal("1000"),
        rate=Decimal("19"),
        supplier_country="DE",
        currency="EUR",
        buyer_country="FR",
        buyer_vat_registered=True,
        buyer_rate=Decimal("20"),
    )
    assert r.reverse_charge is True
    # No cash VAT to the supplier...
    assert r.vat_payable == Decimal("0.00")
    assert r.gross_amount == Decimal("1000.00")
    # ...but the VAT is still reportable (buyer self-accounts) — at the
    # BUYER's own domestic rate (20%), not the supplier's (19%).
    assert r.reportable_vat == Decimal("200.00")
    # The supplier-rate reference figure is untouched by buyer_rate.
    assert r.vat_amount == Decimal("190.00")


def test_reverse_charge_reportable_vat_uses_buyer_rate_issue_165():
    # Regression for GH #165: reverse-charge reportable VAT must be the
    # BUYER's domestic rate (FR 20%), never the supplier's (DE 19%).
    r = compute_vat(
        net_amount=Decimal("1000"),
        rate=Decimal("19"),
        supplier_country="DE",
        currency="EUR",
        buyer_country="FR",
        buyer_vat_registered=True,
        buyer_rate=Decimal("20"),
    )
    assert r.reverse_charge is True
    assert r.reportable_vat == Decimal("200.00")
    assert r.reportable_vat != Decimal("190.00")
    assert r.vat_payable == Decimal("0.00")


def test_reverse_charge_without_buyer_rate_falls_back_safely():
    # A caller that hasn't resolved a buyer rate (compute_vat is pure and
    # may be invoked from contexts without one) must not crash — the
    # documented fallback is used instead.
    r = compute_vat(
        net_amount=Decimal("1000"),
        rate=Decimal("19"),
        supplier_country="DE",
        currency="EUR",
        buyer_country="FR",
        buyer_vat_registered=True,
    )
    assert r.reverse_charge is True
    assert r.reportable_vat is not None
    assert isinstance(r.reportable_vat, Decimal)


def test_buyer_rate_does_not_affect_non_reverse_charge_path():
    # Non-reverse-charge (buyer not VAT-registered): reportable_vat must
    # still equal vat_amount at the supplier's rate, regardless of
    # buyer_rate being passed.
    r = compute_vat(
        net_amount=Decimal("1000"),
        rate=Decimal("19"),
        supplier_country="DE",
        currency="EUR",
        buyer_country="FR",
        buyer_vat_registered=False,
        buyer_rate=Decimal("20"),
    )
    assert r.reverse_charge is False
    assert r.reportable_vat == r.vat_amount == Decimal("190.00")

    # Same-country supply (domestic, not reverse charge either).
    r2 = compute_vat(
        net_amount=Decimal("500"),
        rate=Decimal("19"),
        supplier_country="DE",
        currency="EUR",
        buyer_country="DE",
        buyer_vat_registered=True,
        buyer_rate=Decimal("19"),
    )
    assert r2.reverse_charge is False
    assert r2.reportable_vat == r2.vat_amount == Decimal("95.00")


def test_reverse_charge_needs_vat_registered_buyer():
    # Same corridor but buyer not VAT-registered -> normal VAT.
    r = compute_vat(
        net_amount=Decimal("1000"),
        rate=Decimal("19"),
        supplier_country="DE",
        currency="EUR",
        buyer_country="FR",
        buyer_vat_registered=False,
    )
    assert r.reverse_charge is False
    assert r.vat_payable == Decimal("190.00")


def test_no_reverse_charge_when_buyer_outside_eu():
    # DE supplier -> US buyer: not intra-EU, no reverse charge here.
    r = compute_vat(
        net_amount=Decimal("1000"),
        rate=Decimal("19"),
        supplier_country="DE",
        currency="EUR",
        buyer_country="US",
        buyer_vat_registered=True,
    )
    assert r.reverse_charge is False


def test_gst_country_rejected_by_vat_path():
    with pytest.raises(ValueError):
        compute_vat(
            net_amount=Decimal("100"), rate=Decimal("10"), supplier_country="AU", currency="AUD"
        )


def test_validate_vat_number():
    assert validate_vat_number("DE", "DE123456789") is True
    assert validate_vat_number("DE", "FR123456789") is False  # wrong prefix for EU
    assert validate_vat_number("DE", None) is False
    assert validate_vat_number("GB", "123456789") is True  # non-EU, no prefix required


def test_a_fractional_base_is_rounded_once_before_the_tax():
    """A direct caller passing ¥104.5 gets tax on the base it is echoed: ¥105
    at 10% is ¥11, never ¥10 computed on the unrounded figure."""
    r = compute_vat(
        net_amount=Decimal("104.5"), rate=Decimal("10"), supplier_country="DE", currency="JPY"
    )
    assert r.net_amount == Decimal("105")
    assert r.vat_amount == Decimal("11")
    assert r.gross_amount == Decimal("116")


# ---------------------------------------------------------------------------
# The calculator bodies take their currency's minor units (decisions §840)
# ---------------------------------------------------------------------------


def _tax_bodies(amount: str, currency: str):
    from app.schemas.international_tax import GSTRequest, VATRequest, WithholdingRequest

    return (
        lambda: VATRequest(net_amount=amount, currency=currency, supplier_country="DE"),
        lambda: GSTRequest(net_amount=amount, currency=currency, country="AU"),
        lambda: WithholdingRequest(gross_amount=amount, currency=currency, supplier_country="IN"),
    )


@pytest.mark.parametrize("currency", ["KWD", "BHD", "OMR", "JOD", "TND"])
def test_a_three_decimal_base_keeps_its_fils_on_every_calculator_body(currency):
    for build in _tax_bodies("1234.125", currency):
        body = build()
        amount = getattr(body, "net_amount", None) or body.gross_amount
        assert amount == Decimal("1234.125")


@pytest.mark.parametrize(
    "amount,currency",
    [
        ("1234.125", "USD"),  # a third place on a cent currency
        ("1234.125", "EUR"),
        ("104.5", "JPY"),  # a fraction of a yen, as before
        ("1234.1255", "KWD"),  # a fourth place on any currency
        ("12345678901234.5", "KWD"),  # past the column's 13 integer digits
    ],
)
def test_a_base_finer_than_its_currency_is_refused_on_every_calculator_body(amount, currency):
    from pydantic import ValidationError

    for build in _tax_bodies(amount, currency):
        with pytest.raises(ValidationError):
            build()


def test_a_two_place_base_is_accepted_as_before():
    for build in _tax_bodies("9999999999999.99", "GBP"):
        build()


def test_vat_on_a_dinar_base_is_computed_to_the_fils():
    r = compute_vat(
        net_amount=Decimal("1234.125"), rate=Decimal("5"), supplier_country="DE", currency="KWD"
    )
    assert r.net_amount == Decimal("1234.125")
    assert r.vat_amount == Decimal("61.706")  # 61.70625 half-up
    assert r.gross_amount == Decimal("1295.831")
