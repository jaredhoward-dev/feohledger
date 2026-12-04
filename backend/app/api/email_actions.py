"""Email approval — approve / reject an assigned invoice from an email link.

``GET  /api/invoices/email-action/{token}``          — PUBLIC, renders a confirm page
``POST /api/invoices/email-action/{token}/confirm``  — PUBLIC, performs the action

The single-action token (built in :mod:`app.services.email_action_token`) IS the
credential — there is no JWT and no session, so both routes are public-by-design
and live in ``ALTERNATE_AUTH``. The token is HMAC-signed over the tenant +
invoice + reviewer + action + expiry, so it can't be forged or have its action
flipped.

Two-step on purpose: the **GET only renders an HTML confirmation page** — it
never mutates — so an email link-prefetcher or corporate security scanner that
issues a bare GET can't auto-approve an invoice. The state change happens only
on the **POST** the reviewer submits from that page.

The POST re-runs the *normal* :mod:`app.services.review` approve/reject path as
the reviewer named in the token, so segregation of duties, the approval
thresholds, the CFO gate, the immutable audit row, and the approval digital
signature all apply exactly as if they had logged in. Single-use is layered:
the workflow state machine (the invoice must be in ``ready_for_review``) plus a
Redis consume on the token's PAIR (``ActionToken.consume_key``) — redeeming
either link of a message spends both, which closes the reject→resubmit replay
window.
"""

from __future__ import annotations

import html
import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, Form, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.api.permissions import PERM_INVOICE_APPROVE, effective_permissions
from app.config import settings
from app.database import _make_tenant_url, get_control_db
from app.db_engine import create_async_engine
from app.models.invoice import Invoice, InvoiceStatus
from app.models.organization import Organization
from app.models.user import User
from app.schemas.workflow import RejectRequest
from app.services import legal_acceptance
from app.services import review as review_svc
from app.services.email_action_token import (
    ACTION_APPROVE,
    FACTS_CHANGED_MESSAGE,
    ActionToken,
    approval_facts_changed,
    verify_action_token,
)
from app.utils.currency_code import iso_currency_or_none
from app.utils.http import detail_text
from app.utils.tenant_urls import invoice_url

logger = logging.getLogger(__name__)

public_router = APIRouter(prefix="/invoices", tags=["email-approval"])

_CONSUMED_PREFIX = "email_action:consumed:"


def may_approve(reviewer: User) -> bool:
    """Is this reviewer allowed to decide an invoice, out of the app?

    Gates on the same granular permission the in-app route does
    (``workflow.py`` → ``require_permission(PERM_INVOICE_APPROVE)``), not on a
    hardcoded role-name set. The out-of-app surfaces must not be a *weaker* door
    than the in-app one — and they must not be a needlessly *narrower* one
    either: the whole point of the permission layer is that an org can mint a
    custom role carrying ``invoice.approve``, and such a reviewer could approve
    in the app while every approval email, Slack button and Teams card sent to
    them dead-ended on "not permitted".

    For the four system roles this is exactly equivalent to the role-name set it
    replaces — ``ROLE_DEFAULT_PERMISSIONS`` grants ``invoice.approve`` to
    admin / ap_manager / cfo and to no one else — so nothing about the built-in
    matrix changes. Shared with the Slack and Teams interactivity endpoints so
    the three surfaces can't drift.
    """
    return PERM_INVOICE_APPROVE in effective_permissions(reviewer.roles or ())


#: What every token door says to a reviewer who owes a Terms / Privacy
#: acceptance (decisions §505): the accept step lives in the app.
LEGAL_ACCEPTANCE_MESSAGE = (
    "Please sign in to the app and accept the current Terms of Service and "
    "Privacy Policy before approving or rejecting invoices."
)


async def owes_legal_acceptance(ctrl_db: AsyncSession, reviewer: User) -> bool:
    """Does the reviewer named in an action token owe a Terms / Privacy
    acceptance?

    The email link and the Slack / Teams buttons act for a person on a signed
    token, not a JWT, so they never reach ``get_current_user``'s gate; each
    door asks this right after :func:`may_approve` and refuses as that check
    does, before the token's single-use claim, so the link still works once
    the reviewer has accepted (decisions §505). Shared so the three doors
    cannot drift."""
    return await legal_acceptance.requires_acceptance(ctrl_db, reviewer)


