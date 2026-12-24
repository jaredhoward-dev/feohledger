"""1099 e-filing adapter interface.

E-filing submits a batch of 1099-NEC / 1099-MISC forms for a tax year to a
filing partner, which in turn transmits to the IRS FIRE / IRIS system (and,
where the partner offers it, to the states + recipient copies). The IRS does
not expose a direct public filing API to non-transmitters, so every real
deployment goes through a partner (Tax1099 is the common one).

The adapter contract is deliberately small:

  - ``submit_batch`` takes the already-aggregated per-vendor form payloads
    plus a caller-supplied ``idempotency_key`` and returns a
    ``FilingBatchResult``. The key makes a retried submission safe — the
    adapter (and the partner, via the same key) must not double-file.
  - ``read_status`` asks the partner what became of a batch it took earlier
    without a final answer. It reads; it never files. A provider with no
    documented way to ask raises ``FilingStatusUnsupportedError``.
  - ``test_connection`` probes auth.

The ``mock`` adapter is the local-first default: it "accepts" every
well-formed batch and returns a deterministic confirmation number derived
from the idempotency key, so the whole flow runs with no cloud account and
re-submitting the same key returns the same confirmation. The ``tax1099``
adapter is a skeleton for the real partner.

PII discipline: form payloads carry TINs (the IRS requires them on the
form), but the adapter must never log them; the result object carries only
counts + confirmation, never a TIN.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Protocol

# Batch-level status.
BATCH_ACCEPTED = "accepted"  # partner accepted the batch for transmission
# The partner EXPLICITLY rejected the whole batch: nothing was filed. This is
# the only status that frees the idempotency key for another send (decisions
# §911), so an adapter returns it only when the partner's reply says so, never
# because the reply was empty, unfinished or not understood.
BATCH_REJECTED = "rejected"
BATCH_PARTIAL = "partial"  # some forms accepted, some rejected
# The partner took the batch and its outcome is not final or cannot be told
# from the reply. In force: the key is held and nothing is sent again.
BATCH_PENDING = "pending"

IN_FORCE_STATUSES = frozenset({BATCH_ACCEPTED, BATCH_PARTIAL, BATCH_PENDING})

#: ``FilingFormResult.reason_code`` of a form whose outcome the partner has
#: not given (or gave in a word the adapter does not know).
FORM_PENDING = "status_pending"


@dataclass(frozen=True)
class FilingFormPayload:
    """One 1099 form to file. Money is Decimal — never float."""

    vendor_id: str
    form_type: str  # "1099-NEC" | "1099-MISC"
    recipient_name: str
    recipient_tin: str  # required by the IRS on the form; never logged
    box_amount: Decimal  # the form's total — sum of `box_amounts` when present
    tax_year: int
    # Per-box detail behind `box_amount`, keyed by box code ("MISC-1", "MISC-6").
    # A 1099-MISC carrying both rent and medical payments is TWO boxes on ONE
    # form; transmitting only the total files the whole figure in whichever box
    # the partner defaults to. Empty means "no split available" (a hand-built
    # row, or a tenant with no mapping configured) — a consumer then files
    # `box_amount` against its own box of record, which is the prior behaviour.
    box_amounts: Mapping[str, Decimal] = field(default_factory=dict)


@dataclass(frozen=True)
class FilingFormResult:
    """Per-form outcome. References the vendor, never echoes the TIN."""

    vendor_id: str
    form_type: str
    accepted: bool
    reason_code: str | None = None
    # The partner holds the form and has not said accepted or rejected. Not
    # accepted, and NOT rejected either: it may yet be filed.
    pending: bool = False


@dataclass(frozen=True)
class FilingBatchResult:
    """Outcome of a batch submission."""

    status: str  # accepted | rejected | partial
    provider: str
    confirmation_number: str | None
    tax_year: int
    submitted_count: int
    accepted_count: int
    rejected_count: int
    forms: list[FilingFormResult] = field(default_factory=list)
    reason_code: str | None = None

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "provider": self.provider,
            "confirmation_number": self.confirmation_number,
            "tax_year": self.tax_year,
            "submitted_count": self.submitted_count,
            "accepted_count": self.accepted_count,
            "rejected_count": self.rejected_count,
            "reason_code": self.reason_code,
            "forms": [
                {
                    "vendor_id": f.vendor_id,
                    "form_type": f.form_type,
                    "accepted": f.accepted,
                    "reason_code": f.reason_code,
                    "pending": f.pending,
                }
                for f in self.forms
            ],
        }


class FilingStatusUnsupportedError(RuntimeError):
    """This provider has no confirmed way to read a submitted batch's status.
    Raised instead of a guessed answer (decisions §914)."""


@dataclass(frozen=True)
class SentForm:
    """One form a stored filing sent: who it was for, never the TIN."""

    vendor_id: str
    form_type: str


def _norm(value: object) -> str:
    return str(value or "").strip().lower()


def final_answer(
    answer: FilingBatchResult,
    *,
    confirmation_number: str | None,
    sent: list[SentForm],
    accepted_before: int = 0,
) -> FilingBatchResult | None:
    """The partner's final answer about a stored ``pending`` batch, or None
    while there is none: the only way such a filing leaves ``pending``
    (decisions §914).

    Final means the answer is about THIS batch and settles every form in it.
    Fails closed to None, which changes nothing:

    - the status word is not accepted / partial / rejected, or a form is open;
    - it carries a confirmation number other than the stored one;
    - it names a vendor or a form the batch did not send, or one twice;
    - ``accepted`` / ``partial`` without an answer for each form sent;
    - the word and the per-form answers disagree;
    - the batch is refused as a whole, with no word on each form, after the
      partner had already accepted some of them (``accepted_before``).

    ``rejected`` needs either no per-form answers (the partner refused the
    batch as a whole) or a rejection of every form. A stored confirmation
    number does not contradict it here, as it does on a submission reply
    (``status_to_store``): it was the receipt for a batch now refused.

    The returned forms carry OUR vendor ids and form type, and the counts are
    counted from them, so a reader never depends on how the partner echoes."""
    if answer.status not in (BATCH_ACCEPTED, BATCH_PARTIAL, BATCH_REJECTED):
        return None
    if not sent:
        # Which forms were sent is not on record, so nothing can be matched.
        return None
    if (
        answer.confirmation_number
        and confirmation_number
        and answer.confirmation_number != confirmation_number
    ):
        return None

    expected = {_norm(form.vendor_id): form for form in sent}
    matched: dict[str, FilingFormResult] = {}
    for form in answer.forms:
        key = _norm(form.vendor_id)
        ours = expected.get(key)
        if ours is None or key in matched or form.pending:
            return None
        if form.form_type and form.form_type != ours.form_type:
            return None
        matched[key] = FilingFormResult(
            vendor_id=ours.vendor_id,
            form_type=ours.form_type,
            accepted=form.accepted,
            reason_code=form.reason_code,
        )
    accepted = sum(1 for form in matched.values() if form.accepted)
    complete = len(matched) == len(expected)

    if answer.status == BATCH_REJECTED:
        if accepted or (matched and not complete) or (accepted_before and not matched):
            return None
    elif not complete or accepted == 0:
        return None
    elif (answer.status == BATCH_ACCEPTED) != (accepted == len(expected)):
        return None

    return FilingBatchResult(
        status=answer.status,
        provider=answer.provider,
        confirmation_number=confirmation_number or answer.confirmation_number,
        tax_year=answer.tax_year,
        submitted_count=len(expected),
        accepted_count=accepted,
        rejected_count=len(expected) - accepted,
        forms=list(matched.values()),
        reason_code=answer.reason_code,
    )


def status_to_store(result: FilingBatchResult) -> str:
    """The status a filing row takes for ``result``: the API layer's own check
    on an adapter's verdict, failing closed toward "in force" (decisions §911).

    ``rejected`` frees the key for another send, so it is stored only when
    nothing in the result contradicts it: no confirmation number, no accepted
    form, no form still pending. Anything else an adapter called rejected, and
    any status word this module does not define, is stored ``pending``."""
    if result.status in IN_FORCE_STATUSES:
        return result.status
    if (
        result.status == BATCH_REJECTED
        and not result.confirmation_number
        and result.accepted_count == 0
        and not any(f.accepted or f.pending for f in result.forms)
    ):
        return BATCH_REJECTED
    return BATCH_PENDING


class TaxFilingAdapter(Protocol):
    """The minimum contract every 1099 e-filing provider must satisfy."""

    provider_name: str

    async def submit_batch(
        self,
        *,
        tax_year: int,
        forms: list[FilingFormPayload],
        idempotency_key: str,
    ) -> FilingBatchResult:
        """Submit a year's 1099 forms. Must be idempotent on
        ``idempotency_key`` — a retried submission with the same key returns
        the same confirmation and does not double-file."""
        ...

    async def read_status(
        self,
        *,
        tax_year: int,
        confirmation_number: str | None,
        submission_reference: str,
        forms: list[SentForm],
    ) -> FilingBatchResult:
        """What became of a batch submitted earlier under
        ``submission_reference``. Read-only: never submits or re-submits.
        ``pending`` when the partner has not finished; a final status only on
        the partner's explicit word (the caller checks it, ``final_answer``). A
        batch the partner does not know is ``pending``, never ``rejected``: the
        account asked may not be the one it was sent from, and a rejection
        frees the key for a second filing.
        Raises ``FilingStatusUnsupportedError`` when the provider has no
        confirmed way to ask."""
        ...

    async def test_connection(self) -> bool:
        """Cheapest probe the provider supports. Returns True on success."""
        ...
