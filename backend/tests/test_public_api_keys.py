"""Public programmatic API — API-key auth + /api/v1 read surface.

Covers:
  * token primitives (mint shape, hash, constant-time compare) — pure unit
  * mint → use happy path (admin mints a key, the key reads /api/v1/invoices)
  * revoked key is rejected (401)
  * bad / missing key is rejected (401, opaque body)
  * a v1 endpoint returns tenant-scoped data
  * a key for tenant A cannot read tenant B's data (cross-tenant isolation)
  * key management is admin-gated + mint returns the plaintext exactly once,
    list never leaks the hash/plaintext

The auth + cross-tenant tests need the real-Postgres harness (two real tenant
DBs + the real tenant-resolution chokepoint). The token-primitive tests are
pure and always run.
"""

from __future__ import annotations

import base64
import uuid
from datetime import UTC, datetime
from decimal import Decimal

import httpx
import pytest

from app.models.api_key import ApiKey
from app.models.billing import Plan, Subscription
from app.models.invoice import Invoice, InvoiceStatus
from app.models.organization import Organization
from app.services.api_keys import (
    KEY_BRAND,
    PREFIX_LEN,
    constant_time_equals,
    generate_api_key,
    hash_api_key,
)

# ---------------------------------------------------------------------------
# Pure token-primitive tests (no DB).
# ---------------------------------------------------------------------------


def test_generate_api_key_shape():
    full, prefix, digest = generate_api_key()
    assert full.startswith(f"{KEY_BRAND}_")
    assert prefix == full[:PREFIX_LEN]
    assert digest == hash_api_key(full)
    assert len(digest) == 64  # sha256 hex
    # The plaintext is not derivable from prefix + digest.
    assert prefix != full
    assert digest != full


def test_generate_api_key_is_unique():
    keys = {generate_api_key()[0] for _ in range(50)}
    assert len(keys) == 50


def test_hash_is_stable_and_compare_constant_time():
    full, _, digest = generate_api_key()
    assert hash_api_key(full) == digest
    assert constant_time_equals(digest, hash_api_key(full)) is True
    assert constant_time_equals(digest, hash_api_key(full + "x")) is False


# ---------------------------------------------------------------------------
# Real-DB integration: management + v1 surface + cross-tenant isolation.
# ---------------------------------------------------------------------------


def _api_key_client(realdb, key: str, *, api_key: str | None = None) -> httpx.AsyncClient:
    """An ASGI client for the API-key surface — NO JWT, NO X-Tenant-Slug.

    The tenant is resolved from the API key itself. We still install the
    realdb dependency overrides (control DB) by constructing the standard
    client and then stripping the JWT/tenant headers; the api-key path reads
    the (overridden) control DB and resolves the tenant engine directly
    against the real test tenant DB.
    """
    # role=None → no Authorization header; we drop the tenant header too.
    c = realdb.client(key=key, role=None)
    c.headers.pop("X-Tenant-Slug", None)
    if api_key is not None:
        c.headers["X-API-Key"] = api_key
    return c


async def _seed_invoice(mk, org_id, *, number: str) -> uuid.UUID:
    inv_id = uuid.uuid4()
    async with mk() as s:
        s.add(
            Invoice(
                id=inv_id,
                organization_id=org_id,
                correlation_id=uuid.uuid4(),
                invoice_number=number,
                vendor_name="Acme",
                amount=Decimal("123.45"),
                currency="USD",
                status=InvoiceStatus.approved,
            )
        )
        await s.commit()
    return inv_id


#: Code prefix for the throwaway plans this file mints. Shared by the seed and
#: its teardown so the two cannot drift — the teardown is what stops these rows
#: outliving the test that needed them.
_PLAN_PREFIX = "meter_test_"


