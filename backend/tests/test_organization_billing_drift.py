"""`api/organization_billing_drift` — the audited writer of the three
billing-drift thresholds in `settings.enrichment` (decisions §804).

Covers:

  * RBAC — admin-only on GET and PATCH; every other role is 403.
  * Validation — a value outside `BILLING_DRIFT_THRESHOLD_BOUNDS` is the coded
    422 `billing_drift_threshold_invalid` naming the field, nothing saved; an
    unknown key is a 422 too. A key left out is left as stored, so a panel
    sends only what its user changed and never writes back a stale value.
  * The write merges only the three keys: every other `enrichment` key is the
    one stored at the moment of the write — including one a concurrent writer
    committed while this one waited on the org row lock.
  * The audit row names the changed keys with old and new values; a no-op save
    writes no row; an unwritable row is a 503 with nothing saved.
  * The generic `PATCH /api/organization` carries the stored thresholds across
    an `enrichment` save and refuses a different value
    (`guard_billing_drift_thresholds`).

`Organization.settings` is reset by the `realdb` harness before every test.
"""

from __future__ import annotations

import asyncio

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm.attributes import flag_modified

from app.api.organization_billing_drift import (
    BILLING_DRIFT_THRESHOLD_OWNED,
    THRESHOLDS_PATH,
    guard_billing_drift_thresholds,
)
from app.models.organization import Organization
from app.models.workflow import AuditLog

URL = THRESHOLDS_PATH
CLEARED = {
    "new_charge_min_prior_invoices": None,
    "charge_match_similarity": None,
    "fee_increase_tolerance_pct": None,
}


# ---------- the PATCH guard (no database) -------------------------------------


def test_guard_carries_stored_thresholds_across_an_enrichment_save():
    stored = {"enrichment": {"charge_match_similarity": 0.9, "price_tolerance_pct": 10}}
    incoming = {"enrichment": {"price_tolerance_pct": 20}}
    guard_billing_drift_thresholds(incoming, stored)
    assert incoming["enrichment"] == {"price_tolerance_pct": 20, "charge_match_similarity": 0.9}


def test_guard_passes_an_echoed_value_and_keeps_the_stored_one():
    stored = {"enrichment": {"new_charge_min_prior_invoices": 6}}
    incoming = {
        "enrichment": {
            "new_charge_min_prior_invoices": 6.0,
            "fee_increase_tolerance_pct": None,
            "provider": "mock",
        }
    }
    guard_billing_drift_thresholds(incoming, stored)
    assert incoming["enrichment"] == {"provider": "mock", "new_charge_min_prior_invoices": 6}


def test_guard_ignores_a_save_without_enrichment():
    incoming = {"fraud_rules": {"round_amount_enabled": False}}
    guard_billing_drift_thresholds(incoming, {"enrichment": {"charge_match_similarity": 0.9}})
    assert incoming == {"fraud_rules": {"round_amount_enabled": False}}


@pytest.mark.parametrize(
    ("incoming", "field"),
    [
        ({"charge_match_similarity": 0.7}, "charge_match_similarity"),
        ({"charge_match_similarity": None}, "charge_match_similarity"),
        ({"fee_increase_tolerance_pct": 5}, "fee_increase_tolerance_pct"),
        ({"new_charge_min_prior_invoices": True}, "new_charge_min_prior_invoices"),
    ],
)
def test_guard_refuses_a_change_naming_the_field_and_the_writer(incoming, field):
    stored = {"enrichment": {"charge_match_similarity": 0.9, "new_charge_min_prior_invoices": 1}}
    with pytest.raises(HTTPException) as exc:
        guard_billing_drift_thresholds({"enrichment": incoming}, stored)
    assert exc.value.status_code == 422
    assert exc.value.detail["code"] == BILLING_DRIFT_THRESHOLD_OWNED
    assert exc.value.detail["params"] == {"field": field, "path": THRESHOLDS_PATH}


def test_guard_refuses_clearing_a_block_that_holds_a_threshold_only():
    with pytest.raises(HTTPException) as exc:
        guard_billing_drift_thresholds(
            {"enrichment": None}, {"enrichment": {"fee_increase_tolerance_pct": 7.5}}
        )
    assert exc.value.detail["params"] == {"field": None, "path": THRESHOLDS_PATH}
    incoming = {"enrichment": None}
    guard_billing_drift_thresholds(incoming, {"enrichment": {"provider": "mock"}})
    assert incoming == {"enrichment": None}


# ---------- endpoints (real database) ----------------------------------------


async def _settings(realdb, key: str = "a") -> dict:
    async with realdb.control_sessionmaker()() as s:
        org = (
            await s.execute(select(Organization).where(Organization.id == realdb.info(key).org_id))
        ).scalar_one()
    return dict(org.settings or {})


