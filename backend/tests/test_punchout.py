"""Real-DB coverage for the punch-out catalog round-trip.

Covers the live cXML/OCI punch-out flow on top of the catalogs router:
``POST /catalogs/{id}/punchout/start`` (mock adapter → start URL + a pending
:class:`PunchoutSession`), the public secret-gated cart-return webhook
(``POST /catalogs/punchout/return/{slug}`` — BuyerCookie + HMAC match stores the
cart, every rejection is a silent 204), and
``POST /catalogs/punchout/sessions/{id}/convert`` (returned cart → requisition,
idempotent + row-locked). Plus RBAC and tenant isolation. Mirrors
``test_catalogs.py`` / ``test_peppol_inbound.py``. DO NOT RUN concurrently — the
``realdb`` fixture truncates shared tables; the orchestrator runs the suite
sequentially at the end.
"""

import ast
import asyncio
import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import delete, func, select, text, update

from app.models.procurement import (
    Catalog,
    CatalogType,
    PunchoutSession,
    PunchoutSessionStatus,
    PurchaseRequisition,
)
from app.models.workflow import AuditLog
from app.services.catalog_service import (
    CART_OVERDUE_AFTER,
    SESSION_CANCELLED_ACTION,
    SESSION_EXPIRED_ACTION,
    SessionNotOpen,
    cart_overdue_in_seconds,
    discard_session,
)

_DEV_SECRET = "dev-punchout-return-secret"  # matches .env.development


def _uniq(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def _sign(body: bytes, secret: str = _DEV_SECRET) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _cart_envelope(*, buyer_cookie: str, items: list[dict] | None = None, currency="USD") -> bytes:
    """Dev JSON cart envelope the mock adapter parses."""
    return json.dumps(
        {
            "buyer_cookie": buyer_cookie,
            "currency": currency,
            "items": items
            if items is not None
            else [
                {
                    "description": "Widget",
                    "sku": "W-1",
                    "quantity": "3",
                    "unit_price": "10.50",
                    "uom": "EA",
                }
            ],
        }
    ).encode("utf-8")


@pytest.fixture(autouse=True)
def _enable_punchout(monkeypatch):
    """Pin the return signing secret to the known dev value for every test
    (the provider is already `mock` by default)."""
    from app.config import settings

    monkeypatch.setattr(settings, "punchout_return_signing_secret", _DEV_SECRET)
    monkeypatch.setattr(settings, "punchout_provider", "mock")


async def _make_punchout_catalog(
    realdb, *, key="a", url="https://supplier.example/punchout"
) -> str:
    """Create a punch-out catalog (admin/manager setup) and return its id.

    Catalog *creation* is an admin/ap_manager action; the buyer roles
    (ap_clerk) only *shop* an existing punch-out catalog. So the catalog is
    always provisioned with a manager client, independent of whichever role
    drives the punch-out start/convert below.
    """
    async with realdb.client(key=key, role="ap_manager") as c:
        resp = await c.post(
            "/api/catalogs",
            json={"name": _uniq("PunchVendor"), "catalog_type": "punchout", "punchout_url": url},
        )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


# ---------------------------------------------------------------------------
# table existence
# ---------------------------------------------------------------------------


async def test_punchout_sessions_table_exists(realdb):
    mk = realdb.sessionmaker("a")
    async with mk() as s:
        from sqlalchemy import text

        await s.execute(text("SELECT 1 FROM punchout_sessions LIMIT 1"))  # raises if missing


# ---------------------------------------------------------------------------
# start session
# ---------------------------------------------------------------------------


async def test_start_session_returns_url_and_persists_pending(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id

    cid = await _make_punchout_catalog(realdb)
    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.post(f"/api/catalogs/{cid}/punchout/start")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "pending"
    assert body["provider"] == "mock"
    assert body["buyer_cookie"].startswith("poc_")
    # The mock start URL is derived off the catalog's punchout_url.
    assert body["start_url"].startswith("https://supplier.example/punchout")
    assert body["buyer_cookie"] in body["start_url"]

    async with mk() as s:
        session = (
            await s.execute(
                select(PunchoutSession).where(PunchoutSession.id == uuid.UUID(body["session_id"]))
            )
        ).scalar_one()
        assert session.organization_id == org_id
        assert session.status == PunchoutSessionStatus.pending
        assert session.cart_total is None
        assert session.currency is None  # no cart has been accepted, so none is stated
        actions = (
            (
                await s.execute(
                    select(AuditLog.action).where(AuditLog.entity_type == "punchout_session")
                )
            )
            .scalars()
            .all()
        )
        assert "punchout.session_started" in actions


async def test_start_on_non_punchout_catalog_422(realdb):
    async with realdb.client(key="a", role="ap_manager") as c:
        cid = (
            await c.post("/api/catalogs", json={"name": _uniq("Int"), "catalog_type": "internal"})
        ).json()["id"]
        resp = await c.post(f"/api/catalogs/{cid}/punchout/start")
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "catalog_not_punchout"


@pytest.mark.parametrize("stored_url", [None, "javascript:alert(1)", "file:///etc/passwd"])
async def test_start_punchout_without_url_422(realdb, stored_url):
    # A punch-out catalog with no URL — or one saved before the schema accepted
    # only http(s) — fails closed with a PII-free code, and nothing is sent.
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    async with mk() as s:
        from app.tenant import resolve_default_entity_id

        entity_id = await resolve_default_entity_id(s)
        cat = Catalog(
            name=_uniq("NoUrl"),
            catalog_type=CatalogType.punchout,
            punchout_url=stored_url,
            organization_id=org_id,
            entity_id=entity_id,
        )
        s.add(cat)
        await s.commit()
        cid = str(cat.id)

    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.post(f"/api/catalogs/{cid}/punchout/start")
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "no_punchout_url"


# ---------------------------------------------------------------------------
# the cXML shared secret is sent only to its supplier host (decisions §895)
# ---------------------------------------------------------------------------

_SUPPLIER_SECRET = "cxml-shared-secret-must-never-echo"


async def _use_cxml(realdb, key="a"):
    from app.models.organization import Organization

    async with realdb.control_sessionmaker()() as s:
        org = (
            await s.execute(select(Organization).where(Organization.id == realdb.info(key).org_id))
        ).scalar_one()
        org.settings = {**(org.settings or {}), "punchout": {"provider": "cxml"}}
        await s.commit()


async def _store_unbound_secret(realdb, key="a"):
    """A secret sealed before §895 (migration 0163's move, or a save then):
    no host beside it. Written past `validate_update`, which now refuses it."""
    from app.services.provider_credentials import update_secrets

    async with realdb.control_sessionmaker()() as s:
        await update_secrets(
            s, realdb.info(key).org_id, "punchout", {"shared_secret": _SUPPLIER_SECRET}, set()
        )
        await s.commit()


async def _session_count(realdb, key="a") -> int:
    async with realdb.sessionmaker(key)() as s:
        return (await s.execute(select(func.count()).select_from(PunchoutSession))).scalar_one()


async def test_cxml_start_sends_the_secret_to_the_host_it_was_entered_for(realdb):
    await _use_cxml(realdb)
    await realdb.store_provider_secrets(
        "a",
        "punchout",
        {"shared_secret": _SUPPLIER_SECRET, "shared_secret_host": "https://Supplier.Example/"},
    )
    cid = await _make_punchout_catalog(realdb, url="https://supplier.example:8443/punchout")
    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.post(f"/api/catalogs/{cid}/punchout/start")
    assert resp.status_code == 200, resp.text
    assert resp.json()["provider"] == "cxml"
    assert resp.json()["start_url"].startswith("https://supplier.example:8443/punchout?")
    assert _SUPPLIER_SECRET not in resp.text


async def test_cxml_start_refuses_a_catalog_url_on_another_host(realdb):
    await _use_cxml(realdb)
    await realdb.store_provider_secrets(
        "a",
        "punchout",
        {"shared_secret": _SUPPLIER_SECRET, "shared_secret_host": "supplier.example"},
    )
    # A catalog manager points the catalog somewhere the admin never typed the
    # secret for — a look-alike host, and a subdomain, are both other hosts.
    for url in ("https://supplier.example.evil.test/p", "https://shop.supplier.example/p"):
        cid = await _make_punchout_catalog(realdb, url=url)
        async with realdb.client(key="a", role="ap_clerk") as c:
            resp = await c.post(f"/api/catalogs/{cid}/punchout/start")
        assert resp.status_code == 422, resp.text
        detail = resp.json()["detail"]
        assert detail["code"] == "punchout_secret_host_mismatch"
        assert detail["message"]
        assert _SUPPLIER_SECRET not in resp.text
        assert "evil" not in resp.text and "shop." not in resp.text
    assert await _session_count(realdb) == 0, "a session was started for a refused host"


async def test_cxml_start_refuses_a_secret_stored_without_a_host(realdb):
    """Fail closed: a secret sealed with no host is never sent — the catalog's
    current URL is exactly what cannot be trusted to supply it — and the
    refusal says to enter the secret again, with its host."""
    await _use_cxml(realdb)
    await _store_unbound_secret(realdb)
    cid = await _make_punchout_catalog(realdb)
    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.post(f"/api/catalogs/{cid}/punchout/start")
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "punchout_secret_host_unbound"
    assert _SUPPLIER_SECRET not in resp.text
    assert await _session_count(realdb) == 0


async def test_a_punchout_url_change_is_audited_with_both_hosts(realdb):
    cid = await _make_punchout_catalog(realdb, url="https://supplier.example/punchout")
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.patch(
            f"/api/catalogs/{cid}", json={"punchout_url": "https://elsewhere.example/p?token=x"}
        )
    assert resp.status_code == 200, resp.text
    async with realdb.sessionmaker("a")() as s:
        rows = (
            (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.action.in_(("catalog.created", "catalog.updated")),
                        AuditLog.entity_id == uuid.UUID(cid),
                    )
                )
            )
            .scalars()
            .all()
        )
    by_action = {r.action: r.details for r in rows}
    assert by_action["catalog.created"]["punchout_url_host"] == "supplier.example"
    updated = by_action["catalog.updated"]
    assert "punchout_url" in updated["fields"]
    assert updated["punchout_url_host"] == {"from": "supplier.example", "to": "elsewhere.example"}
    # Host only: a query string can carry a supplier token.
    assert "token" not in json.dumps(updated)


def _cxml_ctx(url: str):
    from app.services.punchout_adapters import PunchoutSetupContext

    return PunchoutSetupContext(
        catalog_name="Supplier",
        punchout_url=url,
        buyer_cookie="poc_test",
        return_url="https://api.example/return",
        buyer_identity=None,
    )


