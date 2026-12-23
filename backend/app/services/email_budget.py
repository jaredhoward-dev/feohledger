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

It is reserved atomically BEFORE the lookup (:func:`reserve`), so a parallel
burst cannot all pass a check before any spends, and a database commit in
between (a step-up's) does not give it back. What a request reserves is its
OWN entry, beside any other request's for the same address: giving it back
(:meth:`Reservation.release`, when the answer did not depend on an account
elsewhere) removes that entry and nothing else, so no request can take back
what another one spent. One that met an account elsewhere is kept
(:meth:`Reservation.keep`), and is the spend (decisions §884).

A request that ends without either (a crash) stays counted until the window
passes. Entries still open count too, so a burst that reserves its last places
at the same instant can be refused for a moment although some of them will be
given back: the refusal is the same for every address.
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


#: The entry of an address that has been spent. Any other suffix is one
#: request's own, still open.
_KEPT = "kept"


def _key(org_id: uuid.UUID) -> str:
    return f"{AUTH_FAILURE_PREFIX}{SCOPE}:{auth_identity_key(str(org_id))}"


def _address(org_id: uuid.UUID, email: str) -> str:
    return auth_identity_key(str(org_id), email)


def _entry(address: str, suffix: str) -> str:
    return f"{address}:{suffix}"


def _parse(member: str | bytes) -> tuple[str, bool]:
    """An entry's address, and whether it is a spend. An entry with no suffix
    was written before entries had one, and was a spend or about to be."""
    text = member.decode() if isinstance(member, bytes) else member
    address, _, suffix = text.partition(":")
    return address, suffix in ("", _KEPT)


@dataclass
class Reservation:
    """One request's place in the budget, held from before the lookup."""

    org_id: uuid.UUID
    address: str
    #: This request's own entry; empty when the limiter is off.
    entry: str = ""
    kept: bool = False

    async def keep(self) -> None:
        """The answer depended on an account elsewhere: this is the spend.
        Written at once, as the address's one spent entry."""
        if self.kept:
            return
        # First, so a failed write below leaves this request's entry standing
        # and `release` does not remove it.
        self.kept = True
        if self.entry:
            await _write_spend(self.org_id, self.address, replacing=self.entry)

    async def release(self) -> None:
        """Give this request's place back unless kept. Only its own entry goes:
        another request's, and a spend, stay."""
        if self.kept or not self.entry:
            return
        r = await rate_limit.get_redis()
        await r.zrem(_key(self.org_id), self.entry)


async def reserve(org_id: uuid.UUID, email: str, *, limit: int | None = None) -> Reservation:
    """Reserve ``email``'s place in ``org_id``'s budget, or raise
    ``RateLimitExceeded`` when it would be one distinct address too many. An
    address already spent in the window is never refused; one another request
    has only reserved is no such pass, or two requests for the same address
    would carry each other over the limit."""
    address = _address(org_id, email)
    if not settings.rate_limit_enabled:
        return Reservation(org_id, address)
    key = _key(org_id)
    entry = _entry(address, uuid.uuid4().hex)
    now = time.time()
    r = await rate_limit.get_redis()
    # One MULTI: each request reads the set as it was right after its own entry
    # joined it, so of two at the last place exactly one sees it taken.
    async with r.pipeline(transaction=True) as pipe:
        pipe.zremrangebyscore(key, 0, now - WINDOW_SECONDS)
        pipe.zadd(key, {entry: now})
        pipe.zrange(key, 0, -1, withscores=True)
        pipe.expire(key, WINDOW_SECONDS)
        _, _, entries, _ = await pipe.execute()
    counted: set[str] = set()
    spent: set[str] = set()
    for member, _score in entries:
        held, is_spend = _parse(member)
        counted.add(held)
        if is_spend:
            spent.add(held)
    if len(counted) > (limit or LIMIT) and address not in spent:
        await r.zrem(key, entry)
        retry_after = int(float(entries[0][1]) + WINDOW_SECONDS - now) + 1
        raise RateLimitExceeded(max(retry_after, 1))
    return Reservation(org_id, address, entry)


async def spend(org_id: uuid.UUID, email: str) -> None:
    """Count ``email`` without a reservation (a race the database refused
    after the lookup). Idempotent per address."""
    if settings.rate_limit_enabled:
        await _write_spend(org_id, _address(org_id, email))


async def _write_spend(org_id: uuid.UUID, address: str, *, replacing: str = "") -> None:
    key = _key(org_id)
    r = await rate_limit.get_redis()
    async with r.pipeline(transaction=True) as pipe:
        pipe.zadd(key, {_entry(address, _KEPT): time.time()})
        if replacing:
            pipe.zrem(key, replacing)
        pipe.expire(key, WINDOW_SECONDS)
        await pipe.execute()
