"""Tests for the post-extraction self-correction invariant checks.

Covers the four checks (total reconciliation, date ordering, line-items sum,
line-item unit math), confidence penalisation, the org-settings kill-switch,
and overall-confidence recomputation.

All tests are DB-free — ExtractionResult and friends are plain dataclasses.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.services.extraction_adapters.base import (
    ExtractedField,
    ExtractedLineItem,
    ExtractionResult,
)
from app.services.extraction_self_correction import (
    SelfCorrectionReport,
    run_self_correction,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _field(value: str | None, confidence: float = 0.9) -> ExtractedField:
    """Build an ExtractedField with a non-zero confidence so penalty tests
    have room to move."""
    return ExtractedField(value=value, confidence=confidence)


def _blank() -> ExtractedField:
    """Convenience for fields that should be absent from a particular test."""
    return ExtractedField(value=None, confidence=0.0)


def _result(**overrides) -> ExtractionResult:
    """Return a minimal ExtractionResult with sane defaults for fields the
    test does not care about.  Any keyword arg overrides a field."""
    base = ExtractionResult(
        success=True,
        overall_confidence=0.9,
        invoice_number=_field("INV-001"),
        vendor_name=_field("Acme Corp"),
        amount=overrides.pop("amount", _blank()),
        subtotal=overrides.pop("subtotal", _blank()),
        tax_amount=overrides.pop("tax_amount", _blank()),
        shipping_amount=overrides.pop("shipping_amount", _blank()),
        discount_amount=overrides.pop("discount_amount", _blank()),
        invoice_date=overrides.pop("invoice_date", _blank()),
        due_date=overrides.pop("due_date", _blank()),
        line_items=overrides.pop("line_items", []),
    )
    for k, v in overrides.items():
        setattr(base, k, v)
    return base


def _line_item(qty: str, price: str, total: str, confidence: float = 0.9) -> ExtractedLineItem:
    return ExtractedLineItem(
        quantity=ExtractedField(value=qty, confidence=confidence),
        unit_price=ExtractedField(value=price, confidence=confidence),
        total=ExtractedField(value=total, confidence=confidence),
    )


# ---------------------------------------------------------------------------
# 1. total_reconciliation — passes
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_total_reconciliation_passes():
    """subtotal(100) + tax(10) = amount(110) — no violation raised."""
    result = _result(
        amount=_field("110"),
        subtotal=_field("100"),
        tax_amount=_field("10"),
    )
    report = await run_self_correction(result)

    assert report.violations == []
    assert not report.corrected


# ---------------------------------------------------------------------------
# 2. total_reconciliation — fails
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_total_reconciliation_fails():
    """subtotal(100) + tax(10) = 110 but amount says 120 — violation recorded
    and confidence docked on amount, subtotal, and tax_amount."""
    result = _result(
        amount=_field("120"),
        subtotal=_field("100"),
        tax_amount=_field("10"),
    )
    report = await run_self_correction(result)

    assert len(report.violations) == 1
    assert report.violations[0]["check"] == "total_reconciliation"

    # All three implicated fields must have penalties recorded.
    assert "amount" in report.confidence_penalties
    assert "subtotal" in report.confidence_penalties
    assert "tax_amount" in report.confidence_penalties

    # Confidence values must actually have dropped.
    assert result.amount.confidence < 0.9
    assert result.subtotal.confidence < 0.9
    assert result.tax_amount.confidence < 0.9


# ---------------------------------------------------------------------------
# 3. total_reconciliation — skips when subtotal is missing
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_total_reconciliation_skips_missing_subtotal():
    """When subtotal is None the module can't reconcile — it must skip
    silently rather than flag a spurious violation."""
    result = _result(
        amount=_field("110"),
        subtotal=_blank(),  # value is None
        tax_amount=_field("10"),
    )
    report = await run_self_correction(result)

    checks = [v["check"] for v in report.violations]
    assert "total_reconciliation" not in checks


# ---------------------------------------------------------------------------
# 4. date_ordering — passes
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_date_ordering_passes():
    """due_date(2024-02-01) >= invoice_date(2024-01-01) — no violation."""
    result = _result(
        invoice_date=_field("2024-01-01"),
        due_date=_field("2024-02-01"),
    )
    report = await run_self_correction(result)

    checks = [v["check"] for v in report.violations]
    assert "date_ordering" not in checks


# ---------------------------------------------------------------------------
# 5. date_ordering — fails
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_date_ordering_fails():
    """due_date(2024-01-01) < invoice_date(2024-02-01) — violation recorded
    and confidence docked on due_date only."""
    result = _result(
        invoice_date=_field("2024-02-01"),
        due_date=_field("2024-01-01"),
    )
    original_due_confidence = result.due_date.confidence

    report = await run_self_correction(result)

    assert any(v["check"] == "date_ordering" for v in report.violations)
    assert "due_date" in report.confidence_penalties
    assert result.due_date.confidence < original_due_confidence


# ---------------------------------------------------------------------------
# 6. line_items_sum — matches
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_line_items_sum_matches():
    """Two line items totalling 110 match amount(110) — no violation."""
    result = _result(
        amount=_field("110"),
        line_items=[
            _line_item(qty="1", price="50", total="50"),
            _line_item(qty="1", price="60", total="60"),
        ],
    )
    report = await run_self_correction(result)

    checks = [v["check"] for v in report.violations]
    assert "line_items_sum" not in checks


# ---------------------------------------------------------------------------
# 7. line_items_sum — mismatch
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_line_items_sum_mismatch():
    """Line items sum to 100, but amount is 120 — violation recorded."""
    result = _result(
        amount=_field("120"),
        line_items=[
            _line_item(qty="1", price="60", total="60"),
            _line_item(qty="1", price="40", total="40"),
        ],
    )
    report = await run_self_correction(result)

    assert any(v["check"] == "line_items_sum" for v in report.violations)


# ---------------------------------------------------------------------------
# 7b. line_items_sum — shares the payment gate's definition (issue #566)
# ---------------------------------------------------------------------------


def _us_tax_exclusive(**overrides) -> ExtractionResult:
    """The #566 smoke-test invoice: tax-EXCLUSIVE lines summing to the subtotal,
    sales tax on top. Every figure is internally consistent."""
    fields = {
        "amount": _field("2020.86"),
        "subtotal": _field("1919.15"),
        "tax_amount": _field("101.71"),
        "line_items": [
            _line_item(qty="1", price="1200.00", total="1200.00"),
            _line_item(qty="1", price="719.15", total="719.15"),
        ],
    }
    fields.update(overrides)
    return _result(**fields)


@pytest.mark.asyncio
async def test_tax_exclusive_lines_matching_subtotal_are_not_a_violation():
    """Lines = subtotal, total = subtotal + tax. The payment-blocking
    `line_total_mismatch` check accepts this; self-correction must too — and
    must not dock `amount`, which would suppress auto-approval."""
    result = _us_tax_exclusive()
    original_amount_conf = result.amount.confidence

    report = await run_self_correction(result)

    assert report.violations == []
    assert "amount" not in report.confidence_penalties
    assert result.amount.confidence == original_amount_conf


@pytest.mark.asyncio
async def test_tax_exclusive_lines_reconcile_via_derived_net_without_subtotal():
    """No subtotal extracted, but tax is: the net is derived from the header
    (amount - tax - shipping + discount), exactly as the payment gate does."""
    result = _us_tax_exclusive(subtotal=_blank())

    report = await run_self_correction(result)

    assert "line_items_sum" not in {v["check"] for v in report.violations}
    assert "amount" not in report.confidence_penalties


@pytest.mark.asyncio
async def test_derived_net_accounts_for_shipping_and_discount():
    result = _result(
        amount=_field("1095.00"),
        tax_amount=_field("100.00"),
        shipping_amount=_field("20.00"),
        discount_amount=_field("25.00"),
        line_items=[_line_item(qty="1", price="1000.00", total="1000.00")],
    )
    report = await run_self_correction(result)

    assert "line_items_sum" not in {v["check"] for v in report.violations}


@pytest.mark.asyncio
async def test_tax_inclusive_lines_still_reconcile_against_amount():
    result = _us_tax_exclusive(
        line_items=[
            _line_item(qty="1", price="1300.00", total="1300.00"),
            _line_item(qty="1", price="720.86", total="720.86"),
        ]
    )
    report = await run_self_correction(result)

    assert report.violations == []


@pytest.mark.asyncio
async def test_lines_matching_no_basis_still_fire_with_unchanged_params():
    """Lines (1,500.00) match neither the amount, the subtotal, nor the derived
    net — a genuine extraction mistake, reported exactly as before: same code,
    same params (the browser localizes from them), same `amount` penalty."""
    result = _us_tax_exclusive(line_items=[_line_item(qty="1", price="1500.00", total="1500.00")])
    report = await run_self_correction(result)

    [violation] = [v for v in report.violations if v["check"] == "line_items_sum"]
    assert violation["code"] == "self_correction_line_items_sum"
    assert violation["params"] == {"lineItemsTotal": "1500.00", "amount": "2020.86"}
    assert violation["fields_affected"] == ["amount"]
    assert "amount" in report.confidence_penalties


@pytest.mark.asyncio
async def test_line_sum_uses_the_gates_one_cent_tolerance_not_two_percent():
    """A 1 % gap used to pass under the old 2 % relative slop while the payment
    gate (one cent, absolute) blocked the same invoice. One definition now."""
    one_percent_off = _result(
        amount=_field("1000.00"),
        line_items=[_line_item(qty="1", price="990.00", total="990.00")],
    )
    report = await run_self_correction(one_percent_off)
    assert "line_items_sum" in {v["check"] for v in report.violations}

    within_a_cent = _result(
        amount=_field("1000.00"),
        line_items=[_line_item(qty="1", price="999.99", total="999.99")],
    )
    report = await run_self_correction(within_a_cent)
    assert "line_items_sum" not in {v["check"] for v in report.violations}


# ---------------------------------------------------------------------------
# 8. line_item_unit_math — passes
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_line_item_unit_math_passes():
    """qty(5) × unit_price(10.00) = total(50.00) — no violation."""
    result = _result(
        amount=_field("50"),
        line_items=[_line_item(qty="5", price="10.00", total="50.00")],
    )
    report = await run_self_correction(result)

    checks = [v["check"] for v in report.violations]
    assert "line_item_math" not in checks


# ---------------------------------------------------------------------------
# 9. line_item_unit_math — fails
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_line_item_unit_math_fails():
    """qty(5) × unit_price(10.00) = 50, but total says 60 — violation on
    that line item and the line's total confidence is docked."""
    result = _result(
        amount=_field("60"),
        line_items=[_line_item(qty="5", price="10.00", total="60.00")],
    )
    original_li_confidence = result.line_items[0].total.confidence

    report = await run_self_correction(result)

    assert any(v["check"] == "line_item_math" for v in report.violations)
    assert result.line_items[0].total.confidence < original_li_confidence


