"""ERP integration service — push approved invoices to an external ERP system."""

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.invoice import Invoice, InvoiceLineItem, InvoiceStatus
from app.models.vendor import Vendor
from app.models.workflow import WorkflowInstance
from app.services.audit_dispatch import dispatch_audit
from app.services.erp_adapters import (
    InvoicePayload,
    LineItemPayload,
    get_erp_adapter,
)
from app.services.erp_adapters.base import (
    ACCOUNT_NOT_LINKED,
    NOT_CONNECTED,
    POSTED_TOTAL_MISMATCH,
)
from app.services.erp_adapters.bill_allocation import DUPLICATE_DOCUMENT_NUMBER
from app.services.erp_adapters.deep_links import erp_document_url
from app.services.erp_bill_confirm import (
    CONFIRMED_BILL_KEY,
    LAST_REFUSAL_CODE_KEY,
    WITHDRAWN_OTHER_BILL,
    WITHDRAWN_TOTAL_CHANGED,
    audit_withdrawal,
    confirmed_bill_id,
    take_confirmation,
    withdraw_confirmation,
)
from app.services.erp_export_gate import erp_export_refusal
from app.services.erp_link_realm import (
    bill_realm,
    connection_realm,
    legacy_links_trusted,
    names_company,
)
from app.services.erp_status_sync import status_sync_active
from app.services.gl_chart import resolve_erp_account_ids
from app.services.vendor_erp_links import vendor_erp_ids
from app.services.workflow_engine import (
    complete_workflow,
    ensure_workflow_instance,
    get_invoice_for_update,
    get_workflow_instance,
    transition_invoice,
)

logger = logging.getLogger(__name__)

MAX_RETRIES = 3
BASE_DELAY_SECONDS = 2

#: ``WorkflowInstance.state_data`` key holding an ERP background job an earlier
#: attempt queued but could not confirm (``ErpPostResult.pending_job_id``).
PENDING_JOB_KEY = "erp_pending_job_id"

#: ``WorkflowInstance.state_data`` key: the invoice dates (ISO) earlier attempts
#: of this push sent, newest last, until one succeeds. An adapter whose
#: duplicate lookup narrows by date (Blackbaud FE NXT) searches each of them as
#: well as the current one, so a bill an earlier attempt may have created is
#: still found after someone edits the invoice date (decisions §322). Only an
#: attempt that may have reached the ERP keeps its date: one that states it
#: left nothing (``ErpPostResult.not_posted``) gives its slot back, so refusals
#: never crowd out the date of a bill that may exist. Never trimmed: dropping
#: the oldest would drop the likeliest real bill.
ATTEMPT_INVOICE_DATES_KEY = "erp_attempt_invoice_dates"

#: ``WorkflowInstance.state_data`` keys naming a bill a failed attempt left in
#: the ERP: a ``posted_total_mismatch`` the adapter could not void, a
#: ``posted_total_unconfirmed`` bill, or any other failure that reports the
#: document it created. Without them the invoice sat at ``failed`` while a live
#: bill with the wrong total waited, unfindable, in the ERP. They are the ERP's
#: own ids — never the provider's response body. A later successful push clears
#: them (its ``erp_reference`` names the bill of record); a failure that reports
#: no document leaves them, since the earlier bill is still there.
#: The bill of record a confirmed push left (`state_data`): the ERP holds it.
ERP_REFERENCE_KEY = "erp_reference"
#: A deletion of the disconnected ERP company's data removed this invoice's
#: bill ids (``services/erp_data_purge``, decisions §1040). The bill may still
#: be in that company's books, so this alone keeps :func:`possibly_posted` true.
ERP_RECORD_DELETED_KEY = "erp_record_deleted"
#: Every company an attempt of this push was sent to: a failed one leaves its
#: orphan's ids with no ``erp_realm``, and their deletion needs the company.
ATTEMPT_REALMS_KEY = "erp_attempt_realms"
ORPHAN_DOCUMENT_ID_KEY = "erp_orphan_document_id"
ORPHAN_DOCUMENT_NUMBER_KEY = "erp_orphan_document_number"
_ORPHAN_KEYS = (ORPHAN_DOCUMENT_ID_KEY, ORPHAN_DOCUMENT_NUMBER_KEY)
#: True when the recorded orphan is a document this push itself created
#: (``ErpPostResult.erp_document_is_own``), not one an attempt found. Only then
#: is its id handed back as ``InvoicePayload.own_orphan_document_id``, so an
#: adapter may treat it as its own; a found document's id never is (§397).
ORPHAN_DOCUMENT_OWN_KEY = "erp_orphan_document_own"
#: With the flag: the adapter's digest of that document at creation
#: (``ErpPostResult.erp_document_fingerprint``), handed back so it can tell the
#: document is unchanged (``InvoicePayload.own_orphan_document_fingerprint``).
ORPHAN_DOCUMENT_FINGERPRINT_KEY = "erp_orphan_document_fingerprint"

#: ``WorkflowInstance.state_data`` key: True once an attempt of this push
#: reached the adapter and did not come back with a success, so the ERP may
#: hold the bill even though we recorded a failure; False after a success.
#: Fail-closed on purpose: from here a refusal the adapter made before sending
#: anything (``vendor_not_linked``) cannot be told apart from one it made after
#: the create went through (a QuickBooks read-back that lost its connection
#: returns ``not_connected``; a Xero read-back raises it), so every non-success
#: counts — unless the adapter states the attempt left nothing
#: (``ErpPostResult.not_posted``: QuickBooks' create refused outright, as for
#: closed books), and then only if no earlier attempt was already unknown.
#: It is committed as True BEFORE the adapter call, so a worker that dies
#: mid-call (a Lambda timeout, which SQS redelivers) leaves it True.
#: Read through :func:`possibly_posted`, which is what a later refusal reports.
OUTCOME_UNKNOWN_KEY = "erp_outcome_unknown"

#: ``WorkflowInstance.state_data`` key beside :data:`OUTCOME_UNKNOWN_KEY`: an
#: ISO time no earlier than the end of the latest attempt whose outcome is
#: unknown. Handed to the adapter as ``InvoicePayload.outcome_unknown_since``,
#: so one whose duplicate lookup reads a synced copy (Merge.dev) can wait for a
#: sync after it (decisions §405). Written when an attempt comes back unknown
#: or raises (its end), kept when an attempt sent nothing, dropped on a
#: success. Only such a write is final (:data:`OUTCOME_UNKNOWN_AT_FINAL_KEY`).
OUTCOME_UNKNOWN_AT_KEY = "erp_outcome_unknown_at"

#: True once :data:`OUTCOME_UNKNOWN_AT_KEY` names an attempt's END. The stamp
#: committed before the call is the attempt's start and is written False: an
#: attempt that dies before its failure is committed (a worker crash, a deploy
#: cancelling the task) leaves only that start, and a sync that began after
#: the start but before the create landed would vouch for a listing without
#: the bill (decisions §409). A stamp read back not final, like a row from
#: before the stamp existed, is replaced by the time it is read, which is
#: after the dead attempt, and pinned final.
OUTCOME_UNKNOWN_AT_FINAL_KEY = "erp_outcome_unknown_at_final"

#: ``WorkflowInstance.state_data`` key: an ISO time, the start of the latest
#: attempt that reached the point of calling the ERP adapter. Committed with
#: the pre-call write in :func:`_call_erp` and NEVER cleared, unlike
#: :data:`OUTCOME_UNKNOWN_AT_KEY`, which a clean ``not_posted`` failure drops.
#: The recovery sweep reads it to tell a push mid-backoff (an attempt began,
#: its job is sleeping before the next) from one whose job never ran; reading
#: the outcome stamp instead made a push between two attempts look stranded
#: with none made, and re-driving it ran a second send loop beside the first
#: (decisions §428, round-13 amendment).
ATTEMPT_STARTED_AT_KEY = "erp_attempt_started_at"

#: ``WorkflowInstance.state_data`` keys: the push's owner, an opaque token
#: naming the one job (a local task, or one SQS message and its redeliveries)
#: that runs this push, and when it claimed it. Written by
#: :func:`_claim_push` under the invoice row lock the §410 gate takes, in the
#: transaction that passes the gate; that transaction is still open when
#: :func:`_call_erp` commits the attempt stamp before the adapter call (only
#: database reads come between), so the claim is committed together with the
#: attempt, or with the retry counter or the failure, never alone. A second
#: job of the same push (the recovery sweep's re-drive beside a local job that
#: was merely slow to start, decisions §812) blocks on that lock, then reads
#: the claim and leaves the push; without it both passed the gate on status
#: alone and both reached ``adapter.post_invoice``. Cleared by
#: :func:`reset_erp_push_budget`, which every new push runs, so a claim is
#: always this push's.
PUSH_OWNER_KEY = "erp_push_owner"
PUSH_CLAIMED_AT_KEY = "erp_push_claimed_at"

#: The push refusal for an invoice due before it is dated (`api/refusals`).
INVOICE_DUE_BEFORE_DATE = "invoice_due_before_date"

#: The push refusal for a push that reached `sending_to_erp` with its retry
#: counter already spent (a redelivered job after the last attempt, or a re-drive
#: of one): nothing is attempted, and the invoice lands at `failed` where
#: `POST /{id}/retry-erp` gives it a fresh budget (decisions §428).
ERP_RETRIES_EXHAUSTED = "erp_retries_exhausted"

#: The push refusal for a push that sat at `sending_to_erp` with no attempt made
#: for longer than the recovery sweep re-drives (its lookback), or since before
#: the tenant's current ERP was configured: a person decides whether it still
#: belongs in that ERP, through `POST /{id}/retry-erp` (decisions §428).
ERP_PUSH_INTERRUPTED = "erp_push_interrupted"


def _refutes_confirmation(payload, result) -> bool:
    """Did the push refuse the bill a person confirmed (§587) at a figure
    this invoice no longer has (§588)? Xero and SYSPRO refuse it
    ``duplicate_document_number`` naming it in ``refused_document_id``;
    Business Central ``posted_total_mismatch`` naming it in
    ``erp_document_id`` (a total or currency it does not share, §597). The
    code alone is not enough: Business Central also answers
    ``duplicate_document_number`` for two bills under one number, which
    judges no bill's total (§597)."""
    if not payload.confirmed_bill_id:
        return False
    if result.refusal_code == DUPLICATE_DOCUMENT_NUMBER:
        named = result.refused_document_id
    elif result.refusal_code == POSTED_TOTAL_MISMATCH:
        named = result.erp_document_id
    else:
        return False
    return str(named or "").strip().lower() == str(payload.confirmed_bill_id).strip().lower()


