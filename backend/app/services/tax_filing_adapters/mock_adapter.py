"""Mock 1099 e-filing adapter — deterministic, offline, idempotent.

The local-first default. It never transmits anything: it validates that
every form is well-formed (a recipient TIN + a positive box amount) and
returns an ``accepted`` (or ``partial``) batch with a confirmation number
derived deterministically from the idempotency key.

Determinism on the key is what makes the *endpoint* idempotent without a
real partner: re-submitting the same ``idempotency_key`` returns the same
confirmation number, so the API layer can persist "this batch was filed,
here's the confirmation" and a retry is a no-op rather than a double-file.

It carries no TIN into logs or the result — only counts + confirmation.

A rejection is explicit, as it must be for a real partner (decisions §911):
the mock answers ``rejected`` only when it turned away every form it was sent,
or when told to reject the batch (``config["simulate"] == "reject_batch"``).
``config["simulate"] == "async_ack"`` models a partner that takes the batch,
returns a confirmation number and no per-form results yet: ``pending``, in
force. An empty batch is refused outright; it is never "rejected".

``read_status`` answers for such a batch: every form accepted, unless
``config["simulate_status"]`` is ``pending`` (still no answer), ``partial`` (the
first form accepted, the rest turned away) or ``rejected`` (refused whole).
"""

from __future__ import annotations

import hashlib

from app.services.tax_filing_adapters.base import (
    BATCH_ACCEPTED,
    BATCH_PARTIAL,
    BATCH_PENDING,
    BATCH_REJECTED,
    FilingBatchResult,
    FilingFormPayload,
    FilingFormResult,
    SentForm,
)
from app.services.tax_filing_adapters.dispatcher import register_tax_filing_adapter
from app.services.tin_validation_adapters.format_rules import check_format

SIMULATE_REJECT_BATCH = "reject_batch"
SIMULATE_ASYNC_ACK = "async_ack"


def _confirmation_number(idempotency_key: str, tax_year: int) -> str:
    digest = hashlib.sha256(f"{tax_year}:{idempotency_key}".encode()).hexdigest()
    # Human-readable-ish confirmation: MOCK-<year>-<12 hex chars>.
    return f"MOCK-{tax_year}-{digest[:12].upper()}"


@register_tax_filing_adapter("mock")
class MockTaxFilingAdapter:
    provider_name = "mock"

    def __init__(self, config: dict | None = None):
        self.config = config or {}

    async def submit_batch(
        self,
        *,
        tax_year: int,
        forms: list[FilingFormPayload],
        idempotency_key: str,
    ) -> FilingBatchResult:
        if not forms:
            # Nothing was sent, so nothing was rejected: an empty reply must
            # not read as the explicit rejection that frees the key.
            raise ValueError("a 1099 batch with no forms is not sent to the partner")
        confirmation = _confirmation_number(idempotency_key, tax_year)
        simulate = self.config.get("simulate")
        if simulate == SIMULATE_REJECT_BATCH:
            return FilingBatchResult(
                status=BATCH_REJECTED,
                provider=self.provider_name,
                confirmation_number=None,
                tax_year=tax_year,
                submitted_count=len(forms),
                accepted_count=0,
                rejected_count=len(forms),
                forms=[],
                reason_code="batch_rejected",
            )
        if simulate == SIMULATE_ASYNC_ACK:
            return FilingBatchResult(
                status=BATCH_PENDING,
                provider=self.provider_name,
                confirmation_number=confirmation,
                tax_year=tax_year,
                submitted_count=len(forms),
                accepted_count=0,
                rejected_count=0,
                forms=[],
                reason_code="outcome_not_final",
            )

        results: list[FilingFormResult] = []
        for f in forms:
            reason = self._reject_reason(f)
            results.append(
                FilingFormResult(
                    vendor_id=f.vendor_id,
                    form_type=f.form_type,
                    accepted=reason is None,
                    reason_code=reason,
                )
            )

        accepted = sum(1 for r in results if r.accepted)
        rejected = len(results) - accepted
        if accepted == 0:
            # Every form sent was turned away, each with its reason: explicit.
            status = BATCH_REJECTED
        elif rejected == 0:
            status = BATCH_ACCEPTED
        else:
            status = BATCH_PARTIAL

        return FilingBatchResult(
            status=status,
            provider=self.provider_name,
            # Confirmation only when at least one form went through.
            confirmation_number=confirmation if accepted else None,
            tax_year=tax_year,
            submitted_count=len(results),
            accepted_count=accepted,
            rejected_count=rejected,
            forms=results,
            reason_code=None if accepted else "all_forms_rejected",
        )

    @staticmethod
    def _reject_reason(form: FilingFormPayload) -> str | None:
        if not check_format(form.recipient_tin).ok:
            return "tin_invalid"
        if form.box_amount <= 0:
            return "non_positive_amount"
        if not form.recipient_name.strip():
            return "missing_recipient_name"
        return None

    async def read_status(
        self,
        *,
        tax_year: int,
        confirmation_number: str | None,
        submission_reference: str,
        forms: list[SentForm],
    ) -> FilingBatchResult:
        status = self.config.get("simulate_status") or BATCH_ACCEPTED
        if status in (BATCH_PENDING, BATCH_REJECTED):
            results: list[FilingFormResult] = []
        else:
            results = [
                FilingFormResult(
                    vendor_id=f.vendor_id,
                    form_type=f.form_type,
                    accepted=status == BATCH_ACCEPTED or i == 0,
                    reason_code=None if status == BATCH_ACCEPTED or i == 0 else "form_rejected",
                )
                for i, f in enumerate(forms)
            ]
        accepted = sum(1 for r in results if r.accepted)
        return FilingBatchResult(
            status=status,
            provider=self.provider_name,
            confirmation_number=confirmation_number,
            tax_year=tax_year,
            submitted_count=len(forms),
            accepted_count=accepted,
            rejected_count=len(forms) if status == BATCH_REJECTED else len(results) - accepted,
            forms=results,
            reason_code={BATCH_PENDING: "outcome_not_final", BATCH_REJECTED: "batch_rejected"}.get(
                status
            ),
        )

    async def test_connection(self) -> bool:
        return True