# ---------------------------------------------------------------------------
# Minimal, self-contained HTML rendering (no SPA dependency, no external assets)
# ---------------------------------------------------------------------------


#: These pages style themselves with inline `style` attributes, which the API's
#: global `default-src 'none'` would refuse (style falls back to default-src),
#: so they carry their own policy: inline style and a form posted back to this
#: origin, nothing else; no script from anywhere (decisions §664).
EMAIL_ACTION_PAGE_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; "
    "base-uri 'none'; form-action 'self'"
)


def _page(title: str, body: str, *, status_code: int = 200) -> HTMLResponse:
    doc = (
        "<!doctype html><html lang=en><head><meta charset=utf-8>"
        '<meta name=viewport content="width=device-width,initial-scale=1">'
        "<meta name=robots content=noindex>"  # keep approval links out of search indexes
        f"<title>{html.escape(title)}</title></head>"
        '<body style="font-family:system-ui,sans-serif;max-width:34rem;margin:3rem auto;'
        'padding:0 1rem;color:#1f2937;line-height:1.5">'
        f"{body}</body></html>"
    )
    return HTMLResponse(
        content=doc,
        status_code=status_code,
        headers={"Content-Security-Policy": EMAIL_ACTION_PAGE_CSP},
    )


def _open_link(open_url: str | None) -> str:
    """The "Open invoice in the app" link every page shows once the tenant is
    known. Empty when no tenant base URL is configured: no link beats a
    relative one that resolves against the API host."""
    if not open_url:
        return ""
    return (
        f'<p><a href="{html.escape(open_url, quote=True)}" '
        'style="color:#1d4ed8">Open invoice in the app</a></p>'
    )


def _org_invoice_url(org: Organization, invoice_id: uuid.UUID) -> str | None:
    return invoice_url(org.slug, org.settings, invoice_id)


def _invalid_link_page() -> HTMLResponse:
    return _page(
        "Link invalid or expired",
        "<h1>This link is invalid or has expired</h1>"
        "<p>Email approval links expire for security. Please sign in to the app "
        "to review this invoice.</p>",
        status_code=400,
    )


def _info_page(title: str, message: str, open_url: str | None = None) -> HTMLResponse:
    return _page(
        title,
        f"<h1>{html.escape(title)}</h1><p>{html.escape(message)}</p>{_open_link(open_url)}",
    )


def _invoice_ref(invoice: Invoice) -> str:
    ref = f"Invoice {invoice.invoice_number} ({invoice.vendor_name})"
    if invoice.amount is not None:
        # No code at all when the invoice records none, or a malformed legacy
        # value no reader could use (decisions §473).
        currency = iso_currency_or_none(invoice.currency)
        code = f"{currency} " if currency else ""
        ref += f" for {code}{invoice.amount:,.2f}"
    return ref


#: The one rule for a rejection reason, shared with the in-app reject
#: (``RejectRequest``): required, and no longer than the app accepts.
_REASON_MAX = 2000


def _reason_error(reason: str) -> str | None:
    """Why ``reason`` cannot reject an invoice, or ``None`` when it can."""
    if not reason.strip():
        return "Enter a reason. The submitter sees it as the instruction for what to fix."
    try:
        RejectRequest(reason=reason.strip())
    except ValidationError:
        return f"Keep the reason under {_REASON_MAX} characters."
    return None


