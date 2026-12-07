"""The per-workspace budget on learning that an address has an account
elsewhere (decisions §291, §703).

One budget per workspace, shared by every path that can tell its caller an
address is taken by an account it cannot see: the admin "add user" path (an
invitation instead of a new account) and rename, SCIM's create and rename,
SSO/SAML just-in-time provisioning, and a partner's provisioning.

It counts DISTINCT addresses, not attempts: one sorted-set member per
`(workspace, lower(address))` (hashed, never the address itself), so an IdP
retrying the same create, or a person pressing SSO sign-in again, spends
nothing more and never reaches the limit on its own.

It is reserved atomically BEFORE the lookup (:func:`reserve`): a MULTI that
adds the address's member and counts, so a parallel burst cannot all pass a
check before any spends, and a database commit in between (a step-up's) does
not release it. A reservation the answer did not depend on (the address was
free, or held in this workspace) is given back with
:meth:`Reservation.release`; one that met an account elsewhere is kept, and
is the spend.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass

from app.config import settings
from app.services import rate_limit
from app.services.rate_limit import (
    AUTH_FAILURE_PREFIX,
    RateLimitExceeded,
    auth_identity_key,
)

SCOPE = "admin_email_other_workspace"
LIMIT = 20
WINDOW_SECONDS = 3600


def _key(org_id: uuid.UUID) -> str:
    return f"{AUTH_FAILURE_PREFIX}{SCOPE}:{auth_identity_key(str(org_id))}"


def _member(org_id: uuid.UUID, email: str) -> str:
    return auth_identity_key(str(org_id), email)


@dataclass
class Reservation:
    """One address's place in the budget, held from before the lookup."""

    org_id: uuid.UUID
    member: str
    fresh: bool
    kept: bool = False

    def keep(self) -> None:
        """The answer depended on an account elsewhere: this is the spend."""
        self.kept = True

    async def release(self) -> None:
        """Give the place back unless kept. Only a reservation this request
        made is released: a repeat of an address already counted keeps its
        earlier spend."""
        if self.kept or not self.fresh or not settings.rate_limit_enabled:
            return
        r = await rate_limit.get_redis()
        await r.zrem(_key(self.org_id), self.member)


async def reserve(org_id: uuid.UUID, email: str, *, limit: int | None = None) -> Reservation:
    """Reserve ``email``'s place in ``org_id``'s budget, or raise
    ``RateLimitExceeded`` when it would be one distinct address too many. An
    address already counted in the window is never refused."""
    member = _member(org_id, email)
    if not settings.rate_limit_enabled:
        return Reservation(org_id, member, fresh=False)
    key = _key(org_id)
    now = time.time()
    r = await rate_limit.get_redis()
    async with r.pipeline(transaction=True) as pipe:
        pipe.zremrangebyscore(key, 0, now - WINDOW_SECONDS)
        pipe.zadd(key, {member: now})
        pipe.zcard(key)
        pipe.expire(key, WINDOW_SECONDS)
        _, added, count, _ = await pipe.execute()
    fresh = bool(added)
    if fresh and count > (limit or LIMIT):
        await r.zrem(key, member)
        oldest = await r.zrange(key, 0, 0, withscores=True)
        retry_after = int(oldest[0][1] + WINDOW_SECONDS - now) + 1 if oldest else WINDOW_SECONDS
        raise RateLimitExceeded(max(retry_after, 1))
    return Reservation(org_id, member, fresh=fresh)


async def spend(org_id: uuid.UUID, email: str) -> None:
    """Count ``email`` without a reservation (a race the database refused
    after the lookup). Idempotent per address."""
    if not settings.rate_limit_enabled:
        return
    key = _key(org_id)
    r = await rate_limit.get_redis()
    async with r.pipeline(transaction=True) as pipe:
        pipe.zadd(key, {_member(org_id, email): time.time()})
        pipe.expire(key, WINDOW_SECONDS)
        await pipe.execute()