async def _seed(realdb, extra: dict, key: str = "a") -> None:
    async with realdb.control_sessionmaker()() as s:
        org = (
            await s.execute(select(Organization).where(Organization.id == realdb.info(key).org_id))
        ).scalar_one()
        org.settings = {**(org.settings or {}), **extra}
        flag_modified(org, "settings")
        await s.commit()


async def _rows(realdb, key: str = "a") -> list[AuditLog]:
    async with realdb.sessionmaker(key)() as s:
        return list(
            (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.action == "organization.billing_drift_thresholds_updated"
                    )
                )
            )
            .scalars()
            .all()
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["ap_manager", "ap_clerk", "cfo"])
async def test_admin_only(realdb, role):
    async with realdb.client(key="a", role=role) as c:
        assert (await c.get(URL)).status_code == 403
        body = {**CLEARED, "charge_match_similarity": 0.7}
        assert (await c.patch(URL, json=body)).status_code == 403
    assert "charge_match_similarity" not in ((await _settings(realdb)).get("enrichment") or {})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("body", "params"),
    [
        (
            {**CLEARED, "charge_match_similarity": 1.5},
            {"field": "charge_match_similarity", "min": 0.0, "max": 1.0},
        ),
        (
            {**CLEARED, "charge_match_similarity": 0},
            {"field": "charge_match_similarity", "min": 0.0, "max": 1.0},
        ),
        (
            {**CLEARED, "new_charge_min_prior_invoices": 2.5},
            {"field": "new_charge_min_prior_invoices", "min": 0.0, "max": 100.0},
        ),
        (
            {**CLEARED, "fee_increase_tolerance_pct": "1001"},
            {"field": "fee_increase_tolerance_pct", "min": 0.0, "max": 1000.0},
        ),
    ],
)
async def test_out_of_range_is_a_coded_field_error_and_saves_nothing(realdb, body, params):
    await _seed(realdb, {"enrichment": {"fee_increase_tolerance_pct": 7.5}})
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.patch(URL, json=body)
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "billing_drift_threshold_invalid"
    assert resp.json()["detail"]["params"] == params
    assert (await _settings(realdb))["enrichment"] == {"fee_increase_tolerance_pct": 7.5}
    assert await _rows(realdb) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        {**CLEARED, "price_tolerance_pct": 10},  # not this writer's key
        {**CLEARED, "charge_match_similarity": True},
        {**CLEARED, "charge_match_similarity": [0.7]},
    ],
)
async def test_a_malformed_body_is_refused(realdb, body):
    async with realdb.client(key="a", role="admin") as c:
        assert (await c.patch(URL, json=body)).status_code == 422
    assert await _rows(realdb) == []


@pytest.mark.asyncio
async def test_save_merges_only_the_thresholds_and_audits_the_changed_keys(realdb):
    await _seed(
        realdb,
        {
            "enrichment": {
                "provider": "mock",
                "price_tolerance_pct": 20,
                "fee_increase_tolerance_pct": 7.5,
                "charge_match_similarity": 0.9,
            }
        },
    )
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.patch(
            URL,
            json={
                "new_charge_min_prior_invoices": "6",
                "charge_match_similarity": 0.9,  # unchanged
                "fee_increase_tolerance_pct": None,  # cleared: the default applies
            },
        )
        assert resp.status_code == 200, resp.text
        assert resp.json() == {
            "new_charge_min_prior_invoices": 6,
            "charge_match_similarity": 0.9,
            "fee_increase_tolerance_pct": None,
        }
        assert (await c.get(URL)).json() == resp.json()
        # The same save again changes nothing and records nothing.
        again = await c.patch(
            URL,
            json={
                "new_charge_min_prior_invoices": 6,
                "charge_match_similarity": 0.9,
                "fee_increase_tolerance_pct": None,
            },
        )
        assert again.status_code == 200, again.text
    assert (await _settings(realdb))["enrichment"] == {
        "provider": "mock",
        "price_tolerance_pct": 20,
        "charge_match_similarity": 0.9,
        "new_charge_min_prior_invoices": 6,
    }
    rows = await _rows(realdb)
    assert len(rows) == 1
    assert rows[0].details == {
        "setting": "enrichment",
        "changed": ["new_charge_min_prior_invoices", "fee_increase_tolerance_pct"],
        "old": {"new_charge_min_prior_invoices": None, "fee_increase_tolerance_pct": 7.5},
        "new": {"new_charge_min_prior_invoices": 6, "fee_increase_tolerance_pct": None},
    }