@pytest.mark.asyncio
async def test_gross_line_total_with_its_own_vat_is_not_a_violation():
    """Net / VAT / Gross columns: 2 × 95.00 net + 38.00 VAT = 228.00 gross.

    Flagging this is the #572 defect class on a correct UK/EU tax invoice
    (issue #575).
    """
    line = _line_item(qty="2", price="95.00", total="228.00")
    line.tax = _field("38.00")
    result = _result(amount=_field("228.00"), line_items=[line])

    report = await run_self_correction(result)

    assert [v["check"] for v in report.violations] == []


@pytest.mark.asyncio
async def test_gross_line_total_that_does_not_add_up_is_still_flagged():
    """The gross reading is net + the line's OWN tax — not any tax at all."""
    line = _line_item(qty="2", price="95.00", total="228.00")
    line.tax = _field("19.00")
    result = _result(amount=_field("228.00"), line_items=[line])

    report = await run_self_correction(result)

    assert [v["check"] for v in report.violations] == ["line_item_math"]


# ---------------------------------------------------------------------------
# date_ordering — reads dates the way the invoice row did
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_date_ordering_reads_day_first_dates_for_a_uk_org():
    """28/10/2026 → 28/09/2026 is a due date a month BEFORE the invoice.

    The check used to accept ISO only, so it skipped exactly the dates
    `_apply_extraction` stored from the day-first strings (issue #575).
    """
    result = _result(invoice_date=_field("28/10/2026"), due_date=_field("28/09/2026"))

    report = await run_self_correction(result, {"company": {"companies_house_number": "09999999"}})

    assert [v["check"] for v in report.violations] == ["date_ordering"]
    assert "due_date" in report.confidence_penalties