def _outcome_unknown(state_data: dict | None) -> bool:
    """The recorded :data:`OUTCOME_UNKNOWN_KEY`, read fail-closed for a row
    written before the key existed: any failure it records may have been a
    timeout the ERP applied."""
    state = state_data or {}
    if OUTCOME_UNKNOWN_KEY in state:
        return bool(state[OUTCOME_UNKNOWN_KEY])
    return bool(state.get("last_error") or state.get("erp_retries"))


def _stamp_time(raw: object) -> datetime | None:
    """An :data:`OUTCOME_UNKNOWN_AT_KEY` value as an aware datetime, or None."""
    if not isinstance(raw, str):
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def recorded_unknown_since(state_data: dict | None) -> datetime | None:
    """The time a push's outcome has been unknown since, as recorded, read only:
    the final :data:`OUTCOME_UNKNOWN_AT_KEY` of a push whose outcome is unknown,
    else None. Unlike :func:`_call_erp` it pins nothing and never substitutes
    now: a read-only lookup (``erp_bill_void.lookup_payload``) with no final
    stamp has no time to show a synced listing current since, so the adapter
    must not read its empty listing as "none" (decisions §601)."""
    state = state_data or {}
    if not _outcome_unknown(state) or state.get(OUTCOME_UNKNOWN_AT_FINAL_KEY) is not True:
        return None
    return _stamp_time(state.get(OUTCOME_UNKNOWN_AT_KEY))


def _final_stamp(at: datetime) -> dict:
    """The state keys that record ``at`` as a final unknown-outcome stamp."""
    return {OUTCOME_UNKNOWN_AT_KEY: at.isoformat(), OUTCOME_UNKNOWN_AT_FINAL_KEY: True}


def possibly_posted(state_data: dict | None) -> bool:
    """May the ERP already hold a bill for this invoice?

    True when an earlier attempt's outcome is unknown, an ERP job it queued is
    unconfirmed (``PENDING_JOB_KEY``), it left a bill behind (the orphan keys),
    or an earlier push was confirmed (``erp_reference``). A refusal that stops
    the next attempt says so (decisions §286), because a bill already in the
    ERP is payable there whatever our gate decides.
    """
    state = state_data or {}
    return bool(
        _outcome_unknown(state)
        or state.get(PENDING_JOB_KEY)
        or any(state.get(key) for key in _ORPHAN_KEYS)
        or state.get(ERP_REFERENCE_KEY)
        or state.get(ERP_RECORD_DELETED_KEY)
    )


@dataclass(frozen=True)
class ErpRefs:
    """The ERP's own ids for what an invoice references, resolved once per push.

    ``vendor_erp_id`` is ``vendors.erp_vendor_id`` of ``invoice.vendor_id``;
    ``account_erp_ids`` maps a GL code to ``gl_accounts.erp_account_id`` in the
    invoice's own chart. A missing entry means "not linked" — the payload
    carries None and a direct adapter refuses it (``erp_adapters.base
    .VENDOR_NOT_LINKED`` / ``ACCOUNT_NOT_LINKED``). Never filled from a name.
    """

    vendor_erp_id: str | None = None
    account_erp_ids: dict[str, str] = field(default_factory=dict)


async def _resolve_erp_refs(
    db: AsyncSession,
    invoice: Invoice,
    line_items: list[InvoiceLineItem],
    erp_config: dict | None = None,
) -> ErpRefs:
    """Resolve the ERP ids :func:`_build_payload` puts on the payload.

    At most two queries whatever the line count: one for the vendor, one for
    every distinct GL code on the header and the lines together. The vendor is
    read through the invoice's resolved ``vendor_id`` link only — an invoice
    whose vendor was never matched has no ERP vendor, and the adapter refuses
    it rather than posting against ``vendor_name``. The accounts resolve
    against the invoice's own chart (shared ∪ its entity's —
    ``gl_chart.resolve_erp_account_ids``, the rule the extraction catalogue and
    the coding guards use).

    Both resolve only links made in the ERP company ``erp_config`` connects to
    (``services/erp_link_realm``, docs/decisions.md §284): QuickBooks numbers
    vendors and accounts per company, so a link carried over from the sandbox
    would otherwise post to whatever production calls the same id. A link from
    another company is "not linked" here, and the push refuses it.
    """
    realm = connection_realm(erp_config)
    trust_legacy = legacy_links_trusted(erp_config, realm)
    vendor_erp_id: str | None = None
    if invoice.vendor_id is not None:
        # The vendor's link in THIS company (services/vendor_erp_links): the
        # row's when it was made here, else one kept from an earlier connection
        # here. Never a link another ERP or company set (§284, §356).
        vendor = (
            await db.execute(
                select(Vendor.id, Vendor.erp_vendor_id, Vendor.erp_link_realm).where(
                    Vendor.id == invoice.vendor_id,
                    Vendor.organization_id == invoice.organization_id,
                )
            )
        ).one_or_none()
        if vendor is not None:
            ids = await vendor_erp_ids(
                db, invoice.organization_id, [vendor], realm=realm, trust_legacy=trust_legacy
            )
            vendor_erp_id = ids.get(vendor.id)
    codes = [invoice.gl_account, *(li.gl_account for li in line_items)]
    account_erp_ids = await resolve_erp_account_ids(
        db,
        invoice.organization_id,
        invoice.entity_id,
        codes,
        realm=realm,
        trust_legacy=trust_legacy,
    )
    return ErpRefs(vendor_erp_id=vendor_erp_id, account_erp_ids=account_erp_ids)


def _build_payload(
    invoice: Invoice, line_items: list[InvoiceLineItem], refs: ErpRefs | None = None
) -> InvoicePayload:
    """Convert an Invoice ORM object (+ its line items) to a normalized ERP payload.

    ``refs`` carries the ERP ids :func:`_resolve_erp_refs` looked up; without
    it every ERP reference is None (unlinked), which a direct adapter refuses.
    """
    from app.services.payment_runs import payable_currency_code

    refs = refs or ErpRefs()
    return InvoicePayload(
        correlation_id=str(invoice.correlation_id),
        invoice_number=invoice.invoice_number,
        vendor_name=invoice.vendor_name,
        amount=invoice.amount,
        # The export gate refused a blank or malformed code before this
        # (`erp_export_gate.CURRENCY_BLOCKS_ERP_EXPORT`); never substitute one.
        currency=payable_currency_code(invoice.currency),
        vendor_tax_id=invoice.vendor_tax_id,
        invoice_date=invoice.invoice_date,
        due_date=invoice.due_date,
        po_number=invoice.po_number,
        description=invoice.description,
        subtotal=invoice.subtotal,
        tax_amount=invoice.tax_amount,
        tax_rate=invoice.tax_rate,
        discount_amount=invoice.discount_amount,
        shipping_amount=invoice.shipping_amount,
        gl_account=invoice.gl_account,
        cost_center=invoice.cost_center,
        payment_terms=invoice.payment_terms,
        payment_method=invoice.payment_method,
        bill_to_address=invoice.bill_to_address,
        remit_to_address=invoice.remit_to_address,
        vendor_address=invoice.vendor_address,
        vendor_erp_id=refs.vendor_erp_id,
        gl_account_erp_id=refs.account_erp_ids.get(invoice.gl_account or ""),
        line_items=[
            LineItemPayload(
                # A hand-keyed / legacy row can have a NULL line_number; fall
                # back to its position in the (stable) query order rather than
                # drop it from the ERP payload.
                line_number=li.line_number if li.line_number is not None else idx + 1,
                item_code=li.item_code,
                description=li.description,
                quantity=li.quantity,
                unit_price=li.unit_price,
                tax=li.tax,
                total=li.total,
                gl_account=li.gl_account,
                gl_account_erp_id=refs.account_erp_ids.get(li.gl_account or ""),
            )
            for idx, li in enumerate(line_items)
        ],
    )


def _unlinked_accounts(
    invoice: Invoice, line_items: list[InvoiceLineItem], refs: ErpRefs
) -> list[str]:
    """The GL codes on the invoice that resolved to no ERP account id.

    What an ``account_not_linked`` refusal names, so the reader knows which
    account to sync or recode. Empty when the refusal was for a bill with no
    account at all (an uncoded line and no header account).

    The header account only counts when some line falls back to it — a bill
    with no lines, or a line with no account of its own (``bill_lines``). When
    every line carries its own code the header is posted nowhere, and naming
    it would send the reader to fix an account the bill never used.
    """
    codes = [li.gl_account for li in line_items]
    if not line_items or any(not li.gl_account for li in line_items):
        codes.append(invoice.gl_account)
    return sorted({c for c in codes if c and c not in refs.account_erp_ids})


def _result_refusal(
    result, invoice: Invoice, line_items: list[InvoiceLineItem], refs: ErpRefs
) -> dict | None:
    """The coded refusal an adapter's failed result carries, or None."""
    code = getattr(result, "refusal_code", None)
    if not code:
        return None
    accounts = _unlinked_accounts(invoice, line_items, refs) if code == ACCOUNT_NOT_LINKED else None
    return erp_refusal_record(
        code,
        provider=getattr(result, "refusal_provider", None),
        accounts=accounts,
        extra=getattr(result, "refusal_params", None),
    )


async def _fetch_line_items(db: AsyncSession, invoice_id: uuid.UUID) -> list[InvoiceLineItem]:
    """Load an invoice's line items in stable order.

    A plain query rather than the `Invoice.line_items` relationship: the
    invoice object reaching `_call_erp` may come from a session/loop the
    relationship was never eagerly loaded on (e.g. the `erp_dispatch`
    background task's own session), and a lazy load there would raise
    `MissingGreenlet` instead of silently working.
    """
    result = await db.execute(
        select(InvoiceLineItem)
        .where(InvoiceLineItem.invoice_id == invoice_id)
        .order_by(InvoiceLineItem.line_number.asc().nulls_last(), InvoiceLineItem.id.asc())
    )
    return list(result.scalars().all())


# `send_to_erp` used to sit here: it transitioned `approved → sending_to_erp`
# and then ran the retry loop that now lives in `send_to_erp_internal`. Nothing
# in production reached it — `api/workflow.py` transitions the invoice itself
# and then dispatches, so `erp_dispatch` / `erp_lambda` both call the
# `_internal` variant. Two copies of one push path, and they had already
# diverged on the thing that matters: the reachable one had no retry at all, so
# a transient ERP 503 failed the invoice on the first attempt while this copy's
# 3-attempt backoff was what the tests asserted and `retry_erp`'s counter reset
# implied. The retry moved to the live function and this copy was deleted, so
# there is no longer a second push path to drift against.


