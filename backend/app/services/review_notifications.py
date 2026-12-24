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

Recipients start from a level's named approvers plus their active delegates
(an out-of-office approver's delegate can act in their place, decisions §511),
or, where nothing names them (``auto``, a chain level with no list, a chain no
level of which applies), every active user in the org. Each candidate is then
kept only if the approve door would accept them on this invoice right now:
``review.review_refusals``, the verdict the invoice modal reads, run per
candidate. That is the one statement of who may approve, so the people told
and the people allowed cannot drift apart: segregation of duties (the
implicated set, receipt recorders §267, inspection recorders §404), the
named-approver and chain-level gates, chain level reuse, and the max-amount
and CFO gates (above ``require_cfo_above`` only CFO holders are told). An
invoice nobody can approve tells nobody; its refusal is on the invoice for
whoever opens it. The actor who moved it, and anyone who already signed a
chain level, are left out as well: they have done their part.

Best-effort throughout, like every notification: nothing here raises into the
transition or the approval. Resolution reads the tenant session (recorders,
the structuring window), so it runs inside a SAVEPOINT: a SQL error there rolls
back only the savepoint, never the caller's transaction, and the email and
chat legs queued inside a rolled-back savepoint are dropped with it
(``services/post_commit.py``). ``notify_event`` adds the in-app rows to the
caller's session and sends the email and chat legs after the caller commits,
so no third party is waited on in the transaction.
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


def _chain_level(instance, invoice: Invoice, approval_config: dict, org_settings) -> dict | None:
    """The chain level awaiting a decision: the recorded current level when the
    chain has state, else level 0 of the chain the invoice routes to now (state
    is created at the first approval). ``None`` when no level applies, which
    approves single-level."""
    from app.services.approval_chain import _route_chain, started_chain

    levels, idx = started_chain(instance)
    if levels:
        return levels[idx] if idx < len(levels) else None
    applicable, _routing = _route_chain(invoice, approval_config, org_settings=org_settings)
    return applicable[0] if applicable else None


def _chain_signers(instance) -> set[str]:
    from app.services.approval_chain import UnreadableApprovalStep, signed_seats, started_chain

    try:
        levels, _current = started_chain(instance)
    except UnreadableApprovalStep:
        return set()
    return {uid for level in levels for uid in signed_seats(level)}


def awaiting_seats(
    instance, invoice: Invoice, approval_config: dict, org_settings
) -> list[str] | None:
    """The named seats of the decision ``invoice`` awaits, as user-id strings:
    the ``specific`` step's approvers, or the current chain level's approvers
    who have not signed it yet. ``[]`` when the strategy names nobody (``auto``,
    a chain level with no list, a chain no level of which applies): anyone the
    approve door accepts. ``None`` for ``manual`` and for no approval step,
    which route to the assignee alone, and for a step or chain that cannot be
    read, whose approval everyone is refused (``workflow_approval_invalid``).

    The one statement of "whose turn is it" that both the notification above
    and the "awaiting my decision" queue (``services/approval_queue.py``) read.
    """
    from app.services.approval_chain import (
        UnreadableApprovalStep,
        filled_seats,
        refuse_unreadable_step,
        specific_approver_ids,
    )

    strategy = (approval_config or {}).get("approver_strategy", "manual")
    try:
        refuse_unreadable_step(approval_config or {})
        if not approval_config or strategy not in NOTIFIED_STRATEGIES:
            return None
        if strategy == "specific":
            return specific_approver_ids(approval_config)
        level = None
        if strategy == "chain":
            level = _chain_level(instance, invoice, approval_config, org_settings)
    except UnreadableApprovalStep:
        return None
    if level is None:
        return []
    named = level.get("approver_ids", [])
    if not isinstance(named, list | tuple):
        return None
    # A seat a delegate signed for its holder is not awaited (decisions §858).
    signed_here = filled_seats(level)
    return [str(x) for x in named if str(x) not in signed_here]


async def _load_candidates(organization_id: uuid.UUID, ids: set[str] | None) -> list:
    """Active members of the org, each bound to its membership there and with
    ``effective_permissions`` computed from THAT membership's roles as
    ``deps.get_current_user`` does, so ``review.review_refusals`` judges each
    exactly as it would the signed-in user — never by the account's roles in
    another workspace (#614 Phase 2, decisions §698). ``ids`` limits the load
    to those users; ``None`` loads the org."""
    from app.api.permissions import effective_permissions
    from app.database import control_session_factory
    from app.models.user import User
    from app.services.memberships import bound_members, members_query

    query = members_query(organization_id)
    if ids is not None:
        uuids = []
        for uid in ids:
            try:
                uuids.append(uuid.UUID(uid))
            except (TypeError, ValueError):
                continue
        if not uuids:
            return []
        query = query.where(User.id.in_(uuids))
    async with control_session_factory() as ctrl_db:
        users = await bound_members(ctrl_db, query)
        for user in users:
            user.effective_permissions = effective_permissions(user.roles)
    return users


async def awaiting_approver_ids(
    db: AsyncSession,
    invoice: Invoice,
    *,
    actor_id: uuid.UUID | None,
    instance=None,
    approval_config: dict | None = None,
    org_settings: dict | None = None,
) -> list[uuid.UUID]:
    """Who to tell that ``invoice`` awaits them now: the candidates the
    strategy names whom the approve door would accept right now
    (``review.review_refusals``). Empty under ``manual``, and when there is no
    approval step."""
    from app.services.approval_chain import (
        ApproverLookup,
        active_delegates,
        inspection_recorders,
        receipt_recorders,
    )
    from app.services.review import resolve_approval_config, review_refusals
    from app.services.workflow_engine import get_workflow_instance

    if instance is None:
        instance = await get_workflow_instance(db, invoice.id)
    if approval_config is None:
        approval_config = await resolve_approval_config(db, invoice, instance)
    strategy = (approval_config or {}).get("approver_strategy", "manual")
    if not approval_config or strategy not in NOTIFIED_STRATEGIES:
        return []
    if org_settings is None:
        # The door reads the org's settings for the chain's bands and the
        # money gates' reporting currency; the verdict must read the same.
        org_settings = await _org_settings(invoice.organization_id)

    named = awaiting_seats(instance, invoice, approval_config, org_settings) or []

    excluded = _chain_signers(instance)
    if actor_id is not None:
        excluded.add(str(actor_id))

    if named:
        wanted: set[str] | None = set(named) | set(
            (await active_delegates(named, invoice.organization_id)).values()
        )
        wanted -= excluded
        if not wanted:
            return []
    else:
        # Nothing names the approvers: everyone the approve door accepts.
        wanted = None
    candidates = [
        u
        for u in await _load_candidates(invoice.organization_id, wanted)
        if str(u.id) not in excluded
    ]
    if not candidates:
        return []

    # The per-invoice inputs of the verdict, resolved once for every candidate.
    receivers = inspectors = None
    if approval_config.get("require_segregation", True) is not False:
        receivers = await receipt_recorders(db, invoice)
        inspectors = await inspection_recorders(db, invoice)

    # With no instance yet, the trail's hand keyers the door would stamp,
    # read once for every candidate (decisions §955).
    keyers = None
    if instance is None:
        from app.services.workflow_engine import recorded_keyers_by_invoice

        keyers = (await recorded_keyers_by_invoice(db, [invoice])).get(invoice.id, ())

    approvers = ApproverLookup()
    recipients: list[uuid.UUID] = []
    for user in sorted(candidates, key=lambda u: str(u.id)):
        verdict = await review_refusals(
            db,
            invoice,
            actor=user,
            org_settings=org_settings,
            instance=instance,
            receipt_recorders=receivers,
            inspection_recorders=inspectors,
            approvers=approvers,
            recorded_keyers=keyers,
        )
        if verdict["approve"] is None:
            recipients.append(user.id)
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
        # A SAVEPOINT: resolution queries the tenant session, and a failed
        # statement would otherwise abort the caller's whole transaction (the
        # status change, its audit row) despite this try. Rolled back, it
        # takes only its own work, and the post-commit legs queued inside it.
        async with db.begin_nested():
            await _notify(
                db,
                invoice,
                actor_id=actor_id,
                instance=instance,
                approval_config=approval_config,
                org_settings=org_settings,
            )
    except Exception as exc:  # noqa: BLE001 — a notification never breaks the caller
        _log.warning(
            "review notification failed for invoice=%s (%s)", invoice.id, type(exc).__name__
        )


async def _notify(
    db: AsyncSession,
    invoice: Invoice,
    *,
    actor_id: uuid.UUID | None,
    instance,
    approval_config: dict | None,
    org_settings: dict | None,
) -> None:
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