@pytest.mark.asyncio
async def test_date_ordering_reads_written_out_dates():
    result = _result(invoice_date=_field("March 15, 2026"), due_date=_field("March 1, 2026"))

    report = await run_self_correction(result)

    assert [v["check"] for v in report.violations] == ["date_ordering"]


# ---------------------------------------------------------------------------
# 10. confidence floor at zero
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_confidence_floor_at_zero():
    """A field starting at 0.1 that gets a 0.2 penalty must land at 0.0,
    not go negative."""
    result = _result(
        invoice_date=ExtractedField(value="2024-02-01", confidence=0.1),
        due_date=ExtractedField(value="2024-01-01", confidence=0.1),  # before invoice_date
    )
    report = await run_self_correction(result)

    # The violation must have fired.
    assert any(v["check"] == "date_ordering" for v in report.violations)
    # Confidence must be floored at 0.0, never negative.
    assert result.due_date.confidence == 0.0
    assert result.due_date.confidence >= 0.0


# ---------------------------------------------------------------------------
# 11. disabled via org settings
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_disabled_via_org_settings():
    """When extraction.self_correction_enabled is false the function returns
    an empty report without running any checks — even for obviously wrong data."""
    result = _result(
        amount=_field("999"),
        subtotal=_field("1"),  # will never reconcile with 999
        tax_amount=_field("1"),
        invoice_date=_field("2024-06-01"),
        due_date=_field("2024-01-01"),  # before invoice_date
    )
    org_settings = {"extraction": {"self_correction_enabled": False}}
    report = await run_self_correction(result, org_settings=org_settings)

    assert isinstance(report, SelfCorrectionReport)
    assert report.violations == []
    assert report.confidence_penalties == {}
    assert not report.corrected


