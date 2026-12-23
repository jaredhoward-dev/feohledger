"""Assistant token-budget meter (control plane).

``assert_within_budget`` gates a turn at the top of the orchestrator;
``record_detached`` debits every turn, however it ended, to the per-``(org,
period)`` counter and the per-``(org, user, period)`` one. The
``assistant_usage`` row is the single source of truth for the cap and for
``GET /api/assistant/usage``; ``assistant_user_usage`` is the one for a user's
share of it.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime

import anyio
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import control_session_factory
from app.models.assistant import AssistantUsage, AssistantUserUsage
from app.models.organization import Organization
from app.services.memberships import hold_member

logger = logging.getLogger(__name__)

# Strong references to in-flight detached meter writes: the event loop holds
# tasks only weakly, and a write whose awaiting turn was cancelled must still
# run to completion rather than be collected half-way.
_DETACHED_WRITES: set[asyncio.Task] = set()


class AssistantBudgetExceeded(Exception):
    """Raised when the org's monthly token budget is exhausted."""

    code = "assistant_budget_exceeded"
    message = "Monthly AI assistant token budget exceeded."

    def __init__(self, *, used: int, budget: int, period: str):
        self.used = used
        self.budget = budget
        self.period = period
        super().__init__(f"Assistant token budget exceeded: {used}/{budget} for {period}")


class AssistantUserBudgetExceeded(AssistantBudgetExceeded):
    """Raised when ONE user has spent their share of the org's monthly budget.

    A subclass, so every route that maps the org refusal to its 429 maps this
    one too, with the same body shape (``used`` / ``budget`` / ``period`` are
    the user's own figures) under its own ``code``."""

    code = "assistant_user_budget_exceeded"
    message = "Your share of the monthly AI assistant token budget is used up."


def _current_period() -> str:
    return datetime.now(UTC).strftime("%Y-%m")


def _budget_for(org: Organization) -> int:
    """Per-org override wins; else the platform default."""
    override = ((org.settings or {}).get("assistant") or {}).get("monthly_token_budget")
    try:
        if override is not None:
            return int(override)
    except (TypeError, ValueError):
        pass
    return settings.assistant_monthly_token_budget


async def _get_usage(
    control_db: AsyncSession, org_id: uuid.UUID, period: str
) -> AssistantUsage | None:
    return (
        await control_db.execute(
            select(AssistantUsage).where(
                AssistantUsage.organization_id == org_id,
                AssistantUsage.period == period,
            )
        )
    ).scalar_one_or_none()


