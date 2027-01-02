"""Which ERP company supplied a value, and what is left when it goes
(decisions §1040)."""

from __future__ import annotations

from types import SimpleNamespace

from app.services.erp_field_origin import (
    forget_values,
    plan_removal,
    record_created,
    record_write,
    replaced_values,
)

A, B = "quickbooks_online:a", "quickbooks_online:b"
FIELDS = ("name", "phone")


def _row(**values):
    return SimpleNamespace(**{"name": None, "phone": None, "erp_origin": None, **values})


def _write(row, realm, **values):
    record_write(row, realm, values)
    for name, value in values.items():
        setattr(row, name, value)


def test_a_created_row_is_wholly_the_companys_until_a_person_changes_it():
    row = _row(name="Acme", phone="1")
    record_created(row, A, FIELDS)
    assert plan_removal(row, A, FIELDS).wholly_synced
    assert not plan_removal(row, B, FIELDS).wholly_synced
    row.phone = "typed"
    plan = plan_removal(row, A, FIELDS)
    assert not plan.wholly_synced
    assert plan.restore == {"name": None}


def test_an_overwritten_value_goes_back_to_the_persons():
    row = _row(name="Typed", phone="1")
    _write(row, A, name="First")
    _write(row, A, name="Second")
    plan = plan_removal(row, A, FIELDS)
    assert plan.restore == {"name": "Typed"}
    assert not plan.origin


def test_a_value_two_companies_gave_stays_until_both_are_gone():
    row = _row(name="Typed")
    _write(row, A, name="Same")
    _write(row, B, name="Same")
    plan = plan_removal(row, A, FIELDS)
    assert plan.restore == {}
    row.erp_origin = plan.origin
    assert plan_removal(row, B, FIELDS).restore == {"name": "Typed"}


def test_erasure_forgets_the_value_kept_to_go_back_to():
    row = _row(name="Typed", phone="old personal number")
    _write(row, A, name="QB", phone="2")
    assert replaced_values(row, FIELDS) == {"name": "Typed", "phone": "old personal number"}
    forget_values(row, ("phone",))
    assert "old personal number" not in str(row.erp_origin)
    assert plan_removal(row, A, FIELDS).restore["name"] == "Typed"
