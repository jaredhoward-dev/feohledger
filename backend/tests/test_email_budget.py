"""The per-workspace budget on "this address has an account elsewhere"
(``services/email_budget``, ``docs/decisions.md`` §291, §703, §884), on a real
Redis: what one request gives back is only ever its own.
"""

from __future__ import annotations

import asyncio
import inspect
import time
import uuid

import pytest
import redis.asyncio as redis

from app.config import settings
from app.services import email_budget
from app.services.rate_limit import RateLimitExceeded

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def budget(monkeypatch):
    """A workspace of its own, on the Redis the app is configured with."""
    client = redis.Redis.from_url(settings.redis_url)
    org_id = uuid.uuid4()

    async def _get_redis():
        return client

    monkeypatch.setattr("app.services.rate_limit.get_redis", _get_redis)
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    try:
        yield org_id, client
    finally:
        await client.delete(email_budget._key(org_id))
        await client.aclose()


async def _keep(reservation) -> None:
    done = reservation.keep()
    if inspect.isawaitable(done):
        await done


async def _full(org_id, *, limit: int) -> bool:
    """Whether an address nobody has named is refused now."""
    try:
        probe = await email_budget.reserve(org_id, f"{uuid.uuid4().hex}@example.test", limit=limit)
    except RateLimitExceeded:
        return True
    await probe.release()
    return False


@pytest.mark.parametrize(
    "order",
    ["release_then_keep", "keep_then_release"],
)
@pytest.mark.parametrize("spender_reserves", ["first", "second"])
async def test_a_refused_request_never_gives_back_anothers_spend(budget, order, spender_reserves):
    org_id, _ = budget
    email = "both@example.test"
    first = await email_budget.reserve(org_id, email, limit=1)
    second = await email_budget.reserve(org_id, email, limit=1)
    spender, refused = (first, second) if spender_reserves == "first" else (second, first)
    if order == "release_then_keep":
        await refused.release()
        await _keep(spender)
    else:
        await _keep(spender)
        await refused.release()
    await spender.release()
    assert await _full(org_id, limit=1)


async def test_an_open_reservation_outlives_another_requests_release(budget):
    """Between the two, the place is still held: a third request cannot use it."""
    org_id, _ = budget
    refused = await email_budget.reserve(org_id, "both@example.test", limit=1)
    still_open = await email_budget.reserve(org_id, "both@example.test", limit=1)
    await refused.release()
    assert await _full(org_id, limit=1)
    await still_open.release()
    assert not await _full(org_id, limit=1)


async def test_a_spend_without_a_reservation_survives_a_release(budget):
    org_id, _ = budget
    refused = await email_budget.reserve(org_id, "raced@example.test", limit=1)
    await email_budget.spend(org_id, "raced@example.test")
    await refused.release()
    assert await _full(org_id, limit=1)


async def test_every_spent_address_counts_whatever_ran_beside_it(budget):
    org_id, _ = budget
    refused_at = None
    for n in range(6):
        email = f"known{n}@example.test"
        try:
            beside = await email_budget.reserve(org_id, email, limit=3)
            real = await email_budget.reserve(org_id, email, limit=3)
        except RateLimitExceeded:
            refused_at = n
            break
        await beside.release()
        await _keep(real)
        await real.release()
    assert refused_at == 3


async def test_two_requests_for_one_address_do_not_carry_each_other_past_the_limit(budget):
    org_id, _ = budget
    await _keep(await email_budget.reserve(org_id, "spent@example.test", limit=1))
    answers = await asyncio.gather(
        *(email_budget.reserve(org_id, "next@example.test", limit=1) for _ in range(20)),
        return_exceptions=True,
    )
    assert all(isinstance(a, RateLimitExceeded) for a in answers), answers


async def test_a_spent_address_is_never_refused_and_is_one_entry(budget):
    org_id, client = budget
    for _ in range(5):
        again = await email_budget.reserve(org_id, "Retry@Example.test ", limit=1)
        await _keep(again)
        await again.release()
    assert await client.zcard(email_budget._key(org_id)) == 1
    assert await _full(org_id, limit=1)
    # Asked again and not kept (refused at some other check): still spent.
    again = await email_budget.reserve(org_id, "retry@example.test", limit=1)
    await again.release()
    assert await _full(org_id, limit=1)


async def test_a_burst_admits_exactly_the_places_left(budget):
    org_id, _ = budget
    answers = await asyncio.gather(
        *(email_budget.reserve(org_id, f"b{n}@example.test", limit=5) for n in range(30)),
        return_exceptions=True,
    )
    admitted = [a for a in answers if not isinstance(a, BaseException)]
    assert len(admitted) == 5
    for a in admitted:
        await a.release()
    # What was given back is free again, and the refused left nothing behind.
    assert not await _full(org_id, limit=1)


async def test_a_spend_written_before_entries_had_a_suffix_still_counts(budget):
    org_id, client = budget
    old = email_budget.auth_identity_key(str(org_id), "old@example.test")
    await client.zadd(email_budget._key(org_id), {old: time.time()})
    assert await _full(org_id, limit=1)
    again = await email_budget.reserve(org_id, "old@example.test", limit=1)
    await again.release()
    assert await _full(org_id, limit=1)


async def test_no_address_is_stored_in_the_clear(budget):
    org_id, client = budget
    await email_budget.reserve(org_id, "private@example.test", limit=5)
    stored = await client.zrange(email_budget._key(org_id), 0, -1)
    assert stored and not any(b"private" in m or b"example" in m for m in stored)
