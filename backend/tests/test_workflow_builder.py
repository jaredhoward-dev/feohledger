"""``validate_builder_steps`` catches malformed config: a bad operator, a missing
url, a dangling goto, a threshold that is no number. Pure functions, no DB.
"""

from __future__ import annotations

import pytest

from app.services.workflow_builder import (
    BUILDER_STEP_TYPES,
    validate_builder_steps,
)

# ---------------------------------------------------------------------------
# validate_builder_steps — catches malformed config
# ---------------------------------------------------------------------------


def test_validate_builder_steps_accepts_a_valid_workflow():
    steps = [
        {"number": 1, "type": "extraction", "name": "Extract", "config": {}},
        {
            "number": 2,
            "type": "condition",
            "name": "Big?",
            "config": {
                "rules": [{"field": "amount", "operator": "gt", "value": 1000}],
                "match": "all",
                "on_true_goto": 3,
                "on_false_goto": None,
            },
        },
        {
            "number": 3,
            "type": "approval",
            "name": "Approve",
            "config": {},
        },
    ]
    assert validate_builder_steps(steps) == []


def test_validate_builder_steps_flags_bad_operator():
    steps = [
        {
            "number": 1,
            "type": "condition",
            "name": "c",
            "config": {"rules": [{"field": "amount", "operator": "BOGUS", "value": 1}]},
        }
    ]
    errors = validate_builder_steps(steps)
    assert any("operator" in e for e in errors)


def test_validate_builder_steps_flags_bad_field():
    steps = [
        {
            "number": 1,
            "type": "condition",
            "name": "c",
            "config": {"rules": [{"field": "nope", "operator": "eq", "value": 1}]},
        }
    ]
    assert any("field" in e for e in validate_builder_steps(steps))


def test_validate_builder_steps_flags_missing_webhook_url():
    steps = [{"number": 1, "type": "webhook", "name": "w", "config": {"method": "POST"}}]
    assert any("url" in e for e in validate_builder_steps(steps))


def test_validate_builder_steps_flags_non_http_webhook_url():
    steps = [
        {
            "number": 1,
            "type": "webhook",
            "name": "w",
            "config": {"url": "ftp://x", "method": "POST"},
        }
    ]
    assert any("http" in e for e in validate_builder_steps(steps))


def test_validate_builder_steps_flags_dangling_goto():
    steps = [
        {
            "number": 1,
            "type": "condition",
            "name": "c",
            "config": {
                "rules": [{"field": "amount", "operator": "gt", "value": 1}],
                "on_true_goto": 99,  # no step 99
            },
        }
    ]
    assert any("99" in e and "does not exist" in e for e in validate_builder_steps(steps))


def test_validate_builder_steps_flags_bad_match():
    steps = [
        {
            "number": 1,
            "type": "condition",
            "name": "c",
            "config": {
                "rules": [{"field": "amount", "operator": "gt", "value": 1}],
                "match": "either",
            },
        }
    ]
    assert any("match" in e for e in validate_builder_steps(steps))


def test_validate_builder_steps_flags_min_approvals_over_branch_count():
    steps = [
        {
            "number": 1,
            "type": "parallel",
            "name": "p",
            "config": {"branches": [{"approver_ids": ["a"]}], "min_approvals": 3},
        }
    ]
    assert any("min_approvals" in e for e in validate_builder_steps(steps))


def test_validate_builder_steps_flags_empty_parallel_branches():
    steps = [{"number": 1, "type": "parallel", "name": "p", "config": {"branches": []}}]
    assert any("branches" in e for e in validate_builder_steps(steps))


def test_validate_builder_steps_flags_email_custom_without_addresses():
    steps = [
        {"number": 1, "type": "email", "name": "e", "config": {"to": "custom", "subject": "x"}}
    ]
    assert any("to_addresses" in e for e in validate_builder_steps(steps))


def test_validate_builder_steps_flags_delay_without_duration_or_field():
    steps = [{"number": 1, "type": "delay", "name": "d", "config": {}}]
    assert any("delay" in e for e in validate_builder_steps(steps))


def test_validate_builder_steps_ignores_canonical_steps():
    steps = [
        {"number": 1, "type": "extraction", "name": "x", "config": {}},
        {"number": 2, "type": "approval", "name": "a", "config": {}},
        {"number": 3, "type": "erp_export", "name": "e", "config": {}},
        {"number": 4, "type": "done", "name": "d", "config": {}},
    ]
    assert validate_builder_steps(steps) == []


def test_validate_builder_steps_flags_non_dict_config():
    steps = [{"number": 1, "type": "webhook", "name": "w", "config": "nope"}]
    assert any("config" in e for e in validate_builder_steps(steps))


# ---------------------------------------------------------------------------
# module surface
# ---------------------------------------------------------------------------