async def _grant_public_api(realdb, key: str) -> None:
    """Give the tenant a live plan that includes the ``public_api`` entitlement.

    The ``/api/v1`` routes are plan-gated (``require_api_entitlement("public_api")``
    → 402 without a granting plan), so any test that exercises a metered v1 call
    must seed one. Mirrors ``tests/test_billing.py::_seed_plan/_seed_subscription``.
    """
    org_id = realdb.info(key).org_id
    plan_id = uuid.uuid4()
    # Clear the org's live subscription AND any plan this helper left behind:
    # a leftover live subscription trips uq_subscription_one_live_per_org, and
    # the plan half used to be missing entirely, so `meter_test_*` rows piled up
    # for the whole session. `purge_plans` owns both halves (see conftest).
    await realdb.purge_plans(_PLAN_PREFIX, org_ids=[org_id])
    async with realdb.control_sessionmaker()() as s:
        s.add(
            Plan(
                id=plan_id,
                code=f"{_PLAN_PREFIX}{uuid.uuid4().hex[:8]}",
                name="Meter Test",
                monthly_price=Decimal("49.00"),
                currency="USD",
                entitlements={"public_api": True},
                trial_days=14,
            )
        )
        s.add(
            Subscription(
                id=uuid.uuid4(),
                organization_id=org_id,
                plan_id=plan_id,
                status="active",
                current_period_start=datetime(2026, 6, 1, tzinfo=UTC),
                current_period_end=datetime(2026, 6, 30, tzinfo=UTC),
            )
        )
        await s.commit()


async def _mint_key(realdb, key: str, name: str = "ci-key") -> tuple[str, dict]:
    """Mint a key via the admin JWT management endpoint; return (plaintext, body)."""
    async with realdb.client(key=key, role="admin") as c:
        resp = await c.post("/api/api-keys", json={"name": name})
    assert resp.status_code == 201, resp.text
    body = resp.json()
    return body["key"], body


@pytest.mark.asyncio
async def test_mint_then_use_happy_path(realdb):
    mk = realdb.sessionmaker("a")
    inv_id = await _seed_invoice(mk, realdb.info("a").org_id, number="INV-A1")
    # The /api/v1 surface is plan-gated (require_api_entitlement("public_api")).
    # Seed the grant here rather than relying on leaked state from another test.
    await _grant_public_api(realdb, "a")

    plaintext, body = await _mint_key(realdb, "a")
    # Mint returns the plaintext exactly once + metadata (no hash anywhere).
    assert plaintext.startswith(f"{KEY_BRAND}_")
    assert "key_hash" not in body["api_key"]
    assert body["api_key"]["scopes"] == ["read"]
    assert body["api_key"]["key_prefix"] == plaintext[:PREFIX_LEN]

    async with _api_key_client(realdb, "a", api_key=plaintext) as c:
        resp = await c.get("/api/v1/invoices")
        assert resp.status_code == 200, resp.text
        listed = resp.json()
        ids = {row["id"] for row in listed["data"]}
        assert str(inv_id) in ids
        # Money serialised as an exact string (public contract).
        row = next(r for r in listed["data"] if r["id"] == str(inv_id))
        assert row["amount"] == "123.45"

        detail = await c.get(f"/api/v1/invoices/{inv_id}")
        assert detail.status_code == 200
        assert detail.json()["invoice_number"] == "INV-A1"


@pytest.mark.asyncio
async def test_missing_and_bad_key_rejected(realdb):
    # No key at all.
    async with _api_key_client(realdb, "a") as c:
        resp = await c.get("/api/v1/invoices")
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Invalid API key"

    # Garbage key.
    async with _api_key_client(realdb, "a", api_key="feoh_live_not-a-real-key") as c:
        resp = await c.get("/api/v1/invoices")
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Invalid API key"


