"""Voiding a flagged bill in the ERP, from the exception that flags it (decisions §539).

A ``duplicate`` or ``fraud_flag`` (``payment_gates.ERP_EXPORT_BLOCKING_EXCEPTION_TYPES``)
refuses the ERP push while it is open (§286), but such a flag can open AFTER the
bill is already in the ERP: a Positive Pay return, a fraud rule re-run on an
edit, a third copy entered later. Our payment run still refuses the invoice;
the ERP's own Bill Pay does not know. This module is the person's way to act on
that from the exception: void the bill there (``ErpAdapter.void_invoice``) and
walk the invoice back to ``approved``, where both gates still hold it until the
flag is decided. Never automatic — the flag may be false.

One rule (issue #575): :func:`void_refusal` is what the queue shows and what
the endpoint raises from before it calls anyone. Gated like a payment void
(``payment.void``), idempotent on a replay, audited append-only.

**Three steps, no row lock across the ERP (decisions §545).** The endpoint
used to hold the invoice, flag and workflow-instance locks across both ERP
calls, so a slow ERP stalled every other writer of that invoice for up to
~105 s. Now:

1. :func:`begin_void`, under the locks: every refusal that needs no ERP call,
   then a durable "void in progress" marker on ``invoices.erp_void_pending``
   (:func:`live_pending`), committed. While it is live a second click is
   refused (``erp_void_in_progress``) and the flag it names cannot be cleared
   (:func:`clear_refusal`), so every payment, card and push gate keeps holding
   the invoice by its existing open-flag predicate.
2. :func:`call_erp`, with no lock and no session: the read, and the void only
   on a positive one (§542).
3. Re-lock: :func:`finish_void` checks the marker is still this attempt's and
   the invoice still holds the same bill, then walks it to ``approved``;
   :func:`abandon_void` clears the marker after a refusal from step 2.

A crash between 1 and 3 leaves a marker no one finishes. It stops being live
after :data:`PENDING_STALE_AFTER_S` (well past the bound on step 2), and the
same endpoint then takes it over: the read finds the bill gone and converges
(§542), or open and voids it — what the person asked for. No sweep: a stale
marker fails closed (the flag stays open, so nothing pays the invoice), and
once stale it blocks nothing, the flag can be decided either way.

The invoice's own void (§595) has no flag, so step 1 also opens a
payment-blocking ``payment_reconciliation`` row (kind ``void_in_flight``) that
step 3 closes on every exit (decisions §611): after a crash that row, not the
stale marker, keeps every rail refusing the invoice until a person checks the
ERP or a retry finishes the void.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.exception import Exception as APException
from app.models.invoice import Invoice, InvoiceStatus
from app.services.exception_lifecycle import ACTIONABLE_STATUSES
from app.services.payment_gates import ERP_EXPORT_BLOCKING_EXCEPTION_TYPES

logger = logging.getLogger(__name__)

#: The statuses an invoice holds a confirmed bill in the ERP in and nothing
#: else holds it: from `payment_scheduled` on a FeohLedger payment does, and the
#: live-claim gate answers for it. `failed` with a possibly-posted bill has no
#: document id to void: the orphan section below names one first (§556).
VOIDABLE_STATUSES = frozenset({InvoiceStatus.sent_to_erp, InvoiceStatus.posted_in_erp})

#: `WorkflowInstance.state_data` key recording the void this module made:
#: ``{"document_id", "exception_id", "voided_at", "actor_id"}``. A replay finds
#: it and answers with it instead of calling the ERP a second time.
ERP_BILL_VOIDED_KEY = "erp_bill_voided"

#: The audit action on the exception row; the invoice's own transition row is
#: ``workflow_engine.ERP_VOID_ACTION``.
ACTION_EXCEPTION_ERP_BILL_VOIDED = "exception.erp_bill_voided"

#: The audit action when this attempt sent a void to the ERP but could not
#: record it here: its marker had been taken over, or the invoice had moved on
#: (decisions §550). The bill may be void in the ERP with nothing else here
#: saying so.
ACTION_EXCEPTION_ERP_BILL_VOID_ORPHANED = "exception.erp_bill_void_orphaned"

#: ``erp_report["kind"]`` of the payment-blocking row an orphaned void opens
#: when the invoice is payable here (decisions §550).
ERP_REPORT_VOID_ORPHANED = "void_orphaned"

#: Bounds, in seconds, on each ERP call of step 2 (decisions §542; since §545
#: no row lock is held across them, and §550 bounds the step as a whole). Each adapter's HTTP
#: client already times out per request (15–30 s); these bound the whole call,
#: which may make several requests (a token refresh, a read before a delete). A
#: read that runs out is ``erp_void_failed`` (nothing was written); a void that
#: runs out is ``erp_void_unconfirmed`` (the ERP may have voided it).
STATUS_READ_TIMEOUT_S = 30
VOID_CALL_TIMEOUT_S = 45

#: Seconds after which a void-in-progress marker no longer counts (decisions
#: §545). Step 2 as a whole is bounded at :data:`CALL_ERP_TIMEOUT_S`, so a
#: marker older than this belongs to an attempt that died between its commit
#: and its finish; the endpoint then takes it over.
PENDING_STALE_AFTER_S = 300

#: The bound on the WHOLE of step 2 (decisions §550): the credential unseal and
#: the adapter's construction as well as the read, the deleted-bill report and
#: the void. The per-call bounds above leave the unseal (a KMS call in a
#: worker thread) unbounded here, and an attempt that outran
#: :data:`PENDING_STALE_AFTER_S` could void a bill in the ERP after its marker
#: stopped holding the flag. Half the staleness window, so step 2 has always
#: given up long before its marker goes stale.
CALL_ERP_TIMEOUT_S = 150
assert CALL_ERP_TIMEOUT_S * 2 <= PENDING_STALE_AFTER_S

# ---------- the coded refusals (`api/refusals.coded_refusal`) ----------

#: The row is not an open/escalated `duplicate` / `fraud_flag` on an invoice.
ERP_VOID_NOT_FLAGGED = "erp_void_not_flagged"
#: The invoice holds no confirmed bill FeohLedger can name.
ERP_VOID_NO_BILL = "erp_void_no_bill"
#: A FeohLedger payment or virtual card is already paying it (`params.claim`).
ERP_VOID_CLAIMED = "erp_void_claimed"
#: The ERP reads the bill as paid or part-paid: voiding it would not undo that.
ERP_VOID_BILL_PAID = "erp_void_bill_paid"
#: The configured ERP adapter cannot void a bill.
ERP_VOID_UNSUPPORTED = "erp_void_unsupported"
#: The ERP answered that it did not void the bill.
ERP_VOID_REJECTED = "erp_void_rejected"
#: Before any write to the ERP, the call failed (network, credentials) or the
#: read did not say where the bill stands: nothing was changed.
ERP_VOID_FAILED = "erp_void_failed"
#: The void call itself failed or timed out: the ERP may have voided the bill.
#: A retry reads the bill first and, if it is gone, finishes the job (§542).
ERP_VOID_UNCONFIRMED = "erp_void_unconfirmed"
#: The ERP reads the bill as settled with no payment (a credit, a write-off).
ERP_VOID_BILL_SETTLED = "erp_void_bill_settled"
#: The connected ERP can void only a draft / pending-approval bill, and this one
#: is past that (`ErpAdapter.bill_void_scope`, §542).
ERP_VOID_DRAFT_ONLY = "erp_void_draft_only"
#: Another attempt to void this bill is calling the ERP right now (§545).
ERP_VOID_IN_PROGRESS = "erp_void_in_progress"
#: The adapter's lookup no longer names the bill the person chose to void: it
#: is gone, or it is not the one our push created (decisions §556).
ERP_VOID_NOT_FOUND = "erp_void_not_found"
#: The invoice's own void (decisions §595): the invoice no longer holds the bill
#: the person saw and named (a void already ran and a re-push created another).
#: The id in the request is the void's idempotency key, so a stale repeat can
#: never void a bill nobody chose.
ERP_VOID_BILL_CHANGED = "erp_void_bill_changed"

_MESSAGES = {
    ERP_VOID_NOT_FLAGGED: (
        "Only an open duplicate or fraud flag can void an invoice's bill from the "
        "exception queue. A bill nobody flagged is voided from the invoice itself."
    ),
    ERP_VOID_NO_BILL: "FeohLedger has no bill in the ERP for this invoice to void.",
    ERP_VOID_CLAIMED: (
        "FeohLedger is already paying this invoice. Void that payment or card first."
    ),
    ERP_VOID_BILL_PAID: (
        "The ERP shows this bill as paid or partly paid, so voiding it would not undo "
        "that. Reverse the payment in the ERP first."
    ),
    ERP_VOID_UNSUPPORTED: "The connected ERP can't void a bill from FeohLedger. Void it there.",
    ERP_VOID_REJECTED: "The ERP did not void the bill. Check it in the ERP.",
    ERP_VOID_FAILED: (
        "The ERP could not be reached, or did not say where the bill stands. Nothing "
        "was changed; try again."
    ),
    ERP_VOID_UNCONFIRMED: (
        "The ERP did not confirm the void. Check the bill in the ERP before retrying."
    ),
    ERP_VOID_BILL_SETTLED: (
        "The ERP shows nothing owing on this bill but no payment against it (a credit "
        "or a write-off). Check it in the ERP."
    ),
    ERP_VOID_DRAFT_ONLY: (
        "The connected ERP can void a bill from FeohLedger only while it is a draft or "
        "awaiting approval there. Reverse this one in the ERP."
    ),
    ERP_VOID_IN_PROGRESS: (
        "This bill is being voided in the ERP right now. Wait a few minutes, then check again."
    ),
    ERP_VOID_NOT_FOUND: (
        "The ERP no longer shows this bill as the one this invoice's push created. "
        "Look it up again."
    ),
    ERP_VOID_BILL_CHANGED: (
        "This invoice's bill in the ERP has changed since you opened it. Reopen the "
        "invoice and check its bill again."
    ),
}

#: ``source`` on the void record and marker of ``POST /api/invoices/{id}/void-erp``
#: (decisions §595): the invoice's own door, with no flag behind it.
INVOICE_VOID_SOURCE = "invoice"

#: The roles that may push or re-push to the ERP (``POST /send-to-erp`` /
#: ``/retry-erp``). The invoice's own void requires one of them AND
#: ``payment.void`` (decisions §595): it undoes a push, and voiding a bill is how
#: a payment out of the ERP is stopped (§539).
INVOICE_VOID_ROLES = ("admin", "ap_manager", "cfo")


def refusal_message(code: str) -> str:
    from app.services import config_suspension

    if code == config_suspension.CREDENTIAL_SUSPENDED:
        return config_suspension.credential_suspended_message("erp")
    return _MESSAGES[code]


@dataclass(frozen=True)
class VoidRefused(Exception):  # noqa: N818 — a refusal, not an error
    """A refusal :func:`void_flagged_erp_bill` raised before anything was written."""

    code: str
    status_code: int
    params: dict

    def detail(self) -> dict:
        from app.api.refusals import coded_refusal

        return coded_refusal(self.code, refusal_message(self.code), **self.params)


def is_void_candidate(exc: APException) -> bool:
    """Is this the kind of row the void is offered from at all? (The queue adds
    the verdict only on these, so other rows carry nothing.)"""
    return exc.exception_type in ERP_EXPORT_BLOCKING_EXCEPTION_TYPES and exc.invoice_id is not None


def bill_holder(inv: Invoice | None) -> bool:
    """Does ``inv`` hold a confirmed bill in the ERP this module may void?"""
    return bool(inv is not None and inv.erp_document_id and inv.status in VOIDABLE_STATUSES)


def bill_void_scope(org_settings: dict | None) -> str | None:
    """The configured ERP adapter's :attr:`ErpAdapter.bill_void_scope`, read
    from its class: no credential is opened and nothing is called. ``None`` for
    an adapter we do not have (the endpoint refuses it as unsupported)."""
    from app.services.erp_adapters.dispatcher import adapter_class, resolve_adapter_key

    erp = (org_settings or {}).get("erp") if isinstance(org_settings, dict) else None
    config = erp if isinstance(erp, dict) and erp else _LOCAL_ERP
    cls = adapter_class(resolve_adapter_key(config))
    return getattr(cls, "bill_void_scope", None) if cls is not None else None


#: The local-first default the void (and every ERP writer) uses when the org
#: configures no ERP.
_LOCAL_ERP = {"type": "mock", "integration_method": "direct"}


def void_refusal(
    exc: APException, inv: Invoice | None, user, *, void_scope: str | None = None
) -> dict | None:
    """What ``POST /api/exceptions/{id}/void-erp-bill`` would answer ``user``
    before it reads the claim gates or calls the ERP: the permission, the row,
    the bill, and — given the adapter's ``void_scope`` — a bill the ERP's API
    cannot void (a draft-only ERP's bill at ``posted_in_erp``, which the push
    confirmed past draft). ``None`` offers the button. The live-claim, paid-in-
    ERP and other adapter refusals need a read or a network call, so they are
    the endpoint's alone and come back coded from it."""
    from app.api.deps import holds_any_permission
    from app.api.permissions import PERM_PAYMENT_VOID
    from app.api.refusals import coded_refusal, role_not_permitted

    if not holds_any_permission(user, {PERM_PAYMENT_VOID}):
        return role_not_permitted()
    if not is_void_candidate(exc) or exc.status not in ACTIONABLE_STATUSES:
        return coded_refusal(ERP_VOID_NOT_FLAGGED, refusal_message(ERP_VOID_NOT_FLAGGED))
    return _bill_refusal(inv, void_scope)


