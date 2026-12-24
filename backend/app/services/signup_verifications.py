"""Forget signup verifications once nothing can use them (sweep
``signup-verification-purge``, ``docs/decisions.md`` §888).

An ``email_verifications`` row holds what a visitor typed at
``POST /api/signup/start``: address, name, company, IP and user agent. Nothing
used to delete one that was spent, and an unspent one went only when the same
address signed up again.

**What still reads a row, and until when.** ``api/signup`` looks one up by its
token. Until ``expires_at`` a spent link is answered with the workspace it
created, and must not create a second one. After ``expires_at`` it is refused
exactly as a token that never existed is (the uniform 410), so a deleted row
and an expired one cannot be told apart, and a deleted token can never be
redeemed. What has to outlive the row is recorded elsewhere when the link is
spent: the Terms acceptance in ``legal_acceptances``, the IP in the workspace's
audit trail.

Two callers: the sweep, for every row a day past its expiry, and
``privacy_erasure``, for an erased account's address at once.

**Neither waits for a locked row** (``SKIP LOCKED``). ``POST /signup/continue``
holds its row while a second session of its own waits for the account, which an
erasure has locked: waiting here would hang both, in a cycle Postgres cannot
see. A row skipped is purged by a later tick.

Our own control plane only, so the sweep is on by default. Counts only in logs.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import ColumnElement, delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import control_session_factory
from app.models.signup import EmailVerification
from app.services.sweep_health import SWEEP_SIGNUP_VERIFICATIONS, run_sweep_loop
from app.utils.emails import email_matches

logger = logging.getLogger(__name__)

#: How long after its expiry a row is purged. A request that found its link
#: valid may still be provisioning when it expires, and reads the row again.
PURGE_AFTER = timedelta(days=1)


@dataclass
class VerificationPurgeResult:
    purged: int = 0


async def _delete_unlocked(db: AsyncSession, where: ColumnElement[bool]) -> int:
    free = select(EmailVerification.id).where(where).with_for_update(skip_locked=True)
    result = await db.execute(
        delete(EmailVerification)
        .where(EmailVerification.id.in_(free))
        .execution_options(synchronize_session=False)
    )
    return int(result.rowcount or 0)


async def forget_address(db: AsyncSession, address: str) -> int:
    """Delete every signup verification for ``address``, spent or not. The
    caller commits. A pending signup goes too: it is the same person's data,
    and they can start again."""
    return await _delete_unlocked(db, email_matches(EmailVerification.email, address))


async def purge_expired_once(now: datetime | None = None) -> VerificationPurgeResult:
    """Delete the verifications that expired more than :data:`PURGE_AFTER` ago."""
    from app.services import email_change  # it uses `forget_address` above

    cutoff = (now or datetime.now(UTC)) - PURGE_AFTER
    async with control_session_factory() as db:
        purged = await _delete_unlocked(db, EmailVerification.expires_at < cutoff)
        # The other table of addresses typed and never confirmed (§952).
        await email_change.purge_expired(db, now=cutoff)
        await db.commit()
    if purged:
        logger.info("[signup-verifications] purged %d expired verification(s)", purged)
    return VerificationPurgeResult(purged=purged)


async def run_signup_verification_purge_loop() -> None:
    """Long-lived loop started in ``main.lifespan``; cancelled on shutdown."""
    await run_sweep_loop(
        SWEEP_SIGNUP_VERIFICATIONS,
        lambda: purge_expired_once(),
        interval_seconds=settings.signup_verification_purge_interval_seconds,
        log=logger,
        log_prefix="[signup-verifications]",
    )
