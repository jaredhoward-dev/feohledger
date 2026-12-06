"""Pure tests for `services/billing_drift.py`: the new-charge-line and
fee-increase detectors, the normaliser, and the settings merge (issue #803).

No database: the detectors take already-shaped rows. The real-DB wiring through
`refresh_warnings` (entity scope, status filter, statement count) is in
`test_billing_drift_realdb.py`.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.services.billing_drift import (
    DEFAULT_BILLING_DRIFT_SETTINGS,
    billing_drift_settings,
    detect_fee_increases,
    detect_new_charge_lines,
    is_fee_like,
    normalize_charge,
)

SIM = Decimal("0.85")


def _h(invoice_id, description, total=None, currency="USD", item_code=None, unit_price=None):
    return {
        "invoice_id": invoice_id,
        "description": description,
        "total": None if total is None else Decimal(total),
        "unit_price": None if unit_price is None else Decimal(unit_price),
        "currency": currency,
        "item_code": item_code,
    }


def _d(description, total=None, item_code=None):
    return {
        "description": description,
        "total": None if total is None else Decimal(total),
        "unit_price": None,
        "item_code": item_code,
    }


# ---------- normalize_charge / is_fee_like ----------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Admin Fee - March 2026", "admin fee"),
        ("ADMIN FEE (04/2026)", "admin fee"),
        ("  Fuel   surcharge 12.5% ", "fuel surcharge"),
        ("Monthly service: Sept", "monthly service"),
        ("Zählerservice — Gebühr", "zählerservice gebühr"),
        ("2026-03-01", None),
        ("", None),
        (None, None),
    ],
)
def test_normalize_charge(raw, expected):
    assert normalize_charge(raw) == expected


@pytest.mark.parametrize(
    ("desc", "fee"),
    [
        ("admin fee", True),
        ("fuel surcharge", True),
        ("equipment protection program", True),
        ("monthly service charge", True),
        ("late charge", True),
        ("widgets", False),
        ("service call", False),
        ("feeder cable", False),  # whole words only
        (None, False),
    ],
)
def test_is_fee_like(desc, fee):
    assert is_fee_like(desc) is fee


# ---------- new charge line --------------------------------------------------

HISTORY = [
    _h(1, "Fuel cards - March 2026", "1000"),
    _h(1, "Admin fee", "10"),
    _h(2, "Fuel cards - Feb 2026", "900"),
    _h(2, "Admin fees", "10"),
    _h(3, "Fuel cards - Jan 2026", "950"),
]


def test_new_line_is_flagged_and_fee_lines_marked():
    out = detect_new_charge_lines(
        [
            _d("Fuel cards - April 2026", "1000"),
            _d("Admin Fee", "10"),
            _d("Fraud Protection Program", "49"),
            _d("Roadside assistance", "5"),
        ],
        HISTORY,
        min_prior_invoices=3,
        similarity=SIM,
    )
    assert [(f.line_index, f.description, f.fee_like) for f in out] == [
        (2, "Fraud Protection Program", True),
        (3, "Roadside assistance", False),
    ]


def test_silent_until_the_vendor_has_enough_prior_invoices():
    draft = [_d("Fraud Protection Program", "49")]
    assert detect_new_charge_lines(draft, HISTORY, min_prior_invoices=4, similarity=SIM) == []
    assert len(detect_new_charge_lines(draft, HISTORY, min_prior_invoices=3, similarity=SIM)) == 1
    # No history at all is never "new", whatever the threshold.
    assert detect_new_charge_lines(draft, [], min_prior_invoices=0, similarity=SIM) == []


def test_fuzzy_match_absorbs_small_wording_changes_only():
    hist = [_h(i, "Equipment protection program") for i in (1, 2, 3)]
    near = detect_new_charge_lines(
        [_d("Equipment protection programme")], hist, min_prior_invoices=3, similarity=SIM
    )
    assert near == []
    far = detect_new_charge_lines(
        [_d("Equipment insurance")], hist, min_prior_invoices=3, similarity=SIM
    )
    assert len(far) == 1


def test_item_code_match_counts_as_seen():
    hist = [_h(i, "Widget", item_code="W-1") for i in (1, 2, 3)]
    out = detect_new_charge_lines(
        [_d("Completely different wording", item_code="w-1")],
        hist,
        min_prior_invoices=3,
        similarity=SIM,
    )
    assert out == []


def test_repeated_new_line_flags_once_and_blank_lines_skip():
    out = detect_new_charge_lines(
        [_d("Setup fee"), _d("Setup fee"), _d("  "), _d(None), _d("12/2026")],
        HISTORY,
        min_prior_invoices=3,
        similarity=SIM,
    )
    assert [f.line_index for f in out] == [0]


# ---------- fee increase ----------------------------------------------------


def test_fee_rise_over_tolerance_flags_against_the_most_recent_charge():
    hist = [  # newest first
        _h(3, "Admin fee - March", "12.00"),
        _h(2, "Admin fee - Feb", "10.00"),
        _h(1, "Admin fee - Jan", "10.00"),
    ]
    out = detect_fee_increases(
        [_d("Admin Fee - April", "15.00"), _d("Widgets", "500")],
        hist,
        currency="usd",
        tolerance_pct=Decimal("5"),
        similarity=SIM,
    )
    assert len(out) == 1
    f = out[0]
    assert (f.line_index, f.amount, f.previous_amount, f.delta_pct) == (
        0,
        Decimal("15.00"),
        Decimal("12.00"),
        Decimal("25.0"),
    )
    assert all(isinstance(v, Decimal) for v in (f.amount, f.previous_amount, f.delta_pct))


def test_fee_rise_within_tolerance_or_a_drop_is_silent():
    hist = [_h(1, "Admin fee", "100.00")]
    for amount in ("105.00", "90.00", "100.00"):
        assert (
            detect_fee_increases(
                [_d("Admin fee", amount)],
                hist,
                currency="USD",
                tolerance_pct=Decimal("5"),
                similarity=SIM,
            )
            == []
        )
    assert (
        len(
            detect_fee_increases(
                [_d("Admin fee", "105.01")],
                hist,
                currency="USD",
                tolerance_pct=Decimal("5"),
                similarity=SIM,
            )
        )
        == 1
    )


def test_fee_increase_never_compares_across_currencies():
    hist = [_h(1, "Admin fee", "10.00", currency="EUR")]
    out = detect_fee_increases(
        [_d("Admin fee", "50.00")], hist, currency="USD", tolerance_pct=Decimal("0"), similarity=SIM
    )
    assert out == []
    # Same-currency history further back is still the baseline.
    hist.append(_h(0, "Admin fee", "40.00", currency="USD"))
    out = detect_fee_increases(
        [_d("Admin fee", "50.00")], hist, currency="USD", tolerance_pct=Decimal("0"), similarity=SIM
    )
    assert [f.previous_amount for f in out] == [Decimal("40.00")]


@pytest.mark.parametrize("currency", [None, "", "  "])
def test_fee_increase_fails_closed_without_a_currency(currency):
    hist = [_h(1, "Admin fee", "10.00", currency=None), _h(2, "Admin fee", "10.00")]
    assert (
        detect_fee_increases(
            [_d("Admin fee", "99.00")],
            hist,
            currency=currency,
            tolerance_pct=Decimal("0"),
            similarity=SIM,
        )
        == []
    )


def test_fee_increase_uses_unit_price_when_total_absent_and_skips_non_fees():
    hist = [_h(1, "Handling", unit_price="5.00"), _h(1, "Widgets", "100")]
    draft = [
        {
            "description": "Handling",
            "total": None,
            "unit_price": Decimal("6.00"),
            "item_code": None,
        },
        _d("Widgets", "300"),  # a price rise, but not a fee: price variance's job
    ]
    out = detect_fee_increases(
        draft, hist, currency="USD", tolerance_pct=Decimal("5"), similarity=SIM
    )
    assert [(f.line_index, f.previous_amount) for f in out] == [(0, Decimal("5.00"))]


# ---------- settings --------------------------------------------------------


def test_settings_defaults_and_overrides():
    assert billing_drift_settings(None) == DEFAULT_BILLING_DRIFT_SETTINGS
    cfg = billing_drift_settings(
        {
            "enrichment": {
                "new_charge_min_prior_invoices": "5",
                "charge_match_similarity": "0.9",
                "fee_increase_tolerance_pct": 0,
                "price_tolerance_pct": "99",  # someone else's knob, ignored here
            }
        }
    )
    assert cfg == {
        "new_charge_min_prior_invoices": 5,
        "charge_match_similarity": Decimal("0.9"),
        "fee_increase_tolerance_pct": Decimal("0"),
    }


@pytest.mark.parametrize(
    "bad",
    [
        {"new_charge_min_prior_invoices": "x"},
        {"new_charge_min_prior_invoices": -1},
        {"charge_match_similarity": "0"},
        {"charge_match_similarity": "1.5"},
        {"fee_increase_tolerance_pct": "abc"},
        {"fee_increase_tolerance_pct": "-3"},
    ],
)
def test_settings_bad_values_fall_back(bad):
    assert billing_drift_settings({"enrichment": bad}) == DEFAULT_BILLING_DRIFT_SETTINGS