def test_builder_step_types_constant():
    # An immutable tuple, not a list: it is the shared source of truth
    # (services/workflow_step_types.py) that this module and the engine both
    # re-export, so a stray `.append()` anywhere would edit both vocabularies.
    assert BUILDER_STEP_TYPES == ("condition", "parallel", "webhook", "email", "delay")


def test_engine_knows_builder_step_types():
    """The engine must accept a definition containing builder steps rather than
    rejecting it."""
    from app.services.workflow_engine import is_known_step_type

    for t in BUILDER_STEP_TYPES:
        assert is_known_step_type(t) is True
    # canonical + legacy alias still recognised
    assert is_known_step_type("extraction") is True
    assert is_known_step_type("review") is True  # legacy alias → approval
    assert is_known_step_type("not_a_step") is False


# ---------------------------------------------------------------------------
# Canonical-step numbers that gate money. `validate_builder_steps` used to skip
# every canonical step outright ("no builder config to check"), so the ONE save
# path that takes `steps_config` free-form — `POST /api/workflows/import` —
# persisted a non-numeric `max_invoice_amount` / `require_cfo_above` /
# `auto_approve_below`, which then raised `InvalidOperation` out of the approval
# gate: a 500 on every approval under that workflow.
# ---------------------------------------------------------------------------


def _approval_step(config: dict) -> list[dict]:
    return [{"number": 1, "type": "approval", "name": "Approval", "config": config}]


@pytest.mark.parametrize("bad", ["abc", "10,000", "5000 USD", "NaN", "Infinity", True])
def test_validate_rejects_a_non_numeric_approval_threshold(bad):
    from app.services.workflow_builder import validate_builder_steps

    for field in ("auto_approve_below", "require_cfo_above", "max_invoice_amount"):
        errors = validate_builder_steps(_approval_step({field: bad}))
        assert errors, (field, bad)
        assert field in errors[0]


def test_validate_accepts_wellformed_approval_thresholds():
    from app.services.workflow_builder import validate_builder_steps

    assert not validate_builder_steps(
        _approval_step(
            {
                "required": True,
                "auto_approve_below": None,
                "require_cfo_above": 5000,
                "max_invoice_amount": "10000.00",
            }
        )
    )


def test_validate_rejects_a_non_numeric_chain_level_bound():
    """`resolve_applicable_levels` reads an unparseable bound as 'no bound', so
    a typo here silently widens the level to every amount instead of failing."""
    from app.services.workflow_builder import validate_builder_steps

    errors = validate_builder_steps(
        _approval_step({"approval_chain": [{"name": "L1", "min_amount": "lots"}]})
    )
    assert errors and "min_amount" in errors[0]


@pytest.mark.parametrize("bad", ["high", 95, -1, True])
def test_validate_rejects_a_bad_extraction_confidence_bar(bad):
    from app.services.workflow_builder import validate_builder_steps

    errors = validate_builder_steps(
        [
            {
                "number": 1,
                "type": "extraction",
                "name": "Extract",
                "config": {"auto_approve_threshold": bad},
            }
        ]
    )
    assert errors and "auto_approve_threshold" in errors[0]


def test_validate_accepts_a_canonical_step_with_no_config_key_at_all():
    """`config` is OPTIONAL on a canonical step — `{"number": 1, "type":
    "approval"}` is how a minimal experiment variant is written
    (`schemas/workflow_experiments` runs this same validator over `config_a` /
    `config_b`). Absent means "no thresholds to check", not "malformed"; the
    five BUILDER types are the ones that genuinely require a config object."""
    from app.services.workflow_builder import validate_builder_steps

    assert not validate_builder_steps(
        [
            {"number": 1, "type": "approval"},
            {"number": 2, "type": "extraction"},
        ]
    )
    # A PRESENT but non-object config is still wrong.
    assert any(
        "config" in e
        for e in validate_builder_steps([{"number": 1, "type": "approval", "config": "oops"}])
    )


def test_validate_still_ignores_canonical_steps_that_carry_no_gates():
    from app.services.workflow_builder import validate_builder_steps

    assert not validate_builder_steps(
        [
            {"number": 1, "type": "erp_export", "name": "ERP", "config": {"whatever": "x"}},
            {"number": 2, "type": "done", "name": "Done", "config": {}},
        ]
    )


def test_validate_checks_the_legacy_review_alias_too():
    """`review` is the legacy alias for `approval`; a definition still spelling
    it that way carries the same live gates."""
    from app.services.workflow_builder import validate_builder_steps

    errors = validate_builder_steps(
        [
            {
                "number": 1,
                "type": "review",
                "name": "Review",
                "config": {"max_invoice_amount": "abc"},
            }
        ]
    )
    assert errors and "max_invoice_amount" in errors[0]