@pytest.mark.asyncio
async def test_revoked_key_rejected(realdb):
    await _grant_public_api(realdb, "a")
    plaintext, body = await _mint_key(realdb, "a")
    key_id = body["api_key"]["id"]

    # Works before revoke.
    async with _api_key_client(realdb, "a", api_key=plaintext) as c:
        assert (await c.get("/api/v1/invoices")).status_code == 200

    # Revoke via admin management endpoint.
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.delete(f"/api/api-keys/{key_id}")
    assert resp.status_code == 200
    assert resp.json()["revoked_at"] is not None

    # Now rejected.
    async with _api_key_client(realdb, "a", api_key=plaintext) as c:
        resp = await c.get("/api/v1/invoices")
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_cross_tenant_key_cannot_read_other_tenant(realdb):
    mk_a = realdb.sessionmaker("a")
    mk_b = realdb.sessionmaker("b")
    inv_a = await _seed_invoice(mk_a, realdb.info("a").org_id, number="INV-ONLY-A")
    inv_b = await _seed_invoice(mk_b, realdb.info("b").org_id, number="INV-ONLY-B")
    await _grant_public_api(realdb, "a")

    # Mint a key for tenant A only.
    plaintext_a, _ = await _mint_key(realdb, "a")

    async with _api_key_client(realdb, "a", api_key=plaintext_a) as c:
        listed = (await c.get("/api/v1/invoices")).json()
        ids = {row["id"] for row in listed["data"]}
        # Sees its own invoice, never tenant B's.
        assert str(inv_a) in ids
        assert str(inv_b) not in ids

        # Direct fetch of tenant B's invoice id is a 404 (not found in A's DB),
        # never leaks its existence.
        resp = await c.get(f"/api/v1/invoices/{inv_b}")
        assert resp.status_code == 404


@pytest.mark.asyncio
async def test_management_is_admin_gated(realdb):
    # A clerk JWT cannot mint or list keys.
    async with realdb.client(key="a", role="ap_clerk") as c:
        assert (await c.post("/api/api-keys", json={"name": "x"})).status_code == 403
        assert (await c.get("/api/api-keys")).status_code == 403


# API-key management is plan-gated (decisions §258); the harness org reads as free.
@pytest.mark.asyncio
@pytest.mark.plan("scale")
async def test_list_returns_metadata_only(realdb):
    plaintext, _ = await _mint_key(realdb, "a", name="reporting-bot")
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.get("/api/api-keys")
    assert resp.status_code == 200
    rows = resp.json()
    assert any(r["name"] == "reporting-bot" for r in rows)
    for r in rows:
        # Never the secret material.
        assert "key_hash" not in r
        assert "key" not in r
        # The full plaintext must not be reconstructable from list output.
        assert plaintext not in str(r)


# ---------------------------------------------------------------------------
# Per-key usage metering (feeds billing).
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_metered_call_increments_usage(realdb):
    """Each authenticated /api/v1 call bumps the per-key, per-day counter, and the
    admin usage endpoint reports the running total — counts only, no key material."""
    mk = realdb.sessionmaker("a")
    await _seed_invoice(mk, realdb.info("a").org_id, number="INV-USAGE-1")
    await _grant_public_api(realdb, "a")

    plaintext, body = await _mint_key(realdb, "a", name="metered-bot")
    key_id = body["api_key"]["id"]

    # Three programmatic reads (list + detail-ish + list again).
    async with _api_key_client(realdb, "a", api_key=plaintext) as c:
        for _ in range(3):
            assert (await c.get("/api/v1/invoices")).status_code == 200

    # Admin reads the meter.
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.get(f"/api/api-keys/{key_id}/usage")
    assert resp.status_code == 200, resp.text
    usage = resp.json()
    assert usage["api_key_id"] == key_id
    assert usage["key_prefix"] == plaintext[:PREFIX_LEN]
    assert usage["total_requests"] == 3
    assert usage["window_requests"] == 3
    # Aggregate, not per-request: a single day row holding the running count.
    assert len(usage["daily"]) == 1
    assert usage["daily"][0]["request_count"] == 3
    # last_used_at was stamped by the same auth path.
    assert usage["last_used_at"] is not None
    # No key material leaks anywhere in the response.
    assert "key_hash" not in str(usage)
    assert plaintext not in str(usage)


# API-key management is plan-gated (decisions §258); the harness org reads as free.
@pytest.mark.asyncio
@pytest.mark.plan("scale")
async def test_usage_endpoint_is_admin_gated(realdb):
    plaintext, body = await _mint_key(realdb, "a")
    key_id = body["api_key"]["id"]
    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.get(f"/api/api-keys/{key_id}/usage")
    assert resp.status_code == 403


