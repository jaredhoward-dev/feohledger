"""What a Slack or Teams Approve / Reject click does, once the request is
known to come from the provider.

The Slack and Teams interactivity routes differ only in how the provider signs
its POST, where the action token sits in the payload, and how the reply is
shaped. Everything after that is one flow, here, so the two doors cannot drift:

* **An unverifiable token** (malformed, forged, wrong channel) or an unknown
  tenant gets ``None``: the route answers with its opaque ack, the same as a bad
  request signature. Nothing about the tenant or the invoice is said.
* **A genuinely signed token** gets an honest :class:`ChatReply`: what
  happened, or why nothing did, and a link to open the invoice in the app. That
  covers an expired button (verified with ``ignore_expiry`` only so the reply
  can say so), an unavailable or unpermitted reviewer, an owed Terms
  acceptance, a spent message, an invoice no longer awaiting review or whose
  figures changed, and a refusal by the review rules (thresholds, segregation
  of duties, the CFO gate).
* **Reject never rejects from the chat message.** A rejection needs a reason:
  the submitter, and for a portal invoice the supplier, reads it as what to fix,
  and the in-app, mobile and bulk rejects all require one. So the Reject click
  answers with the email-action reason page for the same reviewer
  (``build_reject_reason_token``); the rejection happens there, with the
  reviewer's own words (decisions §668).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.email_actions import (
    LEGAL_ACCEPTANCE_MESSAGE,
    _claim_jti,
    _load_reviewer,
    _release_jti,
    _resolve_org,
    _tenant_session,
    is_claimed,
    may_approve,
    owes_legal_acceptance,
)
from app.config import settings
from app.models.invoice import Invoice, InvoiceStatus
from app.services import review as review_svc
from app.services.email_action_token import (
    ACTION_APPROVE,
    FACTS_CHANGED_MESSAGE,
    ActionToken,
    approval_facts_changed,
    build_reject_reason_token,
    email_action_url,
    verify_action_token,
)
from app.utils.http import detail_text
from app.utils.tenant_urls import invoice_url

logger = logging.getLogger(__name__)

OPEN_INVOICE_LABEL = "Open invoice"
REASON_LABEL = "Give a reason and reject"

EXPIRED_MESSAGE = (
    "This approval button has expired, so nothing was recorded. Review the invoice in the app."
)
NOT_AWAITING_MESSAGE = (
    "This invoice is no longer awaiting review, so nothing was recorded. "
    "It may already have been approved, rejected or reassigned."
)
ALREADY_USED_MESSAGE = "A decision was already recorded from this message."
UNAVAILABLE_MESSAGE = (
    "Your account could not be verified for this action, so nothing was recorded. "
    "Sign in to the app to review the invoice."
)
NOT_PERMITTED_MESSAGE = (
    "Your account is not permitted to approve or reject invoices, so nothing was "
    "recorded. Ask your administrator."
)
FAILED_MESSAGE = (
    "That action could not be completed, so nothing was recorded. Review it in the app."
)


@dataclass(frozen=True)
class ChatReply:
    """An honest answer to a signed click: the text, and the one link to show.

    ``link`` is ``None`` when the tenant has no base URL configured; the route
    then sends the text alone."""

    text: str
    link: str | None = None
    link_label: str = OPEN_INVOICE_LABEL


async def expired_reply(
    ctrl_db: AsyncSession, token: str | None, *, channel: str
) -> ChatReply | None:
    """The answer for a token the route's strict verify refused.

    A genuinely signed token that has only expired gets an honest "expired"
    with the invoice link; anything else (malformed, forged, wrong channel)
    gets ``None``, the opaque ack. ``ignore_expiry`` is used only to word this
    reply: nothing is ever decided on a token verified that way."""
    decoded = verify_action_token(
        token, settings.email_action_signing_key, expected_channel=channel, ignore_expiry=True
    )
    if decoded is None:
        logger.warning("%s interactivity: invalid action token", channel)
        return None
    org = await _resolve_org(ctrl_db, decoded.tenant_slug)
    if org is None:
        logger.warning("%s interactivity: unknown tenant", channel)
        return None
    return ChatReply(EXPIRED_MESSAGE, invoice_url(org.slug, org.settings, decoded.invoice_id))


async def run_chat_action(
    ctrl_db: AsyncSession, decoded: ActionToken, *, channel: str
) -> ChatReply | None:
    """Act on one click whose token the route verified (signature, expiry,
    channel). ``None`` means "answer opaquely" (the tenant is unknown)."""
    org = await _resolve_org(ctrl_db, decoded.tenant_slug)
    if org is None:
        logger.warning("%s interactivity: unknown tenant", channel)
        return None
    open_url = invoice_url(org.slug, org.settings, decoded.invoice_id)

    def reply(text: str) -> ChatReply:
        return ChatReply(text, open_url)

    reviewer = await _load_reviewer(ctrl_db, decoded.actor_id, org.id)
    if reviewer is None:
        logger.warning("%s interactivity: reviewer unavailable", channel)
        return reply(UNAVAILABLE_MESSAGE)
    if not may_approve(reviewer):
        logger.warning("%s interactivity: reviewer not permitted", channel)
        return reply(NOT_PERMITTED_MESSAGE)
    # Owes a Terms / Privacy acceptance: refused before the claim, so the
    # button still works once they accept in the app (decisions §505).
    if await owes_legal_acceptance(ctrl_db, reviewer):
        logger.info("%s interactivity: reviewer owes a legal acceptance", channel)
        return reply(LEGAL_ACCEPTANCE_MESSAGE)

    if decoded.action != ACTION_APPROVE:
        return await _reason_page_reply(org, decoded, reply)

    # Single-use consume on the message's button PAIR — a re-clicked button
    # can't double-act, and once one button is used the other is spent too.
    # Released below when nothing was recorded, so the reviewer can still act.
    if not await _claim_jti(decoded):
        return reply(ALREADY_USED_MESSAGE)

    reviewer_roles = {r.name for r in (reviewer.roles or [])}
    try:
        async with _tenant_session(org) as db:
            committed, text = await _apply_approve(
                db, decoded, reviewer, reviewer_roles, org_settings=org.settings
            )
            if committed:
                await db.commit()
            else:
                await db.rollback()
                await _release_jti(decoded)
            return reply(text)
    except HTTPException as exc:
        # Threshold / CFO gate / segregation: the review rules refused this
        # reviewer. Say which, as the email door does, and release the claim.
        await _release_jti(decoded)
        detail = detail_text(exc.detail)
        return reply(f"Nothing was recorded: {detail}" if detail else FAILED_MESSAGE)
    except Exception:  # noqa: BLE001 — never surface a stack trace on a public route
        logger.exception("%s interactivity: action failed for action=%s", channel, decoded.action)
        await _release_jti(decoded)
        return reply(FAILED_MESSAGE)


async def _reason_page_reply(org, decoded: ActionToken, reply) -> ChatReply:
    """The Reject click: check the message still stands, then hand out the
    reason page. Read-only; nothing is claimed until the reason is submitted."""
    async with _tenant_session(org) as db:
        invoice = (
            await db.execute(select(Invoice).where(Invoice.id == decoded.invoice_id))
        ).scalar_one_or_none()
        current_round = (
            await review_svc.review_round_of(db, invoice.id) if invoice is not None else 0
        )
    if invoice is None or invoice.status != InvoiceStatus.ready_for_review:
        return reply(NOT_AWAITING_MESSAGE)
    if approval_facts_changed(decoded, invoice, review_round=current_round):
        return reply(FACTS_CHANGED_MESSAGE)
    if await is_claimed(decoded):
        return reply(ALREADY_USED_MESSAGE)
    reason_token = build_reject_reason_token(decoded, settings.email_action_signing_key)
    if reason_token is None:
        return reply(FAILED_MESSAGE)
    return ChatReply(
        f"To reject invoice {invoice.invoice_number}, give the submitter a reason for "
        "what to fix. Nothing is recorded until you confirm.",
        email_action_url(settings.api_public_url, reason_token),
        REASON_LABEL,
    )


async def _apply_approve(
    db, decoded: ActionToken, reviewer, reviewer_roles, *, org_settings: dict | None = None
) -> tuple[bool, str]:
    """Approve against a row-locked invoice. Returns (commit?, reply text).

    ``org_settings`` is threaded for the same reason as the email door: this is
    the same approval decision, so it must read the org's own ``fraud_rules`` /
    ``matching`` tolerances / structuring window, not the platform defaults.
    May raise HTTPException (threshold / segregation / CFO gate)."""
    from app.services.review import awaiting_review
    from app.services.workflow_engine import get_invoice_for_update

    invoice = await get_invoice_for_update(db, decoded.invoice_id)
    # The one review-stage predicate every decision door reads.
    if not awaiting_review(invoice):
        return False, NOT_AWAITING_MESSAGE
    # The message's figures, checked against the row under the lock — an edit
    # since the post was sent is re-reviewed in the app, not approved from chat.
    if approval_facts_changed(
        decoded, invoice, review_round=await review_svc.review_round_of(db, invoice.id)
    ):
        return False, FACTS_CHANGED_MESSAGE

    await review_svc.approve_invoice(
        db,
        invoice,
        actor_id=reviewer.id,
        actor_name=reviewer.full_name,
        actor_roles=reviewer_roles,
        org_settings=org_settings,
    )
    # A multi-level chain leaves the invoice in `ready_for_review` for the
    # next approver — don't say "approved" for a payable that isn't cleared.
    if invoice.status is not InvoiceStatus.approved:
        return True, (
            f"Your approval of invoice {invoice.invoice_number} was recorded. "
            "It still needs a further approval."
        )
    return True, f"Invoice {invoice.invoice_number} approved. Thank you."