def test_the_process_level_secret_is_bound_to_its_configured_host(monkeypatch):
    """`FEOH_PUNCHOUT_SHARED_SECRET` is no exemption: with no
    `FEOH_PUNCHOUT_SHARED_SECRET_HOST` it is never sent, and with one it is
    sent only there. An org secret's host never stands in for it."""
    from app.config import settings
    from app.services.punchout_adapters import PunchoutError
    from app.services.punchout_adapters.cxml_adapter import CxmlPunchoutAdapter

    monkeypatch.setattr(settings, "punchout_shared_secret", _SUPPLIER_SECRET)
    monkeypatch.setattr(settings, "punchout_shared_secret_host", "")
    adapter = CxmlPunchoutAdapter({"shared_secret_host": "supplier.example"})
    with pytest.raises(PunchoutError) as exc:
        adapter.build_setup_request(_cxml_ctx("https://supplier.example/p"))
    assert exc.value.code == "punchout_secret_host_unbound"

    monkeypatch.setattr(settings, "punchout_shared_secret_host", "supplier.example")
    adapter = CxmlPunchoutAdapter({})
    assert adapter.build_setup_request(_cxml_ctx("https://supplier.example/p")).start_url
    with pytest.raises(PunchoutError) as exc:
        adapter.build_setup_request(_cxml_ctx("https://other.example/p"))
    assert exc.value.code == "punchout_secret_host_mismatch"


# ---------------------------------------------------------------------------
# cart return (public, secret-gated)
# ---------------------------------------------------------------------------


async def test_return_stores_cart_on_buyer_cookie_match(realdb):
    mk = realdb.sessionmaker("a")
    slug = realdb.info("a").slug

    cid = await _make_punchout_catalog(realdb)
    async with realdb.client(key="a", role="ap_clerk") as c:
        start = (await c.post(f"/api/catalogs/{cid}/punchout/start")).json()
        cookie = start["buyer_cookie"]
        sid = start["session_id"]

    body = _cart_envelope(buyer_cookie=cookie)
    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(
            f"/api/catalogs/punchout/return/{slug}?buyer_cookie={cookie}",
            content=body,
            headers={"X-Punchout-Signature": _sign(body)},
        )
    assert resp.status_code == 204

    async with mk() as s:
        session = (
            await s.execute(select(PunchoutSession).where(PunchoutSession.id == uuid.UUID(sid)))
        ).scalar_one()
        assert session.status == PunchoutSessionStatus.returned
        assert session.returned_at is not None
        # Exact Decimal: 3 * 10.50 = 31.50.
        assert session.cart_total == Decimal("31.50")
        assert isinstance(session.cart_total, Decimal)
        assert len(session.cart_items) == 1
        assert session.cart_items[0]["sku"] == "W-1"

        actions = (
            (
                await s.execute(
                    select(AuditLog.action).where(AuditLog.action == "punchout.cart_returned")
                )
            )
            .scalars()
            .all()
        )
        assert len(actions) == 1


async def _start_pending(realdb) -> tuple[str, str, str]:
    """Start a punch-out and return (slug, buyer_cookie, session_id)."""
    slug = realdb.info("a").slug
    cid = await _make_punchout_catalog(realdb)
    async with realdb.client(key="a", role="ap_clerk") as c:
        start = (await c.post(f"/api/catalogs/{cid}/punchout/start")).json()
    return slug, start["buyer_cookie"], start["session_id"]


async def _post_cart(realdb, slug: str, cookie: str, body: bytes):
    async with realdb.client(key="a", role=None) as c:
        return await c.post(
            f"/api/catalogs/punchout/return/{slug}?buyer_cookie={cookie}",
            content=body,
            headers={"X-Punchout-Signature": _sign(body)},
        )


async def test_return_refuses_a_mixed_currency_cart(realdb):
    """`PunchoutCart.total` sums every line's face value regardless of
    per-item currency, and the cXML adapter labelled the cart from the LAST
    parsed item — so €100 + $100 was stored as a single "200" under one label
    and `convert` turned that into a requisition. Money in two currencies is
    not summable."""
    mk = realdb.sessionmaker("a")
    slug, cookie, sid = await _start_pending(realdb)

    body = _cart_envelope(
        buyer_cookie=cookie,
        items=[
            {"description": "EU item", "quantity": "1", "unit_price": "100.00", "currency": "EUR"},
            {"description": "US item", "quantity": "1", "unit_price": "100.00", "currency": "USD"},
        ],
    )
    resp = await _post_cart(realdb, slug, cookie, body)
    assert resp.status_code == 204  # every rejection is a silent 204

    async with mk() as s:
        session = (
            await s.execute(select(PunchoutSession).where(PunchoutSession.id == uuid.UUID(sid)))
        ).scalar_one()
        # Still pending — nothing stored, so `convert` can't mint a requisition
        # off an unsummable total.
        assert session.status == PunchoutSessionStatus.pending
        assert session.cart_total is None
        assert session.currency is None  # no cart has been accepted, so none is stated
        actions = (
            (
                await s.execute(
                    select(AuditLog.action).where(AuditLog.action == "punchout.cart_returned")
                )
            )
            .scalars()
            .all()
        )
        assert actions == []


async def test_return_refuses_an_unstorable_currency_code(realdb):
    """`PunchoutSession.currency` is `String(3)` and the cart's code is
    unbounded supplier input — a 4-character code used to raise a DataError at
    commit and escape the PUBLIC handler as a 500, breaking its "every
    rejection path returns 204 silently" contract."""
    mk = realdb.sessionmaker("a")
    slug, cookie, sid = await _start_pending(realdb)

    body = _cart_envelope(
        buyer_cookie=cookie,
        items=[
            {"description": "Widget", "quantity": "1", "unit_price": "5.00", "currency": "USDX"}
        ],
    )
    resp = await _post_cart(realdb, slug, cookie, body)
    assert resp.status_code == 204

    async with mk() as s:
        session = (
            await s.execute(select(PunchoutSession).where(PunchoutSession.id == uuid.UUID(sid)))
        ).scalar_one()
        assert session.status == PunchoutSessionStatus.pending


async def test_return_normalizes_a_lowercase_currency_code(realdb):
    mk = realdb.sessionmaker("a")
    slug, cookie, sid = await _start_pending(realdb)

    body = _cart_envelope(
        buyer_cookie=cookie,
        currency="eur",
        items=[{"description": "Widget", "quantity": "2", "unit_price": "5.00", "currency": "eur"}],
    )
    resp = await _post_cart(realdb, slug, cookie, body)
    assert resp.status_code == 204

    async with mk() as s:
        session = (
            await s.execute(select(PunchoutSession).where(PunchoutSession.id == uuid.UUID(sid)))
        ).scalar_one()
        assert session.status == PunchoutSessionStatus.returned
        assert session.currency == "EUR"
        assert session.cart_items[0]["currency"] == "EUR"
        assert session.cart_total == Decimal("10.00")


async def test_return_bad_signature_rejected_no_state_change(realdb):
    mk = realdb.sessionmaker("a")
    slug = realdb.info("a").slug

    cid = await _make_punchout_catalog(realdb)
    async with realdb.client(key="a", role="ap_clerk") as c:
        start = (await c.post(f"/api/catalogs/{cid}/punchout/start")).json()
        cookie = start["buyer_cookie"]
        sid = start["session_id"]

    body = _cart_envelope(buyer_cookie=cookie)
    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(
            f"/api/catalogs/punchout/return/{slug}?buyer_cookie={cookie}",
            content=body,
            headers={"X-Punchout-Signature": "deadbeef"},  # wrong signature
        )
    # Silent 204 — no enumeration.
    assert resp.status_code == 204

    async with mk() as s:
        session = (
            await s.execute(select(PunchoutSession).where(PunchoutSession.id == uuid.UUID(sid)))
        ).scalar_one()
        # Still pending — the bad signature changed nothing.
        assert session.status == PunchoutSessionStatus.pending
        assert session.cart_total is None
        assert session.currency is None  # no cart has been accepted, so none is stated


async def test_return_unknown_cookie_rejected(realdb):
    slug = realdb.info("a").slug
    body = _cart_envelope(buyer_cookie="poc_does_not_exist")
    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(
            f"/api/catalogs/punchout/return/{slug}",
            content=body,
            headers={"X-Punchout-Signature": _sign(body)},
        )
    # No matching session → silent 204.
    assert resp.status_code == 204


async def test_return_query_cookie_mismatch_rejected(realdb):
    mk = realdb.sessionmaker("a")
    slug = realdb.info("a").slug

    cid = await _make_punchout_catalog(realdb)
    async with realdb.client(key="a", role="ap_clerk") as c:
        start = (await c.post(f"/api/catalogs/{cid}/punchout/start")).json()
        cookie = start["buyer_cookie"]
        sid = start["session_id"]

    # The signed body's cookie disagrees with the query-string cookie → reject.
    body = _cart_envelope(buyer_cookie=cookie)
    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(
            f"/api/catalogs/punchout/return/{slug}?buyer_cookie=poc_other",
            content=body,
            headers={"X-Punchout-Signature": _sign(body)},
        )
    assert resp.status_code == 204

    async with mk() as s:
        session = (
            await s.execute(select(PunchoutSession).where(PunchoutSession.id == uuid.UUID(sid)))
        ).scalar_one()
        assert session.status == PunchoutSessionStatus.pending


# ---------------------------------------------------------------------------
# convert returned cart → requisition (idempotent, row-locked)
# ---------------------------------------------------------------------------


async def _start_and_return(realdb, *, role="ap_clerk") -> tuple[str, str]:
    """Drive start + cart-return; return (session_id, buyer_cookie)."""
    slug = realdb.info("a").slug
    cid = await _make_punchout_catalog(realdb)
    async with realdb.client(key="a", role=role) as c:
        start = (await c.post(f"/api/catalogs/{cid}/punchout/start")).json()
    cookie = start["buyer_cookie"]
    sid = start["session_id"]
    body = _cart_envelope(buyer_cookie=cookie)
    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(
            f"/api/catalogs/punchout/return/{slug}?buyer_cookie={cookie}",
            content=body,
            headers={"X-Punchout-Signature": _sign(body)},
        )
        assert resp.status_code == 204
    return sid, cookie


async def test_convert_returned_session_creates_requisition(realdb):
    mk = realdb.sessionmaker("a")
    sid, _ = await _start_and_return(realdb)

    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(f"/api/catalogs/punchout/sessions/{sid}/convert")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["created"] is True
    assert body["total"] == 31.5
    req_id = body["requisition_id"]

    async with mk() as s:
        session = (
            await s.execute(select(PunchoutSession).where(PunchoutSession.id == uuid.UUID(sid)))
        ).scalar_one()
        assert session.status == PunchoutSessionStatus.converted
        assert session.converted_requisition_id == uuid.UUID(req_id)

        req = (
            await s.execute(
                select(PurchaseRequisition).where(PurchaseRequisition.id == uuid.UUID(req_id))
            )
        ).scalar_one()
        # Exact Decimal total carried from the cart.
        assert req.total == Decimal("31.50")
        assert isinstance(req.total, Decimal)

        actions = (
            (
                await s.execute(
                    select(AuditLog.action).where(AuditLog.action == "punchout.session_converted")
                )
            )
            .scalars()
            .all()
        )
        assert "punchout.session_converted" in actions