async def retry_erp(
    db: AsyncSession,
    invoice: Invoice,
    *,
    actor_id: uuid.UUID | None = None,
    details: dict | None = None,
) -> None:
    """Prepare a failed ERP push for retry. Only valid if the invoice was
    previously approved.

    ``details``: fixed literals for the ``invoice.erp_retried`` row (the
    call-budget re-send sweep marks its retry, decisions §521).

    Resets the retry counter and transitions to sending_to_erp; the actual
    ERP call is the caller's job via `dispatch_erp` (which resolves the
    org's settings.erp and honours FEOH_ERP_MODE). Running it inline here
    would double-post — the route already dispatches after this returns —
    and would bypass both the org's adapter config and the lambda mode.
    """
    if not invoice.approved_by:
        from fastapi import HTTPException

        raise HTTPException(
            status_code=409,
            detail="Cannot retry ERP push — invoice was never approved",
        )

    # Reset the retry count. A NEW dict, never an in-place edit: `state_data` is
    # a plain JSONB column (no MutableDict), so mutating the loaded dict and
    # assigning the same object back leaves SQLAlchemy's history unchanged and
    # the reset is never written — the dispatched push then resumes from the
    # old, exhausted counter and fails without calling the ERP.
    #
    # Everything else is carried over on purpose. `PENDING_JOB_KEY` stays: an
    # ERP whose create is a background job (Blackbaud FE NXT) must poll the job
    # an earlier attempt queued before it queues another, or the retry posts a
    # second bill. The orphan-document keys stay: that bill is still in the ERP
    # until a successful push supersedes it.
    await reset_erp_push_budget(db, invoice.id)

    await transition_invoice(
        db,
        invoice,
        InvoiceStatus.sending_to_erp,
        actor_id=actor_id,
        action_name="invoice.erp_retried",
        details=details,
    )
    await db.commit()


async def reset_erp_push_budget(db: AsyncSession, invoice_id: uuid.UUID) -> None:
    """Give the push about to start a full retry budget (``erp_retries`` = 0).

    Every new push calls it, not only ``retry_erp``: a send from ``approved``
    inherits the counter the invoice's last push left, and a push that ended
    spent (three failures, then a recall and a re-approval, §374) would
    otherwise start with no attempts left and be failed at once as
    ``erp_retries_exhausted`` (decisions §428). Only the counter: the
    outcome-unknown flag, the pending job and the orphan keys describe what may
    already be in the ERP, and the next attempt must still read them. Also
    the last push's owner claim (:data:`PUSH_OWNER_KEY`, §812), which names a
    job, not anything in the ERP.

    An invoice stored without a workflow instance gets it here: the claim and
    the outcome of an attempt are recorded there and nowhere else, so without
    one a second job could not see the first (decisions §891).
    """
    instance = await get_workflow_instance(db, invoice_id)
    if instance is None and (invoice := await db.get(Invoice, invoice_id)) is not None:
        instance = await ensure_workflow_instance(db, invoice)
    if instance:
        # The last failure's refusal code describes that push only: a new one
        # drops it, so a failure that records none cannot inherit it (§587).
        state = {**(instance.state_data or {}), "erp_retries": 0}
        state.pop(LAST_REFUSAL_CODE_KEY, None)
        # The last push's owner ran that push only: this one's job claims
        # afresh at its gate (§812).
        state.pop(PUSH_OWNER_KEY, None)
        state.pop(PUSH_CLAIMED_AT_KEY, None)
        instance.state_data = state
        instance.state = "active"


class ErpPostFailedError(RuntimeError):
    """The adapter reported a failed post (``ErpPostResult.success`` False).

    Carries the ERP's ids for any bill the attempt left behind
    (``ErpPostResult.erp_document_id`` / ``erp_document_number``) so the
    failure can name it on the ``invoice.erp_failed`` audit row. The message is
    the adapter's PII-free ``ErpPostResult.message``.
    """

    def __init__(
        self,
        message: str,
        *,
        erp_document_id: str | None = None,
        erp_document_number: str | None = None,
        refusal: dict | None = None,
    ) -> None:
        super().__init__(message)
        self.erp_document_id = erp_document_id
        self.erp_document_number = erp_document_number
        #: ``{"code", "params"}`` when the adapter refused with a stable reason
        #: code (:func:`erp_refusal_record`) — what the browser localizes.
        self.refusal = refusal


class ErpPostRefusedError(ErpPostFailedError):
    """A non-retryable failure (``ErpPostResult.retryable`` False): a payload
    refused before calling the ERP, or a created bill whose booked total could
    not be confirmed as the approved amount. Never retried."""


def erp_refusal_record(
    code: str,
    *,
    provider: str | None = None,
    accounts: list[str] | None = None,
    extra: dict | None = None,
) -> dict:
    """The coded form of a push refusal, as ``invoice.erp_failed`` records it.

    ``{"code": <ERP_REFUSAL_CODES member>, "params": {...}}`` beside the English
    ``error`` — the shape every coded refusal in this app takes, so the invoice
    modal states it in the reader's language and says what to do
    (``frontend/src/lib/api/erpRefusals.ts``), falling back to ``error`` for a
    code it does not know. PII-free like ``error``: ``provider`` is the adapter's
    fixed literal and ``accounts`` are GL codes, which are tenant configuration.
    """
    # ``extra`` is the adapter's own PII-free params (``ErpPostResult.
    # refusal_params``: an ERP's numeric fault code, the GL codes it named).
    params: dict = dict(extra or {})
    if provider:
        params["provider"] = provider
    if accounts is not None:
        params["accounts"] = accounts
    return {"code": code, "params": params}


def _refusal_details(exc: BaseException) -> dict:
    """``{"refusal": ...}`` for the failure audit row, or empty for an uncoded one."""
    from app.services.erp_oauth import ErpNotConnectedError, ErpTokenRefreshError

    refusal = getattr(exc, "refusal", None)
    if refusal is None and isinstance(exc, ErpNotConnectedError):
        if not isinstance(exc, ErpTokenRefreshError):
            refusal = erp_refusal_record(NOT_CONNECTED)
    return {"refusal": refusal} if refusal else {}


def _orphan_details(exc: BaseException | None, state_data: dict | None) -> dict:
    """The ERP ids of a bill a failed push left behind, for the audit row.

    The failing attempt's own report first; else what an earlier attempt of
    this push persisted on the instance. Empty when no bill is known.
    """
    doc_id = getattr(exc, "erp_document_id", None)
    doc_number = getattr(exc, "erp_document_number", None)
    if not (doc_id or doc_number):
        doc_id = (state_data or {}).get(ORPHAN_DOCUMENT_ID_KEY)
        doc_number = (state_data or {}).get(ORPHAN_DOCUMENT_NUMBER_KEY)
    details: dict[str, str] = {}
    if doc_id:
        details["erp_document_id"] = doc_id
    if doc_number:
        details["erp_document_number"] = doc_number
    return details


def _possibly_posted_details(instance: WorkflowInstance | None) -> dict:
    """``{"possibly_posted": True}`` for the failure audit row when the ERP may
    already hold this bill (:func:`possibly_posted`), so whoever reads why the
    push failed knows to look in the ERP before anyone pays or re-posts it.
    Empty otherwise, and with no workflow instance to read."""
    if instance is not None and possibly_posted(instance.state_data):
        return {"possibly_posted": True}
    return {}


def _attempt_dates(state: dict) -> list[date]:
    """:data:`ATTEMPT_INVOICE_DATES_KEY` as dates (an unreadable entry is skipped)."""
    out: list[date] = []
    for raw in state.get(ATTEMPT_INVOICE_DATES_KEY) or []:
        try:
            out.append(date.fromisoformat(str(raw)))
        except ValueError:
            continue
    return out


def apply_recorded_attempts(payload, state_data: dict | None) -> list[date]:
    """Hand the adapter what earlier attempts of this push recorded: the ERP
    job one queued but never saw finish (``payload.pending_job_id``) and the
    other invoice dates they were sent with (``payload.prior_invoice_dates``).

    The one place both are read, for the push (:func:`_call_erp`) and for the
    read-only orphan-bill lookup (``erp_bill_void.lookup_payload``) alike, so
    the lookup searches the same dates and checks the same job the push's own
    idempotency check would: a date-narrowed search (Blackbaud FE NXT, the
    Sage windows) still finds a bill posted under a since-edited date, and
    Blackbaud refuses to answer "none" past a job it never saw finish
    (decisions §603). Reads only; returns the recorded dates (unreadable
    entries skipped) so the push can append the current one."""
    state = state_data or {}
    attempt_dates = _attempt_dates(state)
    payload.pending_job_id = state.get(PENDING_JOB_KEY)
    payload.prior_invoice_dates = [d for d in attempt_dates if d != payload.invoice_date]
    return attempt_dates


def _is_final(exc: BaseException) -> bool:
    """Would a re-send fail the same way? Then the push is not retried."""
    from app.services.erp_oauth import ErpNotConnectedError, ErpTokenRefreshError

    if isinstance(exc, ErpPostRefusedError):
        return True
    return isinstance(exc, ErpNotConnectedError) and not isinstance(exc, ErpTokenRefreshError)