async def _lock_meter_row(
    control_db: AsyncSession, org_id: uuid.UUID, period: str
) -> AssistantUsage | None:
    """``SELECT … FOR UPDATE`` the ``(org, period)`` meter row. Returns
    ``None`` when no row exists yet (first turn of the period) — the upsert
    in :func:`record` then creates it.

    The caller (:func:`assert_within_budget`) commits right after reading
    this, releasing the lock immediately rather than holding it across the
    model call — see that function's docstring for why.
    """
    return (
        await control_db.execute(
            select(AssistantUsage)
            .where(
                AssistantUsage.organization_id == org_id,
                AssistantUsage.period == period,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()


async def assert_within_budget(control_db: AsyncSession, org: Organization) -> None:
    """Raise :class:`AssistantBudgetExceeded` if the org is at/over its cap.

    Takes a row-level lock on the meter to make the check atomic, but commits
    immediately after reading it — the lock is held only for this one quick
    round-trip, NOT across the model call / SSE stream that follows. Holding
    it for the whole turn (the previous behavior) serialized an org to one
    in-flight ``/chat`` request at a time, since every other turn for that org
    blocked on the same ``FOR UPDATE`` row until the first turn's response
    finished streaming and the control transaction committed at request end.

    This trades perfect serialization for a bounded race: two turns that both
    start within the same short check window can both read ``used < budget``
    and both proceed, so the cap can be overshot by at most a handful of
    concurrent turns' worth of tokens before the next turn's check catches it.
    That's an acceptable trade for a soft usage-shaping guardrail (not a money
    invariant) — an indefinitely long lock is a worse bug than a small,
    self-correcting overshoot.

    Budget ``0`` disables the cap (matches ``FEOH_MAX_CONCURRENT_SESSIONS=0``).
    """
    budget = _budget_for(org)
    if budget <= 0:
        return
    period = _current_period()
    row = await _lock_meter_row(control_db, org.id, period)
    used = (row.input_tokens + row.output_tokens) if row else 0
    over_budget = used >= budget
    # Release the row lock right away — don't hold it across the model call.
    await control_db.commit()
    if over_budget:
        raise AssistantBudgetExceeded(used=used, budget=budget, period=period)


def _user_share_pct_for(org: Organization) -> int:
    override = ((org.settings or {}).get("assistant") or {}).get("user_budget_share_pct")
    try:
        if override is not None:
            return int(override)
    except (TypeError, ValueError):
        pass
    return settings.assistant_user_budget_share_pct


def _period_start(period: str) -> datetime:
    return datetime.strptime(period, "%Y-%m").replace(tzinfo=UTC)


async def user_tokens_this_period(
    control_db: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID
) -> int:
    """Tokens the org has been debited for this user's turns this period, from
    the per-user meter (``assistant_user_usage``, control plane).

    :func:`record` writes it in the same transaction as the org meter, on every
    path the org meter is debited — a turn that persisted no message (the client
    disconnected, or the last hop failed after billing) included. Reading the
    user's persisted messages instead missed exactly those turns, so dropping
    the connection before the final frame spent the org's budget without
    touching the user's share."""
    row = (
        await control_db.execute(
            select(AssistantUserUsage).where(
                AssistantUserUsage.organization_id == org_id,
                AssistantUserUsage.user_id == user_id,
                AssistantUserUsage.period == _current_period(),
            )
        )
    ).scalar_one_or_none()
    return (row.input_tokens + row.output_tokens) if row else 0


async def _active_colleagues(
    control_db: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID
) -> int:
    """Active members of the org other than ``user_id`` (control plane):
    counted by membership in THIS workspace (#614 Phase 2, decisions §698) —
    an active membership of an active account."""
    from sqlalchemy import func

    from app.models.membership import Membership
    from app.models.user import User

    return int(
        (
            await control_db.execute(
                select(func.count(Membership.id))
                .join(User, User.id == Membership.user_id)
                .where(
                    Membership.organization_id == org_id,
                    Membership.is_active.is_(True),
                    User.is_active.is_(True),
                    Membership.user_id != user_id,
                )
            )
        ).scalar_one()
        or 0
    )


async def assert_user_within_share(
    control_db: AsyncSession, org: Organization, user_id: uuid.UUID
) -> None:
    """Raise :class:`AssistantUserBudgetExceeded` if this user has spent their
    share of the org's monthly budget (``assistant_user_budget_share_pct``).

    Without it the budget was org-wide only, so one seat could spend the whole
    month's allowance and lock every colleague out of the assistant and the
    copilot. Off when the org budget is off (``0``) or the share is ``>= 100``,
    and off for a user with no active colleague in the org: the share protects
    other seats, so a one-seat org keeps its whole budget (decisions §630).
    The same bounded, self-correcting race as :func:`assert_within_budget`
    applies — a soft usage-shaping guardrail, not a money invariant.

    Reads the control-plane per-user meter and does not commit, so it holds no
    lock; :func:`assert_within_budget` (which commits) runs first.
    """
    budget = _budget_for(org)
    pct = _user_share_pct_for(org)
    if budget <= 0 or pct >= 100:
        return
    if await _active_colleagues(control_db, org.id, user_id) == 0:
        return
    user_budget = max(0, budget * max(0, pct) // 100)
    used = await user_tokens_this_period(control_db, org.id, user_id)
    if used >= user_budget:
        raise AssistantUserBudgetExceeded(used=used, budget=user_budget, period=_current_period())


async def check_user_turn_rate(org: Organization, user_id: uuid.UUID) -> None:
    """Per-user turn cap on the shared Redis limiter (one-hour sliding window).

    Raises ``RateLimitExceeded`` — the limiter's coded ``rate_limited`` 429 with
    ``Retry-After``, which the web client already tells apart from the budget
    refusal (``assistantBudget.ts``): a throttle is not a spent allowance. Keyed
    on ``(org, user)``, digested, so one user's bucket never throttles another.
    Any limiter failure other than the refusal (Redis down) fails OPEN, as the
    public-API limiter does: the token budgets above still bound spend.
    """
    from app.services.rate_limit import (
        RateLimitExceeded,
        auth_identity_key,
        check_rate_limit,
    )

    limit = settings.assistant_user_turns_per_hour
    if limit <= 0:
        return
    try:
        await check_rate_limit(
            "assistant_turn",
            limit=limit,
            window_seconds=3600,
            subject=auth_identity_key(str(org.id), str(user_id)),
        )
    except RateLimitExceeded:
        raise
    except Exception as exc:  # noqa: BLE001 — fail open on a limiter outage
        logger.warning("assistant turn rate check failed open: %s", exc.__class__.__name__)


async def record(
    control_db: AsyncSession,
    org_id: uuid.UUID,
    user_id: uuid.UUID | None,
    in_tokens: int,
    out_tokens: int,
) -> None:
    """Upsert the ``(org, period)`` meter and the ``(org, user, period)`` meter
    in one go — accumulate this turn's tokens on both.

    Does **not** commit: :func:`record_detached` is the one caller, and owns the
    transaction. Both rows ride it, so the user's share can never fall behind
    what the org was debited for them. ``user_id`` None debits the org alone.
    """
    period = _current_period()
    now = datetime.now(UTC)
    await control_db.execute(
        insert(AssistantUsage)
        .values(
            id=uuid.uuid4(),
            organization_id=org_id,
            period=period,
            input_tokens=in_tokens,
            output_tokens=out_tokens,
            request_count=1,
        )
        .on_conflict_do_update(
            constraint="uq_assistant_usage_org_period",
            set_={
                "input_tokens": AssistantUsage.input_tokens + in_tokens,
                "output_tokens": AssistantUsage.output_tokens + out_tokens,
                "request_count": AssistantUsage.request_count + 1,
                "updated_at": now,
            },
        )
    )
    if user_id is None:
        await control_db.flush()
        return
    await control_db.execute(
        insert(AssistantUserUsage)
        .values(
            id=uuid.uuid4(),
            organization_id=org_id,
            user_id=user_id,
            period=period,
            input_tokens=in_tokens,
            output_tokens=out_tokens,
            request_count=1,
        )
        .on_conflict_do_update(
            constraint="uq_assistant_user_usage_org_user_period",
            set_={
                "input_tokens": AssistantUserUsage.input_tokens + in_tokens,
                "output_tokens": AssistantUserUsage.output_tokens + out_tokens,
                "request_count": AssistantUserUsage.request_count + 1,
                "updated_at": now,
            },
        )
    )
    await control_db.flush()


async def _write_detached(
    org_id: uuid.UUID, user_id: uuid.UUID, in_tokens: int, out_tokens: int
) -> None:
    async with control_session_factory() as session:
        # An erasure deletes the person's own meter rows: a turn it overtook
        # must not write one back. The org still owes the tokens.
        debited = user_id if await hold_member(session, user_id, org_id) else None
        await record(session, org_id, debited, in_tokens, out_tokens)
        await session.commit()


def _log_detached_failure(task: asyncio.Task) -> None:
    _DETACHED_WRITES.discard(task)
    if task.cancelled():
        logger.warning("assistant usage: detached meter write was cancelled")
        return
    exc = task.exception()
    if exc is not None:
        logger.warning("assistant usage: detached meter write failed: %s", exc.__class__.__name__)


async def record_detached(
    org_id: uuid.UUID, user_id: uuid.UUID, in_tokens: int, out_tokens: int
) -> None:
    """Debit the tokens a turn consumed, to the org and to the user, however
    the turn ended. The only way usage is debited.

    Both orchestrator paths call it from a ``finally``: a finished turn, a
    turn whose client disconnected and was cancelled mid-hop, and one that
    raised after the provider had already billed hops all owe what the
    provider charged, whatever became of the turn's rows. Debiting in band on
    the request's own session instead tied the debit to the request's exit
    commit, so a failure there rolled the debit back (an undercount), and a
    turn that never reached it was a free pass past the budget.

    The write runs in its OWN short control-plane transaction (the request's
    session may be cancelled or rolled back), as a task the caller's
    cancellation cannot reach: ``asyncio.shield`` keeps a native ``cancel()``
    from cancelling it, and the anyio shielded scope keeps Starlette's task-group
    cancellation (level-triggered: it would re-cancel every await in the
    ``finally`` that called this) from interrupting the wait. If the caller is
    cancelled anyway the task still completes on its own; :data:`_DETACHED_WRITES`
    holds it until it does.

    Never raises: it runs from a ``finally`` and must not replace the exception
    already unwinding. A failed write is logged (no figures, no org name).
    """
    if in_tokens <= 0 and out_tokens <= 0:
        return
    task = asyncio.ensure_future(
        _write_detached(org_id, user_id, max(0, in_tokens), max(0, out_tokens))
    )
    _DETACHED_WRITES.add(task)
    task.add_done_callback(_log_detached_failure)
    with anyio.CancelScope(shield=True):
        try:
            await asyncio.shield(task)
        except Exception:  # noqa: BLE001 — logged by the done callback
            pass


async def get_usage_snapshot(control_db: AsyncSession, org: Organization) -> dict:
    """For ``GET /api/assistant/usage`` — current period meter + budget."""
    period = _current_period()
    row = await _get_usage(control_db, org.id, period)
    in_tok = row.input_tokens if row else 0
    out_tok = row.output_tokens if row else 0
    req = row.request_count if row else 0
    budget = _budget_for(org)
    total = in_tok + out_tok
    remaining = max(0, budget - total) if budget > 0 else 0
    return {
        "period": period,
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "total_tokens": total,
        "budget": budget,
        "remaining": remaining,
        "request_count": req,
    }