def invoice_void_refusal(inv: Invoice | None, user, *, void_scope: str | None) -> dict | None:
    """What ``POST /api/invoices/{id}/void-erp`` would answer ``user`` before
    it reads the claim gates or calls the ERP (decisions §595): ``payment.void``
    AND one of the push's roles, then the bill checks the flag's void makes.
    ``None`` offers the button; served as ``void_erp`` by ``GET
    /review-actions``. No flag is needed: this is the void of a bill nobody
    flagged, for an invoice that must be corrected or paid here instead."""
    from app.api.deps import holds_any_permission, holds_any_role
    from app.api.permissions import PERM_PAYMENT_VOID
    from app.api.refusals import coded_refusal, role_not_permitted

    if not holds_any_permission(user, {PERM_PAYMENT_VOID}) or not holds_any_role(
        user, INVOICE_VOID_ROLES
    ):
        return role_not_permitted()
    refused = _bill_refusal(inv, void_scope)
    if refused is not None:
        return refused
    # An adapter that declares no void scope cannot void a bill at all (SYSPRO,
    # Merge.dev): refused up front, so the control is never offered for an
    # ERP that would answer `erp_void_unsupported` anyway (decisions §595).
    if void_scope is None:
        return coded_refusal(ERP_VOID_UNSUPPORTED, refusal_message(ERP_VOID_UNSUPPORTED))
    return None


def _bill_refusal(inv: Invoice | None, void_scope: str | None) -> dict | None:
    """The bill half both voids share: a confirmed bill at a voidable status,
    one the adapter's scope can void, and no void of it already running."""
    from app.api.refusals import coded_refusal

    if not bill_holder(inv):
        return coded_refusal(ERP_VOID_NO_BILL, refusal_message(ERP_VOID_NO_BILL))
    if _draft_only_refuses(void_scope, inv):
        return coded_refusal(ERP_VOID_DRAFT_ONLY, refusal_message(ERP_VOID_DRAFT_ONLY))
    if live_pending(inv) is not None:
        return coded_refusal(ERP_VOID_IN_PROGRESS, refusal_message(ERP_VOID_IN_PROGRESS))
    return None


def live_pending(inv, *, now: datetime | None = None) -> dict | None:
    """The invoice's void-in-progress marker while it counts, else ``None``.

    A marker counts until :data:`PENDING_STALE_AFTER_S` after it was written; a
    malformed one (no parseable ``started_at``) does not count, since nothing
    this module writes looks like that."""
    marker = getattr(inv, "erp_void_pending", None)
    return marker if marker_is_live(marker, now=now) else None


def marker_is_live(marker, *, now: datetime | None = None) -> bool:
    """Does ``marker`` (an ``invoices.erp_void_pending`` value) still count?
    The one reading of the marker: this module's refusals and the payment
    run / card gates (``payment_gates.erp_void_pending_invoice_ids``) share it."""
    if not isinstance(marker, dict):
        return False
    try:
        started = datetime.fromisoformat(str(marker.get("started_at")))
    except ValueError:
        return False
    if started.tzinfo is None:
        return False
    age = ((now or datetime.now(UTC)) - started).total_seconds()
    return age < PENDING_STALE_AFTER_S


async def clear_refusal(db: AsyncSession, exception: APException) -> str | None:
    """``erp_void_in_progress`` when ``exception`` is the flag a live void of
    its invoice's bill was started from, else ``None`` (decisions §545).

    The flag is what holds the invoice off every payment, card and push gate
    while the void's ERP calls run with no lock held; clearing it then would
    let a run schedule an invoice whose bill is being voided. Race-free with
    :func:`begin_void`: the flag's row is locked here first (the void locks the
    invoice, then this row, and commits its marker before releasing it), then
    the marker is read fresh from the invoice — a column read, not the
    identity map — so either this sees the committed marker or the void sees
    the flag already cleared and refuses ``erp_void_not_flagged``."""
    from sqlalchemy import select

    in_flight_hold = is_in_flight_hold(exception)
    if not is_void_candidate(exception) and not in_flight_hold:
        return None
    await db.execute(select(APException.id).where(APException.id == exception.id).with_for_update())
    marker = (
        await db.execute(select(Invoice.erp_void_pending).where(Invoice.id == exception.invoice_id))
    ).scalar_one_or_none()
    if not marker_is_live(marker):
        return None
    if in_flight_hold:
        # The invoice door's hold (decisions §611) is closed by the attempt
        # itself; a person clearing it mid-call would leave nothing holding the
        # invoice should that attempt then die.
        return ERP_VOID_IN_PROGRESS
    if marker.get("exception_id") == str(exception.id):
        return ERP_VOID_IN_PROGRESS
    return None