async def send_to_erp_internal(
    db: AsyncSession,
    invoice: Invoice,
    *,
    actor_id: uuid.UUID | None = None,
    erp_config: dict | None = None,
    owner: str | None = None,
) -> None:
    """Run the ERP call, with bounded retries, for an invoice at `sending_to_erp`.

    ``owner`` names the job running the push (:data:`PUSH_OWNER_KEY`): the
    Lambda handler passes its SQS message's token, so a redelivery of the
    message is the same owner; a local job passes none and gets a fresh one.
    Only one owner ever reaches the adapter for a push (decisions §812).

    Any other status (a redelivered job for a push that already landed or
    failed, or whose approval was since recalled) is left exactly as it is: no
    adapter call, no transition, no audit row, one warning log line, and a
    normal return so the job is done rather than retried (decisions §410).

    This is the ONLY path that pushes an invoice to an ERP —
    `api/workflow.py` → `dispatch_erp` → `erp_dispatch` / `erp_lambda` all land
    here. It used to be a single `try/except` that sent a transient 503 or
    timeout straight to `InvoiceStatus.failed`, while a second, unreachable
    copy of this function carried the 3-attempt exponential backoff that the
    tests, `retry_erp`'s counter reset, and the docs all describe. The retry
    semantics were tested but not shipped, and the divergence was invisible
    precisely because nothing in production reached the copy that had them.

    Retrying is safe to do here rather than only by hand: `_call_erp` sends the
    invoice's `correlation_id` as the adapter's idempotency key, so a retry
    after a timeout that the ERP actually applied returns the existing
    document rather than posting a second one.

    The transaction is closed before each sleep, so the wait does not hold a
    pooled connection open — `erp_dispatch` builds a `pool_size=1` engine per
    send, and sleeping with the connection checked out would pin a worker slot
    for the whole backoff instead of just the call.
    """
    owner = owner or uuid.uuid4().hex
    instance = await get_workflow_instance(db, invoice.id)
    state_data = (instance.state_data if instance else None) or {}
    # Resume from whatever the last attempt recorded, so a manual
    # `POST /{id}/retry-erp` (which resets the counter to 0) gets a full budget
    # while an in-flight sequence is not restarted from scratch.
    retry_count = state_data.get("erp_retries", 0)
    if not isinstance(retry_count, int) or retry_count < 0:
        # Unreadable: spend nothing on a guess, fail closed as spent below.
        retry_count = MAX_RETRIES

    if retry_count >= MAX_RETRIES:
        # No attempt left: a redelivered job after the last attempt, or a
        # re-drive of a push whose budget was already spent. Making none and
        # returning left the invoice at `sending_to_erp` with nothing on its
        # trail and nothing that would ever move it. It is a final failure,
        # stated as one, so `POST /{id}/retry-erp` can give it a fresh budget
        # (decisions §428). Still only from `sending_to_erp` (§410).
        if not await _push_gate_open(db, invoice):
            return
        await _fail_push(
            db,
            invoice,
            instance,
            actor_id=actor_id,
            error=f"ERP push not attempted: {ERP_RETRIES_EXHAUSTED}",
            retries=retry_count,
            refusal_code=ERP_RETRIES_EXHAUSTED,
        )
        await db.commit()
        return

    for attempt in range(retry_count, MAX_RETRIES):
        # Only an invoice still at `sending_to_erp` is pushed (decisions §410).
        # The dispatchers hand over whatever row they find, and a redelivered
        # job can arrive after the push it repeats has already landed, failed,
        # or been followed by a recall of the approval, so a bill would be
        # posted for an invoice that is in review again. Asked before EVERY
        # attempt, under the row lock and from the committed row (the
        # dispatchers' sessions do not expire on commit), because each backoff
        # releases the lock and a concurrent push may finish meanwhile.
        if not await _push_gate_open(db, invoice):
            return
        # Still under the gate's row lock: another job of this push (a
        # re-drive beside a slow local job) is never a second sender (§812).
        if not await _claim_push(db, invoice, instance, owner):
            return
        posted = _PostOutcome()
        # Set once the success path has re-checked the claim and applied its
        # held writes: a raise after that (a transition) is unwound, not
        # written over them (§815).
        adopted = False
        lost_ref: str | None = None
        push_error: Exception | None = None
        try:
            erp_ref = await _call_erp(db, invoice, erp_config, instance=instance, outcome=posted)
            # `_call_erp` committed the attempt stamp before the adapter call,
            # which released the gate's lock: the outcome is written from the
            # committed row, re-locked, never from this job's memory of it.
            # Its in-memory writes (the bill on the invoice, the new state,
            # built from the state read BEFORE the call) are held back until
            # the push is known to be still this job's: flushed first, they
            # would write this job's own claim back over another's, and pass
            # the check that reads it (§812, amended in review).
            # With no commit since the gate (no instance to stamp), the gate's
            # lock is still held and nothing can have moved the push.
            if posted.released_lock:
                held_document = (invoice.erp_document_id, invoice.erp_document_url)
                held_state = instance.state_data if instance is not None else None
                db.expire(invoice, ["erp_document_id", "erp_document_url"])
                if instance is not None:
                    db.expire(instance, ["state_data"])
                if not await _still_own_push(db, invoice, instance, owner):
                    # Recorded outside this `try`: a raise while recording
                    # it is not the push's failure, which would roll back the
                    # merged bill, its audit row and its exception (§812).
                    lost_ref = erp_ref
                else:
                    invoice.erp_document_id, invoice.erp_document_url = held_document
                    if instance is not None:
                        instance.state_data = _rebase_held_state(
                            held_state, instance.state_data, posted
                        )
        except Exception as exc:  # noqa: BLE001 — re-raised just below, into the failure path
            push_error = exc
        if lost_ref is not None:
            await _record_post_after_lost_claim(
                db, invoice, instance, lost_ref, posted, actor_id=actor_id
            )
            return
        try:
            if push_error is not None:
                raise push_error
            adopted = True
            if posted.withdrawal is not None:
                await audit_withdrawal(db, invoice, posted.withdrawal)

            await transition_invoice(
                db,
                invoice,
                InvoiceStatus.sent_to_erp,
                actor_id=actor_id,
                action_name="invoice.erp_confirmed",
                details={"erp_reference": erp_ref},
            )
            if status_sync_active(erp_config):
                # The ERP reports this bill's payment status back to us
                # (webhooks + the reconciliation sweep), and our payments are
                # written back to it, so the bill stays PAYABLE here: a bill
                # paid in the ERP reaches `paid` through the ERP-paid path and
                # leaves the payment queue (decisions §295).
                await transition_invoice(
                    db,
                    invoice,
                    InvoiceStatus.posted_in_erp,
                    actor_id=actor_id,
                    action_name="invoice.erp_status_posted_in_erp",
                    details={"erp_reference": erp_ref, "erp_status": "confirmed_by_push"},
                )
            else:
                # Nothing would ever tell us the ERP paid this bill, so it is
                # the ERP's to pay: leaving it payable here invites a double
                # payment.
                await transition_invoice(
                    db,
                    invoice,
                    InvoiceStatus.done,
                    actor_id=actor_id,
                    action_name="invoice.completed",
                )

            if instance:
                instance.state_data = {
                    **(instance.state_data or {}),
                    "erp_reference": erp_ref,
                    "erp_retries": attempt + 1,
                }
                await complete_workflow(db, instance, action="erp_confirmed")

            await db.commit()
            return

        except Exception as exc:
            # A raise after the outcome was adopted is not the push's failure:
            # the ERP holds the bill. Rolled back to the committed row with
            # only that bill merged in, it is retried or failed from there, so
            # the next attempt adopts the bill and re-runs the transitions
            # rather than leaving a half-landed success (§815).
            unwound = False
            if adopted:
                if not await _unwind_adopted_push(
                    db, invoice, instance, owner, posted, erp_ref, exc, actor_id=actor_id
                ):
                    return
                # Written from here as a failure that names the bill it left,
                # so the `invoice.erp_failed` row says where to look even with
                # no workflow instance to hold the orphan. The raise is named
                # by its type alone, as the unwind's log line names it: its
                # text (a DBAPIError's SQL and parameters) would reach
                # `last_error`, the append-only audit row and the UI.
                unwound = True
                exc = ErpPostFailedError(
                    f"ERP push posted but did not land: {type(exc).__name__}",
                    erp_document_id=posted.document_id,
                    erp_document_number=posted.document_number,
                )
            # As on success: once `_call_erp` committed before the adapter
            # call, the failure is written only if the push is still this
            # job's, from the re-locked row. On a lost claim nothing of the
            # failure's state, transition or retry is written: only the bill
            # it reported, merged in, and the job stops (§812, amended again).
            # A failure before that commit still holds the gate's lock and an
            # uncommitted claim, and is written as before.
            elif posted.released_lock and instance is not None:
                held_state = instance.state_data
                db.expire(instance, ["state_data"])
                if not await _still_own_push(db, invoice, instance, owner):
                    await _record_failure_after_lost_claim(db, invoice, instance, posted)
                    return
                instance.state_data = _rebase_held_state(held_state, instance.state_data, posted)
                if posted.withdrawal is not None:
                    await audit_withdrawal(db, invoice, posted.withdrawal)
            # A pre-flight refusal (vendor or account not linked to the ERP) or
            # an OAuth ERP with no usable connection fails at once: neither
            # changes on a re-send. A provider outage while refreshing a token
            # (ErpTokenRefreshError) is transient and keeps the backoff.
            if attempt + 1 < MAX_RETRIES and not _is_final(exc):
                if instance:
                    instance.state_data = {
                        **(instance.state_data or {}),
                        "erp_retries": attempt + 1,
                        "last_error": str(exc),
                    }
                # Commit unconditionally, even with no instance to write: it is
                # what returns this session's connection to the pool for the
                # duration of the backoff.
                await db.commit()
                await asyncio.sleep(BASE_DELAY_SECONDS * (2**attempt))
            else:
                await transition_invoice(
                    db,
                    invoice,
                    InvoiceStatus.failed,
                    actor_id=actor_id,
                    action_name="invoice.erp_failed",
                    details={
                        "error": str(exc),
                        "retries": attempt + 1,
                        **_refusal_details(exc),
                        **_orphan_details(exc, instance.state_data if instance else None),
                        **(
                            {"possibly_posted": True}
                            if unwound
                            else _possibly_posted_details(instance)
                        ),
                    },
                )
                if instance:
                    instance.state = "failed"
                    instance.state_data = {
                        **(instance.state_data or {}),
                        "erp_retries": attempt + 1,
                        "last_error": str(exc),
                        # What the bill confirmation's verdict reads (§587).
                        LAST_REFUSAL_CODE_KEY: (_refusal_details(exc).get("refusal") or {}).get(
                            "code"
                        ),
                    }
                await db.commit()
                return


async def _push_gate_open(db: AsyncSession, invoice: Invoice) -> bool:
    """The §410 gate: True, holding the row lock, when the invoice is still at
    `sending_to_erp`. Otherwise one warning, a rollback, and False: the job is
    done and nothing about the invoice is the push's to change."""
    current = await _locked_push_status(db, invoice)
    if current is InvoiceStatus.sending_to_erp:
        return True
    # Logged before the rollback that releases the lock: a rollback expires
    # every loaded attribute, `invoice.id` included.
    logger.warning(
        "ERP push skipped: invoice %s is at %s, not sending_to_erp",
        invoice.id,
        current.value if current is not None else "missing",
    )
    await db.rollback()
    return False


