"""The year's stored 1099 filings measured against the report as it stands
(decisions §905). Pure: no database. The read through the endpoint is covered
in ``tests/test_tax.py``.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

import pytest

from app.models.tax_filing import Tax1099FiledForm
from app.services.tax_1099 import (
    FORM_MISC,
    FORM_NEC,
    BoxAllocation,
    Report1099,
    VendorReportRow,
    forms_requiring_filing,
)
from app.services.tax_1099_filed_state import (
    FiledState,
    amounts_kept,
    changes_since_filing,
    filable_amount,
    filed_state_from_filings,
    filing_form_type,
    forms_sent,
    mark_report,
    partner_submission_key,
    unresolved_count,
)

YEAR = 2025  # $600 on NEC-1 and MISC-1


@dataclass
class _Filing:
    status: str
    result: dict | None
    sent_forms: list = field(default_factory=list)


def _alloc(box: str, amount: str) -> BoxAllocation:
    form = FORM_NEC if box.startswith("NEC") else FORM_MISC
    return BoxAllocation(
        box=box,
        form_type=form,
        box_number=box.split("-")[1],
        label=box,
        amount=Decimal(amount),
        payment_count=1,
    )


def _row(*boxes: tuple[str, str], eligible: bool = True) -> VendorReportRow:
    allocations = tuple(_alloc(box, amount) for box, amount in boxes)
    required = forms_requiring_filing(allocations, YEAR)
    return VendorReportRow(
        vendor_id=uuid.uuid4(),
        vendor_name="Contractor",
        tax_id="12-3456789",
        tax_classification="individual",
        is_1099_eligible=eligible,
        w9_received_date=None,
        w9_on_file=False,
        ytd_paid=sum((a.amount for a in allocations), Decimal("0")),
        over_threshold=bool(required),
        payment_count=len(allocations),
        box_allocations=allocations,
        required_forms=required,
    )


def _filing(
    *forms: tuple[VendorReportRow, str, bool, str | None],
    status: str = "accepted",
) -> _Filing:
    """A filing made before migration 0210: no ``sent_forms``.
    ``forms``: (row, form type, accepted by the partner, stored form total)."""
    return _Filing(
        status=status,
        result={
            "forms": [
                {
                    "vendor_id": str(row.vendor_id),
                    "form_type": form_type,
                    "accepted": accepted,
                    "reason_code": None if accepted else "tin_mismatch",
                }
                for row, form_type, accepted, _total in forms
            ],
            "box_breakdown": [
                {"vendor_id": str(row.vendor_id), "boxes": [], "form_total": total}
                for row, _form_type, _accepted, total in forms
                if total is not None
            ],
        },
    )


def test_no_filing_marks_nothing():
    row = _row(("NEC-1", "900.00"))
    state = filed_state_from_filings([])
    assert state == FiledState()
    assert changes_since_filing(row, state) == ((), ())


def test_a_vendor_over_the_threshold_and_not_in_the_filing_is_owed_a_form():
    filed = _row(("NEC-1", "900.00"))
    late = _row(("NEC-1", "650.00"))
    state = filed_state_from_filings([_filing((filed, FORM_NEC, True, "900.00"))])
    assert state.filing_in_force is True
    assert changes_since_filing(late, state) == ((FORM_NEC,), ())
    assert changes_since_filing(filed, state) == ((), ())


def test_a_form_whose_batch_has_not_been_filed_is_not_owed_yet():
    """A NEC batch in force says nothing about the MISC batch: a vendor who
    needs a MISC is waiting for that batch, not left out of one."""
    filed = _row(("NEC-1", "900.00"))
    rent = _row(("MISC-1", "5000.00"))
    state = filed_state_from_filings([_filing((filed, FORM_NEC, True, "900.00"))])
    assert changes_since_filing(rent, state) == ((), ())


def test_a_vendor_under_the_threshold_or_not_eligible_is_not_owed_a_form():
    filed = _row(("NEC-1", "900.00"))
    state = filed_state_from_filings([_filing((filed, FORM_NEC, True, "900.00"))])
    assert changes_since_filing(_row(("NEC-1", "599.99")), state) == ((), ())
    assert changes_since_filing(_row(("NEC-1", "5000.00"), eligible=False), state) == ((), ())


def test_a_rejected_batch_filed_nothing():
    filed = _row(("NEC-1", "900.00"))
    late = _row(("NEC-1", "650.00"))
    state = filed_state_from_filings(
        [_filing((filed, FORM_NEC, False, "900.00"), status="rejected")]
    )
    assert state == FiledState()
    assert changes_since_filing(late, state) == ((), ())
    assert changes_since_filing(filed, state) == ((), ())


def test_a_form_the_partner_turned_away_in_a_partial_batch_is_still_owed():
    taken = _row(("NEC-1", "900.00"))
    refused = _row(("NEC-1", "700.00"))
    state = filed_state_from_filings(
        [
            _filing(
                (taken, FORM_NEC, True, "900.00"),
                (refused, FORM_NEC, False, "700.00"),
                status="partial",
            )
        ]
    )
    assert changes_since_filing(refused, state) == ((FORM_NEC,), ())
    assert changes_since_filing(taken, state) == ((), ())


def test_a_filed_amount_that_no_longer_matches_is_reported_exactly():
    row = _row(("NEC-1", "900.01"))
    state = filed_state_from_filings([_filing((row, FORM_NEC, True, "900.00"))])
    owed, differences = changes_since_filing(row, state)
    assert owed == ()
    assert [d.to_dict() for d in differences] == [
        {"form_type": FORM_NEC, "filed_amount": "900.00", "current_amount": "900.01", "boxes": []}
    ]


def test_the_same_amount_at_another_scale_is_not_a_difference():
    row = _row(("NEC-1", "900.000"))
    state = filed_state_from_filings([_filing((row, FORM_NEC, True, "900.00"))])
    assert changes_since_filing(row, state) == ((), ())


def test_a_filed_vendor_who_would_no_longer_be_filed_differs_against_zero():
    row = _row(("NEC-1", "100.00"))
    state = filed_state_from_filings([_filing((row, FORM_NEC, True, "900.00"))])
    _owed, differences = changes_since_filing(row, state)
    assert [(d.filed_amount, d.current_amount) for d in differences] == [
        (Decimal("900.00"), Decimal("0"))
    ]


def test_a_filing_that_kept_no_amount_is_never_reported_as_differing():
    """Filings made before the per-box split stored no ``box_breakdown``. The
    vendor is known to be filed, so no form is owed, and no amount is known,
    so none is said to differ."""
    row = _row(("NEC-1", "950.00"))
    state = filed_state_from_filings([_filing((row, FORM_NEC, True, None))])
    assert changes_since_filing(row, state) == ((), ())

    unreadable = filed_state_from_filings([_filing((row, FORM_NEC, True, "n/a"))])
    assert changes_since_filing(row, unreadable) == ((), ())


def test_a_filing_with_no_forms_names_no_form_and_marks_nothing():
    late = _row(("NEC-1", "650.00"))
    state = filed_state_from_filings(
        [_Filing(status="accepted", result={"forms": [], "box_breakdown": []})]
    )
    assert state.filing_in_force is True
    assert state.forms_filed == frozenset()
    assert changes_since_filing(late, state) == ((), ())
    # A claimed slot with no result yet reads the same way.
    pending = filed_state_from_filings([_Filing(status="pending", result=None)])
    assert pending.filing_in_force is True
    assert changes_since_filing(late, pending) == ((), ())


def test_the_latest_accepted_form_is_what_was_filed():
    row = _row(("NEC-1", "1200.00"))
    earlier = _filing((row, FORM_NEC, True, "900.00"))
    later = _filing((row, FORM_NEC, True, "1200.00"))
    assert changes_since_filing(row, filed_state_from_filings([earlier, later])) == ((), ())
    _owed, differences = changes_since_filing(row, filed_state_from_filings([later, earlier]))
    assert [d.filed_amount for d in differences] == [Decimal("900.00")]


def test_each_form_is_measured_on_its_own():
    row = _row(("NEC-1", "900.00"), ("MISC-1", "2000.00"))
    other = _row(("MISC-1", "800.00"))
    state = filed_state_from_filings(
        [
            _filing((row, FORM_NEC, True, "900.00")),
            _filing((other, FORM_MISC, True, "800.00")),
        ]
    )
    assert filable_amount(row, FORM_MISC) == Decimal("2000.00")
    assert changes_since_filing(row, state) == ((FORM_MISC,), ())


def test_mark_report_stamps_rows_and_counts_each_vendor_once():
    filed = _row(("NEC-1", "900.00"))
    moved = _row(("NEC-1", "1000.00"))
    late = _row(("NEC-1", "650.00"))
    state = filed_state_from_filings(
        [_filing((filed, FORM_NEC, True, "900.00"), (moved, FORM_NEC, True, "800.00"))]
    )
    report = Report1099(year=YEAR, generated_at=date(2026, 1, 31), rows=[filed, moved, late])
    unmarked = report.summary()
    assert unmarked["filing_in_force"] is False
    assert unmarked["vendor_count_changed_since_filing"] == 0

    mark_report(report, state)
    summary = report.summary()
    assert summary["filing_in_force"] is True
    assert summary["vendor_count_changed_since_filing"] == 2
    assert summary["vendor_count_form_owed_after_filing"] == 1
    assert summary["vendor_count_filed_amount_differs"] == 1

    by_id = {r.vendor_id: r.to_dict() for r in report.rows}
    assert by_id[filed.vendor_id]["changed_since_filing"] is False
    assert by_id[filed.vendor_id]["forms_owed_after_filing"] == []
    assert by_id[filed.vendor_id]["filed_amount_differences"] == []
    assert by_id[late.vendor_id]["forms_owed_after_filing"] == [FORM_NEC]
    assert by_id[moved.vendor_id]["filed_amount_differences"] == [
        {
            "form_type": FORM_NEC,
            "filed_amount": "800.00",
            "current_amount": "1000.00",
            "boxes": [],
        }
    ]


def test_the_first_attempt_sends_the_key_and_each_later_one_its_own_reference():
    """Decisions §911: a batch rejected whole is sent again under the same
    key, and the partner must not take the re-send for the one it refused."""
    assert partner_submission_key("org:2026:1099-NEC", 1) == "org:2026:1099-NEC"
    assert partner_submission_key("org:2026:1099-NEC", 2) == "org:2026:1099-NEC:attempt-2"
    assert partner_submission_key("org:2026:1099-NEC", 3) == "org:2026:1099-NEC:attempt-3"
    references = {partner_submission_key("k", n) for n in range(1, 50)}
    assert len(references) == 49
    with pytest.raises(ValueError):
        partner_submission_key("k", 0)


def test_only_a_filing_in_force_holds_its_idempotency_key():
    """The model declares the key unique over every status but `rejected`,
    the rule `filed_state_from_filings` reads a year by, and nothing else on
    the table makes the key unique (migration 0195)."""
    from sqlalchemy import UniqueConstraint

    from app.models.tax_filing import Tax1099Filing
    from app.services.tax_filing_adapters.base import BATCH_REJECTED

    table = Tax1099Filing.__table__
    index = next(i for i in table.indexes if i.name == "uq_tax_1099_filing_key_in_force")
    assert index.unique is True
    assert [c.name for c in index.columns] == ["organization_id", "idempotency_key"]
    assert str(index.dialect_options["postgresql"]["where"]) == f"status <> '{BATCH_REJECTED}'"
    assert not [c for c in table.constraints if isinstance(c, UniqueConstraint)]
    assert not [i for i in table.indexes if i.unique and i is not index]


def test_a_form_the_partner_still_holds_is_not_owed_a_second_one():
    """A `pending` filing is in force (decisions §911). A form in it with no
    answer yet may still be filed, so the vendor is not marked as owed one; a
    form the partner did turn away still is."""
    held = _row(("NEC-1", "900.00"))
    refused = _row(("NEC-1", "950.00"))
    filing = _Filing(
        status="pending",
        result={
            "forms": [
                {
                    "vendor_id": str(held.vendor_id),
                    "form_type": FORM_NEC,
                    "accepted": False,
                    "pending": True,
                    "reason_code": "status_pending",
                },
                {
                    "vendor_id": str(refused.vendor_id),
                    "form_type": FORM_NEC,
                    "accepted": False,
                    "pending": False,
                    "reason_code": "tin_invalid",
                },
            ],
            "box_breakdown": [{"vendor_id": str(held.vendor_id), "form_total": "900.00"}],
        },
    )
    state = filed_state_from_filings([filing])
    assert state.filing_in_force is True
    assert changes_since_filing(held, state) == ((), ())
    assert changes_since_filing(refused, state) == ((FORM_NEC,), ())


# --- filings that recorded what they sent (decisions §984) -------------------


def _sent(
    *rows: VendorReportRow,
    form_type: str = FORM_NEC,
    status: str = "accepted",
    answers: dict[uuid.UUID, dict] | None = None,
) -> _Filing:
    """``rows`` sent as they stood, with only the ``answers`` the partner gave."""
    return _Filing(
        status=status,
        result={
            "forms": [
                {"vendor_id": str(vendor), "form_type": form_type, **answer}
                for vendor, answer in (answers or {}).items()
            ],
            "form_type": form_type,
        },
        sent_forms=[
            Tax1099FiledForm(
                vendor_id=row.vendor_id,
                form_type=form_type,
                amount=sum(a.amount for a in row.box_allocations if a.form_type == form_type),
                box_amounts={
                    a.box: str(a.amount) for a in row.box_allocations if a.form_type == form_type
                },
            )
            for row in rows
        ],
    )


def _now(row: VendorReportRow, *boxes: tuple[str, str]) -> VendorReportRow:
    """``row``'s vendor with other figures."""
    now = _row(*boxes)
    now.vendor_id = row.vendor_id
    return now