# API-key management is plan-gated (decisions §258); the harness org reads as free.
@pytest.mark.asyncio
@pytest.mark.plan("scale")
async def test_usage_endpoint_other_tenant_key_is_404(realdb):
    # Mint a key in tenant A; tenant B's admin must not read its usage.
    _, body = await _mint_key(realdb, "a")
    key_id = body["api_key"]["id"]
    async with realdb.client(key="b", role="admin") as c:
        resp = await c.get(f"/api/api-keys/{key_id}/usage")
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_failed_usage_write_does_not_break_auth(monkeypatch):
    """Metering is best-effort: if the per-day usage write blows up, the API-key
    auth dependency must STILL resolve a principal (the meter is observability,
    not auth). Pure unit test with a stub control session — no realdb harness —
    so it deterministically pins the swallow-and-continue contract.
    """
    import app.api.deps as deps
    from app.api.deps import ApiKeyPrincipal, get_api_key_principal
    from app.services.api_keys import generate_api_key

    full_key, prefix, digest = generate_api_key()
    org_id = uuid.uuid4()
    key_id = uuid.uuid4()

    matched = ApiKey(
        id=key_id,
        organization_id=org_id,
        name="stub",
        key_prefix=prefix,
        key_hash=digest,
        scopes=["read"],
        revoked_at=None,
    )
    org = Organization(id=org_id, name="Stub", slug="stub", db_name="feoh_stub")

    rollback_calls = {"n": 0}

    class _StubResult:
        def scalars(self):
            return self

        def all(self):
            return [matched]

    class _StubSession:
        async def execute(self, *_a, **_k):
            # First call: the prefix SELECT in get_api_key_principal.
            return _StubResult()

        async def get(self, _model, _id):
            return org

        async def commit(self):  # pragma: no cover - not reached on the failure path
            pass

        async def rollback(self):
            rollback_calls["n"] += 1

    # Make the meter write blow up; the auth path must swallow it.
    async def _boom(*_a, **_k):
        raise RuntimeError("simulated meter failure")

    monkeypatch.setattr(deps, "_record_api_key_usage", _boom)

    principal = await get_api_key_principal(x_api_key=full_key, db=_StubSession())

    # Auth still succeeded — a valid principal for the org.
    assert isinstance(principal, ApiKeyPrincipal)
    assert principal.api_key_id == key_id
    assert principal.organization_id == org_id
    assert "read" in principal.scopes
    # The best-effort block caught the failure and rolled back (never raised).
    assert rollback_calls["n"] == 1


# ---------------------------------------------------------------------------
# Per-key rate limiting (Redis sliding window keyed on api_key_id).
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_rate_limit_429s_after_cap(realdb, monkeypatch):
    """An authenticated key over its per-minute cap gets a 429 with Retry-After;
    calls up to and including the cap succeed (the limit is inclusive)."""
    from app.config import settings

    mk = realdb.sessionmaker("a")
    await _seed_invoice(mk, realdb.info("a").org_id, number="INV-RL-1")
    await _grant_public_api(realdb, "a")
    plaintext, _ = await _mint_key(realdb, "a", name="rl-bot")

    # Tiny cap so the test is fast + deterministic. The autouse fake Redis is a
    # single per-test instance, so the sliding window accumulates across calls.
    monkeypatch.setattr(settings, "public_api_rate_limit_per_minute", 3)

    async with _api_key_client(realdb, "a", api_key=plaintext) as c:
        # 3 calls at limit=3 all pass (count > limit raises, so count == limit is OK).
        for _ in range(3):
            assert (await c.get("/api/v1/invoices")).status_code == 200
        # The 4th call in the window is over the cap → 429 with Retry-After.
        resp = await c.get("/api/v1/invoices")
        assert resp.status_code == 429, resp.text
        assert "retry-after" in {k.lower() for k in resp.headers}
        retry_after = int(resp.headers["retry-after"])
        assert 1 <= retry_after <= 60