def _draft_only_refuses(void_scope: str | None, inv) -> bool:
    from app.services.erp_adapters.base import BILL_VOID_DRAFT_ONLY

    return void_scope == BILL_VOID_DRAFT_ONLY and inv.status == InvoiceStatus.posted_in_erp


async def _positively_gone(adapter, document_id: str) -> bool:
    """Does the ERP POSITIVELY say the bill is gone, when its status read could
    not say? ``bill_report``'s ``deleted`` is that answer for every adapter that
    has it (QuickBooks reads a deleted bill as unreadable, ``unknown``, in
    ``get_invoice_status``); a failure, or the base class's ``unknown``, is not."""
    from app.services.erp_adapters.base import ErpBillState

    try:
        report = await asyncio.wait_for(adapter.bill_report(document_id), STATUS_READ_TIMEOUT_S)
    except Exception as exc_:  # noqa: BLE001 — unreadable is never gone
        logger.warning("erp bill void: bill report failed (%s)", exc_.__class__.__name__)
        return False
    return getattr(report, "state", None) == ErpBillState.deleted


@dataclass(frozen=True)
class VoidOutcome:
    document_id: str
    replayed: bool
    status: str


@dataclass(frozen=True)
class VoidAttempt:
    """What step 1 committed, carried to steps 2 and 3."""

    attempt_id: str
    document_id: str
    invoice_status: InvoiceStatus
    #: Set for the void of a bill a failed push left behind (decisions §556):
    #: the payload the adapter's read-only lookup matches on. Step 2 re-runs
    #: that lookup and voids only a bill it still names.
    lookup_payload: object | None = None


@dataclass(frozen=True)
class ErpAnswer:
    """What step 2 learned: the bill's read, and whether it was already gone
    (no void sent) or voided now."""

    read: str
    already_gone: bool


def _refused(code: str, status_code: int, **params) -> VoidRefused:
    return VoidRefused(code, status_code, params)


async def _refuse_suspended_erp(org) -> None:
    """Before any adapter is opened: an ERP credential suspended because the
    person who last set it can no longer vouch for it (decisions §703) voids
    and searches nothing. The same coded refusal the push gives."""
    from fastapi import status as http_status

    from app.services import config_suspension

    # An `Organization` row always has an id; a stand-in without one (a unit
    # test's) has no workspace to ask about, as in `erp_export_gate`.
    org_id = getattr(org, "id", None)
    if org_id is not None and await config_suspension.credential_suspended(org_id, "erp"):
        raise _refused(
            config_suspension.CREDENTIAL_SUSPENDED, http_status.HTTP_409_CONFLICT, block="erp"
        )


async def begin_void(
    db: AsyncSession,
    *,
    exception: APException | None,
    invoice: Invoice | None,
    instance,
    user,
    reason: str,
    expected_document_id: str | None = None,
    void_scope: str | None = None,
    erp_type: str | None = None,
) -> VoidOutcome | VoidAttempt:
    """Step 1, under the caller's locks (invoice, then flag, then instance).

    1. replay: the invoice no longer names a bill and its workflow state records
       a void THIS exception made → the same answer, nothing called;
    2. :func:`void_refusal` (permission, row, bill, a live marker);
    3. no live FeohLedger payment or card (`erp_export_gate.live_claims`);
    4. the marker, written on the invoice. The caller commits it.

    A marker past :data:`PENDING_STALE_AFTER_S` is overwritten: the attempt
    that wrote it died, and this one finishes its work (§545).

    With no ``exception`` this is the invoice's own void (decisions §595):
    ``expected_document_id`` is the bill the person saw. The replay is a void
    record from this door naming that bill, which the invoice no longer holds;
    the verdict is :func:`invoice_void_refusal`; and an invoice now holding a
    DIFFERENT bill is refused ``erp_void_bill_changed``, so a repeat can never
    void a bill a later push created. It also opens the in-flight hold
    (:func:`open_in_flight_hold`, decisions §611) in the same transaction as
    the marker: the invoice door has no flag to hold the invoice should this
    attempt die before step 3."""
    from fastapi import status as http_status

    from app.services.erp_export_gate import live_claims

    state = dict((getattr(instance, "state_data", None) or {}) if instance is not None else {})
    previous = state.get(ERP_BILL_VOIDED_KEY)
    if exception is not None:
        replay = (
            invoice is not None
            and not invoice.erp_document_id
            and isinstance(previous, dict)
            and previous.get("exception_id") == str(exception.id)
        )
    else:
        replay = (
            invoice is not None
            and bool(expected_document_id)
            and invoice.erp_document_id != expected_document_id
            and isinstance(previous, dict)
            and previous.get("source") == INVOICE_VOID_SOURCE
            and previous.get("document_id") == expected_document_id
        )
    if replay:
        return VoidOutcome(
            document_id=str(previous.get("document_id") or ""),
            replayed=True,
            status=invoice.status.value,
        )

    verdict = (
        void_refusal(exception, invoice, user)
        if exception is not None
        else invoice_void_refusal(invoice, user, void_scope=void_scope)
    )
    if verdict is not None:
        code = verdict["code"]
        raise _refused(
            code,
            http_status.HTTP_403_FORBIDDEN
            if code == "role_not_permitted"
            else http_status.HTTP_409_CONFLICT,
        )
    assert invoice is not None  # bill_holder() above
    if exception is None and invoice.erp_document_id != expected_document_id:
        raise _refused(ERP_VOID_BILL_CHANGED, http_status.HTTP_409_CONFLICT)

    claim = (await live_claims(db, [invoice.id])).get(invoice.id)
    if claim is not None:
        raise _refused(ERP_VOID_CLAIMED, http_status.HTTP_409_CONFLICT, claim=claim)

    attempt = VoidAttempt(
        attempt_id=str(uuid.uuid4()),
        document_id=invoice.erp_document_id,
        invoice_status=invoice.status,
    )
    marker = {
        "attempt_id": attempt.attempt_id,
        "exception_id": str(exception.id) if exception is not None else None,
        "document_id": attempt.document_id,
        "actor_id": str(user.id),
        "reason": reason,
        "started_at": datetime.now(UTC).isoformat(),
    }
    if exception is None:
        marker["source"] = INVOICE_VOID_SOURCE
    invoice.erp_void_pending = marker
    if exception is None:
        await open_in_flight_hold(
            db, attempt=attempt, invoice=invoice, user=user, erp_type=erp_type
        )
    return attempt


@dataclass
class _Phase:
    """How far step 2 got: whether the void call has been started."""

    void_sent: bool = False


async def call_erp(org, attempt: VoidAttempt) -> ErpAnswer:
    """Step 2, bounded as a whole at :data:`CALL_ERP_TIMEOUT_S` (decisions §550).

    Running out before the void call started is ``erp_void_failed`` (nothing
    was written to the ERP); after, ``erp_void_unconfirmed``. The timeout
    cancels the coroutine, so no later step runs: a credential unseal already
    in its worker thread cannot be cancelled and may finish afterwards, but
    nothing awaits its result, so no void follows it."""
    from fastapi import status as http_status

    phase = _Phase()
    try:
        return await asyncio.wait_for(_call_erp(org, attempt, phase), CALL_ERP_TIMEOUT_S)
    except TimeoutError:
        logger.warning(
            "erp bill void: ERP step timed out (%s the void call)",
            "after" if phase.void_sent else "before",
        )
        if phase.void_sent:
            raise _refused(ERP_VOID_UNCONFIRMED, http_status.HTTP_502_BAD_GATEWAY) from None
        raise _refused(ERP_VOID_FAILED, http_status.HTTP_502_BAD_GATEWAY) from None