def test_a_batch_with_no_per_form_answer_is_compared_by_what_it_sent():
    """The partner only acknowledged the batch. Before the forms were recorded
    it named no form: nobody was owed one and no amount could differ."""
    sent = _row(("NEC-1", "900.00"))
    late = _row(("NEC-1", "650.00"))
    filing = _sent(sent, status="pending")
    state = filed_state_from_filings([filing])
    assert state.forms_filed == {FORM_NEC}
    assert changes_since_filing(sent, state) == ((), ())
    assert changes_since_filing(late, state) == ((FORM_NEC,), ())
    _owed, (difference,) = changes_since_filing(_now(sent, ("NEC-1", "950.00")), state)
    assert (difference.filed_amount, difference.current_amount) == (
        Decimal("900.00"),
        Decimal("950.00"),
    )

    older = _Filing(status="pending", result={**filing.result, "box_breakdown": []})
    assert changes_since_filing(late, filed_state_from_filings([older])) == ((), ())


def test_what_was_sent_wins_over_what_the_partner_echoes():
    """The reply names a vendor and a form the batch never sent. Only the
    recorded forms are filed; an unanswered one stands."""
    sent = _row(("NEC-1", "900.00"))
    stranger = _row(("NEC-1", "700.00"))
    filing = _sent(sent, answers={stranger.vendor_id: {"accepted": True, "form_type": FORM_MISC}})
    state = filed_state_from_filings([filing])
    assert state.forms_filed == {FORM_NEC}
    assert changes_since_filing(stranger, state) == ((FORM_NEC,), ())
    assert changes_since_filing(sent, state) == ((), ())