@pytest.mark.asyncio
async def test_rate_limit_is_per_key_not_global(realdb, monkeypatch):
    """Key A hitting its limit must not 429 key B — the bucket is keyed on the
    api_key_id, so one noisy key can't lock out another (even same-org)."""
    from app.config import settings

    mk = realdb.sessionmaker("a")
    await _seed_invoice(mk, realdb.info("a").org_id, number="INV-RL-2")
    await _grant_public_api(realdb, "a")
    plaintext_a, _ = await _mint_key(realdb, "a", name="rl-a")
    plaintext_b, _ = await _mint_key(realdb, "a", name="rl-b")

    monkeypatch.setattr(settings, "public_api_rate_limit_per_minute", 2)

    # Drive key A over its cap.
    async with _api_key_client(realdb, "a", api_key=plaintext_a) as c:
        for _ in range(2):
            assert (await c.get("/api/v1/invoices")).status_code == 200
        assert (await c.get("/api/v1/invoices")).status_code == 429

    # Key B's own bucket is untouched — first call still succeeds.
    async with _api_key_client(realdb, "a", api_key=plaintext_b) as c:
        assert (await c.get("/api/v1/invoices")).status_code == 200


@pytest.mark.asyncio
async def test_rate_limited_call_is_not_metered(realdb, monkeypatch):
    """A 429 is refused work: it must not bump the billing meter or write to the
    control plane at all.

    The meter feeds billing, so counting a refused call bills the customer for a
    request we declined to serve; and if the limiter ran after the meter's
    upsert + commit, a key flooding past its cap would still cost the control
    database two writes per request — the load the limiter exists to shed.
    """
    from app.config import settings

    mk = realdb.sessionmaker("a")
    await _seed_invoice(mk, realdb.info("a").org_id, number="INV-RL-METER")
    await _grant_public_api(realdb, "a")
    plaintext, body = await _mint_key(realdb, "a", name="rl-meter")
    key_id = body["api_key"]["id"]

    monkeypatch.setattr(settings, "public_api_rate_limit_per_minute", 2)

    async with _api_key_client(realdb, "a", api_key=plaintext) as c:
        for _ in range(2):
            assert (await c.get("/api/v1/invoices")).status_code == 200
        for _ in range(3):
            assert (await c.get("/api/v1/invoices")).status_code == 429

    async with realdb.client(key="a", role="admin") as c:
        resp = await c.get(f"/api/api-keys/{key_id}/usage")
    assert resp.status_code == 200, resp.text
    usage = resp.json()
    assert usage["total_requests"] == 2
    assert usage["daily"][0]["request_count"] == 2


@pytest.mark.asyncio
async def test_bad_key_gets_401_not_429(realdb, monkeypatch):
    """The rate-limit check runs AFTER the key authenticates, so a garbage key
    always gets the opaque 401 — never a 429 that would confirm a key exists."""
    from app.config import settings

    # Cap of 0 would 429 every *authenticated* call, but an unauthenticated key
    # must never reach the limiter — it short-circuits on the 401.
    monkeypatch.setattr(settings, "public_api_rate_limit_per_minute", 0)

    async with _api_key_client(realdb, "a", api_key="feoh_live_not-a-real-key") as c:
        for _ in range(3):
            resp = await c.get("/api/v1/invoices")
            assert resp.status_code == 401, resp.text
            assert resp.json()["detail"] == "Invalid API key"


@pytest.mark.asyncio
async def test_rate_limit_recovers_when_window_ages_out(realdb, _autouse_fake_redis, monkeypatch):
    """Once the windowed entries age past the 60s window, the key can call again.

    Drives the key to its cap, then walks the fake-Redis bucket timestamps back
    beyond the window so the limiter's trim drops them — the next call passes.
    """
    from app.config import settings

    fake = _autouse_fake_redis
    mk = realdb.sessionmaker("a")
    await _seed_invoice(mk, realdb.info("a").org_id, number="INV-RL-3")
    await _grant_public_api(realdb, "a")
    plaintext, _ = await _mint_key(realdb, "a", name="rl-recover")

    monkeypatch.setattr(settings, "public_api_rate_limit_per_minute", 2)

    async with _api_key_client(realdb, "a", api_key=plaintext) as c:
        for _ in range(2):
            assert (await c.get("/api/v1/invoices")).status_code == 200
        assert (await c.get("/api/v1/invoices")).status_code == 429

        # Age every entry in the public_api bucket back beyond the 60s window.
        for bucket_key, entries in list(fake.sset.store.items()):
            if "public_api" in bucket_key:
                fake.sset.store[bucket_key] = [(m, s - 120) for m, s in entries]

        # The trim now drops the stale entries, so the next call is under the cap.
        assert (await c.get("/api/v1/invoices")).status_code == 200