async def test_convert_is_idempotent(realdb):
    mk = realdb.sessionmaker("a")
    sid, _ = await _start_and_return(realdb)

    async with realdb.client(key="a", role="ap_manager") as c:
        first = (await c.post(f"/api/catalogs/punchout/sessions/{sid}/convert")).json()
        second = await c.post(f"/api/catalogs/punchout/sessions/{sid}/convert")

    assert second.status_code == 200
    sbody = second.json()
    # Replay returns the SAME requisition and flags created=False.
    assert sbody["created"] is False
    assert sbody["requisition_id"] == first["requisition_id"]

    async with mk() as s:
        count = (
            await s.execute(
                select(func.count())
                .select_from(PurchaseRequisition)
                .where(
                    PurchaseRequisition.id == uuid.UUID(first["requisition_id"]),
                )
            )
        ).scalar_one()
        assert count == 1


async def test_convert_pending_session_422(realdb):
    # A session that has not returned a cart cannot be converted.
    cid = await _make_punchout_catalog(realdb)
    async with realdb.client(key="a", role="ap_clerk") as c:
        start = (await c.post(f"/api/catalogs/{cid}/punchout/start")).json()
        sid = start["session_id"]
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(f"/api/catalogs/punchout/sessions/{sid}/convert")
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "punchout_cart_not_returned"


# ---------------------------------------------------------------------------
# RBAC + tenant isolation
# ---------------------------------------------------------------------------


async def test_cfo_read_only_cannot_start_or_convert(realdb):
    # CFO is read-only on punch-out mutations (buyers shop; cfo only reads).
    cid = await _make_punchout_catalog(realdb)
    async with realdb.client(key="a", role="cfo") as c:
        resp = await c.post(f"/api/catalogs/{cid}/punchout/start")
    assert resp.status_code == 403


async def test_cfo_can_read_session(realdb):
    cid = await _make_punchout_catalog(realdb)
    async with realdb.client(key="a", role="ap_clerk") as c:
        sid = (await c.post(f"/api/catalogs/{cid}/punchout/start")).json()["session_id"]
    async with realdb.client(key="a", role="cfo") as c:
        resp = await c.get(f"/api/catalogs/punchout/sessions/{sid}")
    assert resp.status_code == 200
    assert resp.json()["id"] == sid


async def test_tenant_isolation_session_not_visible_cross_tenant(realdb):
    cid = await _make_punchout_catalog(realdb)
    async with realdb.client(key="a", role="ap_clerk") as c:
        sid = (await c.post(f"/api/catalogs/{cid}/punchout/start")).json()["session_id"]
    async with realdb.client(key="b", role="ap_manager") as c:
        assert (await c.get(f"/api/catalogs/punchout/sessions/{sid}")).status_code == 404


# ---------------------------------------------------------------------------
# Boot guard — a deployed env (FEOH_DEBUG=false) may not run a live punch-out
# provider without a return-signing secret configured: `_verify_return_signature`
# falls back to `bool(settings.debug)` when the secret is empty, which fails
# closed today only because `settings.debug` defaults False — this guard makes
# a misconfigured live deploy fail loudly at boot instead of silently rejecting
# every supplier cart return. Mirrors the PEPPOL-inbound / email-intake /
# billing boot guards in `app/main.py::lifespan`.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_boot_refuses_live_provider_without_return_secret(monkeypatch):
    from app.config import settings
    from app.main import lifespan

    monkeypatch.setattr(settings, "debug", False)
    monkeypatch.setattr(settings, "secret_key", "a-real-non-default-secret-value")
    monkeypatch.setattr(settings, "punchout_provider", "cxml")
    monkeypatch.setattr(settings, "punchout_return_signing_secret", "")

    with pytest.raises(RuntimeError, match="FEOH_PUNCHOUT_RETURN_SIGNING_SECRET"):
        async with lifespan(object()):  # pragma: no cover - never enters body
            pass


@pytest.mark.asyncio
async def test_boot_allows_mock_provider_without_return_secret(monkeypatch):
    """The documented local-first default: mock provider + no secret (both
    defaults) must never trip the guard — a fresh `pnpm dev` clone boots fine."""
    from app.config import settings
    from app.main import lifespan

    monkeypatch.setattr(settings, "debug", False)
    monkeypatch.setattr(settings, "secret_key", "a-real-non-default-secret-value")
    monkeypatch.setattr(settings, "punchout_provider", "mock")
    monkeypatch.setattr(settings, "punchout_return_signing_secret", "")
    monkeypatch.setattr(settings, "extraction_reaper_enabled", False)
    monkeypatch.setattr(settings, "extraction_queue_enabled", False)
    monkeypatch.setattr(settings, "audit_outbox_drain_enabled", False)
    monkeypatch.setattr(settings, "owner_claim_sweep_enabled", False)
    monkeypatch.setattr(settings, "erasure_deferral_sweep_enabled", False)
    monkeypatch.setattr(settings, "signup_verification_purge_enabled", False)
    monkeypatch.setattr(settings, "punchout_session_expiry_enabled", False)

    async with lifespan(object()):
        pass


@pytest.mark.asyncio
async def test_boot_allows_live_provider_with_return_secret(monkeypatch):
    """A deployed env with a real provider + secret configured is unaffected."""
    from app.config import settings
    from app.main import lifespan

    monkeypatch.setattr(settings, "debug", False)
    monkeypatch.setattr(settings, "secret_key", "a-real-non-default-secret-value")
    monkeypatch.setattr(settings, "punchout_provider", "cxml")
    monkeypatch.setattr(settings, "punchout_return_signing_secret", _DEV_SECRET)
    monkeypatch.setattr(settings, "extraction_reaper_enabled", False)
    monkeypatch.setattr(settings, "extraction_queue_enabled", False)
    monkeypatch.setattr(settings, "audit_outbox_drain_enabled", False)
    monkeypatch.setattr(settings, "owner_claim_sweep_enabled", False)
    monkeypatch.setattr(settings, "erasure_deferral_sweep_enabled", False)
    monkeypatch.setattr(settings, "signup_verification_purge_enabled", False)
    monkeypatch.setattr(settings, "punchout_session_expiry_enabled", False)

    async with lifespan(object()):
        pass


# ---------------------------------------------------------------------------
# cXML PunchOutOrderMessage parsing — pure, no DB.
#
# A real supplier cart carries `Shipping`, `Tax`, `SpendDetail` and
# `Distribution` blocks as SIBLINGS of `ItemDetail` inside `ItemIn`, and each of
# them contains its own `<Money>` and `<Description>`. Price / description /
# UoM must therefore be read from `ItemDetail` specifically — scanning every
# descendant lets the LAST such block win, pricing the line off the tax figure.
# ---------------------------------------------------------------------------


def _cxml_cart(buyer_cookie: str, item_in_body: str) -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<cXML><Message><PunchOutOrderMessage>"
        f"<BuyerCookie>{buyer_cookie}</BuyerCookie>"
        "<PunchOutOrderMessageHeader/>"
        f"{item_in_body}"
        "</PunchOutOrderMessage></Message></cXML>"
    ).encode()


def test_cxml_price_comes_from_item_detail_not_a_trailing_tax_block():
    from app.services.punchout_adapters.cxml import parse_cxml_order_message

    body = _cxml_cart(
        "cookie-1",
        '<ItemIn quantity="10">'
        "<ItemID><SupplierPartID>SKU-1</SupplierPartID></ItemID>"
        "<ItemDetail>"
        '<UnitPrice><Money currency="USD">250.00</Money></UnitPrice>'
        "<Description>Laptop dock</Description>"
        "<UnitOfMeasure>EA</UnitOfMeasure>"
        "</ItemDetail>"
        # Legal cXML siblings, each carrying their own Money + Description.
        '<Shipping><Money currency="USD">15.00</Money>'
        "<Description>Ground</Description></Shipping>"
        '<Tax><Money currency="USD">200.00</Money>'
        "<Description>Sales tax</Description></Tax>"
        "</ItemIn>",
    )
    cart = parse_cxml_order_message(body)
    assert cart is not None
    assert len(cart.items) == 1
    item = cart.items[0]
    assert item.unit_price == Decimal("250.00")
    assert item.description == "Laptop dock"
    assert item.uom == "EA"
    assert item.sku == "SKU-1"
    assert item.quantity == Decimal("10")
    # 10 x 250.00 — never 10 x 200.00 (the tax figure).
    assert cart.total == Decimal("2500.00")


def test_cxml_plain_item_without_sibling_money_blocks_still_parses():
    from app.services.punchout_adapters.cxml import parse_cxml_order_message

    body = _cxml_cart(
        "cookie-2",
        '<ItemIn quantity="2">'
        "<ItemID><SupplierPartID>SKU-9</SupplierPartID></ItemID>"
        "<ItemDetail>"
        '<UnitPrice><Money currency="EUR">10.50</Money></UnitPrice>'
        "<Description>Widget</Description>"
        "</ItemDetail>"
        "</ItemIn>",
    )
    cart = parse_cxml_order_message(body)
    assert cart is not None
    assert cart.items[0].unit_price == Decimal("10.50")
    assert cart.items[0].currency == "EUR"
    assert cart.currency == "EUR"
    assert cart.total == Decimal("21.00")


# ---------------------------------------------------------------------------
# cart lines are held to the requisition line's own bounds at the chokepoint
# ---------------------------------------------------------------------------
#
# A returned cart becomes `RequisitionLineItem` rows on convert, but it never
# passes `RequisitionLineItemBase`'s field bounds (non-negative, the columns'
# digits): the supplier's numbers were stored verbatim. A negative line quietly
# shrank the requisition total the approver and `/budgets/check` read (the
# schema's own rule is "a credit is a credit memo, not a requisition line"); a
# non-finite or oversized figure escaped the PUBLIC return handler, or the
# later convert, as a 500.