def test_a_recorded_form_the_partner_turned_away_is_owed():
    taken, refused = _row(("NEC-1", "900.00")), _row(("NEC-1", "700.00"))
    state = filed_state_from_filings(
        [
            _sent(
                taken,
                refused,
                status="partial",
                answers={
                    taken.vendor_id: {"accepted": True},
                    refused.vendor_id: {"accepted": False, "reason_code": "tin_invalid"},
                },
            )
        ]
    )
    assert changes_since_filing(taken, state) == ((), ())
    assert changes_since_filing(refused, state) == ((FORM_NEC,), ())


def test_money_moved_between_boxes_differs_though_the_total_does_not():
    sent = _row(("MISC-1", "5000.00"))
    now = _now(sent, ("MISC-1", "4000.00"), ("MISC-6", "1000.00"))
    state = filed_state_from_filings([_sent(sent, form_type=FORM_MISC)])
    _owed, (difference,) = changes_since_filing(now, state)
    assert difference.to_dict() == {
        "form_type": FORM_MISC,
        "filed_amount": "5000.00",
        "current_amount": "5000.00",
        "boxes": [
            {"box": "MISC-1", "filed_amount": "5000.00", "current_amount": "4000.00"},
            {"box": "MISC-6", "filed_amount": "0", "current_amount": "1000.00"},
        ],
    }
    # An older filing kept the total alone, so the same move is not seen; the
    # filing says that totals are all it is compared by.
    older = _filing((sent, FORM_MISC, True, "5000.00"))
    assert changes_since_filing(now, filed_state_from_filings([older])) == ((), ())
    assert amounts_kept(older) == "form_totals"