def _confirm_page(
    token: str,
    action: str,
    invoice: Invoice,
    *,
    open_url: str | None = None,
    error: str | None = None,
    reason: str = "",
) -> HTMLResponse:
    ref = html.escape(_invoice_ref(invoice))
    verb = "Approve" if action == ACTION_APPROVE else "Reject"
    colour = "#16a34a" if action == ACTION_APPROVE else "#dc2626"
    action_url = f"/api/invoices/email-action/{html.escape(token, quote=True)}/confirm"
    error_html = (
        f'<p id=reason-error role=alert style="color:#b91c1c">{html.escape(error)}</p>'
        if error
        else ""
    )
    reason_field = (
        ""
        if action == ACTION_APPROVE
        else (
            "<p><label for=reason>Reason (required)</label><br>"
            '<textarea id=reason name=reason rows=3 required maxlength="'
            f'{_REASON_MAX}" style="width:100%;box-sizing:border-box" '
            + ("aria-describedby=reason-error aria-invalid=true " if error else "")
            + 'placeholder="What should the submitter fix?">'
            f"{html.escape(reason)}</textarea></p>"
            f"{error_html}"
        )
    )
    body = (
        f"<h1>{verb} invoice?</h1>"
        f"<p>You are about to <strong>{verb.lower()}</strong> {ref}.</p>"
        f"{_open_link(open_url)}"
        f'<form method=post action="{action_url}">'
        f"{reason_field}"
        f'<button type=submit style="background:{colour};color:#fff;border:0;'
        'padding:10px 20px;border-radius:4px;font-size:1rem;cursor:pointer">'
        f"Confirm {verb.lower()}</button>"
        "</form>"
    )
    return _page(f"{verb} invoice", body, status_code=422 if error else 200)


# ---------------------------------------------------------------------------
# Shared resolution: token -> (org, tenant-session-factory, invoice, reviewer)
# ---------------------------------------------------------------------------


async def _resolve_org(ctrl_db: AsyncSession, slug: str) -> Organization | None:
    result = await ctrl_db.execute(select(Organization).where(Organization.slug == slug))
    return result.scalar_one_or_none()


@asynccontextmanager
async def _tenant_session(org: Organization) -> AsyncIterator[AsyncSession]:
    """Open a short-lived session bound to the tenant DB, disposed on exit.

    A fresh per-call engine (``pool_size=1``) — same shape as
    ``peppol_receive`` / email-intake — not the module-global pool: this route
    has no ``get_tenant_db`` dependency (the token, not a header, carries the
    tenant), and a per-call engine keeps the connection on the request's own
    event loop and is overridable/clean in tests."""
    engine = create_async_engine(_make_tenant_url(org.db_name), pool_size=1, max_overflow=0)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            yield session
    finally:
        await engine.dispose()


async def _load_reviewer(
    ctrl_db: AsyncSession, actor_id: uuid.UUID, org_id: uuid.UUID
) -> User | None:
    """Load the reviewer named in the token, scoped to the token's org, with
    roles eager-loaded. Returns None if missing, inactive, or wrong org."""
    result = await ctrl_db.execute(
        select(User).options(selectinload(User.roles)).where(User.id == actor_id)
    )
    user = result.scalar_one_or_none()
    if user is None or not user.is_active or user.organization_id != org_id:
        return None
    return user


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@public_router.get("/email-action/{token}", response_class=HTMLResponse)
async def email_action_confirm_page(
    token: str,
    ctrl_db: AsyncSession = Depends(get_control_db),
) -> HTMLResponse:
    """Render the confirmation page for an email-approval link. Read-only —
    never mutates (so prefetchers can't auto-approve)."""
    decoded = verify_action_token(token, settings.email_action_signing_key)
    if decoded is None:
        return _invalid_link_page()

    org = await _resolve_org(ctrl_db, decoded.tenant_slug)
    if org is None:
        return _invalid_link_page()

    async with _tenant_session(org) as db:
        invoice = (
            await db.execute(select(Invoice).where(Invoice.id == decoded.invoice_id))
        ).scalar_one_or_none()
        # The round the invoice is in now (decisions §379), read in the same
        # session: a link from a round a recall or a rejection ended is stale.
        current_round = (
            await review_svc.review_round_of(db, invoice.id) if invoice is not None else 0
        )

    if invoice is None:
        return _invalid_link_page()
    open_url = _org_invoice_url(org, invoice.id)
    if invoice.status != InvoiceStatus.ready_for_review:
        return _info_page(
            "No longer awaiting review",
            "This invoice is no longer awaiting review — it may already have been "
            "approved, rejected, or reassigned. Sign in to the app to see its status.",
            open_url,
        )
    # The page shows the invoice as it is NOW; an Approve link minted for other
    # figures must not ask the reviewer to confirm these ones.
    if approval_facts_changed(decoded, invoice, review_round=current_round):
        return _info_page("Invoice has changed", FACTS_CHANGED_MESSAGE, open_url)
    return _confirm_page(token, decoded.action, invoice, open_url=open_url)