async def _claim_push(
    db: AsyncSession,
    invoice: Invoice,
    instance: WorkflowInstance | None,
    owner: str,
) -> bool:
    """Claim the push for ``owner``, under the row lock :func:`_push_gate_open`
    holds; False (one warning, a rollback) when another job owns it.

    The instance is re-read from the committed row first: the gate's lock is
    on the invoice, and every writer of a push's ``state_data`` (this, the
    recovery sweep's re-drive claim, ``_fail_push``) takes that lock, so the
    read is current. It also stops this job's later write from replaying a
    stale copy over the sweep's claim (§805).

    The claim is written, not committed: ``_call_erp`` commits it with the
    attempt stamp, before the adapter call, in this same transaction (only
    database reads come between), and a failure before that commits it with
    the retry counter or the failure. A claim is never on the row without
    the progress the recovery sweep reads, so the sweep needs no lease for it:
    a job that dies before that commit leaves no claim and is re-driven as
    before; one that dies after is an attempt, left inside the lookback and
    then failed (§428). No instance: nowhere to record a claim, and nothing
    recorded either by ``_call_erp`` (the sweep fails such a push rather than
    re-driving it, §805)."""
    if instance is None:
        return True
    await db.refresh(instance, attribute_names=["state_data"])
    state = instance.state_data or {}
    holder = state.get(PUSH_OWNER_KEY)
    if holder == owner:
        return True
    if holder is not None:
        # Another job of this push holds it (an unreadable holder counts: never
        # a second sender on a claim that cannot be read). Logged before the
        # rollback expires the row.
        logger.warning(
            "ERP push skipped: invoice %s is already being pushed by another job", invoice.id
        )
        await db.rollback()
        return False
    instance.state_data = {
        **state,
        PUSH_OWNER_KEY: owner,
        PUSH_CLAIMED_AT_KEY: datetime.now(UTC).isoformat(),
    }
    return True


async def _still_own_push(
    db: AsyncSession,
    invoice: Invoice,
    instance: WorkflowInstance | None,
    owner: str,
) -> bool:
    """After the adapter call: re-lock the row and check this job still owns
    a push at `sending_to_erp` (§812). Every writer that moves a claimed push
    off `sending_to_erp` checks the claim first, so this holds unless one
    bypassed it; then the outcome is not written over whatever that writer
    left (a `failed` a person may already have retried, a new job's claim).

    Read with autoflush off: nothing this job holds in memory may reach the
    row before the answer is known. That also keeps the lock order: the
    invoice row is locked first, the instance only read (§581)."""
    with db.no_autoflush:
        if await _locked_push_status(db, invoice) is not InvoiceStatus.sending_to_erp:
            return False
        if instance is None:
            return True
        await db.refresh(instance, attribute_names=["state_data"])
        return (instance.state_data or {}).get(PUSH_OWNER_KEY) == owner


#: Every key that records a bill an attempt left behind.
_ORPHAN_RECORD_KEYS = (*_ORPHAN_KEYS, ORPHAN_DOCUMENT_OWN_KEY, ORPHAN_DOCUMENT_FINGERPRINT_KEY)


def _rebase_held_state(held: dict | None, committed: dict | None, posted: "_PostOutcome") -> dict:
    """The held state to write once the push is known to be still this job's,
    rebased onto the committed row :func:`_still_own_push` just re-read.

    The held state was built from the row as it stood before the adapter
    call. Another job that lost this push meanwhile may have merged the bill
    it posted into the row as the orphan (:func:`_record_post_after_lost_claim`,
    :func:`_record_failure_after_lost_claim`); written back as held, that
    record would be gone, and the next attempt would find the bill as someone
    else's instead of adopting it. So when the committed orphan record differs
    from the one this job committed before its call, the committed one is
    kept, unless this attempt's own result replaces it: a success (its bill is
    the bill of record) or a failure that named a bill (§812, amended a
    fourth time)."""
    out = dict(held or {})
    replaces = posted.success or bool(posted.document_id or posted.document_number)
    if replaces or posted.precall_state is None:
        return out
    committed = committed or {}
    before = {k: posted.precall_state.get(k) for k in _ORPHAN_RECORD_KEYS}
    now = {k: committed.get(k) for k in _ORPHAN_RECORD_KEYS}
    if before == now:
        return out
    for key in _ORPHAN_RECORD_KEYS:
        if key in committed:
            out[key] = committed[key]
        else:
            out.pop(key, None)
    return out


@dataclass
class _PostOutcome:
    """What the adapter said of a post, success or failure, for the caller
    that may have to record the bill without adopting the outcome
    (:func:`_record_post_after_lost_claim`, :func:`_record_failure_after_lost_claim`)."""

    document_id: str | None = None
    document_number: str | None = None
    #: The ERP's link to a successful post's bill, as written onto the
    #: invoice row; restored with the id when an unwind keeps it there (§815).
    document_url: str | None = None
    fingerprint: object = None
    #: Set once ``_call_erp`` committed before the adapter call, releasing the
    #: gate's row lock: only then can another writer have moved the push.
    released_lock: bool = False
    #: The adapter said it created the bill itself (``erp_document_is_own``),
    #: success or failure: a success that adopted a bill it found or one a
    #: person confirmed did not, and that bill is never recorded as ours.
    document_is_own: bool = False
    #: The ``state_data`` committed before the adapter call, for
    #: :func:`_rebase_held_state`.
    precall_state: dict | None = None
    #: The adapter answered success.
    success: bool = False
    #: A failure the ERP answered outright: nothing was posted.
    not_posted: bool = False
    #: ``(document_id, reason)`` of a confirmation the held state dropped
    #: (``erp_bill_confirm.take_confirmation``): audited only once the state
    #: is applied.
    withdrawal: tuple[str, str] | None = None


#: The exception a bill posted after its push was lost raises (§812).
LOST_CLAIM_EXCEPTION_TYPE = "payment_reconciliation"


async def _record_post_after_lost_claim(
    db: AsyncSession,
    invoice: Invoice,
    instance: WorkflowInstance | None,
    erp_ref: str,
    posted: _PostOutcome,
    *,
    actor_id: uuid.UUID | None,
    audit_keys: tuple[object, object] | None = None,
) -> None:
    """The adapter posted, but the push was no longer this job's when it
    returned (§812), or it posted, the job adopted it, something after that
    raised and the unwind found the claim gone (§815). The status is left as
    the other writer set it, and so is everything in the committed state but
    what describes this bill:

    - the bill is merged in as this invoice's own orphan (``ORPHAN_*``), so
      the invoice reads as possibly posted and the next attempt adopts it
      rather than posting a second; the outcome-unknown flag stays as the
      other writer committed it (set True only when the adapter named no
      bill at all, so nothing else would say one may exist);
    - an audit row and an error log name the reference;
    - a payment-blocking ``payment_reconciliation`` exception names the bill
      to a person before anyone pays or retries, unless the committed state
      already records this very bill as the invoice's. Opened in a savepoint:
      if it raises, the rest is still committed and the raise propagates.

    Called outside the push's failure handling, so a raise here is never
    taken for the push's own failure (which would roll all of it back).

    With no workflow instance (only an unwound push, §815: one with no
    instance never releases the gate's lock before adopting) the bill id goes
    onto the invoice row when that holds none, where the recall's and the
    delete's refusals read it.

    An invoice deleted meanwhile is not touched: the audit row and the error
    log are all that is left to find the bill by. ``audit_keys`` (its
    correlation id and organization id) are for that case after a rollback,
    which expired them with nothing left to reload them from."""
    invoice_id = _invoice_id(invoice)
    logger.error(
        "ERP push posted for invoice %s after it stopped owning the push; reference %s",
        invoice_id,
        erp_ref,
    )
    with db.no_autoflush:
        status = await _locked_push_status(db, invoice)
    details: dict = {"erp_reference": erp_ref, "status": status.value if status else None}
    if status is None:
        details["invoice_deleted"] = True
        correlation_id, organization_id = audit_keys or (
            invoice.correlation_id,
            invoice.organization_id,
        )
        await dispatch_audit(
            db,
            correlation_id=correlation_id,
            organization_id=organization_id,
            actor_id=actor_id,
            action="invoice.erp_posted_after_lost_claim",
            entity_type="invoice",
            entity_id=invoice_id,
            details=details,
        )
        await db.commit()
        return

    already_recorded = False
    if instance is not None:
        await db.refresh(instance, attribute_names=["state_data"])
        state = dict(instance.state_data or {})
        # As :func:`_already_landed` reads a landed commit: the committed
        # ``erp_reference`` names this bill (its id, or the number a
        # number-only success adopts), never ``UNKNOWN``. Read at any status,
        # so a landed push whose invoice moved on to payment does not have its
        # own bill re-filed as an orphan and flagged.
        already_recorded = (
            bool(posted.document_id)
            and (
                state.get("erp_reference") == posted.document_id
                or invoice.erp_document_id == posted.document_id
            )
        ) or _names_this_bill(state.get("erp_reference"), erp_ref)
        if not already_recorded:
            if posted.document_id:
                state[ORPHAN_DOCUMENT_ID_KEY] = posted.document_id
                state[ORPHAN_DOCUMENT_NUMBER_KEY] = posted.document_number
                # Ours only when the adapter said it created it: a found or
                # confirmed bill marked ours would skip the shared-key
                # refusal next time (§572, §587).
                if posted.document_is_own:
                    state[ORPHAN_DOCUMENT_OWN_KEY] = True
                    state[ORPHAN_DOCUMENT_FINGERPRINT_KEY] = posted.fingerprint
                else:
                    state.pop(ORPHAN_DOCUMENT_OWN_KEY, None)
                    state.pop(ORPHAN_DOCUMENT_FINGERPRINT_KEY, None)
            elif posted.document_number:
                state[ORPHAN_DOCUMENT_NUMBER_KEY] = posted.document_number
            elif not _outcome_unknown(state):
                state[OUTCOME_UNKNOWN_KEY] = True
                state.update(_final_stamp(datetime.now(UTC)))
            instance.state_data = state
    else:
        already_recorded = bool(posted.document_id) and (
            invoice.erp_document_id == posted.document_id
        )
        if posted.document_id and not invoice.erp_document_id:
            invoice.erp_document_id = posted.document_id
            invoice.erp_document_url = posted.document_url

    await dispatch_audit(
        db,
        correlation_id=invoice.correlation_id,
        organization_id=invoice.organization_id,
        actor_id=actor_id,
        action="invoice.erp_posted_after_lost_claim",
        entity_type="invoice",
        entity_id=invoice_id,
        details=details,
    )
    if not already_recorded:
        await _open_lost_claim_exception(db, invoice, erp_ref)
    await db.commit()


