"""Classify a payment's free-text ``failure_reason`` into a fixed code.

No imports from the app: the response schemas and the services both read it.
"""

# ── Why did a payment fail? (the code a client localises) ─────────────────
#
# `Payment.failure_reason` is the dispatcher's own record: a machine prefix,
# often followed by free text (an English compliance finding, an exception
# class, a provider's error code, the voiding user's name and note). That text
# is right for an operator reading the database and wrong for a screen in six
# locales — and some of it names people. So the screen reads a CODE from this
# fixed vocabulary, never the reason itself.
#
# First match wins; the order matters only where one prefix contains another.
# A reason nothing here recognises (a processor's own return code, a future
# adapter) is `other` — still a failure the page states, just without a
# specific cause, rather than a raw string.
PAYMENT_FAILURE_CODES: tuple[str, ...] = (
    "voided",
    "compliance_dismissed",
    "compliance_hold",
    "compliance_refusal",
    "amount_changed",
    "invoice_changed",
    "invoice_blocked",
    "vendor_not_active",
    "erp_bill",
    "pay_in_erp",
    "international",
    "not_configured",
    "payee_details_missing",
    "card",
    "duplicate_suppressed",
    "processor_no_answer",
    "processor_error",
    "internal_error",
    "other",
)

_FAILURE_PREFIX_CODES: tuple[tuple[str, str], ...] = (
    ("Voided by ", "voided"),
    ("compliance_dismissed", "compliance_dismissed"),
    ("compliance_hold", "compliance_hold"),
    ("compliance_refusal", "compliance_refusal"),
    ("compliance_provider_unconfigured", "not_configured"),
    ("net_amount_changed", "amount_changed"),
    ("discount_changed", "amount_changed"),
    ("applied_credit_mismatch", "amount_changed"),
    ("invoice_not_payable", "invoice_changed"),
    ("invoice_locked", "invoice_changed"),
    ("invoice_missing", "invoice_changed"),
    ("currency_unknown", "invoice_changed"),
    ("invoice_has_live_card", "invoice_changed"),
    ("invoice_blocked", "invoice_blocked"),
    ("vendor_not_active", "vendor_not_active"),
    ("erp_bill_pay_in_erp", "pay_in_erp"),
    ("erp_bill_", "erp_bill"),
    ("erp_void_in_progress", "erp_bill"),
    ("international_payment_error", "international"),
    ("fx_provider_unsupported", "international"),
    ("no_eligible_corridor", "international"),
    ("cards_not_enabled", "not_configured"),
    ("card_provider_not_configured", "not_configured"),
    ("card_", "card"),
    ("adapter_error:", "card"),
    ("method '", "payee_details_missing"),
    ("checkeeper_duplicate_suppressed", "duplicate_suppressed"),
    ("reconciler_max_age_exceeded", "processor_no_answer"),
    ("unexpected_error", "internal_error"),
    ("dispatch_db_error", "internal_error"),
    ("db_error_after_processor_call", "internal_error"),
    ("Modern Treasury", "processor_error"),
    ("Network error", "processor_error"),
    ("gateway_", "processor_error"),
)

_FAILURE_INFIX_CODES: tuple[tuple[str, str], ...] = (
    ("_not_configured", "not_configured"),
    ("_no_counterparty", "payee_details_missing"),
    ("_no_external_account", "payee_details_missing"),
    ("_no_destination_funding_source", "payee_details_missing"),
    ("_missing_mailing_address", "payee_details_missing"),
    ("_api_error", "processor_error"),
    ("_transport_error", "processor_error"),
    ("_idempotency_unavailable", "processor_error"),
)


def payment_failure_code(reason: str | None) -> str | None:
    """The `PAYMENT_FAILURE_CODES` member ``reason`` falls under, or ``None``
    when there is no reason at all. Never returns the reason itself."""
    if not reason:
        return None
    for prefix, code in _FAILURE_PREFIX_CODES:
        if reason.startswith(prefix):
            return code
    head = reason.split(":", 1)[0]
    for infix, code in _FAILURE_INFIX_CODES:
        if infix in head:
            return code
    return "other"