@pytest.mark.asyncio
async def test_rate_limit_fails_open_on_redis_outage(monkeypatch):
    """A Redis outage during the rate-limit check must FAIL OPEN — an
    otherwise-valid authenticated key still resolves a principal. Pure unit test
    with a stub control session (mirrors test_failed_usage_write_does_not_break_auth).
    """
    import app.api.deps as deps
    import app.services.rate_limit as rl
    from app.api.deps import ApiKeyPrincipal, get_api_key_principal
    from app.services.api_keys import generate_api_key

    full_key, prefix, digest = generate_api_key()
    org_id = uuid.uuid4()
    key_id = uuid.uuid4()

    matched = ApiKey(
        id=key_id,
        organization_id=org_id,
        name="stub",
        key_prefix=prefix,
        key_hash=digest,
        scopes=["read"],
        revoked_at=None,
    )
    org = Organization(id=org_id, name="Stub", slug="stub", db_name="feoh_stub")

    class _StubResult:
        def scalars(self):
            return self

        def all(self):
            return [matched]

    class _StubSession:
        async def execute(self, *_a, **_k):
            return _StubResult()

        async def get(self, _model, _id):
            return org

        async def commit(self):
            pass

        async def rollback(self):
            pass

    # The usage meter is best-effort and irrelevant here — let it succeed.
    async def _noop(*_a, **_k):
        return None

    monkeypatch.setattr(deps, "_record_api_key_usage", _noop)

    # Make the limiter's Redis unreachable.
    async def _boom_redis():
        raise RuntimeError("redis down")

    monkeypatch.setattr(rl, "get_redis", _boom_redis)

    principal = await get_api_key_principal(x_api_key=full_key, db=_StubSession())

    # Failed open — auth still succeeded despite the limiter outage.
    assert isinstance(principal, ApiKeyPrincipal)
    assert principal.api_key_id == key_id


# ---------------------------------------------------------------------------
# Pagination: a walk must see every row once while the set changes under it.
# ---------------------------------------------------------------------------


async def _seed_dated_invoice(mk, org_id, *, number: str, created_at: datetime) -> uuid.UUID:
    inv_id = uuid.uuid4()
    async with mk() as s:
        s.add(
            Invoice(
                id=inv_id,
                organization_id=org_id,
                correlation_id=uuid.uuid4(),
                invoice_number=number,
                vendor_name="Acme",
                amount=Decimal("10.00"),
                currency="USD",
                status=InvoiceStatus.approved,
                created_at=created_at,
            )
        )
        await s.commit()
    return inv_id


@pytest.mark.asyncio
async def test_cursor_walk_sees_every_row_once_while_the_set_changes(realdb):
    """A filtered walk over ``/api/v1/invoices`` must not skip or repeat a row
    when the set changes between pages.

    Offset paging cannot promise that: walking ``status=approved`` one row a
    page, an invoice on page 1 that moves to ``paid`` shifts every later row up
    one, so ``page=2`` returns what was row 3 and row 2 is never seen — and a
    newer insert shifts rows down, repeating one. ``next_cursor`` resumes after
    the last row returned (``created_at``, ``id``), so neither change moves it.
    """
    from sqlalchemy import update

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    # Far-future stamps so these three are the newest approved rows in the
    # tenant, whatever else the harness has seeded.
    base = datetime(2099, 1, 1, tzinfo=UTC)
    oldest = await _seed_dated_invoice(mk, org_id, number="INV-CUR-1", created_at=base)
    middle = await _seed_dated_invoice(
        mk, org_id, number="INV-CUR-2", created_at=base.replace(month=2)
    )
    newest = await _seed_dated_invoice(
        mk, org_id, number="INV-CUR-3", created_at=base.replace(month=3)
    )
    await _grant_public_api(realdb, "a")
    plaintext, _ = await _mint_key(realdb, "a", name="cursor-walk")

    async with _api_key_client(realdb, "a", api_key=plaintext) as c:
        first = await c.get("/api/v1/invoices", params={"status": "approved", "page_size": 1})
        assert first.status_code == 200, first.text
        body = first.json()
        assert [r["id"] for r in body["data"]] == [str(newest)]
        cursor = body["next_cursor"]
        assert cursor

        # The set changes under the walk: the row just read leaves the filter,
        # and a newer approved invoice arrives.
        async with mk() as s:
            await s.execute(
                update(Invoice).where(Invoice.id == newest).values(status=InvoiceStatus.paid)
            )
            await s.commit()
        await _seed_dated_invoice(mk, org_id, number="INV-CUR-4", created_at=base.replace(month=4))

        seen: list[str] = []
        for _ in range(2):
            resp = await c.get(
                "/api/v1/invoices",
                params={"status": "approved", "page_size": 1, "cursor": cursor},
            )
            assert resp.status_code == 200, resp.text
            page = resp.json()
            seen.extend(r["id"] for r in page["data"])
            cursor = page["next_cursor"]
        assert seen == [str(middle), str(oldest)]


