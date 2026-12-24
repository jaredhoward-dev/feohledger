"""Tax1099 e-filing adapter — skeleton.

Tax1099 (Zenwork) is the common partner for programmatic 1099 e-filing: you
POST a batch of forms and it transmits to the IRS (FIRE/IRIS), files the
states, and mails/e-delivers recipient copies. Auth is an API key; the API
supports a submission-id / reference so a retried POST does not double-file.

API: https://www.tax1099.com/

This adapter ships as a working skeleton — the request shape and the
response→result mapping match the published API, but the live API key must
be set in ``Organization.settings.tax.filing.api_key`` before
``submit_batch`` will call out. Without a key it raises ``RuntimeError`` so
the orchestrator surfaces "filing provider unconfigured" rather than a false
``accepted`` (same pattern as the OXR FX + ComplyAdvantage skeletons).

Idempotency is delegated to the partner via the ``idempotency_key`` (sent as
the submission reference) AND enforced at our API layer (the filing batch
row keyed on the same idempotency key) — defence in depth against
double-filing. PII discipline: TINs are in the request body but never logged;
the result carries only counts + confirmation.

What counts as a rejection is narrow on purpose: see ``_result``. The reply
mapping has not been confirmed against the live partner.

``read_status`` always refuses. The partner's API reference
(https://developer.tax1099.com/) opens only to a signed-in developer account,
so no status endpoint or reply shape could be confirmed when this was written.
An invented one could move a filing on a reply that means something else, and
``rejected`` lets the batch be sent to the IRS again (decisions §914).
"""

from __future__ import annotations

import logging

import httpx

from app.services.tax_filing_adapters.base import (
    BATCH_ACCEPTED,
    BATCH_PARTIAL,
    BATCH_PENDING,
    BATCH_REJECTED,
    FORM_PENDING,
    FilingBatchResult,
    FilingFormPayload,
    FilingFormResult,
    FilingStatusUnsupportedError,
    SentForm,
)
from app.services.tax_filing_adapters.dispatcher import register_tax_filing_adapter

logger = logging.getLogger(__name__)

_BASE_URL = "https://api.tax1099.com"