async def _call_erp(org, attempt: VoidAttempt, phase: _Phase) -> ErpAnswer:
    """Step 2, with no row lock and no session: open the adapter, read the
    bill, and void it only on a positive read (§542).

    ``open`` / ``draft`` → ``void_invoice`` (False → rejected; raised or timed
    out → ``erp_void_unconfirmed``, since the ERP may have acted);
    ``cancelled``, or ``unknown`` with ``bill_report`` saying ``deleted`` → the
    bill is already gone, so no void is sent (a lost commit converges on
    retry); paid / part-paid / settled with no payment / unreadable → refused.
    Opening the adapter (a KMS unseal) is here too, off the locks."""
    from fastapi import status as http_status

    from app.services.credential_crypto import CredentialCryptoError
    from app.services.erp_adapters import get_erp_adapter
    from app.services.erp_adapters.base import BILL_VOID_DRAFT_ONLY, ErpInvoiceStatus
    from app.services.provider_credentials import provider_config

    await _refuse_suspended_erp(org)
    try:
        config = await provider_config(org, "erp") or dict(_LOCAL_ERP)
        adapter = get_erp_adapter(config)
    except CredentialCryptoError:
        raise _refused(ERP_VOID_FAILED, http_status.HTTP_502_BAD_GATEWAY) from None
    except Exception:  # noqa: BLE001 — an unknown adapter type cannot void anything
        raise _refused(ERP_VOID_UNSUPPORTED, http_status.HTTP_409_CONFLICT) from None

    void_scope = getattr(adapter, "bill_void_scope", None)
    if void_scope == BILL_VOID_DRAFT_ONLY and attempt.invoice_status == InvoiceStatus.posted_in_erp:
        raise _refused(ERP_VOID_DRAFT_ONLY, http_status.HTTP_409_CONFLICT)

    document_id = attempt.document_id
    try:
        read = await asyncio.wait_for(
            adapter.get_invoice_status(document_id), STATUS_READ_TIMEOUT_S
        )
    except NotImplementedError:
        read = None
    except Exception as exc_:  # noqa: BLE001 — never void a bill whose state is unknown
        logger.warning("erp bill void: status read failed (%s)", exc_.__class__.__name__)
        raise _refused(ERP_VOID_FAILED, http_status.HTTP_502_BAD_GATEWAY) from None
    if read in (ErpInvoiceStatus.paid, ErpInvoiceStatus.partially_paid):
        raise _refused(ERP_VOID_BILL_PAID, http_status.HTTP_409_CONFLICT)
    if read == ErpInvoiceStatus.settled_no_payment:
        raise _refused(ERP_VOID_BILL_SETTLED, http_status.HTTP_409_CONFLICT)
    if attempt.lookup_payload is not None:
        # An orphan's id came from the client: only the lookup names it as
        # this invoice's bill, so it runs BEFORE the already-gone answer too —
        # else an id the ERP reports cancelled / deleted would be recorded as
        # this invoice's voided bill without ever being shown to be it
        # (decisions §560). A bill gone from the lookup is refused, not voided.
        await _still_the_orphan(adapter, attempt)
    already_gone = read == ErpInvoiceStatus.cancelled
    if read in (None, ErpInvoiceStatus.unknown):
        already_gone = await _positively_gone(adapter, document_id)
        if not already_gone:
            raise _refused(ERP_VOID_FAILED, http_status.HTTP_502_BAD_GATEWAY)

    if not already_gone:
        if void_scope == BILL_VOID_DRAFT_ONLY and read != ErpInvoiceStatus.draft:
            raise _refused(ERP_VOID_DRAFT_ONLY, http_status.HTTP_409_CONFLICT)
        phase.void_sent = True
        try:
            voided = await asyncio.wait_for(adapter.void_invoice(document_id), VOID_CALL_TIMEOUT_S)
        except NotImplementedError:
            raise _refused(ERP_VOID_UNSUPPORTED, http_status.HTTP_409_CONFLICT) from None
        except Exception as exc_:  # noqa: BLE001 — the ERP may have voided it
            logger.warning("erp bill void: void call unconfirmed (%s)", exc_.__class__.__name__)
            raise _refused(ERP_VOID_UNCONFIRMED, http_status.HTTP_502_BAD_GATEWAY) from None
        if not voided:
            raise _refused(ERP_VOID_REJECTED, http_status.HTTP_409_CONFLICT)

    # A bill found already voided reads `cancelled` whichever way the ERP said
    # so (a status read, or a report of it deleted).
    return ErpAnswer(read="cancelled" if already_gone else read.value, already_gone=already_gone)


async def _still_the_orphan(adapter, attempt: VoidAttempt) -> None:
    """The positive identification an orphan void needs on top of the status
    read (decisions §556): the adapter's own idempotency lookup, run again,
    still names the bill the person saw. The id came from that lookup a moment
    ago, but only this read says it is still the bill our push created and not
    one someone has since keyed or replaced."""
    from fastapi import status as http_status

    try:
        found = await asyncio.wait_for(
            adapter.find_posted_bill(attempt.lookup_payload), STATUS_READ_TIMEOUT_S
        )
    except NotImplementedError:
        raise _refused(ERP_VOID_UNSUPPORTED, http_status.HTTP_409_CONFLICT) from None
    except Exception as exc_:  # noqa: BLE001 — never void a bill we cannot name
        logger.warning("erp orphan void: lookup failed (%s)", exc_.__class__.__name__)
        raise _refused(ERP_VOID_FAILED, http_status.HTTP_502_BAD_GATEWAY) from None
    if found is None or str(found.document_id) != attempt.document_id:
        raise _refused(ERP_VOID_NOT_FOUND, http_status.HTTP_409_CONFLICT)


def _ours(invoice: Invoice | None, attempt: VoidAttempt) -> bool:
    marker = getattr(invoice, "erp_void_pending", None)
    return isinstance(marker, dict) and marker.get("attempt_id") == attempt.attempt_id


def _still_holds(invoice: Invoice, attempt: VoidAttempt) -> bool:
    """Does the invoice still hold the bill this attempt set out to void, at a
    status a void may finish from? For an orphan (decisions §556): still
    `failed`, naming no bill of its own (a retry would have adopted one)."""
    if attempt.lookup_payload is not None:
        return invoice.status in ORPHAN_VOID_STATUSES and not invoice.erp_document_id
    return invoice.erp_document_id == attempt.document_id and invoice.status in VOIDABLE_STATUSES


def lost_its_invoice(invoice: Invoice | None, attempt: VoidAttempt) -> bool:
    """Can this attempt no longer record its void here: its marker taken over,
    or the invoice moved on from the bill?"""
    return invoice is None or not _ours(invoice, attempt) or not _still_holds(invoice, attempt)


def configured_erp_type(org_settings: dict | None) -> str | None:
    """The adapter key the org's ERP configuration resolves to, for naming the
    ERP in a finding (the local default when none is configured)."""
    from app.services.erp_adapters.dispatcher import resolve_adapter_key

    erp = (org_settings or {}).get("erp") if isinstance(org_settings, dict) else None
    return resolve_adapter_key(erp if isinstance(erp, dict) and erp else _LOCAL_ERP)


async def record_orphaned_void(
    db: AsyncSession,
    *,
    attempt: VoidAttempt,
    exception: APException | None,
    invoice: Invoice | None,
    user,
    void_result: str,
    erp_type: str | None,
) -> None:
    """This attempt sent the void to the ERP (``void_result`` ``voided``, or
    ``unconfirmed`` when the ERP may have acted) but cannot record it here
    (decisions §550): its marker went stale and was taken over, or the invoice
    moved on (a person dismissed the flag once the marker was stale and a run
    scheduled it). Nothing on the invoice is changed — what happened to it
    since is someone's decision — but the void must not go unrecorded:

    * an append-only ``exception.erp_bill_void_orphaned`` row on the flag,
      naming the bill, the actor, the attempt and the invoice's status now;
    * when the invoice no longer holds the bill and is payable here
      (``PAYABLE_STATUSES``), a payment-blocking ``payment_reconciliation``
      row (kind ``void_orphaned``, deduped by kind), since a payment against a
      bill void in the ERP needs a person. An invoice still holding the same
      bill, its marker taken over by a newer attempt, gets none: that attempt
      reads the bill gone and converges, and the open flag holds it meanwhile."""
    from app.models.invoice_status import PAYABLE_STATUSES
    from app.services.erp_status_sync import (
        PAYMENT_RECONCILIATION_EXCEPTION_TYPE,
        erp_finding,
        open_erp_reconciliation_exception,
    )
    from app.services.exception_lifecycle import _write

    status_now = invoice.status.value if invoice is not None else None
    logger.warning(
        "erp bill void: attempt %s %s bill on invoice %s but could not record it",
        attempt.attempt_id,
        void_result,
        getattr(invoice, "id", None),
    )
    details = {
        "exception_id": str(exception.id) if exception is not None else None,
        "invoice_id": str(exception.invoice_id if exception is not None else invoice.id),
        "erp_document_id": attempt.document_id,
        "attempt_id": attempt.attempt_id,
        "actor_id": str(user.id),
        "void_result": void_result,
        "invoice_status": status_now,
        "marker_taken_over": invoice is not None and not _ours(invoice, attempt),
    }
    if exception is not None:
        await _write(
            db,
            exception=exception,
            invoice=invoice,
            action=ACTION_EXCEPTION_ERP_BILL_VOID_ORPHANED,
            actor_id=user.id,
            details=details,
        )
    else:
        # The void of a failed push's bill (decisions §556) and the invoice's
        # own void (§595) have no flag: their trail is the invoice's, each
        # under its own action.
        await _audit_invoice(
            db,
            invoice,
            action=(
                ACTION_INVOICE_ERP_ORPHAN_VOID_ORPHANED
                if attempt.lookup_payload is not None
                else ACTION_INVOICE_ERP_BILL_VOID_ORPHANED
            ),
            actor_id=user.id,
            details=details,
        )
    if (
        invoice is not None
        and not _still_holds(invoice, attempt)
        and invoice.status in PAYABLE_STATUSES
    ):
        await open_erp_reconciliation_exception(
            db,
            invoice,
            org_id=invoice.organization_id,
            # Only a void the ERP confirmed may say the ERP voided the bill;
            # an unconfirmed one may have left it standing, and the invoice
            # has moved on, so it cannot be voided again from it (§642).
            finding=erp_finding(
                (
                    "erp_voided_after_post"
                    if void_result == "voided"
                    else "erp_void_orphaned_outcome_unknown"
                ),
                erp_type,
            ),
            exception_type=PAYMENT_RECONCILIATION_EXCEPTION_TYPE,
            erp_report={
                "kind": ERP_REPORT_VOID_ORPHANED,
                "erp_type": erp_type,
                "erp_document_id": attempt.document_id,
                "attempt_id": attempt.attempt_id,
                "void_result": void_result,
                "invoice_status": status_now,
                "exception_id": str(exception.id) if exception is not None else None,
            },
        )