@pytest.mark.asyncio
async def test_cursor_is_validated_and_exclusive_with_page(realdb):
    """A cursor the server did not mint is a 422, never a 500, and a cursor with
    ``page`` > 1 is refused rather than one of them being silently ignored."""
    mk = realdb.sessionmaker("a")
    for n in ("INV-CUR-BAD-1", "INV-CUR-BAD-2"):
        await _seed_invoice(mk, realdb.info("a").org_id, number=n)
    await _grant_public_api(realdb, "a")
    plaintext, _ = await _mint_key(realdb, "a", name="cursor-bad")
    async with _api_key_client(realdb, "a", api_key=plaintext) as c:
        # The last is ~16 KB of base64'd "[" — deep enough nesting to make
        # json.loads raise RecursionError, which must still be the 422.
        def enc(raw: bytes) -> str:
            return base64.urlsafe_b64encode(raw).decode()

        nested = enc(b"[" * 12000)
        shapes = (
            enc(b'{"c":"2026-01-01T00:00:00+00:00","i":5}'),  # uuid.UUID(5) is AttributeError
            enc(b'{"c":"2026-01-01T00:00:00+00:00","i":[]}'),
            enc(b'{"c":5,"i":"00000000-0000-0000-0000-000000000000"}'),
            enc(b'"just a string"'),
            enc(b'{"c":"0001-01-01T00:00:00+05:00","i":"00000000-0000-0000-0000-000000000000"}'),
            enc(b'{"c":"2026-01-01T00:00:00","i":"00000000-0000-0000-0000-000000000000"}'),
        )
        for bad in ("not-a-cursor", "eyJ4IjoxfQ", "", nested, *shapes):
            resp = await c.get("/api/v1/invoices", params={"cursor": bad})
            assert resp.status_code == 422, (bad, resp.text)
            # The published 422 (HTTPValidationError), not a bare string.
            (error,) = resp.json()["detail"]
            assert error["loc"] == ["query", "cursor"]
            assert error["msg"] == "Invalid cursor"
            assert "input" not in error
        first = (await c.get("/api/v1/invoices", params={"page_size": 1})).json()
        assert first["next_cursor"]
        resp = await c.get("/api/v1/invoices", params={"cursor": first["next_cursor"], "page": 2})
        assert resp.status_code == 422, resp.text
        assert resp.json()["detail"][0]["loc"] == ["query", "page"]


@pytest.mark.asyncio
@pytest.mark.parametrize("value", ["no-such-status", "approved\x00", "\x00"])
async def test_a_status_no_invoice_has_is_an_empty_list_never_a_500(realdb, value):
    """An unknown ``status`` answers an empty page. One carrying a NUL byte did
    not: Postgres text cannot hold it, so the query raised (decisions §1023)."""
    await _seed_invoice(realdb.sessionmaker("a"), realdb.info("a").org_id, number="INV-NUL-1")
    await _grant_public_api(realdb, "a")
    plaintext, _ = await _mint_key(realdb, "a", name="status-nul")
    async with _api_key_client(realdb, "a", api_key=plaintext) as c:
        resp = await c.get("/api/v1/invoices", params={"status": value})
        assert resp.status_code == 200, resp.text
        assert (resp.json()["data"], resp.json()["total"]) == ([], 0)
        assert resp.json()["next_cursor"] is None


