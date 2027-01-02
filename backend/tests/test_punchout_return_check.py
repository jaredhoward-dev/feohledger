"""An administrator's test of a supplier's punch-out returns (decisions §991).

The test session is told why a return was dropped; a buyer's session, and every
stranger, still is not (§913). The first half needs no database.
"""

import json
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.config import settings
from app.models.procurement import PunchoutSession, PunchoutSessionStatus, PurchaseRequisition
from app.models.workflow import AuditLog
from app.services import punchout_return_check as check
from app.services.catalog_service import SESSION_EXPIRED_ACTION, generate_buyer_cookie
from tests.test_punchout import (
    _DEV_SECRET,
    _backdate,
    _cart_envelope,
    _make_punchout_catalog,
    _NoDatabase,
    _open_sessions,
    _post_cart,
    _return_request,
    _session_row,
    _sign,
    _start,
    _start_pending,
)


@pytest.fixture(autouse=True)
def _enable_punchout(monkeypatch):
    monkeypatch.setattr(settings, "punchout_return_signing_secret", _DEV_SECRET)
    monkeypatch.setattr(settings, "punchout_provider", "mock")


@pytest.fixture
def _no_throttle(monkeypatch):
    async def always(_key, _ttl):
        return "owner"

    monkeypatch.setattr(check, "claim_lock", always)


# --- the cookie: no database -------------------------------------------------


def test_a_test_cookie_is_ours_for_one_workspace_only():
    cookie = check.generate_test_cookie("acme")
    assert check.is_genuine_test_cookie(cookie, tenant_slug="acme")
    assert not check.is_genuine_test_cookie(cookie, tenant_slug="globex")
    assert check.generate_test_cookie("acme") != cookie
    # The start URL and the column hold it exactly as they hold a buyer's.
    assert len(cookie) == len(generate_buyer_cookie())


@pytest.mark.parametrize(
    "forged",
    [
        None,
        "",
        "pot_",
        "pot_x",
        "pot_" + "A" * 43,
        "pot_é",
        "pot_\ud800",
        "poc_" + "A" * 43,
        generate_buyer_cookie(),
        generate_buyer_cookie().replace("poc_", "pot_"),
    ],
)
def test_a_made_up_cookie_is_not_a_test(forged):
    assert not check.is_genuine_test_cookie(forged, tenant_slug="acme")


def test_one_test_cookie_has_one_spelling():
    cookie = check.generate_test_cookie("acme")
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    # The last character carries spare bits; another that decodes the same is refused.
    twin = alphabet[alphabet.index(cookie[-1]) ^ 1]
    for other in (cookie + "=", cookie[:-1] + twin, cookie[:-1]):
        assert not check.is_genuine_test_cookie(other, tenant_slug="acme")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "cookie",
    ["poc_a_live_cookie", "pot_" + "A" * 43, check.generate_test_cookie("another-workspace")],
)
@pytest.mark.parametrize("signature", [None, "deadbeef"])
async def test_an_unsigned_return_costs_nothing_unless_it_names_a_genuine_test(
    monkeypatch, cookie, signature
):
    from app.api.catalogs import punchout_cart_return

    async def no_redis(*_a):
        raise AssertionError("a stranger's return reached Redis")

    monkeypatch.setattr(check, "claim_lock", no_redis)
    body = _cart_envelope(buyer_cookie=cookie)
    headers = {} if signature is None else {"X-Punchout-Signature": signature}
    resp = await punchout_cart_return("acme", _return_request(body, headers), cookie, _NoDatabase())
    assert (resp.status_code, resp.body) == (204, b"")


@pytest.mark.asyncio
async def test_a_result_that_cannot_be_recorded_still_answers_204(_no_throttle):
    """A genuine cookie does reach for the workspace; a failure there is not the
    sender's to see."""
    from app.api.catalogs import punchout_cart_return

    class Broken:
        async def execute(self, *_a):
            raise RuntimeError("database away")

    resp = await punchout_cart_return(
        "acme", _return_request(b"{}", {}), check.generate_test_cookie("acme"), Broken()
    )
    assert (resp.status_code, resp.body) == (204, b"")