async def _open_lost_claim_exception(db: AsyncSession, invoice: Invoice, erp_ref: str) -> None:
    """Open the payment-blocking exception naming a bill a push left in the ERP
    after it lost its claim (§812), so a person sees it before paying or
    retrying, whichever recorder merged the bill."""
    from app.services.exception_service import create_exception
    from app.services.invoice_warning_catalog import exception_finding

    finding = exception_finding("erp_posted_after_lost_claim", erpRef=str(erp_ref))
    # In a savepoint: if opening the exception raises, the bill merged in
    # above and its audit row are still committed (they are what the next
    # attempt and a person read), and the raise reaches the job's caller.
    try:
        async with db.begin_nested():
            await create_exception(
                db,
                exception_type=LOST_CLAIM_EXCEPTION_TYPE,
                severity="error",
                invoice=invoice,
                organization_id=invoice.organization_id,
                description=finding["message"],
                description_code=finding.get("code"),
                description_params=finding.get("params"),
                raised_by_user_id=None,
            )
    except Exception as exc:
        logger.error(
            "Could not open the lost-claim exception for invoice %s (%s); reference %s",
            invoice.id,
            type(exc).__name__,
            erp_ref,
        )
        await db.commit()
        raise


async def _record_failure_after_lost_claim(
    db: AsyncSession,
    invoice: Invoice,
    instance: WorkflowInstance,
    posted: _PostOutcome,
) -> None:
    """The adapter call failed, but the push was no longer this job's when it
    returned (§812, amended again in review). No transition, retry counter,
    error or refusal is written over what the other writer committed; only
    what the outcome says of a bill the ERP may now hold is merged in
    (:func:`_merge_reported_bill`), as :func:`_record_post_after_lost_claim`
    does for a success, and a bill id merged opens the lost-claim exception.

    The row lock :func:`_still_own_push` took is held; this commits or rolls
    back. An invoice deleted meanwhile is left alone."""
    logger.warning(
        "ERP push failed for invoice %s after it stopped owning the push", _invoice_id(invoice)
    )
    with db.no_autoflush:
        if await _locked_push_status(db, invoice) is None:
            await db.rollback()
            return
        await db.refresh(instance, attribute_names=["state_data"])
    state = dict(instance.state_data or {})
    if not _merge_reported_bill(state, posted):
        await db.rollback()
        return
    instance.state_data = state
    if posted.document_id and state.get(ORPHAN_DOCUMENT_ID_KEY) == posted.document_id:
        # A bill a lost failure names is in front of a person too, not only in
        # the orphan slot an owner's later failure can replace (§812).
        await _open_lost_claim_exception(db, invoice, posted.document_number or posted.document_id)
    await db.commit()


def _merge_reported_bill(state: dict, posted: _PostOutcome) -> bool:
    """Merge into ``state`` (the committed row's, re-read) what an attempt's
    outcome says of a bill the ERP may now hold, the way ``_call_erp``'s
    failure records it; True when ``state`` changed.

    - a bill it named, as the orphan (its own only when the adapter said it
      created it: a found or confirmed bill marked ours would skip the
      shared-key refusal next time, §572, §587), unless the state already
      names that bill;
    - a number alone, as the orphan number;
    - no bill named and no outright refusal (the adapter raised, or the ERP
      may have acted): the outcome-unknown flag, unless already set.

    Shared by a failed job that lost its claim
    (:func:`_record_failure_after_lost_claim`) and one whose adopted success
    raised before it landed and still owns the push
    (:func:`_unwind_adopted_push`)."""
    if posted.document_id:
        if posted.document_id in (state.get(ORPHAN_DOCUMENT_ID_KEY), state.get("erp_reference")):
            return False
        state[ORPHAN_DOCUMENT_ID_KEY] = posted.document_id
        state[ORPHAN_DOCUMENT_NUMBER_KEY] = posted.document_number
        if posted.document_is_own:
            state[ORPHAN_DOCUMENT_OWN_KEY] = True
            state[ORPHAN_DOCUMENT_FINGERPRINT_KEY] = posted.fingerprint
        else:
            state.pop(ORPHAN_DOCUMENT_OWN_KEY, None)
            state.pop(ORPHAN_DOCUMENT_FINGERPRINT_KEY, None)
        return True
    if posted.document_number:
        if state.get(ORPHAN_DOCUMENT_NUMBER_KEY) == posted.document_number:
            return False
        state[ORPHAN_DOCUMENT_NUMBER_KEY] = posted.document_number
        return True
    if not posted.not_posted and not _outcome_unknown(state):
        state[OUTCOME_UNKNOWN_KEY] = True
        state.update(_final_stamp(datetime.now(UTC)))
        return True
    return False


async def _unwind_adopted_push(
    db: AsyncSession,
    invoice: Invoice,
    instance: WorkflowInstance | None,
    owner: str,
    posted: _PostOutcome,
    erp_ref: str,
    exc: BaseException,
    *,
    actor_id: uuid.UUID | None,
) -> bool:
    """The adapter posted and the job adopted the outcome, then something
    after the adoption raised (a transition, ``complete_workflow``, the
    commit): the push did not fail, it did not land (§815).

    Written as a failure from where it stood, the retry branch committed the
    first transition (`sent_to_erp`) and the bill with the counter and error
    over them, and the next attempt's §410 gate then found the invoice off
    `sending_to_erp` and left it half-landed for good. So everything since
    the pre-call commit is rolled back (the adopted state, the bill pair on
    the invoice row, any transition, its audit row, a confirmation withdrawal
    and the outbound jobs queued on the session; in ``lambda`` audit mode the
    audit row was already sent to SQS and cannot be recalled), the row is
    re-locked and the claim re-read (:func:`_still_own_push`), and only what
    the success decided about bills is re-applied to the committed state: the
    bill, as the orphan the next attempt adopts and re-runs the transitions
    for, and the withdrawal of a person's confirmation of another bill
    (``posted.withdrawal``), with its audit row.

    True when the push is still this job's and the caller should write the
    ordinary retry or final failure from that state. False when it is not,
    and the job stops:

    - the committed row already records this bill as the invoice's
      (``erp_reference`` is ``erp_ref`` as an id or a number, never
      ``UNKNOWN``, or with no instance the invoice row carries its id at a
      landed status): the commit landed and only its answer was lost, so
      nothing is written;
    - otherwise it is a success posted after a lost claim, recorded as one
      (:func:`_record_post_after_lost_claim`: the bill merged in, an
      ``invoice.erp_posted_after_lost_claim`` row and the payment-blocking
      exception), instance or none."""
    invoice_id = _invoice_id(invoice)
    # Read before the rollback expires them: an invoice deleted meanwhile has
    # no row to reload them from, and its audit row still needs them.
    loaded = sa_inspect(invoice).dict
    audit_keys = (loaded.get("correlation_id"), loaded.get("organization_id"))
    logger.error(
        "ERP push for invoice %s posted but did not land (%s); reference %s kept for the "
        "next attempt",
        invoice_id,
        type(exc).__name__,
        erp_ref,
    )
    await db.rollback()
    if not await _still_own_push(db, invoice, instance, owner):
        if await _already_landed(db, invoice, instance, erp_ref, posted):
            logger.warning(
                "ERP push for invoice %s had landed; its commit's answer was lost", invoice_id
            )
            await db.rollback()
            return False
        await _record_post_after_lost_claim(
            db, invoice, instance, erp_ref, posted, actor_id=actor_id, audit_keys=audit_keys
        )
        return False
    if instance is None:
        # Nowhere to hold an orphan: the bill stays on the invoice row, where
        # the recall's refusal (`review.recall_refusal`) and the delete
        # refusal read it, so the figures are not reopened under a payable
        # bill, and the invoice still links to it. The next attempt's
        # idempotency key (`correlation_id`) finds it.
        if posted.document_id:
            invoice.erp_document_id = posted.document_id
            invoice.erp_document_url = posted.document_url
        return True
    # Every attribute, not only the state the claim check re-read: the
    # rollback expired them all, and the next attempt's success path reads
    # the instance's step and id (``complete_workflow``).
    with db.no_autoflush:
        await db.refresh(instance)
    state = dict(instance.state_data or {})
    changed = _merge_reported_bill(state, posted)
    if _outcome_unknown(state) and state.get(OUTCOME_UNKNOWN_AT_FINAL_KEY) is not True:
        # The attempt has ended and its bill was sent by now, as
        # ``_call_erp`` stamps a failure that names a bill (§409).
        state.update(_final_stamp(datetime.now(UTC)))
        changed = True
    if posted.withdrawal is not None and confirmed_bill_id(state) == posted.withdrawal[0]:
        # The success refuted a person's confirmation of another bill, and
        # the rollback restored it: left standing beside the bill this push
        # posted, the next attempt would be handed both, and the trail would
        # never say the confirmation went (§588). Only that confirmation: one
        # a person made of yet another bill meanwhile was never refuted.
        state, withdrawal = take_confirmation(state, reason=posted.withdrawal[1])
        if withdrawal is not None:
            changed = True
            await audit_withdrawal(db, invoice, withdrawal)
    if changed:
        instance.state_data = state
    return True


async def _already_landed(
    db: AsyncSession,
    invoice: Invoice,
    instance: WorkflowInstance | None,
    erp_ref: str,
    posted: _PostOutcome,
) -> bool:
    """After an unwind found the claim gone: did this push's own commit land,
    and only its answer fail (§815)? Read from the committed row, under the
    lock :func:`_still_own_push` holds and with autoflush off. With an
    instance, its committed ``erp_reference`` is this attempt's id or
    number; with none, the invoice row carries this bill's id at a status a
    landed push leaves. A success that named no bill (``UNKNOWN``) never
    counts: that reference says nothing of which bill, so another writer's
    ``UNKNOWN`` would hide this one; it is recorded as a lost claim's and
    flagged."""
    if not (posted.document_id or posted.document_number):
        return False
    # Absent when the row is gone: the rollback expired it and the re-lock
    # found nothing to reload it from.
    status = sa_inspect(invoice).dict.get("status")
    if status not in _LANDED_STATUSES:
        return False
    if instance is not None:
        with db.no_autoflush:
            await db.refresh(instance, attribute_names=["state_data"])
        return _names_this_bill((instance.state_data or {}).get("erp_reference"), erp_ref)
    return bool(posted.document_id) and invoice.erp_document_id == posted.document_id


def _names_this_bill(committed: object, erp_ref: str) -> bool:
    """Does a committed ``erp_reference`` name this push's bill? Only a named
    reference does: ``UNKNOWN`` says nothing of which bill (§815)."""
    return bool(erp_ref) and erp_ref != "UNKNOWN" and committed == erp_ref


#: Where a push that landed leaves the invoice, before anything after it.
_LANDED_STATUSES = frozenset(
    {InvoiceStatus.sent_to_erp, InvoiceStatus.posted_in_erp, InvoiceStatus.done}
)