@public_router.post("/email-action/{token}/confirm", response_class=HTMLResponse)
async def email_action_perform(
    token: str,
    reason: str = Form(default=""),
    ctrl_db: AsyncSession = Depends(get_control_db),
) -> HTMLResponse:
    """Perform the approve/reject encoded in the token, as the named reviewer."""
    decoded = verify_action_token(token, settings.email_action_signing_key)
    if decoded is None:
        return _invalid_link_page()

    org = await _resolve_org(ctrl_db, decoded.tenant_slug)
    if org is None:
        return _invalid_link_page()

    open_url = _org_invoice_url(org, decoded.invoice_id)
    reviewer = await _load_reviewer(ctrl_db, decoded.actor_id, org.id)
    if reviewer is None:
        return _info_page(
            "Account unavailable",
            "Your account could not be verified for this action. Please sign in to "
            "the app to review this invoice.",
            open_url,
        )
    reviewer_roles = {r.name for r in (reviewer.roles or [])}
    if not may_approve(reviewer):
        return _info_page(
            "Not permitted",
            "Your account is not permitted to approve or reject invoices. Please "
            "contact your administrator.",
            open_url,
        )
    if await owes_legal_acceptance(ctrl_db, reviewer):
        return _info_page("Terms acceptance required", LEGAL_ACCEPTANCE_MESSAGE, open_url)

    # Single-use consume on the token jti — claim it BEFORE mutating, release it
    # if the action turns out not to be applicable / permitted so the reviewer
    # can still act in-app. A genuine success keeps the claim for the token TTL.
    consumed = await _claim_jti(decoded)
    if not consumed:
        return _info_page(
            "Already used",
            "This approval link has already been used. Sign in to the app to see "
            "the invoice's current status.",
            open_url,
        )

    try:
        async with _tenant_session(org) as db:
            result = await _apply_action(
                db,
                decoded,
                reviewer,
                reviewer_roles,
                reason,
                org_settings=org.settings,
                token=token,
                open_url=open_url,
            )
            if result.committed:
                await db.commit()
            else:
                await db.rollback()
                await _release_jti(decoded)
            return result.page
    except HTTPException as exc:
        # Threshold / CFO gate / segregation — the reviewer genuinely can't take
        # this action from email. Release the claim so they can sign in instead.
        await _release_jti(decoded)
        return _info_page("Action not allowed", detail_text(exc.detail) or "", open_url)
    except Exception:  # noqa: BLE001 — never surface a stack trace on a public route
        logger.exception("email_action: unexpected failure for action=%s", decoded.action)
        await _release_jti(decoded)
        return _page(
            "Something went wrong",
            "<h1>Something went wrong</h1><p>Please sign in to the app to review this invoice.</p>"
            f"{_open_link(open_url)}",
            status_code=500,
        )


class _ActionResult:
    __slots__ = ("committed", "page")

    def __init__(self, committed: bool, page: HTMLResponse):
        self.committed = committed
        self.page = page