# --- over HTTP ---------------------------------------------------------------


async def _start_test(realdb, cid: str, *, role: str | None = "admin", key: str = "a"):
    async with realdb.client(key=key, role=role) as c:
        return await c.post(f"/api/catalogs/{cid}/punchout/test")


async def _read_test(realdb, cid: str, *, role: str | None = "admin", key: str = "a"):
    async with realdb.client(key=key, role=role) as c:
        return await c.get(f"/api/catalogs/{cid}/punchout/test")


async def _begin(realdb) -> tuple[str, str, str]:
    """Start a test and return ``(catalog id, session id, cookie)``."""
    cid = await _make_punchout_catalog(realdb)
    resp = await _start_test(realdb, cid)
    assert resp.status_code == 200, resp.text
    sid = resp.json()["id"]
    return cid, sid, (await _session_row(realdb, sid)).buyer_cookie


async def _send(realdb, cookie: str | None, body: bytes, signature: str | None):
    slug = realdb.info("a").slug
    query = f"?buyer_cookie={cookie}" if cookie else ""
    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(
            f"/api/catalogs/punchout/return/{slug}{query}",
            content=body,
            headers={"X-Punchout-Signature": signature} if signature else {},
        )
    assert (resp.status_code, resp.content) == (204, b"")


async def _actions(realdb, sid: str) -> list[tuple[str, dict]]:
    async with realdb.sessionmaker("a")() as s:
        rows = await s.execute(
            select(AuditLog)
            .where(AuditLog.entity_id == uuid.UUID(sid))
            .order_by(AuditLog.created_at)
        )
        return [(r.action, r.details) for r in rows.scalars()]


async def test_a_new_test_is_waiting_and_audited(realdb):
    cid = await _make_punchout_catalog(realdb)
    assert (await _read_test(realdb, cid)).json() is None

    started = (await _start_test(realdb, cid)).json()

    row = await _session_row(realdb, started["id"])
    assert check.is_test_session(row)
    assert started["start_url"] == row.start_url
    assert row.buyer_cookie in row.start_url
    assert started["status"] == "pending"
    assert (started["outcome"], started["problem"], started["overdue"]) == (None, None, False)
    assert (await _read_test(realdb, cid)).json() == started
    assert await _actions(realdb, started["id"]) == [
        ("punchout.test_started", {"catalog_id": cid, "provider": "mock"})
    ]


async def test_a_test_nothing_came_back_for_says_so_after_the_buyers_threshold(realdb):
    cid, sid, _cookie = await _begin(realdb)
    await _backdate(realdb, sid, timedelta(minutes=4))
    read = (await _read_test(realdb, cid)).json()
    assert (read["outcome"], read["overdue"]) == (None, True)


async def test_a_signed_return_is_verified_and_keeps_nothing_of_the_cart(realdb):
    cid, sid, cookie = await _begin(realdb)
    body = _cart_envelope(buyer_cookie=cookie)

    await _send(realdb, cookie, body, _sign(body))

    read = (await _read_test(realdb, cid)).json()
    assert (read["status"], read["outcome"], read["problem"]) == ("returned", "verified", None)
    assert read["outcome_at"] and read["start_url"] is None and read["overdue"] is False
    row = await _session_row(realdb, sid)
    assert (row.cart_total, row.currency) == (None, None)
    assert "Widget" not in json.dumps(row.cart_items)
    assert (await _actions(realdb, sid))[1:] == [
        ("punchout.test_returned", {"provider": "mock", "outcome": "verified", "reason": None})
    ]