@pytest.mark.asyncio
async def test_a_key_left_out_keeps_the_value_another_admin_saved(realdb):
    """Admin B saved the fee tolerance after admin A's page loaded; A changes
    only the match ratio. A's save names only that key, so B's value stays."""
    await _seed(realdb, {"enrichment": {"fee_increase_tolerance_pct": 7.5}})
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.patch(URL, json={"charge_match_similarity": 0.7})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "new_charge_min_prior_invoices": None,
        "charge_match_similarity": 0.7,
        "fee_increase_tolerance_pct": 7.5,
    }
    rows = await _rows(realdb)
    assert len(rows) == 1
    assert rows[0].details["changed"] == ["charge_match_similarity"]


@pytest.mark.asyncio
async def test_an_equal_number_of_another_json_type_is_no_change(realdb):
    """A count stored as `8.0` (or a percent as `8`) by the old PATCH path is
    the same threshold: re-saving it records nothing."""
    await _seed(
        realdb,
        {"enrichment": {"new_charge_min_prior_invoices": 8.0, "fee_increase_tolerance_pct": 8}},
    )
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.patch(
            URL, json={"new_charge_min_prior_invoices": 8, "fee_increase_tolerance_pct": 8.0}
        )
    assert resp.status_code == 200, resp.text
    assert await _rows(realdb) == []


@pytest.mark.asyncio
async def test_no_audit_row_means_no_save(realdb, monkeypatch):
    from app.services import audit_dispatch

    async def _fail(**_kwargs):
        raise ConnectionError("audit store down")

    monkeypatch.setattr(audit_dispatch, "_write_auth_audit", _fail)
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.patch(URL, json={**CLEARED, "charge_match_similarity": 0.7})
    assert resp.status_code == 503
    assert "charge_match_similarity" not in ((await _settings(realdb)).get("enrichment") or {})


async def _wait_for_lock_waiter(mk, *, timeout: float = 15.0) -> bool:
    """True once Postgres reports another backend here waiting on a lock —
    the server's own wait state, never a sleep (as `test_credit_memos.py`)."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        async with mk() as s:
            waiting = (
                await s.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE datname = current_database() "
                        "AND pid <> pg_backend_pid() "
                        "AND wait_event_type = 'Lock'"
                    )
                )
            ).scalar_one()
        if waiting:
            return True
        await asyncio.sleep(0.05)
    return False


@pytest.mark.asyncio
async def test_a_concurrent_enrichment_write_survives_the_threshold_save(realdb):
    """The §798 gap: the panel re-read `enrichment`, then PATCHed the whole
    block, so a write landing in between was reverted. Here another session
    holds the org row and changes `price_tolerance_pct` while the save waits on
    the lock; the save then merges its key into the block as committed."""
    await _seed(realdb, {"enrichment": {"price_tolerance_pct": 10, "provider": "mock"}})
    mk = realdb.control_sessionmaker()
    org_id = realdb.info("a").org_id
    async with mk() as held:
        org = (
            await held.execute(
                select(Organization).where(Organization.id == org_id).with_for_update()
            )
        ).scalar_one()
        async with realdb.client(key="a", role="admin") as c:
            save = asyncio.create_task(c.patch(URL, json={"charge_match_similarity": 0.7}))
            assert await _wait_for_lock_waiter(mk), "the save never queued behind the lock"
            org.settings = {
                **(org.settings or {}),
                "enrichment": {"price_tolerance_pct": 25, "provider": "mock"},
            }
            flag_modified(org, "settings")
            await held.commit()
            resp = await save
    assert resp.status_code == 200, resp.text
    assert (await _settings(realdb))["enrichment"] == {
        "price_tolerance_pct": 25,
        "provider": "mock",
        "charge_match_similarity": 0.7,
    }


@pytest.mark.asyncio
async def test_generic_patch_carries_the_thresholds_and_refuses_a_change(realdb):
    await _seed(realdb, {"enrichment": {"charge_match_similarity": 0.9, "provider": "mock"}})
    async with realdb.client(key="a", role="admin") as c:
        ok = await c.patch(
            "/api/organization",
            json={"settings": {"enrichment": {"provider": "mock", "price_tolerance_pct": 15}}},
        )
        assert ok.status_code == 200, ok.text
        refused = await c.patch(
            "/api/organization",
            json={"settings": {"enrichment": {"charge_match_similarity": 0.5}}},
        )
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"]["code"] == BILLING_DRIFT_THRESHOLD_OWNED
        assert refused.json()["detail"]["params"] == {
            "field": "charge_match_similarity",
            "path": THRESHOLDS_PATH,
        }
        cleared = await c.patch("/api/organization", json={"settings": {"enrichment": None}})
        assert cleared.status_code == 422, cleared.text
    assert (await _settings(realdb))["enrichment"] == {
        "provider": "mock",
        "price_tolerance_pct": 15,
        "charge_match_similarity": 0.9,
    }
