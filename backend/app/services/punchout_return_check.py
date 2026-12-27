"""An administrator's test of a supplier's punch-out returns (``docs/decisions.md``
§991).

A return that is not verified writes nothing to a buyer's session and costs no
query (§913), so nobody in the workspace learns that a supplier does not sign,
or signs with the wrong secret, until a buyer's cart is lost. A **test session**
is how an administrator finds out first: it is started from the catalog, taken
to the supplier's site like any other, and then says what became of the return.

**What makes a session a test is its BuyerCookie.** Every cookie is generated
here or in ``catalog_service.generate_buyer_cookie``; a test's starts with
``pot_`` and carries a MAC over the workspace slug, so:

- the row is marked for good, with no extra column, and every buyer route
  leaves it out by one predicate (:func:`is_test_clause`);
- the public return route can tell a genuine test cookie from anything else
  **without a query**. An unsigned return naming a buyer's session, an unknown
  cookie or a made-up test cookie still costs nothing and writes nothing.

**What a test records** is one of our own codes and a time, on its own row, the
latest replacing the one before. Nothing is read from the content of a return
that failed its signature: the cookie is taken from the query string of the
return address we issued. The record sits in the row's ``cart_items`` JSON,
which a test never uses for a cart.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
from datetime import UTC, datetime
from typing import Literal, NamedTuple

from sqlalchemy import ColumnElement, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.refusals import (
    PUNCHOUT_TEST_COOKIE_MISMATCH,
    PUNCHOUT_TEST_NOT_SIGNED,
    PUNCHOUT_TEST_SECRET_NOT_SET,
    PUNCHOUT_TEST_TOO_LARGE,
    PUNCHOUT_TEST_WRONG_SIGNATURE,
)
from app.config import settings
from app.models.organization import Organization
from app.models.procurement import PunchoutSession, PunchoutSessionStatus
from app.redis import claim_lock
from app.services.webhook_security import constant_time_str_equal

logger = logging.getLogger(__name__)

TEST_COOKIE_PREFIX = "pot_"
_NONCE_BYTES = 16
_MAC_BYTES = 16

TEST_STARTED_ACTION = "punchout.test_started"
#: A SIGNED return that names a test session. An unverified one is recorded on
#: the test's own row only, never on the append-only trail (decisions §991).
TEST_RETURNED_ACTION = "punchout.test_returned"

#: The problems that mean the signature was never accepted. Any other problem
#: is about a return whose signature was right.
SIGNATURE_PROBLEMS = frozenset(
    {
        PUNCHOUT_TEST_NOT_SIGNED,
        PUNCHOUT_TEST_WRONG_SIGNATURE,
        PUNCHOUT_TEST_TOO_LARGE,
        PUNCHOUT_TEST_SECRET_NOT_SET,
    }
)
#: The problems a return dropped before a cart is read can be recorded with.
_DROPPED_PROBLEMS = SIGNATURE_PROBLEMS | {PUNCHOUT_TEST_COOKIE_MISMATCH}

#: At most one unverified return is written per test in this many seconds,
#: whatever is posted.
UNVERIFIED_WRITE_EVERY_SECONDS = 5

Outcome = Literal["verified", "cart_refused", "not_verified"]


def _mac(nonce: bytes, tenant_slug: str) -> bytes:
    message = b"punchout-test\x00" + tenant_slug.encode("utf-8") + b"\x00" + nonce
    return hmac.new(settings.secret_key.encode("utf-8"), message, hashlib.sha256).digest()[
        :_MAC_BYTES
    ]


def _encode(nonce: bytes, tenant_slug: str) -> str:
    token = base64.urlsafe_b64encode(nonce + _mac(nonce, tenant_slug)).decode("ascii")
    return TEST_COOKIE_PREFIX + token.rstrip("=")


def generate_test_cookie(tenant_slug: str) -> str:
    """The BuyerCookie of a test session: as long as a buyer's, unguessable, and
    provably ours for this workspace."""
    return _encode(secrets.token_bytes(_NONCE_BYTES), tenant_slug)


def is_genuine_test_cookie(cookie: str | None, *, tenant_slug: str) -> bool:
    """Whether we issued ``cookie`` for a test in this workspace. No query, and
    never raises on what a stranger sent."""
    if not cookie or not cookie.startswith(TEST_COOKIE_PREFIX):
        return False
    body = cookie.removeprefix(TEST_COOKIE_PREFIX)
    try:
        raw = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
        if len(raw) != _NONCE_BYTES + _MAC_BYTES:
            return False
        # Re-encoded and compared whole, so one test has one spelling.
        return constant_time_str_equal(_encode(raw[:_NONCE_BYTES], tenant_slug), cookie)
    except ValueError:
        return False


def is_test_session(session: PunchoutSession) -> bool:
    return session.buyer_cookie.startswith(TEST_COOKIE_PREFIX)


def is_test_clause() -> ColumnElement[bool]:
    """The SQL form of :func:`is_test_session`."""
    return PunchoutSession.buyer_cookie.startswith(TEST_COOKIE_PREFIX, autoescape=True)


class TestReturn(NamedTuple):
    """What the last return for a test came to. ``problem`` is ``None`` for one
    that was verified and could have been used."""

    problem: str | None
    at: str

    @property
    def outcome(self) -> Outcome:
        if self.problem is None:
            return "verified"
        return "not_verified" if self.problem in SIGNATURE_PROBLEMS else "cart_refused"


def last_test_return(session: PunchoutSession) -> TestReturn | None:
    """The recorded result, or ``None`` while nothing has arrived."""
    if not session.cart_items:
        return None
    record = session.cart_items[0]
    return TestReturn(problem=record["problem"], at=record["at"])


def record_test_return(session: PunchoutSession, problem: str | None) -> None:
    """Record what became of a return on a pending test session.

    Verified ends the test (``returned``), so nothing later can replace it. Any
    problem leaves it ``pending``: the supplier fixes it and sends again.
    """
    now = datetime.now(UTC)
    session.cart_items = [{"problem": problem, "at": now.isoformat()}]
    if problem is None:
        session.status = PunchoutSessionStatus.returned
        session.returned_at = now


async def note_dropped_return(
    ctrl_db: AsyncSession, *, tenant_slug: str, buyer_cookie: str | None, problem: str
) -> None:
    """Record, on a test session only, why a return was dropped before its cart
    was read. ``buyer_cookie`` is the query string's, never the body's.

    For anything but a genuine test cookie this is a prefix check or one MAC: no
    Redis, no query. For one, at most one short write every
    ``UNVERIFIED_WRITE_EVERY_SECONDS``, skipped when the row is locked, so
    repeated posts neither queue behind it nor stand in front of a signed
    return. Never raises: the public route answers the same 204 whatever
    happens here.
    """
    if problem not in _DROPPED_PROBLEMS:
        raise ValueError(f"unknown punch-out test problem: {problem}")
    if buyer_cookie is None or not is_genuine_test_cookie(buyer_cookie, tenant_slug=tenant_slug):
        return
    try:
        digest = hashlib.sha256(buyer_cookie.encode("ascii")).hexdigest()
        if not await claim_lock(f"punchout:test-return:{digest}", UNVERIFIED_WRITE_EVERY_SECONDS):
            return
        db_name = (
            await ctrl_db.execute(
                select(Organization.db_name).where(Organization.slug == tenant_slug)
            )
        ).scalar_one_or_none()
        if db_name is None:
            return
        await _record_in_tenant(db_name, buyer_cookie, problem)
    except Exception as exc:  # noqa: BLE001 — the answer is the silent 204 either way
        logger.warning("Punch-out test: result not recorded (%s)", exc.__class__.__name__)


async def _record_in_tenant(db_name: str, buyer_cookie: str, problem: str) -> None:
    from app.database import _make_tenant_url
    from app.db_engine import create_async_engine

    engine = create_async_engine(_make_tenant_url(db_name), pool_size=1, max_overflow=0)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            session = (
                await db.execute(
                    select(PunchoutSession)
                    .where(
                        PunchoutSession.buyer_cookie == buyer_cookie,
                        PunchoutSession.status == PunchoutSessionStatus.pending,
                    )
                    .with_for_update(of=PunchoutSession, skip_locked=True)
                )
            ).scalar_one_or_none()
            if session is None:
                return
            record_test_return(session, problem)
            await db.commit()
    finally:
        await engine.dispose()