async def _fail_push(
    db: AsyncSession,
    invoice: Invoice,
    instance: WorkflowInstance | None,
    *,
    actor_id: uuid.UUID | None,
    error: str,
    retries: int,
    refusal_code: str,
) -> None:
    """Land a push at `failed` without an attempt now, with a coded refusal.

    The refusal carries ``possibly_posted`` when an EARLIER attempt may have
    left the bill in the ERP (:func:`possibly_posted`), as the export gate's
    refusals do, so whoever retries looks there first; the audit row carries
    the flag and any known orphan as a failed attempt's does. The counter and
    every other state key are left as they are. The caller commits."""
    state = instance.state_data if instance is not None else None
    extra = {"possibly_posted": True} if possibly_posted(state) else None
    await transition_invoice(
        db,
        invoice,
        InvoiceStatus.failed,
        actor_id=actor_id,
        action_name="invoice.erp_failed",
        details={
            "error": error,
            "retries": retries,
            "refusal": erp_refusal_record(refusal_code, extra=extra),
            **_orphan_details(None, state),
            **_possibly_posted_details(instance),
        },
    )
    if instance is not None:
        instance.state = "failed"
        instance.state_data = {**(instance.state_data or {}), LAST_REFUSAL_CODE_KEY: refusal_code}


async def fail_interrupted_erp_send(db: AsyncSession, invoice_id: uuid.UUID) -> bool:
    """Land a push the recovery sweep will not re-drive at `failed` (§428).

    A push that has sat at `sending_to_erp` with no attempt for longer than the
    sweep's lookback, or since before the tenant's current ERP was configured,
    is not sent on nobody's say-so: the bill may have been keyed into the ERP
    by hand meanwhile, or the push was meant for a different ERP. At `failed`
    it is visible, coded ``erp_push_interrupted``, and `POST /{id}/retry-erp`
    takes it. Re-locked, and only moved from `sending_to_erp`. True when moved.
    """
    invoice = await get_invoice_for_update(db, invoice_id)
    if invoice.status is not InvoiceStatus.sending_to_erp:
        await db.rollback()
        return False
    instance = await get_workflow_instance(db, invoice_id)
    await _fail_push(
        db,
        invoice,
        instance,
        actor_id=None,
        error=f"ERP push interrupted: {ERP_PUSH_INTERRUPTED}",
        retries=((instance.state_data or {}).get("erp_retries", 0) if instance else 0),
        refusal_code=ERP_PUSH_INTERRUPTED,
    )
    await db.commit()
    return True


def _invoice_id(invoice: Invoice) -> uuid.UUID:
    """The invoice's id without loading it: a rollback expires every loaded
    attribute, ``id`` included, and reading an expired one is a lazy load,
    which an async session cannot do (§815's unwind reads it after one)."""
    identity = sa_inspect(invoice).identity
    return identity[0] if identity else invoice.id