@pytest.mark.parametrize(
    "line",
    [
        # A negative price: the cart "total" nets down to 50.00.
        {"description": "Discount", "quantity": "1", "unit_price": "-50.00"},
        # A negative quantity, same effect.
        {"description": "Return", "quantity": "-1", "unit_price": "50.00"},
        # Not money at all.
        {"description": "NaN", "quantity": "1", "unit_price": "NaN"},
        {"description": "sNaN", "quantity": "1", "unit_price": "sNaN"},
        {"description": "Inf", "quantity": "1", "unit_price": "Infinity"},
        # Beyond `cart_total` / `unit_price` Numeric(15, 2).
        {"description": "Huge", "quantity": "1", "unit_price": "1E+14"},
        # Beyond the requisition line's `quantity` Numeric(12, 4): stored fine
        # on the session, then a DataError on convert.
        {"description": "Bulk", "quantity": "1E+9", "unit_price": "0.01"},
        # Finer than the columns: stored rounded, so qty x price disagrees with
        # the line total; and a value under a bound rounds up past it.
        {"description": "Sub-cent", "quantity": "3", "unit_price": "1.005"},
        {"description": "Edge", "quantity": "1", "unit_price": "9999999999999.995"},
        {"description": "Fine qty", "quantity": "99999999.99995", "unit_price": "0"},
        {"description": "Tiny qty", "quantity": "0.00001", "unit_price": "1.00"},
        # A real fifth place behind trailing zeros is still too fine.
        {"description": "Sub-cent padded", "quantity": "1", "unit_price": "1.00500"},
    ],
    ids=[
        "neg-price",
        "neg-qty",
        "nan",
        "snan",
        "inf",
        "huge-price",
        "huge-qty",
        "sub-cent-price",
        "price-rounds-past-bound",
        "qty-too-fine",
        "qty-below-column-scale",
        "sub-cent-price-with-trailing-zeros",
    ],
)
async def test_return_refuses_a_cart_line_a_requisition_could_not_hold(realdb, line):
    mk = realdb.sessionmaker("a")
    slug, cookie, sid = await _start_pending(realdb)

    body = _cart_envelope(
        buyer_cookie=cookie,
        items=[
            {"description": "Widget", "quantity": "1", "unit_price": "100.00"},
            line,
        ],
    )
    resp = await _post_cart(realdb, slug, cookie, body)
    assert resp.status_code == 204  # every rejection is a silent 204, never a 500

    async with mk() as s:
        session = (
            await s.execute(select(PunchoutSession).where(PunchoutSession.id == uuid.UUID(sid)))
        ).scalar_one()
        # Nothing stored: `convert` has no cart to mint a requisition from.
        assert session.status == PunchoutSessionStatus.pending
        assert session.cart_total is None
        assert session.currency is None  # no cart has been accepted, so none is stated
        assert session.cart_items is None


async def test_return_accepts_a_line_at_the_column_bounds(realdb):
    """Positive control: zero-priced and 4-dp-quantity lines are legitimate."""
    mk = realdb.sessionmaker("a")
    slug, cookie, sid = await _start_pending(realdb)

    body = _cart_envelope(
        buyer_cookie=cookie,
        items=[
            {"description": "Freebie", "quantity": "1", "unit_price": "0"},
            {"description": "Cable", "quantity": "2.5000", "unit_price": "4.00"},
        ],
    )
    resp = await _post_cart(realdb, slug, cookie, body)
    assert resp.status_code == 204

    async with mk() as s:
        session = (
            await s.execute(select(PunchoutSession).where(PunchoutSession.id == uuid.UUID(sid)))
        ).scalar_one()
        assert session.status == PunchoutSessionStatus.returned
        assert session.cart_total == Decimal("10.00")


async def test_return_accepts_trailing_zeros_and_stores_the_column_scale(realdb):
    """`12.5000` is the price 12.50 and `1.000` the quantity 1: both fit the
    columns exactly, so a catalog that writes trailing zeros must punch out.
    The check reads the value, not the exponent the supplier happened to send,
    and the blob keeps the requisition columns' own scale."""
    mk = realdb.sessionmaker("a")
    slug, cookie, sid = await _start_pending(realdb)

    body = _cart_envelope(
        buyer_cookie=cookie,
        items=[
            {"description": "Padded", "quantity": "1.000", "unit_price": "12.5000"},
            {"description": "Very padded", "quantity": "2.00000000", "unit_price": "3.000000"},
        ],
    )
    resp = await _post_cart(realdb, slug, cookie, body)
    assert resp.status_code == 204

    async with mk() as s:
        session = (
            await s.execute(select(PunchoutSession).where(PunchoutSession.id == uuid.UUID(sid)))
        ).scalar_one()
        assert session.status == PunchoutSessionStatus.returned
        assert session.cart_total == Decimal("18.50")
        stored = [(i["quantity"], i["unit_price"]) for i in session.cart_items]
        assert stored == [("1.0000", "12.50"), ("2.0000", "3.00")]


# ---------------------------------------------------------------------------
# a cart with no currency is refused, never booked as USD
# ---------------------------------------------------------------------------


def _cxml_line(money: str) -> str:
    return (
        '<ItemIn quantity="2">'
        "<ItemID><SupplierPartID>SKU-9</SupplierPartID></ItemID>"
        f"<ItemDetail><UnitPrice>{money}</UnitPrice><Description>Widget</Description></ItemDetail>"
        "</ItemIn>"
    )


def test_cxml_money_without_a_currency_leaves_the_line_without_one():
    """A `Money` element with no `currency` attribute names no currency; the
    parser leaves it missing for the chokepoint to refuse rather than call it
    USD."""
    from app.services.punchout_adapters.cxml import parse_cxml_order_message

    cart = parse_cxml_order_message(_cxml_cart("cookie-3", _cxml_line("<Money>10.50</Money>")))
    assert cart is not None
    assert cart.items[0].unit_price == Decimal("10.50")
    assert cart.items[0].currency is None
    assert cart.currency is None


@pytest.mark.parametrize(
    "lines",
    [
        [_cxml_line("<Money>10.50</Money>")],
        # One named line does not lend its currency to an unnamed one.
        [_cxml_line('<Money currency="EUR">10.50</Money>'), _cxml_line("<Money>4.00</Money>")],
    ],
    ids=["only-line", "beside-a-named-line"],
)
def test_apply_returned_cart_refuses_a_line_with_no_currency(lines):
    from app.services.catalog_service import apply_returned_cart
    from app.services.punchout_adapters.base import PunchoutError
    from app.services.punchout_adapters.cxml import parse_cxml_order_message

    cart = parse_cxml_order_message(_cxml_cart("cookie-4", "".join(lines)))
    session = PunchoutSession(status=PunchoutSessionStatus.pending)
    with pytest.raises(PunchoutError) as exc:
        apply_returned_cart(session, cart)
    assert str(exc.value) == "invalid_cart_currency"
    assert session.status == PunchoutSessionStatus.pending
    assert session.cart_total is None


@pytest.mark.parametrize("shape", ["cxml", "mock-json"])
async def test_return_refuses_a_cart_with_no_currency_silently(realdb, shape):
    """Both adapters' carts reach the return endpoint with no currency: a cXML
    `Money` with no attribute, and the mock's JSON envelope with no
    `currency` key. Each is the silent 204 and the session stays pending."""
    mk = realdb.sessionmaker("a")
    slug, cookie, sid = await _start_pending(realdb)
    if shape == "cxml":
        body = _cxml_cart(cookie, _cxml_line("<Money>10.50</Money>"))
    else:
        body = json.dumps(
            {
                "buyer_cookie": cookie,
                "items": [{"description": "Widget", "quantity": "1", "unit_price": "5.00"}],
            }
        ).encode()
    resp = await _post_cart(realdb, slug, cookie, body)
    assert resp.status_code == 204

    async with mk() as s:
        session = (
            await s.execute(select(PunchoutSession).where(PunchoutSession.id == uuid.UUID(sid)))
        ).scalar_one()
        assert session.status == PunchoutSessionStatus.pending
        assert session.cart_total is None
        assert session.currency is None  # no cart has been accepted, so none is stated


# ---------------------------------------------------------------------------
# a session states no currency until its cart returns (decisions §650; 0161)
# ---------------------------------------------------------------------------


async def test_a_fresh_session_states_no_currency(realdb):
    """A session the buyer only started has heard nothing from the supplier,
    so it reads `null`, never a defaulted USD beside an empty total."""
    mk = realdb.sessionmaker("a")
    _slug, _cookie, sid = await _start_pending(realdb)

    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.get(f"/api/catalogs/punchout/sessions/{sid}")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "pending"
    assert body["currency"] is None
    assert body["cart_total"] is None

    async with mk() as s:
        session = (
            await s.execute(select(PunchoutSession).where(PunchoutSession.id == uuid.UUID(sid)))
        ).scalar_one()
        assert session.currency is None


async def test_a_returned_cart_sets_the_session_currency(realdb):
    slug, cookie, sid = await _start_pending(realdb)
    body = _cart_envelope(
        buyer_cookie=cookie,
        currency="EUR",
        items=[{"description": "Widget", "quantity": "2", "unit_price": "5.00", "currency": "EUR"}],
    )
    assert (await _post_cart(realdb, slug, cookie, body)).status_code == 204

    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.get(f"/api/catalogs/punchout/sessions/{sid}")
    assert resp.status_code == 200, resp.text
    returned = resp.json()
    assert returned["status"] == "returned"
    assert returned["currency"] == "EUR"
    assert [it["currency"] for it in returned["cart_items"]] == ["EUR"]


async def test_convert_refuses_a_session_with_no_currency(realdb):
    """`apply_returned_cart` never leaves a returned session without a
    currency, but convert does not lean on that: a requisition's currency
    drives its approval cap and budget, so a session with none is refused
    rather than booked in an invented one, and nothing is created."""
    mk = realdb.sessionmaker("a")
    _slug, _cookie, sid = await _start_pending(realdb)
    async with mk() as s:
        session = (
            await s.execute(select(PunchoutSession).where(PunchoutSession.id == uuid.UUID(sid)))
        ).scalar_one()
        session.status = PunchoutSessionStatus.returned
        session.cart_items = [
            {"description": "Widget", "quantity": "1", "unit_price": "5.00", "currency": None}
        ]
        session.cart_total = Decimal("5.00")
        assert session.currency is None
        await s.commit()
        before = (
            await s.execute(select(func.count()).select_from(PurchaseRequisition))
        ).scalar_one()

    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.post(f"/api/catalogs/punchout/sessions/{sid}/convert")
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "invalid_cart_currency"

    async with mk() as s:
        session = (
            await s.execute(select(PunchoutSession).where(PunchoutSession.id == uuid.UUID(sid)))
        ).scalar_one()
        assert session.status == PunchoutSessionStatus.returned
        assert session.converted_requisition_id is None
        after = (
            await s.execute(select(func.count()).select_from(PurchaseRequisition))
        ).scalar_one()
        assert after == before


# ---------------------------------------------------------------------------
# Three-decimal currencies (decisions §825): a KWD cart keeps its fils
# ---------------------------------------------------------------------------


def _kwd_cart(price: str, quantity: str = "1.5", currency: str = "KWD"):
    from app.services.punchout_adapters.base import PunchoutCart, PunchoutCartItem

    return PunchoutCart(
        buyer_cookie="cookie-kwd",
        items=[
            PunchoutCartItem(
                description=f"Reel {i}",
                quantity=Decimal(quantity),
                unit_price=Decimal(price),
                currency=currency,
            )
            for i in range(3)
        ],
        currency=currency,
    )