async def _apply_action(
    db: AsyncSession,
    decoded: ActionToken,
    reviewer: User,
    reviewer_roles: set[str],
    reason: str,
    *,
    org_settings: dict | None = None,
    token: str = "",
    open_url: str | None = None,
) -> _ActionResult:
    """Run the approve/reject against a row-locked invoice. Returns whether to
    commit + the page to render. May raise HTTPException (threshold/segregation/
    CFO gate) — the caller releases the jti claim and renders the detail.

    ``org_settings`` must be threaded through: approving from an email is the
    same decision as approving in-app, so it has to read the same org
    ``fraud_rules`` / ``matching`` tolerances / structuring window. Omitting it
    reverted all of them to the platform default for this one door.

    A rejection needs a reason, as it does in the app: the submitter (and, for
    a portal invoice, the supplier) reads it as what to fix. A blank one
    re-renders the form with the error, rolled back and with the link's claim
    released, so the reviewer can fill it in and submit again."""
    from app.services.review import awaiting_review
    from app.services.workflow_engine import get_invoice_for_update

    invoice = await get_invoice_for_update(db, decoded.invoice_id)
    # The one review-stage predicate every decision door reads.
    if not awaiting_review(invoice):
        return _ActionResult(
            False,
            _info_page(
                "No longer awaiting review",
                "This invoice is no longer awaiting review — it may already have "
                "been approved, rejected, or reassigned.",
                open_url,
            ),
        )
    # Re-checked under the row lock: the confirm page's check ran on a read
    # that an edit may have overtaken since.
    if approval_facts_changed(
        decoded, invoice, review_round=await review_svc.review_round_of(db, invoice.id)
    ):
        return _ActionResult(
            False, _info_page("Invoice has changed", FACTS_CHANGED_MESSAGE, open_url)
        )
    if decoded.action != ACTION_APPROVE:
        error = _reason_error(reason)
        if error is not None:
            return _ActionResult(
                False,
                _confirm_page(
                    token,
                    decoded.action,
                    invoice,
                    open_url=open_url,
                    error=error,
                    reason=reason[:_REASON_MAX],
                ),
            )

    if decoded.action == ACTION_APPROVE:
        await review_svc.approve_invoice(
            db,
            invoice,
            actor_id=reviewer.id,
            actor_name=reviewer.full_name,
            actor_roles=reviewer_roles,
            org_settings=org_settings,
        )
        # A multi-level approval chain records THIS level and leaves the invoice
        # in `ready_for_review` for the next approver — `approve_invoice` returns
        # early without transitioning. Reporting "has been approved" there tells
        # the reviewer the payable is cleared when it still needs someone else,
        # so read the resulting status rather than assuming the happy path.
        if invoice.status is InvoiceStatus.approved:
            return _ActionResult(
                True,
                _info_page(
                    "Invoice approved",
                    f"{_invoice_ref(invoice)} has been approved. Thank you.",
                    open_url,
                ),
            )
        return _ActionResult(
            True,
            _info_page(
                "Approval recorded",
                f"Your approval of {_invoice_ref(invoice)} has been recorded. It still "
                "needs a further approval before it is cleared for payment.",
                open_url,
            ),
        )

    await review_svc.reject_invoice(
        db,
        invoice,
        actor_id=reviewer.id,
        actor_name=reviewer.full_name,
        reason=reason.strip(),
    )
    return _ActionResult(
        True,
        _info_page(
            "Invoice rejected",
            f"{_invoice_ref(invoice)} has been rejected.",
            open_url,
        ),
    )


# ---------------------------------------------------------------------------
# Redis single-use consume
# ---------------------------------------------------------------------------


async def _claim_jti(decoded: ActionToken) -> bool:
    """Atomically claim the token's pair. True = first use (proceed); False =
    already consumed. TTL matches the token validity so the key self-expires.

    Claims ``consume_key`` — the message's Approve/Reject PAIR — not the
    individual ``jti``: one message carries one decision, so the sibling link
    must not survive the invoice cycling back to ``ready_for_review``."""
    from app.redis import get_redis

    r = await get_redis()
    ttl = max(1, settings.email_action_ttl_hours * 3600)
    # SET NX EX — only set if absent. Returns True on first claim.
    claimed = await r.set(f"{_CONSUMED_PREFIX}{decoded.consume_key}", "1", nx=True, ex=ttl)
    return bool(claimed)


async def is_claimed(decoded: ActionToken) -> bool:
    """Has the token's pair already been redeemed? A read, not a claim: the
    chat Reject door asks it before handing out a reason page for a message
    whose decision is already spent."""
    from app.redis import get_redis

    r = await get_redis()
    return bool(await r.exists(f"{_CONSUMED_PREFIX}{decoded.consume_key}"))


async def _release_jti(decoded: ActionToken) -> None:
    """Release a previously-claimed jti (best-effort) so a not-applicable /
    not-permitted attempt doesn't permanently burn the link."""
    try:
        from app.redis import get_redis

        r = await get_redis()
        await r.delete(f"{_CONSUMED_PREFIX}{decoded.consume_key}")
    except Exception:  # noqa: BLE001
        logger.warning("email_action: failed releasing jti claim")