#: ``erp_report["kind"]`` of the payment-blocking row the invoice's own void
#: opens when its void call went unconfirmed (decisions §595).
ERP_REPORT_VOID_UNCONFIRMED = "void_unconfirmed"


async def hold_unconfirmed_void(
    db: AsyncSession, *, attempt: VoidAttempt, invoice: Invoice, user, erp_type: str | None
) -> None:
    """The invoice's own void sent its void call and got no answer
    (``erp_void_unconfirmed``): the ERP may have voided the bill, and once the
    marker is cleared nothing else holds the invoice — the flag's void has its
    flag. Open a payment-blocking ``payment_reconciliation`` row (kind
    ``void_unconfirmed``, deduped by kind), so no run, card or recorded payment
    pays it until a person checks the ERP; a retry that reads the bill gone
    finishes the void, and the row stays for that person to resolve
    (decisions §595, the §550 orphan record's shape)."""
    from app.services.erp_status_sync import (
        PAYMENT_RECONCILIATION_EXCEPTION_TYPE,
        erp_finding,
        open_erp_reconciliation_exception,
    )

    await open_erp_reconciliation_exception(
        db,
        invoice,
        org_id=invoice.organization_id,
        finding=erp_finding("erp_void_outcome_unknown", erp_type),
        exception_type=PAYMENT_RECONCILIATION_EXCEPTION_TYPE,
        erp_report={
            "kind": ERP_REPORT_VOID_UNCONFIRMED,
            "erp_type": erp_type,
            "erp_document_id": attempt.document_id,
            "attempt_id": attempt.attempt_id,
            "actor_id": str(user.id),
            "invoice_status": invoice.status.value,
        },
    )


#: ``erp_report["kind"]`` of the payment-blocking row the invoice's own void
#: opens with its marker and closes on every exit of step 3 (decisions §611).
ERP_REPORT_VOID_IN_FLIGHT = "void_in_flight"

#: ``exceptions.resolved_by`` on a hold the void itself closed: no person
#: decided it, so ``decided_by_user_id`` stays NULL.
IN_FLIGHT_HOLD_RESOLVER = "ERP bill void"

#: Audit ``details["via"]`` on that close.
IN_FLIGHT_HOLD_VIA = "erp_bill_void"


def is_in_flight_hold(exception: APException) -> bool:
    """Is ``exception`` the invoice door's in-flight hold (decisions §611)?"""
    from app.services.erp_status_sync import PAYMENT_RECONCILIATION_EXCEPTION_TYPE

    return (
        exception.exception_type == PAYMENT_RECONCILIATION_EXCEPTION_TYPE
        and (exception.erp_report or {}).get("kind") == ERP_REPORT_VOID_IN_FLIGHT
    )


async def open_in_flight_hold(
    db: AsyncSession, *, attempt: VoidAttempt, invoice: Invoice, user, erp_type: str | None
) -> None:
    """Step 1 of the invoice's own void: a payment-blocking
    ``payment_reconciliation`` row (kind ``void_in_flight``), in the marker's
    transaction (decisions §611). The marker holds the payment path only for
    :data:`PENDING_STALE_AFTER_S`; this row holds it until something closes
    it. Step 3 closes it on every exit (:func:`close_in_flight_hold`), so it
    outlives the request only when the process died between steps 1 and 3 —
    then every rail refuses the invoice until a person checks the ERP and
    resolves it, under the usual segregation rules (or a retry of the void
    finishes and closes it). Deduped by kind: a retry that takes over a dead
    attempt's marker reuses the dead attempt's row rather than open another."""
    from app.services.erp_status_sync import (
        PAYMENT_RECONCILIATION_EXCEPTION_TYPE,
        erp_finding,
        open_erp_reconciliation_exception,
    )

    await open_erp_reconciliation_exception(
        db,
        invoice,
        org_id=invoice.organization_id,
        finding=erp_finding("erp_void_outcome_unknown", erp_type),
        exception_type=PAYMENT_RECONCILIATION_EXCEPTION_TYPE,
        erp_report={
            "kind": ERP_REPORT_VOID_IN_FLIGHT,
            "erp_type": erp_type,
            "erp_document_id": attempt.document_id,
            "attempt_id": attempt.attempt_id,
            "actor_id": str(user.id),
            "invoice_status": invoice.status.value,
        },
    )


async def close_in_flight_hold(
    db: AsyncSession,
    *,
    invoice: Invoice,
    attempt: VoidAttempt,
    user,
    outcome: str,
    any_attempt: bool = False,
) -> int:
    """Resolve the invoice's live in-flight holds (decisions §611), each with
    an append-only ``exception.resolved`` row naming the attempt and its
    ``outcome``. Only the rows this attempt opened, unless ``any_attempt``:
    a finished void read the bill gone and walked the invoice back, so a dead
    predecessor's row has nothing left to hold for; a refused retry learned
    nothing about what its predecessor sent, so that row stays for a person.

    Not :func:`exception_lifecycle.record_decision`: no person decides this,
    so there is no segregation question to ask of the voider (who may be the
    invoice's uploader), and ``decided_by_user_id`` stays NULL."""
    from sqlalchemy import select

    from app.services.erp_status_sync import PAYMENT_RECONCILIATION_EXCEPTION_TYPE
    from app.services.exception_lifecycle import (
        ACTION_RESOLVED,
        _base_details,
        _write,
        apply_resolution,
    )

    conditions = [
        APException.invoice_id == invoice.id,
        APException.exception_type == PAYMENT_RECONCILIATION_EXCEPTION_TYPE,
        APException.status.in_(ACTIONABLE_STATUSES),
        APException.erp_report["kind"].astext == ERP_REPORT_VOID_IN_FLIGHT,
    ]
    if not any_attempt:
        conditions.append(APException.erp_report["attempt_id"].astext == attempt.attempt_id)
    rows = (
        (await db.execute(select(APException).where(*conditions).with_for_update())).scalars().all()
    )
    for row in rows:
        old_status = row.status
        new_status = apply_resolution(
            row, "resolve", f"ERP bill void {outcome}", IN_FLIGHT_HOLD_RESOLVER
        )
        row.decided_by_user_id = None
        details = _base_details(row)
        details.update(
            {
                "old_status": old_status,
                "new_status": new_status,
                "via": IN_FLIGHT_HOLD_VIA,
                "outcome": outcome,
                "attempt_id": attempt.attempt_id,
                "erp_document_id": attempt.document_id,
            }
        )
        await _write(
            db,
            exception=row,
            invoice=invoice,
            action=ACTION_RESOLVED,
            actor_id=user.id,
            details=details,
        )
    return len(rows)


def abandon_void(invoice: Invoice | None, attempt: VoidAttempt) -> None:
    """Step 3 after a refusal from step 2, under the re-taken invoice lock:
    clear the marker if it is still this attempt's. Nothing else was written;
    the flag stays open, and a retry starts over (an unconfirmed void then
    converges, §542)."""
    if invoice is not None and _ours(invoice, attempt):
        invoice.erp_void_pending = None


async def abandon_invoice_void(
    db: AsyncSession, *, invoice: Invoice | None, attempt: VoidAttempt, user, outcome: str
) -> None:
    """:func:`abandon_void` for the invoice's own void: also close the
    in-flight hold this attempt opened (decisions §611). An unconfirmed void
    has already opened its own ``void_unconfirmed`` row, which stays. A
    marker taken over by a newer attempt is that attempt's to close."""
    if invoice is not None and _ours(invoice, attempt):
        await close_in_flight_hold(db, invoice=invoice, attempt=attempt, user=user, outcome=outcome)
    abandon_void(invoice, attempt)


