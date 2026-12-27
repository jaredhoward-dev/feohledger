"""`payment_failure_code` turns a payment's free-text `failure_reason` into a
code from a fixed vocabulary — what the run modal and History localise.

The reason itself carries English findings, exception class names and, for a
void or a dismissed hold, a person's name; no screen renders it. These pin the
classification of every reason shape the dispatcher, the adapters and the
manual actions write today, and that the result is always a vocabulary member.
"""

import pytest

from app.services.payment_failure_codes import PAYMENT_FAILURE_CODES, payment_failure_code


@pytest.mark.parametrize(
    ("reason", "code"),
    [
        ("Voided by Jane Doe: wrong vendor", "voided"),
        ("compliance_dismissed by Jane Doe: vendor defunct", "compliance_dismissed"),
        ("compliance_hold: no screenable vendor on invoice", "compliance_hold"),
        ("compliance_refusal: sanctions match", "compliance_refusal"),
        ("compliance_provider_unconfigured", "not_configured"),
        ("net_amount_changed", "amount_changed"),
        ("discount_changed", "amount_changed"),
        ("applied_credit_mismatch:vendor", "amount_changed"),
        ("invoice_not_payable:sent_to_erp", "invoice_changed"),
        ("invoice_locked", "invoice_changed"),
        ("invoice_missing: cannot verify payee, amount or compliance", "invoice_changed"),
        ("currency_unknown", "invoice_changed"),
        ("invoice_has_live_card", "invoice_changed"),
        ("invoice_blocked:duplicate", "invoice_blocked"),
        ("vendor_not_active:rejected", "vendor_not_active"),
        ("erp_bill_not_open:paid", "erp_bill"),
        ("erp_bill_unverified", "erp_bill"),
        ("erp_bill_pay_in_erp", "pay_in_erp"),
        ("erp_void_in_progress", "erp_bill"),
        ("international_payment_error: no rate", "international"),
        ("fx_provider_unsupported", "international"),
        ("no_eligible_corridor", "international"),
        ("cards_not_enabled", "not_configured"),
        ("card_provider_not_configured", "not_configured"),
        ("increase_not_configured", "not_configured"),
        ("card_issuance_failed", "card"),
        ("card_limit_exceeds_payment", "card"),
        ("card_linked_to_other_payment", "card"),
        ("adapter_error:TimeoutError", "card"),
        ("column_no_counterparty", "payee_details_missing"),
        ("increase_no_external_account", "payee_details_missing"),
        ("dwolla_no_destination_funding_source", "payee_details_missing"),
        ("checkeeper_missing_mailing_address", "payee_details_missing"),
        ("method 'wire' is not supported by Dwolla (ach only)", "payee_details_missing"),
        ("checkeeper_duplicate_suppressed", "duplicate_suppressed"),
        ("reconciler_max_age_exceeded after 49.5h", "processor_no_answer"),
        ("unexpected_error:KeyError", "internal_error"),
        ("dispatch_db_error:OperationalError", "internal_error"),
        ("db_error_after_processor_call:OperationalError", "internal_error"),
        ("column_api_error:422", "processor_error"),
        ("stripe_transport_error:ReadTimeout", "processor_error"),
        ("checkeeper_idempotency_unavailable", "processor_error"),
        ("Modern Treasury 500: boom", "processor_error"),
        ("Network error contacting Modern Treasury", "processor_error"),
        ("gateway_error:404", "processor_error"),
        # A processor's own return code: a failure, cause unknown to us.
        ("R01", "other"),
    ],
)
def test_reason_shapes_map_to_their_code(reason, code):
    assert payment_failure_code(reason) == code
    assert code in PAYMENT_FAILURE_CODES


@pytest.mark.parametrize("reason", [None, ""])
def test_no_reason_has_no_code(reason):
    assert payment_failure_code(reason) is None