async def _locked_push_status(db: AsyncSession, invoice: Invoice) -> InvoiceStatus | None:
    """The invoice's committed status, read under ``FOR UPDATE``; None if gone.

    ``populate_existing`` so the caller's in-memory ``Invoice`` (same session)
    is refreshed too: a dispatcher's session keeps attributes across commits.
    """
    result = await db.execute(
        select(Invoice)
        .where(Invoice.id == _invoice_id(invoice))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    row = result.scalar_one_or_none()
    return row.status if row is not None else None


#: The `invoice.erp_failed` reason when a push was committed at `sending_to_erp`
#: and then could not be handed to the dispatcher (an SQS send that raised).
ERP_DISPATCH_FAILED = "ERP send could not be queued"


async def fail_erp_send_not_dispatched(
    db: AsyncSession, invoice_id: uuid.UUID, *, actor_id: uuid.UUID | None
) -> None:
    """Land a committed `sending_to_erp` at `failed` when its dispatch raised.

    Nothing will ever run that push, and `POST /{id}/retry-erp` takes only
    `failed`, so leaving it at `sending_to_erp` would strand it. Re-locked here:
    the caller already committed, and the row is only moved if it is still
    where the caller left it.
    """
    invoice = await get_invoice_for_update(db, invoice_id)
    if invoice.status != InvoiceStatus.sending_to_erp:
        await db.rollback()
        return
    # An SQS send that raised may still have queued the message (a timeout
    # after SQS accepted it): a job that already claimed the push owns it.
    if await _claimed_by_another(db, invoice, await get_workflow_instance(db, invoice_id), None):
        return
    await transition_invoice(
        db,
        invoice,
        InvoiceStatus.failed,
        actor_id=actor_id,
        action_name="invoice.erp_failed",
        details={"error": ERP_DISPATCH_FAILED, "retries": 0},
    )
    await db.commit()


#: The `invoice.erp_failed` reason when the org's sealed ERP credentials could
#: not be opened (`services/provider_credentials`). A code, never the error text.
ERP_CREDENTIALS_UNAVAILABLE = "erp_credentials_unavailable"


async def fail_erp_send_without_credentials(
    db: AsyncSession,
    invoice: Invoice,
    *,
    actor_id: uuid.UUID | None,
    owner: str | None = None,
) -> None:
    """Land an in-flight send at `failed` because its credentials can't be opened.

    The dispatchers resolve the ERP block before any attempt. When the sealed
    secrets cannot be opened (KMS unreachable, a bad envelope) there is no config
    to send with — and falling back to `None` would select the MOCK adapter and
    report the invoice posted. So the invoice goes to `failed`, where it is
    visible and `POST /{id}/retry-erp` can re-drive it once the store is back.

    Only this job's own push is failed (decisions §812): the §410 gate under
    the row lock, then the claim. A push another job has claimed (the sweep's
    re-drive of a local job that was slow to unseal) is that job's, which may
    be inside ``adapter.post_invoice`` right now; failing it here let a person
    retry the `failed` invoice, the retry reset the claim, and a second job
    posted a second bill. ``owner`` is the Lambda message's token, so a
    redelivery of the claimant's own message still fails it.
    """
    if not await _push_gate_open(db, invoice):
        return
    instance = await get_workflow_instance(db, invoice.id)
    if await _claimed_by_another(db, invoice, instance, owner):
        return
    await transition_invoice(
        db,
        invoice,
        InvoiceStatus.failed,
        actor_id=actor_id,
        action_name="invoice.erp_failed",
        details={
            "error": ERP_CREDENTIALS_UNAVAILABLE,
            "retries": 0,
            "refusal": erp_refusal_record(ERP_CREDENTIALS_UNAVAILABLE),
        },
    )
    await db.commit()


async def _claimed_by_another(
    db: AsyncSession,
    invoice: Invoice,
    instance: WorkflowInstance | None,
    owner: str | None,
) -> bool:
    """Under the gate's row lock: does a job other than ``owner`` hold this
    push's claim (§812)? True after one warning and a rollback; the caller
    leaves the push alone. Read from the committed row, as :func:`_claim_push`
    reads it."""
    if instance is None:
        return False
    await db.refresh(instance, attribute_names=["state_data"])
    holder = (instance.state_data or {}).get(PUSH_OWNER_KEY)
    if holder is None or (owner is not None and holder == owner):
        return False
    logger.warning("ERP push left alone: invoice %s is being pushed by another job", invoice.id)
    await db.rollback()
    return True


async def _call_erp(
    db: AsyncSession,
    invoice: Invoice,
    erp_config: dict | None = None,
    *,
    instance: WorkflowInstance | None = None,
    outcome: _PostOutcome | None = None,
) -> str:
    """Send invoice to the configured ERP via the adapter pattern.

    Uses the invoice's correlation_id as an idempotency key.
    Returns an ERP reference ID on success, raises on failure.

    An ERP whose create is an asynchronous job (Blackbaud FE NXT) may report a
    job it queued but could not see finish (``result.pending_job_id``). It is
    kept on ``instance.state_data`` and handed back on the next attempt — a
    manual retry included — so the adapter checks that job before queueing a
    second one. A failure that reports the bill it left in the ERP has that
    bill's ids kept the same way (``ORPHAN_DOCUMENT_ID_KEY`` /
    ``ORPHAN_DOCUMENT_NUMBER_KEY``) and carried on the raised error; a success
    clears them. When the adapter says it created that bill itself
    (``erp_document_is_own``) that is kept too, and the id goes back to the
    adapter as ``payload.own_orphan_document_id``. The caller's commit persists all of it, except
    ``OUTCOME_UNKNOWN_KEY = True``, which is committed here before the call.
    """
    # Pin how much we know about earlier attempts before this one writes
    # `last_error`: a row from before `OUTCOME_UNKNOWN_KEY` is read once, from
    # what it records, and every later read takes the pinned value.
    state = (instance.state_data if instance is not None else None) or {}
    prior_unknown = _outcome_unknown(state)
    if instance is not None and OUTCOME_UNKNOWN_KEY not in state:
        state = {**state, OUTCOME_UNKNOWN_KEY: prior_unknown}
        instance.state_data = state
    # When that earlier outcome is unknown, the time it was unknown since. A
    # stamp that is not final (the start an attempt that died left behind), an
    # unreadable one, or none (a row from before the stamp existed) is
    # replaced by now, which is after that attempt too, and pinned final like
    # the flag, so a later read takes the same time (§405, §409).
    prior_unknown_at = (
        _stamp_time(state.get(OUTCOME_UNKNOWN_AT_KEY))
        if prior_unknown and state.get(OUTCOME_UNKNOWN_AT_FINAL_KEY) is True
        else None
    )
    if prior_unknown and prior_unknown_at is None:
        prior_unknown_at = datetime.now(UTC)
        state = {**state, **_final_stamp(prior_unknown_at)}
        if instance is not None:
            instance.state_data = state

    # Before anything reaches an adapter: a bill whose liability is in question
    # (an open duplicate or fraud flag) is never posted, because once it is in
    # the ERP it can be paid there, past our payment-run gate (decisions §286).
    # A retry after an attempt whose outcome is unknown may find the bill
    # already there, so the refusal says so rather than reading as "nothing
    # was posted". Nothing is looked up in the ERP from here: the gate refuses
    # before any adapter is built, and once a person clears the flag the next
    # push's own idempotency lookup finds that bill instead of posting another.
    # The same gate refuses an invoice FeohLedger is already paying (a live
    # payment or virtual card, decisions §309): posted now, the bill would be
    # payable from the ERP as well. Asked here as well as at the HTTP doors, so
    # a push queued before the run was staged is stopped at the last moment.
    # Last, a vendor the payment path will not pay (blocked, sanctions-held,
    # rejected) is not booked where it could be paid past our screening, and an
    # invoice with no payable currency is not booked as a bill in a guessed one.
    refused = await erp_export_refusal(db, invoice, possibly_posted=possibly_posted(state))
    if refused is not None:
        raise ErpPostRefusedError(refused.error, refusal=refused.refusal)
    # A bill due before it is dated is invalid in the ERP, whichever path made
    # the invoice; entry refuses the pair too (`api/refusals`). No adapter has
    # been built, so this attempt sent nothing.
    if invoice.invoice_date and invoice.due_date and invoice.due_date < invoice.invoice_date:
        raise ErpPostRefusedError(
            f"ERP post refused: {INVOICE_DUE_BEFORE_DATE}",
            refusal=erp_refusal_record(INVOICE_DUE_BEFORE_DATE),
        )

    config = erp_config or {"type": "mock", "integration_method": "direct"}

    adapter = get_erp_adapter(config)
    line_items = await _fetch_line_items(db, invoice.id)
    refs = await _resolve_erp_refs(db, invoice, line_items, config)
    payload = _build_payload(invoice, line_items, refs)
    # An adapter whose bill key is a supplier + number (Xero, Business Central,
    # SYSPRO, Merge.dev: `bill_lookup_key_shared`) must not adopt a
    # bill on a key another invoice shares: it may be that invoice's. One rule
    # with the orphan-bill lookup; no query for any other adapter (§572).
    from app.services.erp_bill_void import shared_lookup_keys

    payload.bill_key_shared = invoice.id in await shared_lookup_keys(db, {"erp": config}, [invoice])
    # A person's confirmation that the bill on that shared key is this
    # invoice's (§587): the adapter adopts that bill, and only that one.
    payload.confirmed_bill_id = confirmed_bill_id(state)
    payload.outcome_unknown_since = prior_unknown_at
    # Strictly `is True`: a row written before the key existed records no
    # proof the orphan was ours, and is read as not ours.
    if state.get(ORPHAN_DOCUMENT_OWN_KEY) is True:
        payload.own_orphan_document_id = state.get(ORPHAN_DOCUMENT_ID_KEY) or None
        payload.own_orphan_document_fingerprint = state.get(ORPHAN_DOCUMENT_FINGERPRINT_KEY)
    attempt_dates = apply_recorded_attempts(payload, state)
    dates_before = state.get(ATTEMPT_INVOICE_DATES_KEY)
    if payload.invoice_date is not None and payload.invoice_date not in attempt_dates:
        attempt_dates = [*attempt_dates, payload.invoice_date]
    if attempt_dates:
        # Recorded before the call, with the outcome-unknown flag: whatever this
        # attempt does, a later one searches the date it was sent with.
        state = {**state, ATTEMPT_INVOICE_DATES_KEY: [d.isoformat() for d in attempt_dates]}
    # Until the ERP answers, assume it may act on this request, and commit that
    # before the call: an exception out of the adapter reaches the caller's
    # failure path with it on the instance, and a worker that dies mid-call
    # leaves it in the row the redelivered attempt reads. The commit also ends
    # the transaction for the length of the HTTP call.
    if instance is not None:
        # The attempt's start, NOT final: if this attempt dies before its end
        # is committed, the next read restamps it (§409).
        attempt_started = datetime.now(UTC).isoformat()
        sent_to = bill_realm(config)
        if names_company(sent_to) and not sent_to.endswith(":"):  # an ERP with no company id
            realms = {*(state.get(ATTEMPT_REALMS_KEY) or []), sent_to}
            state = {**state, ATTEMPT_REALMS_KEY: sorted(realms)}
        precall_state = {
            **state,
            OUTCOME_UNKNOWN_KEY: True,
            OUTCOME_UNKNOWN_AT_KEY: attempt_started,
            OUTCOME_UNKNOWN_AT_FINAL_KEY: False,
            ATTEMPT_STARTED_AT_KEY: attempt_started,
        }
        instance.state_data = precall_state
        await db.commit()
        if outcome is not None:
            outcome.released_lock = True
            outcome.precall_state = precall_state
    try:
        result = await adapter.post_invoice(payload)
    except BaseException:
        if instance is not None:
            # Unknown since this attempt ended, as for an unknown result below.
            # In memory only: the caller's failure path commits it, and if it
            # never runs (a cancellation, a crash) the provisional start stays
            # and is restamped on the next read.
            instance.state_data = {
                **(instance.state_data or {}),
                **_final_stamp(datetime.now(UTC)),
            }
        raise
    reference = result.erp_document_id or result.erp_document_number or "UNKNOWN"

    if outcome is not None:
        # A failure's bill too: on a lost claim it is merged in as the orphan
        # the failure would have recorded (§812).
        outcome.document_id = result.erp_document_id or None
        outcome.document_number = result.erp_document_number or None
        outcome.fingerprint = result.erp_document_fingerprint
        # Only what the adapter says it created: a success that adopted a
        # bill it found or a person confirmed is not this push's own (§397).
        outcome.document_is_own = bool(result.erp_document_is_own)
        outcome.not_posted = not result.success and bool(result.not_posted)
        outcome.success = bool(result.success)
    if result.success:
        # The bill of record, on the invoice row so the invoice can link to it
        # (the UI reads neither state_data nor the audit row). Only the ERP's
        # own id: a number is not addressable and "UNKNOWN" names nothing. A
        # success with no id CLEARS the pair rather than keeping an earlier
        # one, which may name another ERP's bill if the org has switched.
        # Persisted by the caller's commit.
        invoice.erp_document_id = result.erp_document_id or None
        invoice.erp_document_url = erp_document_url(
            config, result.erp_document_id, company_code=result.erp_company_code
        )
        if outcome is not None:
            outcome.document_url = invoice.erp_document_url

    if instance is not None:
        new_state = dict(state)
        # `state` is from before the pre-call write: carry this attempt's start.
        new_state[ATTEMPT_STARTED_AT_KEY] = attempt_started
        # A refusal the ERP answered outright adds no uncertainty of its own,
        # but cannot clear an earlier attempt's: that one may have posted.
        # A retry that recognised the recorded orphan as its own draft and
        # DELETED it (confirmed, under its etag) removed the very document the
        # earlier attempt's uncertainty was about: its lookup had just found
        # nothing else under the bill's key, so nothing of this push stands
        # (decisions §854). Only for the id the orphan keys name.
        removed_orphan = bool(
            result.not_posted
            and state.get(ORPHAN_DOCUMENT_OWN_KEY) is True
            and state.get(ORPHAN_DOCUMENT_ID_KEY) in result.deleted_document_ids
        )
        new_state[OUTCOME_UNKNOWN_KEY] = not result.success and (
            (prior_unknown and not removed_orphan) or not result.not_posted
        )
        if not result.success and not result.not_posted:
            # Unknown since this attempt ended: whatever it created was sent by now.
            new_state.update(_final_stamp(datetime.now(UTC)))
        elif not new_state[OUTCOME_UNKNOWN_KEY]:
            new_state.pop(OUTCOME_UNKNOWN_AT_KEY, None)
            new_state.pop(OUTCOME_UNKNOWN_AT_FINAL_KEY, None)
        # else: this attempt sent nothing, so the earlier attempt's stamp stands.
        if result.success:
            # Recorded with the success itself, not only once the caller's
            # transitions commit: a failure between the two would otherwise
            # leave a confirmed bill reading as never posted.
            new_state["erp_reference"] = reference
            # The ERP company the bill lives in: an ERP's ids are per company,
            # so the status sync matches a bill id only within it (§295). The
            # mock's bills are its own company's (``MOCK_BILL_REALM``, §538).
            new_state["erp_realm"] = bill_realm(config)
        if result.pending_job_id != payload.pending_job_id:
            new_state[PENDING_JOB_KEY] = result.pending_job_id
        # A confirmation (§587) stands only until it is used or refuted: the
        # bill of record carries the claim from a success on, a success on
        # another bill refutes it, and a refusal of the confirmed bill at a
        # changed total means the person confirmed a figure this invoice no
        # longer has (decisions §588).
        if result.success or _refutes_confirmation(payload, result):
            used = result.success and result.erp_document_id == payload.confirmed_bill_id
            if used:
                new_state.pop(CONFIRMED_BILL_KEY, None)
            else:
                reason = WITHDRAWN_OTHER_BILL if result.success else WITHDRAWN_TOTAL_CHANGED
                if outcome is not None:
                    # Held with the state: the caller writes its audit row only
                    # if it applies the state, never on a lost claim (§812).
                    new_state, outcome.withdrawal = take_confirmation(new_state, reason=reason)
                else:
                    new_state = await withdraw_confirmation(db, invoice, new_state, reason=reason)
        if result.success:
            for key in (
                *_ORPHAN_KEYS,
                ORPHAN_DOCUMENT_OWN_KEY,
                ORPHAN_DOCUMENT_FINGERPRINT_KEY,
                ATTEMPT_REALMS_KEY,
                ATTEMPT_INVOICE_DATES_KEY,
            ):
                new_state.pop(key, None)
        elif result.not_posted:
            if removed_orphan:
                for key in (
                    *_ORPHAN_KEYS,
                    ORPHAN_DOCUMENT_OWN_KEY,
                    ORPHAN_DOCUMENT_FINGERPRINT_KEY,
                ):
                    new_state.pop(key, None)
            # This attempt left nothing in the ERP: its date names no bill.
            if dates_before is None:
                new_state.pop(ATTEMPT_INVOICE_DATES_KEY, None)
            else:
                new_state[ATTEMPT_INVOICE_DATES_KEY] = dates_before
        elif result.erp_document_id or result.erp_document_number:
            new_state[ORPHAN_DOCUMENT_ID_KEY] = result.erp_document_id
            new_state[ORPHAN_DOCUMENT_NUMBER_KEY] = result.erp_document_number
            # Written only as True: a document an attempt found, not made,
            # replaces the orphan AND drops any earlier claim to it.
            if result.erp_document_is_own and result.erp_document_id:
                new_state[ORPHAN_DOCUMENT_OWN_KEY] = True
                new_state[ORPHAN_DOCUMENT_FINGERPRINT_KEY] = result.erp_document_fingerprint
            else:
                new_state.pop(ORPHAN_DOCUMENT_OWN_KEY, None)
                new_state.pop(ORPHAN_DOCUMENT_FINGERPRINT_KEY, None)
        instance.state_data = new_state

    if not result.success:
        error = ErpPostFailedError if result.retryable else ErpPostRefusedError
        raise error(
            result.message or ("ERP post failed" if result.retryable else "ERP post refused"),
            erp_document_id=result.erp_document_id,
            erp_document_number=result.erp_document_number,
            refusal=_result_refusal(result, invoice, line_items, refs),
        )

    return reference