@pytest.mark.parametrize(
    ("signature", "code"),
    [
        (None, "punchout_test_not_signed"),
        ("deadbeef", "punchout_test_wrong_signature"),
    ],
)
async def test_an_unverified_return_is_stated_on_the_test_and_nowhere_else(
    realdb, _no_throttle, signature, code
):
    cid, sid, cookie = await _begin(realdb)
    body = _cart_envelope(buyer_cookie=cookie)

    for _ in range(3):
        await _send(realdb, cookie, body, signature)

    read = (await _read_test(realdb, cid)).json()
    assert (read["status"], read["outcome"]) == ("pending", "not_verified")
    assert read["problem"]["code"] == code
    row = await _session_row(realdb, sid)
    # A code and a time, however many were sent, and no row on the trail.
    assert [sorted(r) for r in row.cart_items] == [["at", "problem"]]
    assert [a for a, _ in await _actions(realdb, sid)] == ["punchout.test_started"]

    # The supplier corrects it and sends again; nothing sent later undoes that.
    await _send(realdb, cookie, body, _sign(body))
    await _send(realdb, cookie, body, signature)
    assert (await _read_test(realdb, cid)).json()["outcome"] == "verified"


async def test_unverified_returns_are_written_at_most_once_in_a_while(realdb):
    cid, _sid, cookie = await _begin(realdb)
    await _send(realdb, cookie, b"{}", None)
    first = (await _read_test(realdb, cid)).json()
    await _send(realdb, cookie, b"{}", "deadbeef")
    assert (await _read_test(realdb, cid)).json() == first
    assert first["problem"]["code"] == "punchout_test_not_signed"


async def test_an_oversized_return_is_stated(realdb, monkeypatch, _no_throttle):
    cid, _sid, cookie = await _begin(realdb)
    monkeypatch.setattr(settings, "punchout_return_max_bytes", 8)
    await _send(realdb, cookie, b"x" * 64, "deadbeef")
    assert (await _read_test(realdb, cid)).json()["problem"]["code"] == "punchout_test_too_large"


@pytest.mark.parametrize("code", ["unreadable_cart", "mixed_cart_currency", "cookie_mismatch"])
async def test_a_signed_return_a_buyer_could_not_use_says_why(realdb, _no_throttle, code):
    cid, _sid, cookie = await _begin(realdb)
    line = {"description": "W", "quantity": "1", "unit_price": "1.00"}
    body = {
        "unreadable_cart": b"<cXML><Zebra",
        "mixed_cart_currency": _cart_envelope(
            buyer_cookie=cookie, items=[line, {**line, "currency": "EUR"}]
        ),
        "cookie_mismatch": _cart_envelope(buyer_cookie="poc_another"),
    }[code]

    await _send(realdb, cookie, body, _sign(body))

    read = (await _read_test(realdb, cid)).json()
    assert (read["status"], read["outcome"]) == ("pending", "cart_refused")
    assert read["problem"]["code"] == code.replace("cookie", "punchout_test_cookie")


async def test_with_no_signing_secret_nothing_is_called_verified(realdb, monkeypatch):
    """Local development accepts an unchecked return; a test must not say it was
    signed."""
    cid, _sid, cookie = await _begin(realdb)
    monkeypatch.setattr(settings, "punchout_return_signing_secret", "")
    monkeypatch.setattr(settings, "debug", True)
    await _send(realdb, cookie, _cart_envelope(buyer_cookie=cookie), None)
    read = (await _read_test(realdb, cid)).json()
    assert read["outcome"] == "not_verified"
    assert read["problem"]["code"] == "punchout_test_secret_not_set"


async def test_a_test_is_not_a_buyers_session_on_any_route(realdb):
    """Neither waiting nor with its return in, and not for the administrator who
    started it: no list, no read, no discard, no requisition."""
    cid, sid, cookie = await _begin(realdb)
    body = _cart_envelope(buyer_cookie=cookie)
    for _ in range(2):
        assert (await _open_sessions(realdb, cid, role="admin")).json() == []
        async with realdb.client(key="a", role="admin") as c:
            base = f"/api/catalogs/punchout/sessions/{sid}"
            for resp in (
                await c.get(base),
                await c.post(f"{base}/convert"),
                await c.post(f"{base}/discard"),
            ):
                assert resp.status_code == 404
        await _send(realdb, cookie, body, _sign(body))
    assert (await _read_test(realdb, cid)).json()["outcome"] == "verified"
    async with realdb.sessionmaker("a")() as s:
        assert (await s.execute(select(PurchaseRequisition.id))).first() is None