def test_a_form_sent_with_no_split_compares_its_total_only():
    sent = _row(("NEC-1", "900.00"))
    filing = _sent(sent)
    filing.sent_forms[0].box_amounts = {}
    state = filed_state_from_filings([filing])
    assert changes_since_filing(sent, state) == ((), ())


def test_each_filing_says_what_it_can_be_compared_by():
    a, b = _row(("NEC-1", "900.00")), _row(("NEC-1", "800.00"))
    assert amounts_kept(_sent(a)) == "boxes"
    assert amounts_kept(_filing((a, FORM_NEC, True, "900.00"))) == "form_totals"
    some = _filing((a, FORM_NEC, True, "900.00"), (b, FORM_NEC, True, None))
    assert amounts_kept(some) == "incomplete"
    # The turned-away vendor is owed a form whatever was kept of theirs.
    refused = _filing((a, FORM_NEC, True, "900.00"), (b, FORM_NEC, False, None), status="partial")
    assert amounts_kept(refused) == "form_totals"
    assert amounts_kept(_Filing(status="pending", result=None)) == "incomplete"
    assert amounts_kept(_sent(a, status="rejected")) is None


def test_the_forms_sent_are_read_from_the_record():
    a, b = _row(("MISC-1", "900.00")), _row(("MISC-1", "800.00"))
    filing = _sent(a, b, form_type=FORM_MISC)
    filing.result = None
    assert filing_form_type(filing) == FORM_MISC
    assert {(f.vendor_id, f.form_type) for f in forms_sent(filing)} == {
        (str(a.vendor_id), FORM_MISC),
        (str(b.vendor_id), FORM_MISC),
    }