def test_a_kwd_cart_line_total_and_requisition_lines_keep_their_fils():
    """Pre-fix a KWD price of 1.234 was refused as sub-cent, and 1.5 x 0.33
    was rounded to 0.50 before the flush hook (which keeps the fils) saw it."""
    from app.services.catalog_service import (
        apply_returned_cart,
        build_requisition_lines_from_cart,
    )

    session = PunchoutSession(status=PunchoutSessionStatus.pending)
    assert apply_returned_cart(session, _kwd_cart("0.33")) == Decimal("1.485")
    assert session.cart_total == Decimal("1.485")
    assert [li.total for li in build_requisition_lines_from_cart(session)] == [Decimal("0.495")] * 3

    fils_price = PunchoutSession(status=PunchoutSessionStatus.pending)
    assert apply_returned_cart(fils_price, _kwd_cart("1.234", quantity="1")) == Decimal("3.702")
    assert {i["unit_price"] for i in fils_price.cart_items} == {"1.234"}


def test_a_usd_cart_still_rounds_to_the_cent_and_refuses_a_third_place():
    from app.services.catalog_service import apply_returned_cart
    from app.services.punchout_adapters.base import PunchoutError

    session = PunchoutSession(status=PunchoutSessionStatus.pending)
    assert apply_returned_cart(session, _kwd_cart("0.33", currency="USD")) == Decimal("1.50")
    with pytest.raises(PunchoutError) as exc:
        apply_returned_cart(
            PunchoutSession(status=PunchoutSessionStatus.pending),
            _kwd_cart("1.234", quantity="1", currency="USD"),
        )
    assert str(exc.value) == "invalid_cart_line"


def test_a_kwd_cart_still_refuses_a_fourth_place():
    from app.services.catalog_service import apply_returned_cart
    from app.services.punchout_adapters.base import PunchoutError

    with pytest.raises(PunchoutError) as exc:
        apply_returned_cart(
            PunchoutSession(status=PunchoutSessionStatus.pending),
            _kwd_cart("1.2345", quantity="1"),
        )
    assert str(exc.value) == "invalid_cart_line"


# ---------------------------------------------------------------------------
# a refused cart is stated to the buyer, on the session they are waiting on
# ---------------------------------------------------------------------------


def _line(**over) -> dict:
    return {"description": "Zebra widget", "quantity": "1", "unit_price": "5.00", **over}


async def _read_session(realdb, sid: str) -> dict:
    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.get(f"/api/catalogs/punchout/sessions/{sid}")
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _refusal_rows(realdb) -> list[AuditLog]:
    async with realdb.sessionmaker("a")() as s:
        rows = await s.execute(select(AuditLog).where(AuditLog.action == "punchout.cart_refused"))
        return list(rows.scalars().all())


@pytest.mark.parametrize(
    ("code", "body_for"),
    [
        (
            "invalid_cart_currency",
            lambda ck: _cart_envelope(buyer_cookie=ck, items=[_line(currency="USDX")]),
        ),
        (
            "mixed_cart_currency",
            lambda ck: _cart_envelope(
                buyer_cookie=ck, items=[_line(currency="EUR"), _line(currency="USD")]
            ),
        ),
        (
            "invalid_cart_line",
            lambda ck: _cart_envelope(buyer_cookie=ck, items=[_line(unit_price="-5.00")]),
        ),
        # No readable cookie in the body: the return URL's own names the session.
        ("unreadable_cart", lambda ck: b"<cXML><Zebra"),
        ("unreadable_cart", lambda ck: b'{"items": []}'),
    ],
    ids=["currency", "mixed", "line", "malformed", "no-cookie-in-body"],
)
async def test_a_refused_cart_is_stated_on_the_session(realdb, code, body_for):
    """The supplier's POST gets the same silent 204 as an accepted cart, so the
    session is the only place the buyer can learn it was refused."""
    slug, cookie, sid = await _start_pending(realdb)
    assert (await _read_session(realdb, sid))["cart_refusal"] is None

    resp = await _post_cart(realdb, slug, cookie, body_for(cookie))
    assert resp.status_code == 204
    assert resp.content == b""

    session = await _read_session(realdb, sid)
    assert session["status"] == "pending"
    assert session["cart_refusal"]["code"] == code
    assert session["cart_refusal"]["params"] == {}
    assert session["cart_refusal"]["message"]

    (row,) = await _refusal_rows(realdb)
    assert str(row.entity_id) == sid
    # Our own code and provider name: nothing from the supplier's payload.
    assert row.details == {"provider": "mock", "reason": code}


async def test_a_refusal_that_cannot_be_recorded_still_answers_204(realdb):
    slug, cookie, sid = await _start_pending(realdb)
    body = _cart_envelope(buyer_cookie=cookie, items=[_line(currency="USDX")])
    with patch("app.api.catalogs.dispatch_audit", AsyncMock(side_effect=RuntimeError("down"))):
        resp = await _post_cart(realdb, slug, cookie, body)
    assert (resp.status_code, resp.content) == (204, b"")
    assert (await _read_session(realdb, sid))["status"] == "pending"


async def test_the_latest_refusal_is_stated_and_an_accepted_cart_clears_it(realdb):
    slug, cookie, sid = await _start_pending(realdb)
    for item, code in (
        (_line(currency="USDX"), "invalid_cart_currency"),
        (_line(unit_price="-5.00"), "invalid_cart_line"),
    ):
        body = _cart_envelope(buyer_cookie=cookie, items=[item])
        await _post_cart(realdb, slug, cookie, body)
        assert (await _read_session(realdb, sid))["cart_refusal"]["code"] == code

    body = _cart_envelope(buyer_cookie=cookie, items=[_line()])
    await _post_cart(realdb, slug, cookie, body)
    session = await _read_session(realdb, sid)
    assert session["status"] == "returned"
    assert session["cart_refusal"] is None


async def test_a_refusal_is_not_stated_on_another_session(realdb):
    slug, cookie, _sid = await _start_pending(realdb)
    _slug, _cookie, other = await _start_pending(realdb)
    await _post_cart(
        realdb, slug, cookie, _cart_envelope(buyer_cookie=cookie, items=[_line(currency="USDX")])
    )
    assert (await _read_session(realdb, other))["cart_refusal"] is None


async def test_an_unverified_or_uncorrelated_cart_records_no_refusal(realdb):
    """Only a signed delivery for a known pending session is recorded: an
    unsigned one could otherwise write to a workspace's audit trail."""
    slug, cookie, sid = await _start_pending(realdb)
    url = f"/api/catalogs/punchout/return/{slug}"
    bad = b"<cXML><Zebra"
    async with realdb.client(key="a", role=None) as c:
        for target, signature in (
            (f"{url}?buyer_cookie={cookie}", "deadbeef"),
            (f"{url}?buyer_cookie=poc_unknown", _sign(bad)),
            (url, _sign(bad)),
        ):
            resp = await c.post(target, content=bad, headers={"X-Punchout-Signature": signature})
            assert resp.status_code == 204
    assert (await _read_session(realdb, sid))["cart_refusal"] is None
    assert await _refusal_rows(realdb) == []


async def test_a_refusal_after_the_cart_returned_changes_nothing(realdb):
    slug, cookie, sid = await _start_pending(realdb)
    await _post_cart(realdb, slug, cookie, _cart_envelope(buyer_cookie=cookie))
    await _post_cart(realdb, slug, cookie, b"<cXML><Zebra")
    session = await _read_session(realdb, sid)
    assert session["status"] == "returned"
    assert session["cart_refusal"] is None
    assert await _refusal_rows(realdb) == []


def test_every_code_a_cart_can_be_refused_with_has_a_sentence():
    """A new `PunchoutError` code raised while a cart is applied must have its
    own sentence in the table the web app's vitest pin reads."""
    import inspect
    import re

    from app.api import catalogs
    from app.api.refusals import PUNCHOUT_CART_MESSAGES
    from app.services import catalog_service

    raised = {
        code
        for fn in (
            catalog_service.apply_returned_cart,
            catalog_service.check_cart_line,
            catalog_service.normalize_cart_currency,
        )
        for code in re.findall(r'PunchoutError\("([a-z_]+)"\)', inspect.getsource(fn))
    }
    raised |= set(
        re.findall(r'unusable = "([a-z_]+)"', inspect.getsource(catalogs.punchout_cart_return))
    )
    assert {"invalid_cart_line", "unreadable_cart"} <= raised
    assert raised <= set(PUNCHOUT_CART_MESSAGES)


async def test_a_provider_changed_while_shopping_is_stated_on_the_session(realdb):
    from app.models.organization import Organization

    slug, cookie, sid = await _start_pending(realdb)
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, realdb.info("a").org_id)
        org.settings = {**(org.settings or {}), "punchout": {"provider": "ariba_xyz"}}
        await s.commit()
    resp = await _post_cart(realdb, slug, cookie, _cart_envelope(buyer_cookie=cookie))
    assert resp.status_code == 204
    refusal = (await _read_session(realdb, sid))["cart_refusal"]
    assert refusal["code"] == "punchout_provider_not_configured"


@pytest.mark.parametrize(
    ("quantity", "price"),
    [("2", "1,200.00"), ("2", ""), ("ten", "5.00"), ("", "5.00")],
    ids=["grouped-price", "blank-price", "word-quantity", "blank-quantity"],
)
def test_a_cxml_figure_that_is_no_number_is_refused_not_defaulted(quantity, price):
    """An unreadable price was booked as 0 and an unreadable quantity as 1."""
    from app.services.catalog_service import apply_returned_cart
    from app.services.punchout_adapters.base import PunchoutError
    from app.services.punchout_adapters.cxml import parse_cxml_order_message

    line = _cxml_line(f'<Money currency="USD">{price}</Money>').replace(
        'quantity="2"', f'quantity="{quantity}"'
    )
    cart = parse_cxml_order_message(_cxml_cart("cookie-5", line))
    with pytest.raises(PunchoutError) as exc:
        apply_returned_cart(PunchoutSession(status=PunchoutSessionStatus.pending), cart)
    assert exc.value.code == "invalid_cart_line"


def test_a_cxml_quantity_of_zero_is_not_read_as_one():
    from app.services.punchout_adapters.cxml import parse_cxml_order_message

    line = _cxml_line('<Money currency="USD">5.00</Money>').replace('quantity="2"', 'quantity="0"')
    cart = parse_cxml_order_message(_cxml_cart("cookie-6", line))
    assert cart.items[0].quantity == Decimal("0")


# ---------------------------------------------------------------------------
# a cart that is not verified: one answer, counted for the operator, and
# nothing an unverified sender can write (decisions §913)
# ---------------------------------------------------------------------------


def _return_route_returns() -> list[ast.Return]:
    import inspect

    from app.api import catalogs

    tree = ast.parse(inspect.getsource(catalogs.punchout_cart_return))
    return [n for n in ast.walk(tree) if isinstance(n, ast.Return)]