@register_tax_filing_adapter("tax1099")
class Tax1099FilingAdapter:
    provider_name = "tax1099"

    def __init__(self, config: dict | None = None):
        cfg = config or {}
        self.api_key: str = cfg.get("api_key", "")
        self.timeout = float(cfg.get("timeout_seconds", 30.0))

    async def submit_batch(
        self,
        *,
        tax_year: int,
        forms: list[FilingFormPayload],
        idempotency_key: str,
    ) -> FilingBatchResult:
        if not self.api_key:
            raise RuntimeError("tax1099 filing adapter requires `api_key` in tax.filing config")
        if not forms:
            # Never sent: a reply to an empty batch says nothing about a form.
            raise ValueError("a 1099 batch with no forms is not sent to the partner")

        body = {
            "tax_year": tax_year,
            # The partner dedupes on this reference — same key, same filing.
            "submission_reference": idempotency_key,
            "forms": [
                {
                    "form_type": f.form_type,
                    "recipient_name": f.recipient_name,
                    "recipient_tin": f.recipient_tin,
                    "amount": str(f.box_amount),  # string-Decimal, never float
                    # The per-box split, when the calculation produced one. A
                    # MISC form with rent AND medical payments is two boxes;
                    # sending only the total files it all in one.
                    **(
                        {"boxes": {b: str(a) for b, a in f.box_amounts.items()}}
                        if f.box_amounts
                        else {}
                    ),
                    "external_id": f.vendor_id,
                }
                for f in forms
            ],
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Idempotency-Key": idempotency_key,
        }
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(
                f"{_BASE_URL}/efile/1099/batch", json=body, headers=headers
            )
            response.raise_for_status()
            payload = response.json()

        return self._result(payload, tax_year=tax_year, sent=len(forms))

    def _result(self, payload: object, *, tax_year: int, sent: int) -> FilingBatchResult:
        """Map a 2xx reply onto a ``FilingBatchResult``.

        Reply shape this skeleton reads (UNCONFIRMED against the live partner):
        {"status": "rejected" (optional, batch level), "error_code": "...",
         "confirmation_number": "...", "results": [
             {"external_id": "...", "form_type": "1099-NEC", "status": "accepted"},
             {"external_id": "...", "form_type": "1099-MISC", "status": "rejected",
              "error_code": "..."}, ...]}

        ``rejected`` frees the idempotency key for another send (decisions
        §911), so it is returned only on an EXPLICIT whole-batch rejection:
        the reply carries no confirmation number, no form is accepted or
        still open, and either the batch-level ``status`` is ``rejected`` or
        every form sent has its own ``rejected``. A reply that is empty,
        partial (fewer results than forms), asynchronous (``received``,
        ``queued``, any word but accepted/rejected) or self-contradictory is
        ``pending``: the partner has the batch, so the key stays held. The
        confirmation number is kept whatever the status.
        """
        reply = payload if isinstance(payload, dict) else {}
        confirmation = reply.get("confirmation_number") or None
        if confirmation is not None:
            confirmation = str(confirmation)
        batch_rejected = str(reply.get("status") or "").strip().lower() == "rejected"
        raw_results = reply.get("results")
        raw_results = raw_results if isinstance(raw_results, list) else []

        results: list[FilingFormResult] = []
        for r in raw_results:
            entry = r if isinstance(r, dict) else {}
            word = str(entry.get("status") or "").strip().lower()
            accepted = word == "accepted"
            rejected = word == "rejected"
            if accepted:
                reason = None
            elif rejected:
                reason = str(entry.get("error_code") or "rejected")
            else:
                reason = FORM_PENDING
            results.append(
                FilingFormResult(
                    vendor_id=str(entry.get("external_id", "")),
                    form_type=str(entry.get("form_type", "")),
                    accepted=accepted,
                    reason_code=reason,
                    pending=not accepted and not rejected,
                )
            )

        accepted_count = sum(1 for r in results if r.accepted)
        rejected_count = sum(1 for r in results if not r.accepted and not r.pending)
        open_count = len(results) - accepted_count - rejected_count
        every_form_answered = len(results) >= sent and open_count == 0
        every_form_rejected = bool(results) and every_form_answered and accepted_count == 0

        reason_code: str | None = None
        if (
            confirmation is None
            and accepted_count == 0
            and open_count == 0
            and (batch_rejected or every_form_rejected)
        ):
            status = BATCH_REJECTED
            reason_code = str(reply.get("error_code") or "") or (
                "batch_rejected" if batch_rejected else "all_forms_rejected"
            )
        elif batch_rejected or not every_form_answered or accepted_count == 0:
            # Not final, not complete, or it contradicts itself (a batch
            # "rejected" with a confirmation number or an accepted form; every
            # form rejected under a confirmation number).
            status = BATCH_PENDING
            reason_code = "outcome_not_final"
        elif rejected_count == 0:
            status = BATCH_ACCEPTED
        else:
            status = BATCH_PARTIAL

        return FilingBatchResult(
            status=status,
            provider=self.provider_name,
            confirmation_number=confirmation,
            tax_year=tax_year,
            submitted_count=max(sent, len(results)),
            accepted_count=accepted_count,
            rejected_count=rejected_count,
            forms=results,
            reason_code=reason_code,
        )

    async def read_status(
        self,
        *,
        tax_year: int,
        confirmation_number: str | None,
        submission_reference: str,
        forms: list[SentForm],
    ) -> FilingBatchResult:
        raise FilingStatusUnsupportedError("tax1099: no confirmed way to read a batch's status")

    async def test_connection(self) -> bool:
        if not self.api_key:
            return False
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.get(
                    f"{_BASE_URL}/account/ping",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                )
                response.raise_for_status()
        except Exception:  # noqa: BLE001
            return False
        return True