# ---------------------------------------------------------------------------
# 12. overall_confidence recomputed after penalties
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_overall_confidence_recomputed():
    """After a violation lowers field confidences, overall_confidence must
    be recomputed from the penalised field values — not left at its original
    pre-correction value."""
    result = _result(
        overall_confidence=0.95,
        # Trigger date_ordering violation so report.corrected is True.
        invoice_date=_field("2024-06-01", confidence=0.9),
        due_date=_field("2024-01-01", confidence=0.9),  # before invoice_date → violation
        # Give the other key fields a known confidence so the recomputed
        # average is deterministic.
        invoice_number=_field("INV-001", confidence=0.9),
        vendor_name=_field("Acme", confidence=0.9),
        amount=_blank(),  # no value → excluded from recompute
    )
    original_overall = result.overall_confidence

    report = await run_self_correction(result)

    assert report.corrected  # sanity — violation did fire
    # overall_confidence must have been touched.
    assert result.overall_confidence != original_overall
    # The recomputed value comes from only fields with non-None values;
    # due_date was penalised so the average must be lower than the original.
    assert result.overall_confidence < original_overall


@pytest.mark.asyncio
async def test_overall_confidence_recompute_never_raises():
    """A self-correction that FINDS a violation must never *raise* overall
    confidence. The recompute averages only the 5 key fields, which can exceed
    the adapter's original overall (dragged down by uncertain non-key fields).
    Left unclamped, a flagged-suspect extraction would become MORE eligible for
    touchless auto-approve — the opposite of the intended effect."""
    li = ExtractedLineItem(
        line_number=1,
        quantity=_field("2", confidence=0.9),
        unit_price=_field("10", confidence=0.9),
        total=_field("999", confidence=0.9),  # 2*10=20 != 999 → violation
    )
    result = _result(
        overall_confidence=0.55,  # low original (many uncertain non-key fields)
        invoice_number=_field("INV-1", confidence=0.9),
        vendor_name=_field("Acme", confidence=0.9),
        amount=_field("20", confidence=0.9),
        invoice_date=_field("2024-01-01", confidence=0.9),
        due_date=_field("2024-02-01", confidence=0.9),
        line_items=[li],
    )
    original_overall = result.overall_confidence

    report = await run_self_correction(result)

    assert report.corrected  # a violation fired
    assert result.overall_confidence <= original_overall  # never raised