def test_every_exit_of_the_return_route_is_the_one_silent_answer():
    """Source guard, no database: each `return` in the public route is
    `_dropped(<a known reason>)` or `_silent_204()`, so no path can grow a
    different status, body or header."""
    from app.api.catalogs import RETURN_DROP_REASONS

    used: set[str] = set()
    accepted = 0
    for node in _return_route_returns():
        call = node.value
        assert isinstance(call, ast.Call) and isinstance(call.func, ast.Name), ast.dump(node)
        if call.func.id == "_silent_204":
            assert not call.args and not call.keywords
            accepted += 1
            continue
        assert call.func.id == "_dropped", call.func.id
        (arg,) = call.args
        assert isinstance(arg, ast.Constant), "a drop reason is a literal, never sender input"
        used.add(arg.value)
    assert accepted == 2  # a buyer's cart, and an administrator's test (§991)
    assert used == set(RETURN_DROP_REASONS)


def test_a_dropped_return_is_counted_by_reason_and_answers_like_an_accepted_one(caplog):
    from app.api.catalogs import RETURN_DROP_REASONS, _dropped, _silent_204

    ok = _silent_204()
    for reason in sorted(RETURN_DROP_REASONS):
        caplog.clear()
        with caplog.at_level("WARNING", logger="app.api.catalogs"):
            resp = _dropped(reason)
        assert (resp.status_code, resp.body) == (ok.status_code, ok.body) == (204, b"")
        assert resp.raw_headers == ok.raw_headers
        assert [r.getMessage() for r in caplog.records] == [
            f"punchout_return_dropped reason={reason}"
        ]
    with pytest.raises(ValueError):
        _dropped("anything the sender wrote")


class _NoDatabase:
    """A control-plane session that fails the test if it is touched."""

    def __getattr__(self, name):
        raise AssertionError(f"an unverified return reached the database ({name})")


def _return_request(body: bytes, headers: dict[str, str]):
    from starlette.requests import Request

    raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
    raw.append((b"content-length", str(len(body)).encode()))

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    scope = {"type": "http", "method": "POST", "path": "/", "query_string": b"", "headers": raw}
    return Request(scope, receive)


@pytest.mark.asyncio
@pytest.mark.parametrize("signature", [None, "deadbeef", ""])
async def test_an_unsigned_return_reaches_no_database_whatever_cookie_it_names(signature):
    """The abuse case: someone who knows a waiting session's cookie (it rides
    in the supplier's return URL) but not the signing secret. The delivery is
    dropped before the tenant or the session is looked up, so it cannot mark,
    spam or lock a buyer's session, and it costs no query."""
    from app.api.catalogs import _silent_204, punchout_cart_return

    body = _cart_envelope(buyer_cookie="poc_a_live_cookie")
    headers = {} if signature is None else {"X-Punchout-Signature": signature}
    resp = await punchout_cart_return(
        "acme", _return_request(body, headers), "poc_a_live_cookie", _NoDatabase()
    )
    ok = _silent_204()
    assert (resp.status_code, resp.body, resp.raw_headers) == (204, b"", ok.raw_headers)


@pytest.mark.asyncio
async def test_an_oversized_return_reaches_no_database(monkeypatch):
    from app.api.catalogs import punchout_cart_return
    from app.config import settings

    monkeypatch.setattr(settings, "punchout_return_max_bytes", 8)
    body = b"x" * 64
    resp = await punchout_cart_return(
        "acme", _return_request(body, {"X-Punchout-Signature": _sign(body)}), None, _NoDatabase()
    )
    assert (resp.status_code, resp.body) == (204, b"")


async def test_every_rejection_answers_exactly_like_an_accepted_cart(realdb):
    """Over HTTP: status, body and header names are the same on every path."""
    slug, cookie, _sid = await _start_pending(realdb)
    _slug, done_cookie, _done = await _start_pending(realdb)
    url = f"/api/catalogs/punchout/return/{slug}"
    good = _cart_envelope(buyer_cookie=cookie)
    other = _cart_envelope(buyer_cookie=done_cookie)
    bad = b"<cXML><Zebra"
    accepted = await _post_cart(realdb, slug, done_cookie, other)
    shape = (accepted.status_code, accepted.content, sorted(accepted.headers.keys()))
    assert shape[:2] == (204, b"")
    async with realdb.client(key="a", role=None) as c:
        for target, body, headers in (
            (f"{url}?buyer_cookie={cookie}", good, {"X-Punchout-Signature": "deadbeef"}),
            (f"{url}?buyer_cookie={cookie}", good, {}),
            (f"/api/catalogs/punchout/return/no-such-workspace?buyer_cookie={cookie}", good, None),
            (url, bad, None),
            (f"{url}?buyer_cookie=poc_unknown", bad, None),
            (f"{url}?buyer_cookie=poc_other", good, None),
            (f"{url}?buyer_cookie={done_cookie}", other, None),
            (f"{url}?buyer_cookie={cookie}", bad, None),
        ):
            sent = {"X-Punchout-Signature": _sign(body)} if headers is None else headers
            resp = await c.post(target, content=body, headers=sent)
            assert (resp.status_code, resp.content, sorted(resp.headers.keys())) == shape, target


async def test_unsigned_returns_naming_a_live_session_leave_it_untouched(realdb):
    """Repeated unsigned deliveries with the session's real cookie write no
    audit row, state nothing on the session, do not move it, and do not stop
    the genuine cart that follows."""
    slug, cookie, sid = await _start_pending(realdb)
    before = await _read_session(realdb, sid)
    body = _cart_envelope(buyer_cookie=cookie)
    async with realdb.client(key="a", role=None) as c:
        for signature in ("deadbeef", _sign(body, "not-the-secret"), None):
            headers = {"X-Punchout-Signature": signature} if signature else {}
            resp = await c.post(
                f"/api/catalogs/punchout/return/{slug}?buyer_cookie={cookie}",
                content=body,
                headers=headers,
            )
            assert (resp.status_code, resp.content) == (204, b"")
    after = await _read_session(realdb, sid)
    # The countdown to the "what to check" note runs whatever is posted.
    assert 0 < after.pop("cart_overdue_in_seconds") <= before.pop("cart_overdue_in_seconds")
    assert after == before
    async with realdb.sessionmaker("a")() as s:
        actions = (
            (await s.execute(select(AuditLog.action).where(AuditLog.entity_id == uuid.UUID(sid))))
            .scalars()
            .all()
        )
    assert list(actions) == ["punchout.session_started"]

    assert (await _post_cart(realdb, slug, cookie, body)).status_code == 204
    assert (await _read_session(realdb, sid))["status"] == "returned"


# ---------------------------------------------------------------------------
# a session that has waited too long for its cart (decisions §916)
# ---------------------------------------------------------------------------


_STARTED = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)


def _wait(waited: timedelta, *, status=PunchoutSessionStatus.pending, refusal_code=None):
    session = PunchoutSession(status=status)
    session.created_at = _STARTED
    return cart_overdue_in_seconds(session, refusal_code=refusal_code, now=_STARTED + waited)


def test_a_session_counts_down_to_the_threshold_and_stops_there():
    whole = int(CART_OVERDUE_AFTER.total_seconds())
    assert _wait(timedelta(0)) == whole
    # Rounded up: waiting the seconds given always reaches the threshold.
    assert _wait(timedelta(milliseconds=1)) == whole
    assert _wait(CART_OVERDUE_AFTER - timedelta(milliseconds=1)) == 1
    assert _wait(CART_OVERDUE_AFTER) == 0
    assert _wait(CART_OVERDUE_AFTER * 100) == 0


@pytest.mark.parametrize("waited", [timedelta(0), CART_OVERDUE_AFTER * 100])
def test_only_a_session_still_waiting_for_a_cart_is_measured(waited):
    for status in PunchoutSessionStatus:
        if status != PunchoutSessionStatus.pending:
            assert _wait(waited, status=status) is None, status
    assert _wait(waited, refusal_code="mixed_cart_currency") is None


async def _backdate(realdb, sid: str, waited: timedelta, **values) -> None:
    """Move the session's start into the past, by the database's own clock."""
    async with realdb.sessionmaker("a")() as s:
        await s.execute(
            update(PunchoutSession)
            .where(PunchoutSession.id == uuid.UUID(sid))
            .values(created_at=func.now() - waited, **values)
        )
        await s.commit()


def _stated_wait(session: dict) -> tuple[bool, int | None]:
    return session["cart_overdue"], session["cart_overdue_in_seconds"]


async def test_the_session_read_says_when_a_cart_is_overdue(realdb):
    slug, cookie, sid = await _start_pending(realdb)
    overdue, left = _stated_wait(await _read_session(realdb, sid))
    assert overdue is False
    assert 0 < left <= CART_OVERDUE_AFTER.total_seconds()

    await _backdate(realdb, sid, CART_OVERDUE_AFTER)
    assert _stated_wait(await _read_session(realdb, sid)) == (True, None)

    # A refused cart is stated instead, and an accepted one ends the wait.
    bad = _cart_envelope(buyer_cookie=cookie, items=[_line(currency="USDX")])
    await _post_cart(realdb, slug, cookie, bad)
    refused = await _read_session(realdb, sid)
    assert refused["cart_refusal"]["code"] == "invalid_cart_currency"
    assert _stated_wait(refused) == (False, None)

    await _post_cart(realdb, slug, cookie, _cart_envelope(buyer_cookie=cookie))
    returned = await _read_session(realdb, sid)
    assert returned["status"] == "returned"
    assert _stated_wait(returned) == (False, None)


async def test_an_expired_session_is_never_overdue(realdb):
    _slug, _cookie, sid = await _start_pending(realdb)
    await _backdate(realdb, sid, CART_OVERDUE_AFTER * 2, status=PunchoutSessionStatus.expired)
    session = await _read_session(realdb, sid)
    assert session["status"] == "expired"
    assert _stated_wait(session) == (False, None)


# ---------------------------------------------------------------------------
# the buyer's own open sessions, so a closed panel can be resumed (decisions §939)
# ---------------------------------------------------------------------------


async def _start(realdb, cid: str, *, role: str = "ap_clerk") -> dict:
    async with realdb.client(key="a", role=role) as c:
        resp = await c.post(f"/api/catalogs/{cid}/punchout/start")
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _open_sessions(realdb, cid: str, *, role: str = "ap_clerk", key: str = "a"):
    async with realdb.client(key=key, role=role) as c:
        return await c.get(f"/api/catalogs/{cid}/punchout/sessions")


async def test_open_sessions_lists_only_the_callers_own(realdb):
    cid = await _make_punchout_catalog(realdb)
    mine = {(await _start(realdb, cid))["session_id"] for _ in range(2)}
    theirs = (await _start(realdb, cid, role="ap_manager"))["session_id"]

    resp = await _open_sessions(realdb, cid)
    assert resp.status_code == 200, resp.text
    rows = resp.json()
    assert {r["id"] for r in rows} == mine
    assert all(r["catalog_id"] == cid and r["status"] == "pending" for r in rows)

    other = (await _open_sessions(realdb, cid, role="ap_manager")).json()
    assert [r["id"] for r in other] == [theirs]