_REJECTED = {"form_type": "", "accepted": False, "pending": False, "reason_code": "tin_invalid"}


@pytest.mark.parametrize(
    ("rejection", "owed", "unresolved"),
    [
        ("matched", (FORM_NEC,), ()),
        ("unnamed", (), (FORM_NEC,)),
        ("stranger", (), (FORM_NEC,)),
        ("none", (), ()),
    ],
)
def test_an_unanswered_form_stands_only_when_every_rejection_is_matched(
    rejection, owed, unresolved
):
    """A is accepted. The other entry rejects B, or rejects a form it does not
    name (`external_id` missing) or that was never sent, or is not there. B is
    then owed, of unknown outcome, or taken as filed."""
    a, b = _row(("NEC-1", "900.00")), _row(("NEC-1", "800.00"))
    filing = _sent(a, b, status="partial", answers={a.vendor_id: {"accepted": True}})
    vendor = {"matched": str(b.vendor_id), "unnamed": "", "stranger": str(uuid.uuid4())}
    if rejection != "none":
        filing.result["forms"].append({"vendor_id": vendor[rejection], **_REJECTED})

    # B's figure moved: a difference is stated only for a form taken as filed.
    b_now = _now(b, ("NEC-1", "850.00"))
    report = Report1099(year=YEAR, generated_at=date(2026, 1, 31), rows=[a, b_now])
    mark_report(report, filed_state_from_filings([filing]))
    assert (b_now.forms_owed_after_filing, b_now.forms_unresolved) == (owed, unresolved)
    assert bool(b_now.filed_amount_differences) is (rejection == "none")
    assert b_now.to_dict()["forms_unresolved"] == list(unresolved)
    assert (a.changed_since_filing, a.forms_unresolved) == (False, ())
    assert unresolved_count(filing) == len(unresolved)


def test_a_later_filing_that_stands_resolves_the_form():
    a, b = _row(("NEC-1", "900.00")), _row(("NEC-1", "800.00"))
    first = _sent(a, b, status="partial", answers={a.vendor_id: {"accepted": True}})
    first.result["forms"].append({"vendor_id": "", **_REJECTED})
    later = _sent(b, answers={b.vendor_id: {"accepted": True}})
    state = filed_state_from_filings([first, later])
    assert state.unresolved == frozenset()
    assert changes_since_filing(b, state) == ((), ())


def test_an_unnamed_rejection_leaves_nothing_open_when_every_form_was_answered():
    a = _row(("NEC-1", "900.00"))
    filing = _sent(a, answers={a.vendor_id: {"accepted": True}})
    filing.result["forms"].append({"vendor_id": "", **_REJECTED})
    assert unresolved_count(filing) == 0
    assert unresolved_count(_sent(a, status="rejected")) == 0