@pytest.mark.asyncio
async def test_every_violation_is_json_safe():
    """A violation rides `invoice.warnings` AND the `priors_metadata` JSONB.

    It is built through `invoice_warning_catalog.warning(...)`, which coerces
    every parameter by its declared kind — so no raw `Decimal` or `date` can
    reach the column. A raw one is not cosmetic: it made the whole extraction
    save fail with `Object of type Decimal is not JSON serializable`, which
    surfaced as the invoice stuck at `new` and a 409 on the `failed`
    transition.
    """
    import json

    # One result that trips all four checks at once: the header doesn't add up,
    # the dates are inverted, the lines don't sum to the header, and the one
    # line's own quantity x price doesn't make its total.
    result = _result(
        amount=_field("100.00"),
        subtotal=_field("50.00"),
        tax_amount=_field("1.00"),
        invoice_date=_field("2026-02-10"),
        due_date=_field("2026-02-01"),
        line_items=[_line_item("2", "10.00", "30.00")],
    )
    report = await run_self_correction(result)
    checks = {v["check"] for v in report.violations}
    assert checks == {
        "total_reconciliation",
        "date_ordering",
        "line_items_sum",
        "line_item_math",
    }, checks
    for violation in report.violations:
        # Raises TypeError if anything unserialisable slipped through.
        json.dumps(violation)
        assert violation["code"].startswith("self_correction_")
        assert violation["type"] == "extraction_self_correction"
        for value in violation["params"].values():
            assert isinstance(value, (str, int)), (violation["code"], value)


# ---------------------------------------------------------------------------
# currency_evidence — the document contradicts itself about its currency
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_printed_code_contradicting_the_currency_field_is_flagged():
    """`_apply_extraction` leaves the money unread (decisions §308); this pass
    tells the reviewer why and docks the confidence the auto-approve gate reads."""
    result = _result(amount=_field("USD 1,000.00"), currency=_field("EUR"))
    report = await run_self_correction(result)

    [v] = [v for v in report.violations if v["check"] == "currency_evidence"]
    assert v["code"] == "self_correction_currency_conflict"
    assert v["params"] == {"printedCurrency": "USD", "fieldCurrency": "EUR"}
    assert v["type"] == "extraction_self_correction"
    assert "amount" in report.confidence_penalties
    assert "currency" in report.confidence_penalties


@pytest.mark.asyncio
async def test_amounts_printing_different_codes_are_flagged():
    result = _result(
        amount=_field("GBP 9,500.00"),
        line_items=[_line_item("1", "9,500.00", "USD 9,500.00")],
    )
    report = await run_self_correction(result)

    [v] = [v for v in report.violations if v["check"] == "currency_evidence"]
    assert v["code"] == "self_correction_currency_mixed"
    assert v["params"] == {"printedCurrencies": "GBP, USD"}