async def test_a_buyers_session_is_not_a_test(realdb):
    cid = await _make_punchout_catalog(realdb)
    await _start(realdb, cid, role="admin")
    assert (await _read_test(realdb, cid)).json() is None


async def test_only_an_administrator_of_the_workspace_may_test(realdb):
    cid = await _make_punchout_catalog(realdb)
    for role, status in (("ap_manager", 403), ("ap_clerk", 403), ("cfo", 403), (None, 401)):
        assert (await _start_test(realdb, cid, role=role)).status_code == status
        assert (await _read_test(realdb, cid, role=role)).status_code == status
    assert (await _start_test(realdb, cid, key="b")).status_code == 404
    assert (await _read_test(realdb, cid, key="b")).status_code == 404


async def test_another_administrator_reads_the_result_without_the_cookie(realdb):
    cid, sid, _cookie = await _begin(realdb)
    async with realdb.sessionmaker("a")() as s:
        (await s.get(PunchoutSession, uuid.UUID(sid))).requested_by_user_id = uuid.uuid4()
        await s.commit()
    read = (await _read_test(realdb, cid)).json()
    assert (read["id"], read["start_url"]) == (sid, None)


async def test_a_test_is_refused_for_the_reasons_a_start_is(realdb):
    async with realdb.client(key="a", role="admin") as c:
        cid = (
            await c.post("/api/catalogs", json={"name": "Internal", "catalog_type": "internal"})
        ).json()["id"]
    resp = await _start_test(realdb, cid)
    assert (resp.status_code, resp.json()["detail"]["code"]) == (422, "catalog_not_punchout")


async def test_a_test_expires_like_any_session_and_then_records_nothing(
    realdb, monkeypatch, _no_throttle
):
    from app.services.catalog_service import expire_abandoned_sessions

    cid, sid, cookie = await _begin(realdb)
    await _backdate(realdb, sid, timedelta(hours=25))
    async with realdb.sessionmaker("a")() as s:
        await expire_abandoned_sessions(s, older_than=timedelta(hours=24), batch_size=10)

    body = _cart_envelope(buyer_cookie=cookie)
    await _send(realdb, cookie, body, None)
    await _send(realdb, cookie, body, _sign(body))

    read = (await _read_test(realdb, cid)).json()
    assert (read["status"], read["outcome"], read["overdue"]) == ("expired", None, False)
    assert [a for a, _ in await _actions(realdb, sid)] == [
        "punchout.test_started",
        SESSION_EXPIRED_ACTION,
    ]


async def test_a_tested_catalog_can_still_be_deleted(realdb):
    cid, sid, _cookie = await _begin(realdb)
    async with realdb.client(key="a", role="admin") as c:
        assert (await c.delete(f"/api/catalogs/{cid}")).status_code == 204
    assert await _session_row(realdb, sid) is None


# --- the session read --------------------------------------------------------


async def test_only_the_buyer_who_started_a_session_reads_its_cookie(realdb):
    """The start URL carries the cookie, so it goes with it. Everything else on
    the read is as it was."""
    slug, cookie, sid = await _start_pending(realdb)
    for _ in range(2):
        async with realdb.client(key="a", role="ap_clerk") as c:
            own = (await c.get(f"/api/catalogs/punchout/sessions/{sid}")).json()
        assert own["buyer_cookie"] == cookie and cookie in own["start_url"]
        for role in ("admin", "ap_manager", "cfo"):
            async with realdb.client(key="a", role=role) as c:
                resp = await c.get(f"/api/catalogs/punchout/sessions/{sid}")
            other = resp.json()
            assert cookie not in resp.text, role
            assert (other["buyer_cookie"], other["start_url"]) == (None, None)
            assert other["status"] == own["status"] and other["cart_items"] == own["cart_items"]
        await _post_cart(realdb, slug, cookie, _cart_envelope(buyer_cookie=cookie))
    assert (await _session_row(realdb, sid)).status == PunchoutSessionStatus.returned
