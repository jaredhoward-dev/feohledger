"""The invoice version a client saw, and the refusals that bind a write to it.

`InvoiceResponse.updated_at` is the version token: a client captures it with the
invoice it shows and echoes it back as `expected_updated_at`. The check always
runs against the row as read under `get_invoice_for_update`'s lock (or the bulk
path's `FOR UPDATE`), so a concurrent writer cannot land between the comparison
and the write it guards.

Two writes are bound this way:

- `PATCH /invoices/{id}` — an edit the client never saw is not overwritten
  (`INVOICE_STALE_EDIT`).
- Approval — `POST /invoices/{id}/approve` and the `approved` target of
  `POST /invoices/bulk/status`. An edit landing between an approver reading an
  invoice and clicking Approve would otherwise be approved unseen, for managers
  as well as clerks (`INVOICE_STALE_APPROVAL`; `docs/decisions.md` §263).

The token is optional on the wire, matching the PATCH precedent: the threat it
answers is an honest approver signing figures they were not shown, and every
first-party client (the web modal and bulk bar, the mobile app) sends it. A
caller who could omit it already holds `invoice.approve` and could approve the
current version directly; the check adds nothing against them. The out-of-app
doors (email / Slack / Teams) carry no `updated_at` — their tokens bind the
facts the message displayed instead (`services/email_action_token.py`).
"""

from datetime import UTC, datetime

from fastapi import HTTPException

from app.api.refusals import coded_refusal
from app.models.invoice import Invoice

#: The optimistic-concurrency refusal on `PATCH /invoices/{id}`. A client
#: BRANCHES on it — the web invoice modal turns it into a reload prompt — so it
#: is keyed on this code, never on the sentence (`api/refusals.coded_refusal`).
INVOICE_STALE_EDIT = "invoice_stale_edit"

#: The same refusal on approval: the invoice changed after the approver loaded
#: it. Its own code, because the remedy differs — an edit is reapplied, an
#: approval is re-reviewed — and both clients state it in the reader's language.
INVOICE_STALE_APPROVAL = "invoice_stale_approval"

STALE_APPROVAL_MESSAGE = (
    "This invoice was changed after you loaded it. Reload it and review the "
    "current version before approving."
)


def matches_loaded_version(invoice: Invoice, expected: datetime) -> bool:
    """Whether `expected` (the client's echoed `updated_at`) is the row's current one.

    `invoice.updated_at` is always tz-aware (Postgres `timestamptz`); a naive
    client timestamp is read as UTC rather than raising on a naive/aware
    comparison — it is a token round-tripped from our own response, not
    user-authored input worth refusing over a missing `Z`.
    """
    if expected.tzinfo is None:
        expected = expected.replace(tzinfo=UTC)
    return expected == invoice.updated_at


class ApprovedVersion:
    """The version of the invoice one approve request signs.

    The client's token when it sent one, otherwise what the first attempt read
    under its lock. An approval with corrections can stop to ask outside with
    the row unlocked and then run again (decisions §994); whatever changed the
    invoice meanwhile, this approver has not seen, so the rerun is refused."""

    def __init__(self, expected: datetime | None) -> None:
        self._expected = expected

    def hold(self, invoice: Invoice) -> None:
        """409 unless ``invoice``, just read under its lock, is that version."""
        if self._expected is None:
            self._expected = invoice.updated_at
        elif not matches_loaded_version(invoice, self._expected):
            raise HTTPException(
                status_code=409,
                detail=coded_refusal(INVOICE_STALE_APPROVAL, STALE_APPROVAL_MESSAGE),
            )


class ReviewStateSeen:
    """The status and review round a door's first attempt acted on.

    ``/complete``, ``/resubmit`` and ``/recall-approval`` pick what they do from
    the invoice's status, and run again after an outside answer was awaited with
    the row unlocked (decisions §977). If someone else moved the invoice
    meanwhile, the same request would now do something else: a submit for review
    would push an approved bill to the ERP, or close it unpaid. The rerun is
    refused instead, as a stale edit."""

    def __init__(self) -> None:
        self._seen: tuple | None = None

    def hold(self, status, review_round: int) -> None:
        """409 when a rerun finds another status or round than the first attempt."""
        now = (status, review_round)
        if self._seen is None:
            self._seen = now
        elif self._seen != now:
            raise HTTPException(
                status_code=409,
                detail=coded_refusal(
                    INVOICE_STALE_EDIT,
                    "This invoice was modified while its checks ran, so nothing was done. "
                    "Reload it and look at the current version.",
                ),
            )