@pytest.mark.parametrize(
    "amount, currency",
    [
        ("GBP 9,500.00", None),  # the code is the currency — no contradiction
        ("GBP 9,500.00", "GBP"),  # agreement
        ("9,500.00", "EUR"),  # nothing printed
    ],
)
@pytest.mark.asyncio
async def test_consistent_currency_evidence_is_not_flagged(amount, currency):
    result = _result(amount=_field(amount), currency=_field(currency))
    report = await run_self_correction(result)
    assert not any(v["check"] == "currency_evidence" for v in report.violations)


# ---------------------------------------------------------------------------
# A delivery charge itemised as a line is not also header shipping (issue #804)
# ---------------------------------------------------------------------------


def _described(description: str, qty: str, price: str, total: str) -> ExtractedLineItem:
    li = _line_item(qty, price, total)
    li.description = _field(description)
    return li


def _delivery_bill(**overrides) -> ExtractionResult:
    """The sandbox bill from issue #804: three lines summing to 695.00, one of
    them "Delivery fee 15.00"; subtotal and total both 695.00; and the model
    ALSO reported the delivery fee as the header shipping."""
    lines = overrides.pop(
        "line_items",
        [
            _described("Pallet racking", "4", "120.00", "480.00"),
            _described("Installation", "1", "200.00", "200.00"),
            _described("Delivery fee", "1", "15.00", "15.00"),
        ],
    )
    return _result(
        amount=overrides.pop("amount", _field("695.00")),
        subtotal=overrides.pop("subtotal", _field("695.00")),
        tax_amount=overrides.pop("tax_amount", _field("0")),
        shipping_amount=overrides.pop("shipping_amount", _field("15.00")),
        discount_amount=overrides.pop("discount_amount", _field("0")),
        line_items=lines,
        **overrides,
    )


@pytest.mark.asyncio
async def test_the_issue_804_bill_warned_before_the_shipping_was_normalised():
    """The defect as reported: subtotal 695 + shipping 15 = 710, total 695."""
    report = await run_self_correction(_delivery_bill())

    [v] = [v for v in report.violations if v["check"] == "total_reconciliation"]
    assert v["params"]["expected"] == "710.00"
    assert v["params"]["amount"] == "695.00"


@pytest.mark.asyncio
async def test_an_itemised_delivery_fee_is_dropped_and_said_so():
    from app.services.extraction import ItemisedShipping, drop_itemised_shipping

    result = _delivery_bill()
    amount_conf = result.amount.confidence
    dropped = drop_itemised_shipping(result)
    assert dropped == ItemisedShipping(line_number=3, shipping=Decimal("15.00"))

    # Zero, not empty: a re-read must overwrite a double count an earlier read stored.
    assert result.shipping_amount.value == "0"
    # The line stays where the document put it.
    assert [li.total.value for li in result.line_items] == ["480.00", "200.00", "15.00"]

    # Never silent: the warning names the figure and the line, and the amount
    # and shipping confidences are docked like any other correction.
    report = await run_self_correction(result, itemised_shipping=dropped)
    [v] = report.violations
    assert v["code"] == "itemised_shipping_dropped"
    assert v["type"] == "extraction_self_correction"
    assert v["params"] == {"shipping": "15.00", "lineNumber": 3}
    assert {"amount", "shipping_amount"} <= set(report.confidence_penalties)
    assert result.amount.confidence < amount_conf


@pytest.mark.asyncio
async def test_the_drop_is_said_even_with_self_correction_turned_off():
    from app.services.extraction import drop_itemised_shipping

    result = _delivery_bill()
    dropped = drop_itemised_shipping(result)
    report = await run_self_correction(
        result, {"extraction": {"self_correction_enabled": False}}, itemised_shipping=dropped
    )
    assert [v["code"] for v in report.violations] == ["itemised_shipping_dropped"]