async def finish_void(
    db: AsyncSession,
    *,
    attempt: VoidAttempt,
    answer: ErpAnswer,
    exception: APException | None,
    invoice: Invoice | None,
    instance,
    user,
    reason: str,
    erp_type: str | None = None,
) -> VoidOutcome:
    """Step 3 after the ERP voided the bill (or it was already gone), under the
    re-taken locks, in the caller's transaction.

    The marker must still be this attempt's — one taken over after going stale
    belongs to an attempt that will converge on its own read — and the invoice
    must still hold the same bill at a voidable status; otherwise nothing here
    is written (``erp_void_in_progress`` / ``erp_void_no_bill``, the marker
    cleared in the second case so it cannot hold the flag) but, when this
    attempt sent the void, the orphan record (:func:`record_orphaned_void`).

    Then: the document id, its deep link and the push's ``erp_reference`` are
    cleared (so `review.recall_refusal` no longer finds a bill — any other
    possibly-posted record stays and keeps refusing the recall), the void is
    recorded on the workflow state, the invoice transitions ``→ approved``
    (`workflow_engine.ERP_VOID_ACTION`, its own audit row), the exception gets
    an append-only ``exception.erp_bill_voided`` row and the marker is cleared.
    The exception itself stays open: the flag is still a person's to decide.

    With no ``exception`` (the invoice's own void, decisions §595) there is no
    flag row to write: the transition's own ``invoice.erp_bill_voided`` row is
    the trail, and the record carries ``source: "invoice"`` for the replay. A
    push-orphan record naming the very bill voided here (``erp_orphan_document_id``,
    an adopted orphan) is dropped with ``erp_reference``: it is the same bill,
    so it no longer makes ``erp.possibly_posted`` refuse the recall."""
    from fastapi import status as http_status

    from app.services.exception_lifecycle import _write
    from app.services.workflow_engine import ERP_VOID_ACTION, transition_invoice

    if invoice is None or not _ours(invoice, attempt):
        if not answer.already_gone:
            await record_orphaned_void(
                db,
                attempt=attempt,
                exception=exception,
                invoice=invoice,
                user=user,
                void_result="voided",
                erp_type=erp_type,
            )
        raise _refused(ERP_VOID_IN_PROGRESS, http_status.HTTP_409_CONFLICT)
    document_id = attempt.document_id
    if not _still_holds(invoice, attempt):
        logger.warning(
            "erp bill void: invoice %s changed while its bill was voided; not finished",
            invoice.id,
        )
        if not answer.already_gone:
            await record_orphaned_void(
                db,
                attempt=attempt,
                exception=exception,
                invoice=invoice,
                user=user,
                void_result="voided",
                erp_type=erp_type,
            )
        invoice.erp_void_pending = None
        if exception is None:
            # Anything this send left to settle is the orphan record's row
            # (§550); the in-flight hold has no more to hold for (§611).
            await close_in_flight_hold(
                db, invoice=invoice, attempt=attempt, user=user, outcome="not_finished"
            )
        raise _refused(ERP_VOID_NO_BILL, http_status.HTTP_409_CONFLICT)

    now = datetime.now(UTC)
    previous_status = invoice.status.value
    record = {
        "document_id": document_id,
        "exception_id": str(exception.id) if exception is not None else None,
        "voided_at": now.isoformat(),
        "actor_id": str(user.id),
        "already_gone": answer.already_gone,
        "attempt_id": attempt.attempt_id,
    }
    if exception is None:
        record["source"] = INVOICE_VOID_SOURCE
    invoice.erp_document_id = None
    invoice.erp_document_url = None
    invoice.erp_void_pending = None
    if instance is not None:
        from app.services.erp import ORPHAN_DOCUMENT_ID_KEY, ORPHAN_DOCUMENT_NUMBER_KEY

        state = dict(instance.state_data or {})
        state.pop("erp_reference", None)
        if str(state.get(ORPHAN_DOCUMENT_ID_KEY) or "") == document_id:
            state.pop(ORPHAN_DOCUMENT_ID_KEY, None)
            state.pop(ORPHAN_DOCUMENT_NUMBER_KEY, None)
        state[ERP_BILL_VOIDED_KEY] = record
        instance.state_data = state

    details = {
        "erp_document_id": document_id,
        "exception_id": str(exception.id) if exception is not None else None,
        "exception_type": exception.exception_type if exception is not None else None,
        "source": INVOICE_VOID_SOURCE if exception is None else "exception",
        "reason": reason,
        "erp_status_read": answer.read,
        "already_gone": answer.already_gone,
    }
    await transition_invoice(
        db,
        invoice,
        InvoiceStatus.approved,
        actor_id=user.id,
        action_name=ERP_VOID_ACTION,
        details=details,
    )
    if exception is None:
        await close_in_flight_hold(
            db, invoice=invoice, attempt=attempt, user=user, outcome="voided", any_attempt=True
        )
        return VoidOutcome(document_id=document_id, replayed=False, status=invoice.status.value)
    await _write(
        db,
        exception=exception,
        invoice=invoice,
        action=ACTION_EXCEPTION_ERP_BILL_VOIDED,
        actor_id=user.id,
        details={
            "exception_id": str(exception.id),
            "invoice_id": str(invoice.id),
            "erp_document_id": document_id,
            "previous_invoice_status": previous_status,
            "already_gone": answer.already_gone,
            "reason": reason,
            "voided_at": now.isoformat(),
        },
    )
    return VoidOutcome(document_id=document_id, replayed=False, status=invoice.status.value)


# ---------- the bill a failed push left in the ERP (decisions §556) ----------
#
# A push that timed out or got a 5xx may have created the bill anyway; the
# gate's refusal of the retry says `possibly_posted: true` (§286). From the
# failed invoice a person can run the adapter's read-only idempotency lookup
# (`ErpAdapter.find_posted_bill`, the match its own push uses) to name that
# bill, and void it through the SAME three steps as the flag's void: the
# marker, `call_erp` with no lock (positive status read, plus the lookup run
# again so only a bill it still names is voided), the finish or the orphan
# record. The invoice stays `failed` — `failed` is not payable and nothing
# about the approval changed — and the void is recorded on its workflow
# state. Adopting the found bill instead is the existing retry: the push's
# own lookup finds it and records it rather than create another.

#: The invoice status an orphan bill is looked up and voided from.
ORPHAN_VOID_STATUSES = frozenset({InvoiceStatus.failed})

#: `WorkflowInstance.state_data` key: ``{document_id: record}`` for each bill
#: a failed push left that this flow voided. A replay finds its record.
ERP_ORPHAN_BILL_VOIDED_KEY = "erp_orphan_bills_voided"

#: Audit actions on the invoice (no flag need be open).
ACTION_INVOICE_ERP_ORPHAN_LOOKED_UP = "invoice.erp_orphan_bill_looked_up"
ACTION_INVOICE_ERP_ORPHAN_VOIDED = "invoice.erp_orphan_bill_voided"
ACTION_INVOICE_ERP_ORPHAN_VOID_ORPHANED = "invoice.erp_orphan_bill_void_orphaned"
#: The invoice's own void (decisions §595) sent a void it could not record:
#: not a failed push's orphan bill, so not the orphan flow's action.
ACTION_INVOICE_ERP_BILL_VOID_ORPHANED = "invoice.erp_bill_void_orphaned"

#: The invoice is not a failed push that may have left a bill in the ERP.
ERP_LOOKUP_NOT_FAILED = "erp_lookup_not_failed"
#: The connected ERP's adapter has no read-only lookup.
ERP_LOOKUP_UNSUPPORTED = "erp_lookup_unsupported"
#: The lookup could not finish (network, credentials, an incomplete listing):
#: nothing is known either way.
ERP_LOOKUP_FAILED = "erp_lookup_failed"

_MESSAGES.update(
    {
        ERP_LOOKUP_NOT_FAILED: (
            "Only an invoice whose ERP push failed, and may have left a bill in "
            "the ERP, can be looked up there."
        ),
        ERP_LOOKUP_UNSUPPORTED: (
            "The connected ERP can't be searched for this bill from FeohLedger. "
            "Look for it in the ERP."
        ),
        ERP_LOOKUP_FAILED: (
            "The ERP could not be searched just now, so nothing is known either way. Try again."
        ),
    }
)

#: Bound on the lookup call (and the credential unseal before it).
LOOKUP_TIMEOUT_S = 45


#: The verdict key the invoice's ``GET /review-actions`` and an exception row
#: carry for the lookup (decisions §560): present only on a candidate.
ORPHAN_LOOKUP_VERDICT_KEY = "erp_orphan_lookup_refusal"


def may_be_orphan(inv: Invoice | None) -> bool:
    """The half of :func:`orphan_candidate` the invoice row answers alone: a
    failed push naming no bill. A caller loads the workflow instance (the
    other half) only for these."""
    return bool(inv is not None and inv.status in ORPHAN_VOID_STATUSES and not inv.erp_document_id)


def orphan_candidate(inv: Invoice | None, instance) -> bool:
    """Is ``inv`` a failed push that may have left a bill in the ERP?"""
    from app.services.erp import possibly_posted

    state = getattr(instance, "state_data", None) if instance is not None else None
    return may_be_orphan(inv) and possibly_posted(state)


def orphan_lookup_refusal(inv: Invoice | None, instance, user) -> dict | None:
    """What ``GET /api/invoices/{id}/erp-orphan-bill`` answers before it calls
    the ERP: the permission (``payment.void``, the void's own: only the people
    who may act on the answer spend an ERP call on it) and the invoice."""
    from app.api.deps import holds_any_permission
    from app.api.permissions import PERM_PAYMENT_VOID
    from app.api.refusals import coded_refusal, role_not_permitted

    if not holds_any_permission(user, {PERM_PAYMENT_VOID}):
        return role_not_permitted()
    if not orphan_candidate(inv, instance):
        return coded_refusal(ERP_LOOKUP_NOT_FAILED, refusal_message(ERP_LOOKUP_NOT_FAILED))
    return None


