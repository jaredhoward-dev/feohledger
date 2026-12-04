"""Payment-run CFO sign-off notices.

A run above the org's CFO approval threshold (``payment_runs
.create_payment_run_for_invoices`` sets ``requires_cfo_approval``) cannot be
executed until a CFO signs it off at ``POST /api/payments/runs/{id}/approve``.
Nothing told anyone that: the CFO found out only by opening the Runs tab, and
the run's creator only by trying to execute it. Two notices close that loop:

* ``payment_run_awaiting_cfo`` — to every active CFO except the run's creator
  (who may not sign off their own run, ``payment_controls.run_approve_refusal``),
  when such a run is created;
* ``payment_run_cfo_approved`` — to the run's creator, when a CFO signs it off.

**Both are sent AFTER the caller has committed the run.** The run creation
holds ``FOR UPDATE`` on every invoice in it (``lock_run_invoices``), and the
approval on the run row; resolving recipients is a control-plane round trip
that has no business being charged to those locks. So the route commits the
money write first, then calls one of these, which adds the in-app rows and
commits them in a transaction of their own; ``notify_event`` queues the email
leg onto that second commit (``services/post_commit``). A failure here is
logged and rolled back, and never reaches the response: the run exists either
way, and the Runs tab's "Needs CFO" marker and the dashboard count still show
it (decisions §674).

**That transaction is on a session of its own** (:func:`_notice_session`),
never the caller's. A rollback expires every object of the session it runs
on, so rolling back the caller's would leave the route's ``run`` expired, and
its next ``run.id`` an implicit lazy load — a ``MissingGreenlet`` 500 on a run
that was already committed. The caller's session is only read for its bind,
and ``run`` only for attributes it already holds.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.invoice import Invoice
from app.models.payment import Payment, PaymentRun

logger = logging.getLogger(__name__)


@asynccontextmanager
async def _notice_session(db: AsyncSession) -> AsyncIterator[AsyncSession]:
    """A fresh session on the caller's tenant database, closed on exit.

    Rolled back on any error, which touches only this session's objects."""
    async with AsyncSession(db.bind, expire_on_commit=False) as own:
        try:
            yield own
        except BaseException:
            await _rollback_quietly(own)
            raise


async def notify_run_awaiting_cfo(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    run: PaymentRun,
    total: Decimal | None,
    currency: str | None,
    payment_count: int,
) -> int:
    """Tell every active CFO but the run's creator that ``run`` waits on them.

    Call after the run is committed. No-op for a run that needs no sign-off or
    already has one. Returns how many recipients were notified (0 on any
    failure); never raises."""
    if not run.requires_cfo_approval or run.cfo_approved_at is not None:
        return 0
    run_id, initiated_by = run.id, run.initiated_by
    try:
        from app.api.deps import ROLE_CFO
        from app.models.notification import EVENT_PAYMENT_RUN_AWAITING_CFO
        from app.services.notification_dispatch import notify_event, resolve_role_user_ids
        from app.services.notification_templates import render_payment_run_awaiting_cfo

        cfos = await resolve_role_user_ids(organization_id, ROLE_CFO)
        recipients = [uid for uid in cfos if uid != initiated_by]
        if not recipients:
            return 0

        def _render(locale: str | None = None):
            return render_payment_run_awaiting_cfo(
                run_id=run_id,
                total=total,
                currency=currency,
                payment_count=payment_count,
                locale=locale,
            )

        async with _notice_session(db) as own:
            notified = await notify_event(
                own,
                correlation_id=uuid.uuid4(),
                organization_id=organization_id,
                event_type=EVENT_PAYMENT_RUN_AWAITING_CFO,
                entity_id=run_id,
                entity_type="payment_run",
                recipient_user_ids=recipients,
                rendered=_render(),
                localized=_render,
            )
            await own.commit()
        return notified or 0
    except Exception:  # noqa: BLE001 — a notice must never fail the run it announces
        logger.exception("payment run awaiting-CFO notice failed for run=%s", run_id)
        return 0


async def notify_run_cfo_approved(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    run: PaymentRun,
    approver_id: uuid.UUID,
) -> int:
    """Tell ``run``'s creator that a CFO signed it off and it can be executed.

    Call after the sign-off is committed. Nobody to tell when the run has no
    recorded creator or the approver is the creator (refused upstream, so only
    a legacy row). Returns how many recipients were notified; never raises."""
    if run.initiated_by is None or run.initiated_by == approver_id:
        return 0
    run_id, initiated_by, total = run.id, run.initiated_by, run.total_amount
    try:
        from app.models.notification import EVENT_PAYMENT_RUN_CFO_APPROVED
        from app.services.notification_dispatch import notify_event
        from app.services.notification_templates import render_payment_run_cfo_approved
        from app.services.payment_runs import one_currency

        # The run's payments and the one currency their invoices share — the
        # figures the Runs tab shows beside its total.
        async with _notice_session(db) as own:
            codes = (
                (
                    await own.execute(
                        select(func.upper(Invoice.currency))
                        .select_from(Payment)
                        .outerjoin(Invoice, Payment.invoice_id == Invoice.id)
                        .where(Payment.payment_run_id == run_id)
                    )
                )
                .scalars()
                .all()
            )
            currency = one_currency(set(codes)) if codes else None
            payment_count = len(codes)

            def _render(locale: str | None = None):
                return render_payment_run_cfo_approved(
                    run_id=run_id,
                    total=total,
                    currency=currency,
                    payment_count=payment_count,
                    locale=locale,
                )

            notified = await notify_event(
                own,
                correlation_id=uuid.uuid4(),
                organization_id=organization_id,
                event_type=EVENT_PAYMENT_RUN_CFO_APPROVED,
                entity_id=run_id,
                entity_type="payment_run",
                recipient_user_ids=[initiated_by],
                rendered=_render(),
                localized=_render,
                actor_id=approver_id,
            )
            await own.commit()
        return notified or 0
    except Exception:  # noqa: BLE001 — a notice must never fail the sign-off it announces
        logger.exception("payment run CFO-approved notice failed for run=%s", run_id)
        return 0


async def _rollback_quietly(db: AsyncSession) -> None:
    try:
        await db.rollback()
    except Exception:  # noqa: BLE001
        logger.exception("rollback after a payment run notice failure failed")