@pytest.mark.asyncio
async def test_the_header_arithmetic_finding_follows_the_stored_figures():
    """Sandbox journey F09: the issue #804 bill read before §680's drop kept
    "Amounts don't add up" forever, because refresh carried the read's finding
    forward untouched. Refresh re-judges it on the stored header: it goes once
    the stored figures add up, and is restated with them while they do not."""
    from types import SimpleNamespace

    from app.services.invoice_warnings import _rederive_header_arithmetic

    report = await run_self_correction(_delivery_bill())
    [finding] = [v for v in report.violations if v["check"] == "total_reconciliation"]
    other = {"type": "gl_account_invalid", "code": "gl_account_invalid", "params": {}}

    def stored(shipping):
        return SimpleNamespace(
            amount=Decimal("695.00"),
            subtotal=Decimal("695.00"),
            tax_amount=Decimal("0"),
            shipping_amount=shipping,
            discount_amount=None,
        )

    # Still double-counted in storage: kept, stating the stored figures.
    [kept, still] = _rederive_header_arithmetic(stored(Decimal("15.00")), [other, finding])
    assert kept == other
    assert still["code"] == "self_correction_total_reconciliation"
    assert still["check"] == "total_reconciliation"
    assert still["params"]["expected"] == "710.00"

    # The header corrected (the delivery is a line, not header shipping): gone.
    assert _rederive_header_arithmetic(stored(Decimal("0")), [other, finding]) == [other]
    # No stored subtotal: nothing to judge, the read's finding stands.
    no_subtotal = stored(Decimal("15.00"))
    no_subtotal.subtotal = None
    assert _rederive_header_arithmetic(no_subtotal, [finding]) == [finding]


@pytest.mark.parametrize(
    ("subtotal", "cleared"),
    [
        (Decimal("10000.00"), True),  # adds up exactly
        (Decimal("9999.99"), True),  # one cent: rounding, as the line-total gate allows
        (Decimal("9999.98"), False),  # two cents off is not rounding
        (Decimal("9800.00"), False),  # 2 % off: the self-check's slop would call it equal
    ],
    ids=["exact", "one-cent", "two-cents", "two-percent"],
)
def test_stored_figures_are_re_judged_to_the_cent(subtotal, cleared):
    """Hand-keyed stored figures are exact two-decimal money, so the refresh
    re-judges "Amounts don't add up" with the line-total gate's absolute cent,
    never the AI self-check's 2 % (9,800 + 0 tax against a 10,000 header is a
    missing 200, not a match)."""
    from types import SimpleNamespace

    from app.services.invoice_warnings import _rederive_header_arithmetic

    finding = {
        "type": "self_correction",
        "code": "self_correction_total_reconciliation",
        "severity": "warning",
        "check": "total_reconciliation",
        "params": {},
    }
    row = SimpleNamespace(
        amount=Decimal("10000.00"),
        subtotal=subtotal,
        tax_amount=Decimal("0"),
        shipping_amount=None,
        discount_amount=None,
    )
    out = _rederive_header_arithmetic(row, [finding])
    if cleared:
        assert out == []
    else:
        [still] = out
        assert still["code"] == "self_correction_total_reconciliation"
        assert still["params"]["expected"] == str(subtotal)
        assert still["params"]["amount"] == "10000.00"


@pytest.mark.asyncio
async def test_a_misread_total_beside_a_real_shipping_charge_is_not_hidden():
    """The money-path case: lines 480 + 200 + 15 = 695 with the 15.00 line NOT
    a delivery charge, real shipping 15.00, true total 710.00 — read as 695.00.
    The arithmetic alone matches the itemised pattern; the description does
    not, so the shipping stays and the 710 warning still fires."""
    from app.services.extraction import drop_itemised_shipping

    result = _delivery_bill(
        line_items=[
            _described("Pallet racking", "4", "120.00", "480.00"),
            _described("Installation", "1", "200.00", "200.00"),
            _described("Anchor bolts", "1", "15.00", "15.00"),
        ]
    )
    assert drop_itemised_shipping(result) is None
    assert result.shipping_amount.value == "15.00"

    report = await run_self_correction(result)
    [v] = [v for v in report.violations if v["check"] == "total_reconciliation"]
    assert v["params"]["expected"] == "710.00"
    assert v["params"]["amount"] == "695.00"