def _configured_adapter_class(org_settings: dict | None):
    """The configured ERP adapter's class (the local mock when none is), or
    None. No credential is opened."""
    from app.services.erp_adapters.dispatcher import adapter_class, resolve_adapter_key

    erp = (org_settings or {}).get("erp") if isinstance(org_settings, dict) else None
    config = erp if isinstance(erp, dict) and erp else _LOCAL_ERP
    return adapter_class(resolve_adapter_key(config))


def lookup_supported(org_settings: dict | None) -> bool:
    """Does the configured adapter's class offer the lookup? No credential is
    opened."""
    cls = _configured_adapter_class(org_settings)
    return bool(cls is not None and getattr(cls, "supports_bill_lookup", False) is True)


async def shared_lookup_keys(db: AsyncSession, org_settings: dict | None, invoices) -> set:
    """The ids of ``invoices`` whose lookup key another invoice in this tenant
    shares, when the configured adapter's key is not unique to one invoice
    (``bill_lookup_key_shared``: Xero's supplier + number, decisions §566).
    Empty, with no query, for every other adapter. A caller passes only the
    invoices a verdict is served for (failed pushes that may have posted).

    "Shares" is: another invoice of ANY status (a rejected or done one may
    still have a bill in the ERP) with the same number, trimmed and case-folded
    (wider than the ERP's exact match, so it errs toward refusing), from the
    same supplier. The supplier is the invoice's vendor row, or any vendor that
    could carry the same ERP contact: the contact the lookup itself sends
    (``vendor_erp_links.vendor_erp_ids`` in the connection's realm, as
    ``erp._resolve_erp_refs`` resolves it: the row link when live there, else a
    kept link, §284 / §356) and the vendor row's own ``erp_vendor_id``,
    matched against every other vendor's row link AND every kept link it holds
    in any realm (decisions §569). An invoice with no vendor shares nothing;
    its lookup cannot run (the adapter refuses it unlinked).

    At most three queries whatever the page size: the candidates' vendors,
    their kept links in the realm, and one grouped read of every invoice
    carrying one of the candidates' numbers (decisions §569)."""
    from sqlalchemy import func, select

    from app.models.vendor import Vendor, VendorErpLink
    from app.services.erp_link_realm import connection_realm, legacy_links_trusted
    from app.services.vendor_erp_links import vendor_erp_ids

    cls = _configured_adapter_class(org_settings)
    if not invoices or getattr(cls, "bill_lookup_key_shared", False) is not True:
        return set()
    candidates = [inv for inv in invoices if inv.vendor_id is not None]
    if not candidates:
        return set()

    erp = (org_settings or {}).get("erp") if isinstance(org_settings, dict) else None
    config = erp if isinstance(erp, dict) and erp else _LOCAL_ERP
    realm = connection_realm(config)
    trust_legacy = legacy_links_trusted(config, realm)
    vendor_rows = (
        await db.execute(
            select(Vendor.id, Vendor.erp_vendor_id, Vendor.erp_link_realm).where(
                Vendor.id.in_({inv.vendor_id for inv in candidates})
            )
        )
    ).all()
    # One organization per tenant DB; the kept-link read is scoped by it.
    in_realm = (
        await vendor_erp_ids(
            db,
            candidates[0].organization_id,
            vendor_rows,
            realm=realm,
            trust_legacy=trust_legacy,
        )
        if vendor_rows
        else {}
    )
    contacts: dict = {
        row.id: {c for c in (in_realm.get(row.id), row.erp_vendor_id) if c} for row in vendor_rows
    }

    def number_key(inv) -> str:
        return (inv.invoice_number or "").strip().lower()

    key = func.lower(func.trim(Invoice.invoice_number))
    sharers = (
        await db.execute(
            select(
                Invoice.id,
                key,
                Invoice.vendor_id,
                Vendor.erp_vendor_id,
                func.array_remove(func.array_agg(VendorErpLink.erp_vendor_id), None),
            )
            .join(Vendor, Vendor.id == Invoice.vendor_id)
            .outerjoin(VendorErpLink, VendorErpLink.vendor_id == Vendor.id)
            .where(key.in_({number_key(inv) for inv in candidates}))
            .group_by(Invoice.id, Vendor.id)
        )
    ).all()
    by_number: dict[str, list] = {}
    for row in sharers:
        by_number.setdefault(row[1], []).append(row)

    shared = set()
    for inv in candidates:
        mine = contacts.get(inv.vendor_id, set())
        for other_id, _, other_vendor, other_row, other_kept in by_number.get(number_key(inv), []):
            if other_id == inv.id:
                continue
            if other_vendor == inv.vendor_id or mine & ({other_row, *(other_kept or [])} - {None}):
                shared.add(inv.id)
                break
    return shared


def orphan_lookup_verdict(
    inv: Invoice | None, instance, user, org_settings, *, key_shared: bool = False
) -> dict | None:
    """Everything ``GET /api/invoices/{id}/erp-orphan-bill`` answers before it
    opens a credential, in its order: :func:`orphan_lookup_refusal`, then
    :func:`lookup_supported`, then ``key_shared`` (the invoice is in
    :func:`shared_lookup_keys`: the adapter's key could name another
    invoice's bill, so the lookup is unsupported for it, decisions §566). The
    endpoint raises from this very function, so the verdict the pages read
    cannot disagree with it. No ERP call."""
    from app.api.refusals import coded_refusal

    refused = orphan_lookup_refusal(inv, instance, user)
    if refused is not None:
        return refused
    if not lookup_supported(org_settings) or key_shared:
        return coded_refusal(ERP_LOOKUP_UNSUPPORTED, refusal_message(ERP_LOOKUP_UNSUPPORTED))
    return None


def orphan_lookup_verdicts(
    inv: Invoice | None, instance, user, org_settings, *, key_shared: bool = False
) -> dict:
    """``{ORPHAN_LOOKUP_VERDICT_KEY: verdict}`` on a failed push that may have
    left a bill (:func:`orphan_candidate`), ``{}`` on anything else: an absent
    verdict offers nothing, so the panel is not shown on an invoice the lookup
    would refuse as ``erp_lookup_not_failed`` (decisions §560)."""
    if not orphan_candidate(inv, instance):
        return {}
    return {
        ORPHAN_LOOKUP_VERDICT_KEY: orphan_lookup_verdict(
            inv, instance, user, org_settings, key_shared=key_shared
        )
    }


async def lookup_payload(db: AsyncSession, org, invoice: Invoice):
    """The payload the push would send now, built as the push builds it, so
    the lookup matches what the push's own idempotency check matches.

    Raises :class:`VoidRefused` ``erp_lookup_unsupported`` for an invoice in
    :func:`shared_lookup_keys` (decisions §566): the orphan void builds its
    payload here too, so it can no more name another invoice's bill than the
    lookup can."""
    from fastapi import status as http_status

    from app.services.erp import (
        _build_payload,
        _fetch_line_items,
        _resolve_erp_refs,
        apply_recorded_attempts,
        recorded_unknown_since,
    )
    from app.services.provider_credentials import provider_config

    if await shared_lookup_keys(db, org.settings, [invoice]):
        raise _refused(ERP_LOOKUP_UNSUPPORTED, http_status.HTTP_409_CONFLICT)
    config = await provider_config(org, "erp") or dict(_LOCAL_ERP)
    line_items = await _fetch_line_items(db, invoice.id)
    refs = await _resolve_erp_refs(db, invoice, line_items, config)
    payload = _build_payload(invoice, line_items, refs)
    # The time the failed push's outcome became unknown, as the push hands it
    # to its own lookup: an adapter whose listing is a synced copy (Merge.dev)
    # says "none" only once that copy is current since then (decisions §601).
    state = await _workflow_state(db, invoice.id)
    payload.outcome_unknown_since = recorded_unknown_since(state)
    # The job an earlier attempt queued but never saw finish, and the dates
    # earlier attempts were sent with, read exactly as the push reads them
    # (one helper): a date-narrowed lookup searches each, and Blackbaud
    # refuses "none" past an unseen job (decisions §603).
    apply_recorded_attempts(payload, state)
    return payload


async def _workflow_state(db: AsyncSession, invoice_id) -> dict | None:
    """The invoice's ``WorkflowInstance.state_data`` (None without one)."""
    from sqlalchemy import select

    from app.models.workflow import WorkflowInstance

    return (
        await db.execute(
            select(WorkflowInstance.state_data).where(WorkflowInstance.invoice_id == invoice_id)
        )
    ).scalar_one_or_none()