async def test_open_sessions_carry_no_correlation_token_or_cart_lines(realdb):
    """The list is a way back to a session, not a second copy of it: the token
    the supplier echoes, and the start URL that carries it, stay on the detail
    read."""
    slug = realdb.info("a").slug
    cid = await _make_punchout_catalog(realdb)
    started = await _start(realdb, cid)
    cookie = started["buyer_cookie"]
    await _post_cart(realdb, slug, cookie, _cart_envelope(buyer_cookie=cookie))

    resp = await _open_sessions(realdb, cid)
    (row,) = resp.json()
    assert set(row) == {
        "id",
        "catalog_id",
        "status",
        "cart_line_count",
        "cart_total",
        "currency",
        "created_at",
        "returned_at",
    }
    assert cookie not in resp.text
    assert row["status"] == "returned"
    assert row["cart_line_count"] == 1
    assert Decimal(str(row["cart_total"])) == Decimal("31.50")
    assert row["currency"] == "USD"
    assert row["returned_at"]


async def test_open_sessions_are_the_pending_and_returned_ones_returned_first(realdb):
    slug = realdb.info("a").slug
    cid = await _make_punchout_catalog(realdb)
    pending = (await _start(realdb, cid))["session_id"]
    returned = await _start(realdb, cid)
    converted = await _start(realdb, cid)
    expired = (await _start(realdb, cid))["session_id"]
    cancelled = (await _start(realdb, cid))["session_id"]
    newest_pending = (await _start(realdb, cid))["session_id"]

    for started in (returned, converted):
        cookie = started["buyer_cookie"]
        await _post_cart(realdb, slug, cookie, _cart_envelope(buyer_cookie=cookie))
    async with realdb.client(key="a", role="ap_clerk") as c:
        done = await c.post(f"/api/catalogs/punchout/sessions/{converted['session_id']}/convert")
    assert done.status_code == 200, done.text
    await _backdate(realdb, expired, timedelta(0), status=PunchoutSessionStatus.expired)
    await _backdate(realdb, cancelled, timedelta(0), status=PunchoutSessionStatus.cancelled)
    # Start times a test cannot tie: the order below is by them.
    await _backdate(realdb, pending, timedelta(hours=2))
    await _backdate(realdb, returned["session_id"], timedelta(hours=3))
    await _backdate(realdb, newest_pending, timedelta(hours=1))

    rows = (await _open_sessions(realdb, cid)).json()
    # A cart waiting to be converted leads, however old; then the newest wait.
    assert [r["id"] for r in rows] == [returned["session_id"], newest_pending, pending]
    assert [r["status"] for r in rows] == ["returned", "pending", "pending"]
    assert rows[1]["cart_total"] is None and rows[1]["currency"] is None
    assert rows[1]["cart_line_count"] == 0


async def test_open_sessions_are_those_of_the_catalog_asked_for(realdb):
    first = await _make_punchout_catalog(realdb)
    second = await _make_punchout_catalog(realdb)
    in_first = (await _start(realdb, first))["session_id"]
    in_second = (await _start(realdb, second))["session_id"]

    assert [r["id"] for r in (await _open_sessions(realdb, first)).json()] == [in_first]
    assert [r["id"] for r in (await _open_sessions(realdb, second)).json()] == [in_second]


async def test_open_sessions_stop_at_the_cap(realdb, monkeypatch):
    from app.api import catalogs as catalogs_api

    monkeypatch.setattr(catalogs_api, "OPEN_PUNCHOUT_SESSIONS_LIMIT", 2)
    cid = await _make_punchout_catalog(realdb)
    for _ in range(3):
        await _start(realdb, cid)
    assert len((await _open_sessions(realdb, cid)).json()) == 2


async def test_open_sessions_rbac_and_tenant_isolation(realdb):
    cid = await _make_punchout_catalog(realdb)
    await _start(realdb, cid)

    # Every employee role may ask, as for the session read; each sees its own.
    cfo = await _open_sessions(realdb, cid, role="cfo")
    assert cfo.status_code == 200
    assert cfo.json() == []
    # No session: refused before anything is read.
    assert (await _open_sessions(realdb, cid, role=None)).status_code == 401
    # Another workspace has no such catalog.
    assert (await _open_sessions(realdb, cid, key="b", role="ap_manager")).status_code == 404
    assert (await _open_sessions(realdb, str(uuid.uuid4()))).status_code == 404


# ---------------------------------------------------------------------------
# closing a session nobody converted: the buyer's discard, and the expiry sweep
# (decisions §970)
# ---------------------------------------------------------------------------


async def _discard(realdb, sid: str, *, role: str | None = "ap_clerk", key: str = "a"):
    async with realdb.client(key=key, role=role) as c:
        return await c.post(f"/api/catalogs/punchout/sessions/{sid}/discard")


async def _session_row(realdb, sid: str) -> PunchoutSession:
    async with realdb.sessionmaker("a")() as s:
        return await s.get(PunchoutSession, uuid.UUID(sid))


async def _closing_rows(realdb, sid: str, action: str) -> list[AuditLog]:
    async with realdb.sessionmaker("a")() as s:
        stmt = select(AuditLog).where(
            AuditLog.action == action, AuditLog.entity_id == uuid.UUID(sid)
        )
        return list((await s.execute(stmt)).scalars().all())


async def test_a_buyer_discards_a_session_they_left_pending(realdb):
    cid = await _make_punchout_catalog(realdb)
    kept = (await _start(realdb, cid))["session_id"]
    sid = (await _start(realdb, cid))["session_id"]

    resp = await _discard(realdb, sid)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert (body["id"], body["status"]) == (sid, "cancelled")
    assert "buyer_cookie" not in body
    assert (await _session_row(realdb, sid)).status == PunchoutSessionStatus.cancelled
    # Off the list; the one beside it is untouched.
    assert [r["id"] for r in (await _open_sessions(realdb, cid)).json()] == [kept]
    (audit,) = await _closing_rows(realdb, sid, SESSION_CANCELLED_ACTION)
    assert audit.actor_id == realdb.info("a").users["ap_clerk"]
    assert audit.entity_type == "punchout_session"
    assert audit.details == {
        "catalog_id": cid,
        "provider": "mock",
        "from_status": "pending",
        "cart_line_count": 0,
    }


async def test_a_discarded_returned_cart_can_no_longer_be_converted(realdb):
    sid, _cookie = await _start_and_return(realdb)

    resp = await _discard(realdb, sid)

    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "cancelled"
    (audit,) = await _closing_rows(realdb, sid, SESSION_CANCELLED_ACTION)
    assert audit.details["from_status"] == "returned"
    assert audit.details["cart_line_count"] == 1
    # The cart stays on the row as the record of what was discarded.
    assert (await _session_row(realdb, sid)).cart_items
    async with realdb.client(key="a", role="ap_clerk") as c:
        convert = await c.post(f"/api/catalogs/punchout/sessions/{sid}/convert")
    assert convert.status_code == 422
    assert convert.json()["detail"]["code"] == "punchout_cart_not_returned"
    assert (await _session_row(realdb, sid)).converted_requisition_id is None


async def test_a_second_discard_answers_the_same_and_writes_nothing(realdb):
    _slug, _cookie, sid = await _start_pending(realdb)

    first = await _discard(realdb, sid)
    second = await _discard(realdb, sid)

    assert (first.status_code, second.status_code) == (200, 200)
    assert second.json() == first.json()
    assert len(await _closing_rows(realdb, sid, SESSION_CANCELLED_ACTION)) == 1


async def test_only_the_buyer_who_started_a_session_may_discard_it(realdb):
    _slug, _cookie, sid = await _start_pending(realdb)

    # Another buyer, an admin included: the 404 of a session that is not there.
    for role in ("ap_manager", "admin"):
        other = await _discard(realdb, sid, role=role)
        assert other.status_code == 404, role
    # A cfo cannot start a session and cannot discard one.
    assert (await _discard(realdb, sid, role="cfo")).status_code == 403
    assert (await _discard(realdb, sid, role=None)).status_code == 401
    # Another workspace has no such session.
    assert (await _discard(realdb, sid, key="b")).status_code == 404
    assert (await _discard(realdb, str(uuid.uuid4()))).status_code == 404

    assert (await _session_row(realdb, sid)).status == PunchoutSessionStatus.pending
    assert await _closing_rows(realdb, sid, SESSION_CANCELLED_ACTION) == []


async def test_a_converted_or_expired_session_refuses_a_discard(realdb):
    converted, _cookie = await _start_and_return(realdb)
    async with realdb.client(key="a", role="ap_clerk") as c:
        done = await c.post(f"/api/catalogs/punchout/sessions/{converted}/convert")
    assert done.status_code == 200, done.text
    _slug, _cookie, expired = await _start_pending(realdb)
    await _backdate(realdb, expired, timedelta(0), status=PunchoutSessionStatus.expired)

    for sid, status in ((converted, "converted"), (expired, "expired")):
        resp = await _discard(realdb, sid)
        assert resp.status_code == 409, status
        assert resp.json()["detail"]["code"] == "punchout_session_not_open"
        assert str((await _session_row(realdb, sid)).status) == status
        assert await _closing_rows(realdb, sid, SESSION_CANCELLED_ACTION) == []


@pytest.mark.parametrize("closed", [PunchoutSessionStatus.cancelled, PunchoutSessionStatus.expired])
async def test_a_cart_sent_to_a_closed_session_is_dropped(realdb, closed, caplog):
    """The return route takes a cart for a ``pending`` session only, so closing
    one also ends its BuyerCookie as a key a cart is accepted under."""
    slug, cookie, sid = await _start_pending(realdb)
    if closed == PunchoutSessionStatus.cancelled:
        assert (await _discard(realdb, sid)).status_code == 200
    else:
        await _backdate(realdb, sid, timedelta(0), status=closed)

    with caplog.at_level("WARNING", logger="app.api.catalogs"):
        resp = await _post_cart(realdb, slug, cookie, _cart_envelope(buyer_cookie=cookie))

    assert resp.status_code == 204
    assert "punchout_return_dropped reason=session_not_pending" in caplog.text
    row = await _session_row(realdb, sid)
    assert (row.status, row.cart_items, row.cart_total, row.returned_at) == (
        closed,
        None,
        None,
        None,
    )


def test_discard_closes_only_an_open_session():
    def session(status):
        return PunchoutSession(status=status)

    for was in (PunchoutSessionStatus.pending, PunchoutSessionStatus.returned):
        s = session(was)
        assert discard_session(s) == was
        assert s.status == PunchoutSessionStatus.cancelled
    already = session(PunchoutSessionStatus.cancelled)
    assert discard_session(already) is None
    for closed in (PunchoutSessionStatus.converted, PunchoutSessionStatus.expired):
        s = session(closed)
        with pytest.raises(SessionNotOpen):
            discard_session(s)
        assert s.status == closed