@pytest.mark.asyncio
async def test_cursor_breaks_created_at_ties_by_id_and_ends_with_no_cursor(realdb):
    """Rows sharing one ``created_at`` (to the microsecond) are each returned once
    across a page boundary — the ``id`` tie-break is what holds that, a
    ``created_at``-only predicate would drop the second — and the last page
    carries ``next_cursor: null``."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    stamp = datetime(2098, 6, 1, 12, 0, 0, 123456, tzinfo=UTC)
    tied = {
        await _seed_dated_invoice(mk, org_id, number=f"INV-TIE-{n}", created_at=stamp)
        for n in range(3)
    }
    await _grant_public_api(realdb, "a")
    plaintext, _ = await _mint_key(realdb, "a", name="cursor-tie")

    seen: list[str] = []
    cursor = None
    async with _api_key_client(realdb, "a", api_key=plaintext) as c:
        for _ in range(500):
            params = {"page_size": 1}
            if cursor:
                params["cursor"] = cursor
            resp = await c.get("/api/v1/invoices", params=params)
            assert resp.status_code == 200, resp.text
            page = resp.json()
            seen.extend(r["id"] for r in page["data"])
            cursor = page["next_cursor"]
            if cursor is None:
                break
    assert cursor is None
    assert len(seen) == len(set(seen))
    assert {str(i) for i in tied} <= set(seen)


# ---------------------------------------------------------------------------
# Every mint demands a second-factor step-up, whatever the scopes (§678).
# ---------------------------------------------------------------------------


async def _key_audit_rows(realdb) -> list:
    from sqlalchemy import select

    from app.models.workflow import AuditLog

    async with realdb.sessionmaker("a")() as s:
        return list(
            (await s.execute(select(AuditLog).where(AuditLog.action == "api_key.created")))
            .scalars()
            .all()
        )


async def _key_rows(realdb) -> list:
    from sqlalchemy import select

    async with realdb.control_sessionmaker()() as s:
        return list(
            (
                await s.execute(
                    select(ApiKey).where(ApiKey.organization_id == realdb.info("a").org_id)
                )
            )
            .scalars()
            .all()
        )


@pytest.mark.asyncio
@pytest.mark.plan("scale")
async def test_minting_a_key_needs_a_second_factor_and_records_the_proof(realdb, monkeypatch):
    from tests.step_up_totp import admin_totp

    keys_before = len(await _key_rows(realdb))
    async with admin_totp(realdb, monkeypatch) as totp:
        async with realdb.client(key="a", role="admin") as c:
            bare = await c.post("/api/api-keys", json={"name": "no-proof"})
            password_only = await c.post(
                "/api/api-keys", json={"name": "pw", "step_up": {"password": "nope"}}
            )
            wrong = await c.post(
                "/api/api-keys", json={"name": "wrong", "step_up": {"code": "000000"}}
            )
            for resp in (bare, password_only):
                assert resp.status_code == 403, resp.text
                assert resp.json()["detail"]["code"] == "sensitive_step_up_required"
                assert "key" not in resp.json()
            assert wrong.status_code == 400, wrong.text
            assert wrong.json()["detail"]["code"] == "sensitive_step_up_failed"
            assert len(await _key_rows(realdb)) == keys_before

            ok = await c.post(
                "/api/api-keys", json={"name": "with-proof", "step_up": {"code": totp.now()}}
            )
            assert ok.status_code == 201, ok.text
            # Revoking only removes access: no step-up.
            revoke = await c.delete(f"/api/api-keys/{ok.json()['api_key']['id']}")
            assert revoke.status_code == 200, revoke.text
    rows = [r for r in await _key_audit_rows(realdb) if r.details["name"] == "with-proof"]
    assert [r.details["step_up"] for r in rows] == ["totp"]
