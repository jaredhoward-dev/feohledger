"""Tell the approvers an invoice is waiting for them (decisions §667).

``invoice_assigned`` used to fire only from ``POST /invoices/{id}/assign``,
adaptive routing and escalation, so under the ``specific``, ``auto`` and
``chain`` strategies nobody was told an invoice had entered review, and a
chain's next level learned of its turn only from the queue or an escalation.
Two moments now notify, both through the same ``invoice_assigned`` event, so
the email and the Slack / Teams message carry their Approve / Reject actions:

* **Entering review** — every transition into ``ready_for_review``
  (``workflow_engine.transition_invoice``'s notification hook): the current
  level's approvers.
* **A chain level clearing** — ``review.approve_invoice`` once a partial
  approval moves the chain on: the next level's approvers.

``manual`` sends nothing here: the person who submits picks the approver, and
``assign_reviewer`` notifies exactly them, so notifying here as well would tell
them twice. Neither moment changes who may approve; this is routing.

Recipients are a level's named approvers plus their active delegates (an
out-of-office approver's delegate can act in their place, decisions §511), or,
where nothing names them (``auto``, a chain level with no list, a chain no
level of which applies), every active user holding ``invoice.approve`` — the
set the approve door accepts. Anyone segregation of duties refuses on this
invoice, the actor who moved it, and anyone who already signed a chain level
are left out: they cannot clear it, so the message would only mislead.

Best-effort throughout, like every notification: nothing here raises into the
transition or the approval. ``notify_event`` adds the in-app rows to the
caller's session and sends the email and chat legs after the caller commits
(``services/post_commit.py``), so no third party is waited on in the
transaction.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.invoice import Invoice

_log = logging.getLogger(__name__)

#: The strategies this module notifies for. ``manual`` is notified by
#: ``review.assign_reviewer`` when the submitter picks someone.
NOTIFIED_STRATEGIES = frozenset({"specific", "auto", "chain"})


async def _org_settings(organization_id: uuid.UUID) -> dict | None:
    """The org's settings (control plane): chain routing compares its bands in
    the reporting currency. ``None`` on any miss — routing then fails closed to
    every routing-matched level, the most approvers."""
    from sqlalchemy import select

    from app.database import control_session_factory
    from app.models.organization import Organization

    try:
        async with control_session_factory() as ctrl_db:
            return (
                await ctrl_db.execute(
                    select(Organization.settings).where(Organization.id == organization_id)
                )
            ).scalar_one_or_none()
    except Exception as exc:  # noqa: BLE001 — routing falls back, never breaks the caller
        _log.warning("review notification: org settings lookup failed (%s)", type(exc).__name__)
        return None


def _named_ids(approval_config: dict) -> list[str]:
    ids = approval_config.get("approver_ids") or []
    if not ids and approval_config.get("approver_id"):
        ids = [approval_config["approver_id"]]
    return [str(x) for x in ids]


def _chain_level(instance, invoice: Invoice, approval_config: dict, org_settings) -> dict | None:
    """The chain level awaiting a decision: the recorded current level when the
    chain has state, else level 0 of the chain the invoice routes to now (state
    is created at the first approval). ``None`` when no level applies, which
    approves single-level."""
    from app.services.approval_chain import _route_chain, get_chain_progress

    chain = get_chain_progress(instance) if instance is not None else {}
    levels = (chain or {}).get("levels") or []
    if levels:
        idx = chain.get("current_level", 0)
        return levels[idx] if 0 <= idx < len(levels) else None
    applicable, _routing = _route_chain(invoice, approval_config, org_settings=org_settings)
    return applicable[0] if applicable else None


def _chain_signers(instance) -> set[str]:
    from app.services.approval_chain import get_chain_progress

    chain = get_chain_progress(instance) if instance is not None else {}
    return {
        str(a.get("user_id"))
        for level in (chain or {}).get("levels") or []
        for a in level.get("approvals") or []
    }


async def awaiting_approver_ids(
    db: AsyncSession,
    invoice: Invoice,
    *,
    actor_id: uuid.UUID | None,
    instance=None,
    approval_config: dict | None = None,
    org_settings: dict | None = None,
) -> list[uuid.UUID]:
    """Who to tell that ``invoice`` awaits them now. Empty under ``manual``,
    and when there is no approval step."""
    from app.api.permissions import PERM_INVOICE_APPROVE
    from app.services.approval_chain import active_delegates, implicated_actors
    from app.services.notification_dispatch import resolve_permission_user_ids
    from app.services.review import resolve_approval_config
    from app.services.workflow_engine import get_workflow_instance

    if instance is None:
        instance = await get_workflow_instance(db, invoice.id)
    if approval_config is None:
        approval_config = await resolve_approval_config(db, invoice, instance)
    strategy = (approval_config or {}).get("approver_strategy", "manual")
    if not approval_config or strategy not in NOTIFIED_STRATEGIES:
        return []

    named: list[str] = []
    if strategy == "specific":
        named = _named_ids(approval_config)
    elif strategy == "chain":
        if org_settings is None:
            org_settings = await _org_settings(invoice.organization_id)
        level = _chain_level(instance, invoice, approval_config, org_settings)
        if level is not None:
            signed_here = {str(a.get("user_id")) for a in level.get("approvals") or []}
            named = [str(x) for x in level.get("approver_ids") or [] if str(x) not in signed_here]

    if named:
        candidates = set(named) | set((await active_delegates(named)).values())
    else:
        # Nothing names the approvers: everyone the approve door accepts.
        candidates = {
            str(uid)
            for uid in await resolve_permission_user_ids(
                invoice.organization_id, PERM_INVOICE_APPROVE
            )
        }

    excluded = _chain_signers(instance)
    if actor_id is not None:
        excluded.add(str(actor_id))
    if approval_config.get("require_segregation", True) is not False:
        excluded |= {str(x) for x in implicated_actors(invoice)}

    recipients: list[uuid.UUID] = []
    for uid in sorted(candidates - excluded):
        try:
            recipients.append(uuid.UUID(uid))
        except (TypeError, ValueError):
            continue
    return recipients


async def notify_awaiting_approvers(
    db: AsyncSession,
    invoice: Invoice,
    *,
    actor_id: uuid.UUID | None,
    instance=None,
    approval_config: dict | None = None,
    org_settings: dict | None = None,
) -> None:
    """Send ``invoice_assigned`` to :func:`awaiting_approver_ids`. Never raises.

    Call it once the invoice is as the approvers will see it in this
    transaction: the Approve / Reject actions bind the invoice's facts and
    review round now (``review.approval_message_facts``)."""
    from app.config import settings

    if not settings.notifications_enabled:
        return
    try:
        recipients = await awaiting_approver_ids(
            db,
            invoice,
            actor_id=actor_id,
            instance=instance,
            approval_config=approval_config,
            org_settings=org_settings,
        )
        if not recipients:
            return
        from app.models.notification import EVENT_INVOICE_ASSIGNED
        from app.services.notification_dispatch import notify_event
        from app.services.notification_templates import InvoiceContext
        from app.services.payment_runs import payable_currency_code
        from app.services.review import approval_message_facts

        await notify_event(
            db,
            correlation_id=invoice.correlation_id,
            organization_id=invoice.organization_id,
            event_type=EVENT_INVOICE_ASSIGNED,
            entity_id=invoice.id,
            recipient_user_ids=recipients,
            invoice_ctx=InvoiceContext(
                invoice_number=invoice.invoice_number,
                vendor_name=invoice.vendor_name,
                amount=invoice.amount,
                currency=payable_currency_code(getattr(invoice, "currency", None)),
            ),
            action_facts=await approval_message_facts(db, invoice),
            actor_id=actor_id,
        )
    except Exception as exc:  # noqa: BLE001 — a notification never breaks the caller
        _log.warning(
            "review notification failed for invoice=%s (%s)", invoice.id, type(exc).__name__
        )