async def test_the_sweep_expires_a_pending_session_past_the_age_and_no_other(realdb, monkeypatch):
    from app.config import settings
    from app.services import punchout_session_expiry as expiry

    monkeypatch.setattr(settings, "punchout_session_expiry_hours", 24)
    cid = await _make_punchout_catalog(realdb)
    old = (await _start(realdb, cid))["session_id"]
    recent = (await _start(realdb, cid))["session_id"]
    fresh = (await _start(realdb, cid))["session_id"]
    discarded = (await _start(realdb, cid))["session_id"]
    returned, _cookie = await _start_and_return(realdb)
    assert (await _discard(realdb, discarded)).status_code == 200
    await _backdate(realdb, old, timedelta(hours=24, minutes=1))
    await _backdate(realdb, recent, timedelta(hours=23, minutes=59))
    # A returned cart is the buyer's to convert or discard, however old.
    await _backdate(realdb, returned, timedelta(days=90))
    await _backdate(realdb, discarded, timedelta(days=90))

    result = await expiry.expire_abandoned_sessions_once()

    assert (result.expired, result.failures) == (1, 0)
    assert result.tenants_scanned >= 1
    statuses = {
        sid: str((await _session_row(realdb, sid)).status)
        for sid in (old, recent, fresh, discarded, returned)
    }
    assert statuses == {
        old: "expired",
        recent: "pending",
        fresh: "pending",
        discarded: "cancelled",
        returned: "returned",
    }
    (audit,) = await _closing_rows(realdb, old, SESSION_EXPIRED_ACTION)
    assert audit.actor_id is None
    assert audit.organization_id == realdb.info("a").org_id
    assert audit.details["catalog_id"] == cid
    assert audit.details["expired_after_hours"] == 24
    assert "buyer_cookie" not in audit.details
    # Off the buyer's list, and the session read says what happened.
    assert old not in {r["id"] for r in (await _open_sessions(realdb, cid)).json()}
    assert (await _read_session(realdb, old))["status"] == "expired"

    # A second run finds nothing and writes nothing.
    again = await expiry.expire_abandoned_sessions_once()
    assert (again.expired, again.failures) == (0, 0)
    assert len(await _closing_rows(realdb, old, SESSION_EXPIRED_ACTION)) == 1


async def test_the_sweep_works_through_a_backlog_larger_than_one_batch(realdb, monkeypatch):
    from app.services import punchout_session_expiry as expiry

    monkeypatch.setattr(expiry, "BATCH_SIZE", 2)
    cid = await _make_punchout_catalog(realdb)
    backlog = [(await _start(realdb, cid))["session_id"] for _ in range(5)]
    for sid in backlog:
        await _backdate(realdb, sid, timedelta(days=30))

    result = await expiry.expire_abandoned_sessions_once()

    assert (result.expired, result.failures) == (5, 0)
    for sid in backlog:
        assert (await _session_row(realdb, sid)).status == PunchoutSessionStatus.expired
        assert len(await _closing_rows(realdb, sid, SESSION_EXPIRED_ACTION)) == 1


async def test_the_sweep_reads_the_age_from_its_setting(realdb, monkeypatch):
    from app.config import settings
    from app.services import punchout_session_expiry as expiry

    _slug, _cookie, sid = await _start_pending(realdb)
    await _backdate(realdb, sid, timedelta(hours=3))

    monkeypatch.setattr(settings, "punchout_session_expiry_hours", 4)
    assert (await expiry.expire_abandoned_sessions_once()).expired == 0
    monkeypatch.setattr(settings, "punchout_session_expiry_hours", 2)
    assert (await expiry.expire_abandoned_sessions_once()).expired == 1
    (audit,) = await _closing_rows(realdb, sid, SESSION_EXPIRED_ACTION)
    assert audit.details["expired_after_hours"] == 2


async def test_one_unreachable_workspace_does_not_stop_the_expiry(realdb, monkeypatch):
    from app.services import punchout_session_expiry as expiry

    _slug, _cookie, sid = await _start_pending(realdb)
    await _backdate(realdb, sid, timedelta(days=2))
    b_name = realdb.info("b").db_name
    real = expiry.expire_in_tenant

    async def _b_is_down(db_name, **kwargs):
        if db_name == b_name:
            raise ConnectionError("b is unreachable")
        return await real(db_name, **kwargs)

    monkeypatch.setattr(expiry, "expire_in_tenant", _b_is_down)

    result = await expiry.expire_abandoned_sessions_once()

    assert result.failures == 1
    assert result.expired == 1
    assert (await _session_row(realdb, sid)).status == PunchoutSessionStatus.expired


def test_the_expiry_sweep_is_registered_on_by_default_and_never_sooner_than_an_hour():
    from pydantic import ValidationError

    from app.config import Settings
    from app.services import sweep_health

    flag = sweep_health.SWEEP_ENABLED_FLAGS[sweep_health.SWEEP_PUNCHOUT_SESSION_EXPIRY]
    assert flag == "punchout_session_expiry_enabled"
    assert Settings.model_fields[flag].default is True
    assert Settings.model_fields["punchout_session_expiry_hours"].default == 24
    # Never below the wait the panel itself tells a buyer about (§916).
    assert timedelta(hours=1) > CART_OVERDUE_AFTER
    with pytest.raises(ValidationError):
        Settings(punchout_session_expiry_hours=0)


# ---------------------------------------------------------------------------
# deleting a catalog that was shopped from, and Inactive instead (decisions §999)
# ---------------------------------------------------------------------------


async def _delete_catalog(realdb, cid: str, *, role: str = "ap_manager"):
    async with realdb.client(key="a", role=role) as c:
        return await c.delete(f"/api/catalogs/{cid}")


async def _patch_catalog(realdb, cid: str, body: dict) -> None:
    async with realdb.client(key="a", role="ap_manager") as c:
        assert (await c.patch(f"/api/catalogs/{cid}", json=body)).status_code == 200


async def _deleted_rows(realdb, cid: str) -> int:
    async with realdb.sessionmaker("a")() as s:
        return (
            await s.execute(
                select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.action == "catalog.deleted", AuditLog.entity_id == uuid.UUID(cid))
            )
        ).scalar_one()


@pytest.mark.parametrize("state", ["pending", "returned", "converted", "expired", "cancelled"])
async def test_a_catalog_a_buyer_shopped_from_is_not_deleted(realdb, state):
    """Whatever became of the session: it is the record behind its audit rows."""
    cid = await _make_punchout_catalog(realdb)
    sid = (await _start(realdb, cid))["session_id"]
    async with realdb.sessionmaker("a")() as s:
        await s.execute(
            update(PunchoutSession)
            .where(PunchoutSession.id == uuid.UUID(sid))
            .values(status=PunchoutSessionStatus(state))
        )
        await s.commit()

    resp = await _delete_catalog(realdb, cid)
    assert resp.status_code == 409, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "catalog_has_punchout_sessions"
    assert "make it inactive instead" in detail["message"]
    # Nothing was written, and the session is still there.
    assert await _deleted_rows(realdb, cid) == 0
    assert await _session_row(realdb, sid) is not None


async def test_a_refused_delete_keeps_the_catalogs_tests(realdb):
    cid = await _make_punchout_catalog(realdb)
    await _start(realdb, cid)
    async with realdb.client(key="a", role="admin") as c:
        tested = (await c.post(f"/api/catalogs/{cid}/punchout/test")).json()["id"]
    assert (await _delete_catalog(realdb, cid)).status_code == 409
    assert await _session_row(realdb, tested) is not None


async def test_a_punchout_catalog_nobody_shopped_from_is_deleted(realdb):
    cid = await _make_punchout_catalog(realdb)
    assert (await _delete_catalog(realdb, cid)).status_code == 204
    assert await _deleted_rows(realdb, cid) == 1


async def _until_blocked(mk) -> None:
    """Return once Postgres reports a backend here waiting on a row lock."""
    async with asyncio.timeout(10):
        while True:
            async with mk() as s:
                waiting = await s.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                        "AND pid <> pg_backend_pid() AND wait_event_type = 'Lock'"
                    )
                )
                if waiting.scalar_one():
                    return
            await asyncio.sleep(0.02)


async def test_a_delete_waits_for_a_session_being_started_and_is_refused(realdb):
    """The start has inserted its session and not committed: the delete can't see
    the row yet, so it waits for it rather than failing on the foreign key."""
    cid = await _make_punchout_catalog(realdb)
    mk = realdb.sessionmaker("a")
    async with mk() as starting:
        starting.add(
            PunchoutSession(
                catalog_id=uuid.UUID(cid),
                buyer_cookie=_uniq("poc_race"),
                requested_by_user_id=uuid.uuid4(),
                organization_id=realdb.info("a").org_id,
            )
        )
        await starting.flush()
        deleting = asyncio.create_task(_delete_catalog(realdb, cid))
        await _until_blocked(mk)
        await starting.commit()
    resp = await deleting
    assert (resp.status_code, resp.json()["detail"]["code"]) == (
        409,
        "catalog_has_punchout_sessions",
    )


@pytest.mark.parametrize("path", ["punchout/start", "punchout/test", "items"])
async def test_what_a_delete_got_ahead_of_finds_no_catalog(realdb, path):
    """The other order: the 404 of a catalog that is gone, not a failed insert."""
    cid = await _make_punchout_catalog(realdb)
    mk = realdb.sessionmaker("a")

    async def add():
        async with realdb.client(key="a", role="admin") as c:
            body = {"name": "Widget"} if path == "items" else None
            return await c.post(f"/api/catalogs/{cid}/{path}", json=body)

    async with mk() as gone:
        await gone.execute(delete(Catalog).where(Catalog.id == uuid.UUID(cid)))
        adding = asyncio.create_task(add())
        await _until_blocked(mk)
        await gone.commit()
    resp = await adding
    assert (resp.status_code, resp.json()["detail"]) == (404, "Catalog not found")


async def test_an_inactive_catalog_starts_no_session_but_finishes_an_open_one(realdb):
    """Inactive is what a catalog that can't be deleted is offered, so it has to
    stop new shopping. A cart already on its way is still taken and converted."""
    slug = realdb.info("a").slug
    cid = await _make_punchout_catalog(realdb)
    started = await _start(realdb, cid)
    await _patch_catalog(realdb, cid, {"is_active": False})

    async with realdb.client(key="a", role="ap_clerk") as c:
        refused = await c.post(f"/api/catalogs/{cid}/punchout/start")
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"]["code"] == "catalog_inactive"

        cookie = started["buyer_cookie"]
        await _post_cart(realdb, slug, cookie, _cart_envelope(buyer_cookie=cookie))
        converted = await c.post(f"/api/catalogs/punchout/sessions/{started['session_id']}/convert")
        assert converted.status_code == 200, converted.text

    await _patch_catalog(realdb, cid, {"is_active": True})
    await _start(realdb, cid)


async def test_an_inactive_catalog_can_still_be_tested(realdb):
    """So a supplier is checked before buyers are let in (decisions §991)."""
    cid = await _make_punchout_catalog(realdb)
    await _patch_catalog(realdb, cid, {"is_active": False})
    async with realdb.client(key="a", role="admin") as c:
        assert (await c.post(f"/api/catalogs/{cid}/punchout/test")).status_code == 200