async def find_orphan(org, payload):
    """Step 2 of the lookup, no lock and no session: open the adapter and run
    its read-only lookup. Returns the ``FoundBill`` or None; raises
    :class:`VoidRefused` (``erp_lookup_unsupported`` / ``erp_lookup_failed``)."""
    from fastapi import status as http_status

    from app.services.erp_adapters import get_erp_adapter
    from app.services.provider_credentials import provider_config

    await _refuse_suspended_erp(org)

    async def _run():
        try:
            config = await provider_config(org, "erp") or dict(_LOCAL_ERP)
            adapter = get_erp_adapter(config)
        except Exception:  # noqa: BLE001 — no adapter, nothing to search
            raise _refused(ERP_LOOKUP_FAILED, http_status.HTTP_502_BAD_GATEWAY) from None
        if getattr(adapter, "supports_bill_lookup", False) is not True:
            raise _refused(ERP_LOOKUP_UNSUPPORTED, http_status.HTTP_409_CONFLICT)
        try:
            return await adapter.find_posted_bill(payload)
        except NotImplementedError:
            raise _refused(ERP_LOOKUP_UNSUPPORTED, http_status.HTTP_409_CONFLICT) from None
        except Exception as exc_:  # noqa: BLE001 — unknown is never "not posted"
            logger.warning("erp orphan lookup failed (%s)", exc_.__class__.__name__)
            raise _refused(ERP_LOOKUP_FAILED, http_status.HTTP_502_BAD_GATEWAY) from None

    try:
        return await asyncio.wait_for(_run(), LOOKUP_TIMEOUT_S)
    except TimeoutError:
        raise _refused(ERP_LOOKUP_FAILED, http_status.HTTP_502_BAD_GATEWAY) from None


async def _audit_invoice(
    db: AsyncSession, invoice: Invoice, *, action: str, actor_id, details: dict
) -> None:
    from app.services.audit_dispatch import dispatch_audit

    await dispatch_audit(
        db,
        correlation_id=invoice.correlation_id or uuid.uuid4(),
        organization_id=invoice.organization_id,
        actor_id=actor_id,
        action=action,
        entity_type="invoice",
        entity_id=invoice.id,
        details=details,
    )


async def record_lookup(db: AsyncSession, invoice: Invoice, *, user, found) -> None:
    """The lookup's append-only row: who asked and what the ERP named (ids,
    a total and a status, no vendor data)."""
    await _audit_invoice(
        db,
        invoice,
        action=ACTION_INVOICE_ERP_ORPHAN_LOOKED_UP,
        actor_id=user.id,
        details={
            "found": found is not None,
            "erp_document_id": found.document_id if found is not None else None,
            "erp_status": found.status.value if found is not None else None,
        },
    )


async def begin_orphan_void(
    db: AsyncSession,
    *,
    invoice: Invoice | None,
    instance,
    user,
    reason: str,
    document_id: str,
    payload,
    exception_id: str | None = None,
) -> VoidOutcome | VoidAttempt:
    """Step 1 for a failed push's bill, under the invoice and instance locks:
    the replay, the refusals, then the marker (the caller commits it). The
    same marker as the flag's void, so the void-in-progress refusal, its
    staleness takeover and the retry door's refusal all read one field."""
    from fastapi import status as http_status

    from app.services.erp_export_gate import live_claims

    state = dict((getattr(instance, "state_data", None) or {}) if instance is not None else {})
    previous = (state.get(ERP_ORPHAN_BILL_VOIDED_KEY) or {}).get(document_id)
    if invoice is not None and isinstance(previous, dict):
        return VoidOutcome(document_id=document_id, replayed=True, status=invoice.status.value)

    verdict = orphan_lookup_refusal(invoice, instance, user)
    if verdict is not None:
        code = verdict["code"]
        if code == ERP_LOOKUP_NOT_FAILED:
            code = ERP_VOID_NO_BILL
        raise _refused(
            code,
            http_status.HTTP_403_FORBIDDEN
            if code == "role_not_permitted"
            else http_status.HTTP_409_CONFLICT,
        )
    if invoice is None:
        # Unreachable while `orphan_lookup_refusal` refuses a missing invoice
        # (`orphan_candidate`), but stated as a coded refusal rather than an
        # assert, which `python -O` strips.
        raise _refused(ERP_VOID_NO_BILL, http_status.HTTP_409_CONFLICT)
    if live_pending(invoice) is not None:
        raise _refused(ERP_VOID_IN_PROGRESS, http_status.HTTP_409_CONFLICT)
    claim = (await live_claims(db, [invoice.id])).get(invoice.id)
    if claim is not None:
        raise _refused(ERP_VOID_CLAIMED, http_status.HTTP_409_CONFLICT, claim=claim)

    attempt = VoidAttempt(
        attempt_id=str(uuid.uuid4()),
        document_id=document_id,
        invoice_status=invoice.status,
        lookup_payload=payload,
    )
    invoice.erp_void_pending = {
        "attempt_id": attempt.attempt_id,
        "exception_id": exception_id,
        "document_id": document_id,
        "actor_id": str(user.id),
        "reason": reason,
        "source": "orphan",
        "started_at": datetime.now(UTC).isoformat(),
    }
    return attempt


async def finish_orphan_void(
    db: AsyncSession,
    *,
    attempt: VoidAttempt,
    answer: ErpAnswer,
    invoice: Invoice | None,
    instance,
    user,
    reason: str,
    exception_id: str | None = None,
    erp_type: str | None = None,
) -> VoidOutcome:
    """Step 3 for a failed push's bill, under the re-taken locks: the marker
    must still be this attempt's and the invoice still `failed` with no bill
    of its own; otherwise the orphan record (as the flag's void). Then the
    void is recorded on the workflow state, an append-only
    ``invoice.erp_orphan_bill_voided`` row is written and the marker cleared.
    No transition: the invoice stays `failed`. The push's possibly-posted
    record is left as it is — one bill voided does not prove there is no
    other — so a retry's own lookup still runs first."""
    from fastapi import status as http_status

    if invoice is None or not _ours(invoice, attempt):
        if not answer.already_gone and invoice is not None:
            await record_orphaned_void(
                db,
                attempt=attempt,
                exception=None,
                invoice=invoice,
                user=user,
                void_result="voided",
                erp_type=erp_type,
            )
        raise _refused(ERP_VOID_IN_PROGRESS, http_status.HTTP_409_CONFLICT)
    if not _still_holds(invoice, attempt):
        if not answer.already_gone:
            await record_orphaned_void(
                db,
                attempt=attempt,
                exception=None,
                invoice=invoice,
                user=user,
                void_result="voided",
                erp_type=erp_type,
            )
        invoice.erp_void_pending = None
        raise _refused(ERP_VOID_NO_BILL, http_status.HTTP_409_CONFLICT)

    now = datetime.now(UTC)
    record = {
        "document_id": attempt.document_id,
        "exception_id": exception_id,
        "voided_at": now.isoformat(),
        "actor_id": str(user.id),
        "already_gone": answer.already_gone,
        "attempt_id": attempt.attempt_id,
    }
    invoice.erp_void_pending = None
    if instance is not None:
        state = dict(instance.state_data or {})
        voided = dict(state.get(ERP_ORPHAN_BILL_VOIDED_KEY) or {})
        voided[attempt.document_id] = record
        state[ERP_ORPHAN_BILL_VOIDED_KEY] = voided
        instance.state_data = state
    await _audit_invoice(
        db,
        invoice,
        action=ACTION_INVOICE_ERP_ORPHAN_VOIDED,
        actor_id=user.id,
        details={
            "invoice_id": str(invoice.id),
            "erp_document_id": attempt.document_id,
            "exception_id": exception_id,
            "erp_status_read": answer.read,
            "already_gone": answer.already_gone,
            "reason": reason,
            "voided_at": now.isoformat(),
        },
    )
    return VoidOutcome(document_id=attempt.document_id, replayed=False, status=invoice.status.value)


async def notify_flag_on_posted_bill(
    db: AsyncSession, *, exception: APException, invoice: Invoice | None
) -> None:
    """Tell the people who may void it that a `duplicate` / `fraud_flag` opened
    on an invoice whose bill is already in the ERP, where it is payable past our
    gate. Called from ``exception_service.create_exception``; best-effort,
    never raises. A caller that passed only the invoice id (Positive Pay) has it
    loaded here.

    Recipients are the org's active users whose EFFECTIVE permissions include
    ``payment.void`` (a custom role granting it included, an AP manager without
    it not): the message tells its reader to void the bill, so it goes to the
    people the endpoint lets do that (decisions §542). The body runs in a
    savepoint, so a failed statement in it cannot abort the caller's
    transaction, which holds the flag being raised."""
    if not is_void_candidate(exception):
        return
    try:
        async with db.begin_nested():
            if invoice is None:
                invoice = await db.get(Invoice, exception.invoice_id)
            if not bill_holder(invoice):
                return
            from app.api.permissions import PERM_PAYMENT_VOID
            from app.models.notification import EVENT_ERP_BILL_FLAGGED
            from app.services.notification_dispatch import (
                notify_event,
                resolve_permission_user_ids,
            )
            from app.services.notification_templates import render_erp_bill_flagged

            recipients = await resolve_permission_user_ids(
                exception.organization_id, PERM_PAYMENT_VOID
            )
            if not recipients:
                return
            await notify_event(
                db,
                correlation_id=invoice.correlation_id or uuid.uuid4(),
                organization_id=exception.organization_id,
                event_type=EVENT_ERP_BILL_FLAGGED,
                entity_id=exception.id,
                recipient_user_ids=recipients,
                rendered=render_erp_bill_flagged(
                    exception_type=exception.exception_type,
                    invoice_number=invoice.invoice_number,
                ),
                entity_type="exception",
            )
    except Exception:  # noqa: BLE001 — a notice must never break raising the flag
        logger.exception("erp bill flagged notice failed for exception=%s", exception.id)