@pytest.mark.parametrize(
    "overrides",
    [
        # A real shipping charge added below the subtotal: the header closes WITH it.
        {
            "subtotal": _field("680.00"),
            "line_items": [_described("Racking", "1", "680.00", "680.00")],
        },
        # Lines that do not sum to the subtotal do not prove the charge is inside it.
        {
            "line_items": [
                _described("Racking", "1", "670.00", "670.00"),
                _described("Delivery", "1", "15.00", "15.00"),
            ]
        },
        # No line carries the shipping figure.
        {"line_items": [_described("Racking", "1", "695.00", "695.00")]},
        # A line with no readable total: the sum proves nothing.
        {
            "line_items": [
                _described("Racking", "1", "680.00", "680.00"),
                _described("Delivery", "1", "15.00", ""),
            ]
        },
        # A line equal to the shipping, but no description at all.
        {
            "line_items": [
                _line_item("1", "680.00", "680.00"),
                _line_item("1", "15.00", "15.00"),
            ]
        },
        # The header does not close without the shipping either: leave it for the warning.
        {"amount": _field("700.00")},
        # No subtotal stated.
        {"subtotal": _blank()},
        # No shipping at all.
        {"shipping_amount": _blank()},
    ],
)
def test_header_shipping_is_kept_without_proof_it_is_a_line(overrides):
    from app.services.extraction import drop_itemised_shipping

    result = _delivery_bill(**overrides)
    before = result.shipping_amount.value
    assert drop_itemised_shipping(result) is None
    assert result.shipping_amount.value == before


def test_a_conflicting_currency_on_the_shipping_is_left_for_the_currency_check():
    """Decisions §308: a code on the shipping that contradicts the rest must
    reach `_apply_extraction` intact, which then leaves the money unread."""
    from app.services.extraction import (
        drop_itemised_shipping,
        extraction_amount_convention,
        extraction_currency_evidence,
    )

    result = _delivery_bill(
        amount=_field("GBP 695.00"),
        subtotal=_field("GBP 695.00"),
        shipping_amount=_field("USD 15.00"),
    )
    convention = extraction_amount_convention(result)
    assert extraction_currency_evidence(result, convention).conflict
    assert drop_itemised_shipping(result, convention) is None
    assert result.shipping_amount.value == "USD 15.00"


@pytest.mark.parametrize(
    "description",
    [
        "Delivery fee",
        "FREIGHT",
        "Shipping & handling",
        "Versandkosten",
        "Frais de port",
        "Gastos de envío",
        "Frete",
        "送料",
    ],
)
def test_delivery_words_in_every_shipped_language(description):
    from app.services.extraction import is_delivery_line

    assert is_delivery_line(description)


@pytest.mark.parametrize(
    "description", ["Support plan", "Annual report", "Anchor bolts", "Installation", "", None]
)
def test_other_lines_are_not_delivery(description):
    from app.services.extraction import is_delivery_line

    assert not is_delivery_line(description)


def test_an_itemised_delivery_fee_is_read_under_the_documents_convention():
    """A European bill: 1.234,56 means 1234.56, and the rule reads it so."""
    from app.services.extraction import drop_itemised_shipping, extraction_amount_convention

    result = _delivery_bill(
        amount=_field("1.249,56"),
        subtotal=_field("1.249,56"),
        shipping_amount=_field("15,00"),
        line_items=[
            _described("Regale", "1", "1.234,56", "1.234,56"),
            _described("Lieferung", "1", "15,00", "15,00"),
        ],
    )
    assert drop_itemised_shipping(result, extraction_amount_convention(result)) is not None
    assert result.shipping_amount.value == "0"


def test_the_extraction_prompt_keeps_an_itemised_charge_out_of_header_shipping():
    from app.services.extraction_adapters.claude_vision import EXTRACTION_PROMPT

    assert "already part of the subtotal" in EXTRACTION_PROMPT
    assert "leave shipping_amount empty" in EXTRACTION_PROMPT
