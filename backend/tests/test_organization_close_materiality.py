"""`api/organization_close_materiality` — the audited writer of the vendor
close-readiness threshold, `settings.close_readiness` (decisions §919).

Covers admin-only access, validation (sign, size, the reporting currency's own
decimals, the currency the figure was typed in), exact decimal text with its
currency, set / replace / clear with an audit row each, a no-op writing none,
an unwritable audit row saving nothing, a concurrent settings write surviving,
and the generic PATCH refusing to be a second writer. Which figure the
close-readiness read applies is `tests/test_vendor_statement_recon_api.py`.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm.attributes import flag_modified

from app.api.organization_close_materiality import (
    AUDIT_ACTION,
    CLOSE_MATERIALITY_PATH,
    guard_close_materiality,
)
from app.config import settings as app_settings
from app.models.organization import Organization
from app.models.workflow import AuditLog
from app.services.statement_close_materiality import (
    Materiality,
    resolve_materiality,
)

URL = CLOSE_MATERIALITY_PATH
STORED = {"materiality": "1500.00", "currency": "USD"}


# ---------- which figure applies (no database) --------------------------------


def test_the_call_beats_the_workspace_which_beats_the_platform_default():
    org = {"reporting_currency": "EUR", "close_readiness": {**STORED, "currency": "EUR"}}
    assert resolve_materiality(org, Decimal("7")) == Materiality(Decimal("7"), "EUR", "request")
    assert resolve_materiality(org, None) == Materiality(Decimal("1500.00"), "EUR", "workspace")
    assert resolve_materiality({"reporting_currency": "EUR"}, None) == Materiality(
        app_settings.statement_recon_materiality_default, "EUR", "platform_default"
    )


def test_a_zero_is_a_figure_at_every_rung():
    org = {"close_readiness": {"materiality": "0.00", "currency": "USD"}}
    assert resolve_materiality(org, None) == Materiality(Decimal("0"), "USD", "workspace")
    assert resolve_materiality({"close_readiness": STORED}, Decimal("0")).source == "request"


def test_a_figure_keeps_its_own_currency_when_the_reporting_currency_moves():
    org = {"reporting_currency": "JPY", "close_readiness": STORED}
    assert resolve_materiality(org, None) == Materiality(Decimal("1500.00"), "USD", "workspace")


@pytest.mark.parametrize(
    "block",
    [
        {},
        "1500",
        {"materiality": "1500.00"},
        {"materiality": 1500.0, "currency": "USD"},
        {"materiality": "NaN", "currency": "USD"},
        {"materiality": "-1", "currency": "USD"},
        {"materiality": "lots", "currency": "USD"},
        {"materiality": "1500.00", "currency": "dollars"},
    ],
)
def test_an_unreadable_stored_figure_judges_nothing_rather_than_reading_as_absent(block):
    in_force = resolve_materiality({"close_readiness": block}, None)
    assert (in_force.currency, in_force.source) == ("", "workspace")


# ---------- the PATCH guard (no database) -------------------------------------


def test_guard_drops_an_echoed_block_and_ignores_a_save_without_one():
    incoming = {"close_readiness": dict(STORED), "company": {}}
    guard_close_materiality(incoming, {"close_readiness": STORED})
    assert incoming == {"company": {}}
    guard_close_materiality(incoming, {"close_readiness": STORED})
    assert incoming == {"company": {}}


@pytest.mark.parametrize(
    "value", [None, {}, {**STORED, "materiality": "9.00"}, {"currency": "EUR"}]
)
def test_guard_refuses_a_different_block(value):
    with pytest.raises(HTTPException) as exc:
        guard_close_materiality({"close_readiness": value}, {"close_readiness": STORED})
    assert exc.value.status_code == 422
    assert exc.value.detail["code"] == "close_materiality_owned"
    assert exc.value.detail["params"] == {"path": URL}


# ---------- endpoints (real database) ----------------------------------------


async def _settings(realdb) -> dict:
    async with realdb.control_sessionmaker()() as s:
        org = (
            await s.execute(select(Organization).where(Organization.id == realdb.info("a").org_id))
        ).scalar_one()
    return dict(org.settings or {})


async def _seed(realdb, **extra) -> None:
    async with realdb.control_sessionmaker()() as s:
        org = (
            await s.execute(select(Organization).where(Organization.id == realdb.info("a").org_id))
        ).scalar_one()
        org.settings = {**(org.settings or {}), **extra}
        flag_modified(org, "settings")
        await s.commit()


async def _details(realdb) -> list[dict]:
    async with realdb.sessionmaker("a")() as s:
        rows = await s.execute(
            select(AuditLog).where(AuditLog.action == AUDIT_ACTION).order_by(AuditLog.created_at)
        )
        return [row.details for row in rows.scalars()]


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["ap_manager", "ap_clerk", "cfo"])
async def test_admin_only(realdb, role):
    async with realdb.client(key="a", role=role) as c:
        assert (await c.get(URL)).status_code == 403
        assert (await c.put(URL, json=STORED)).status_code == 403
    assert "close_readiness" not in await _settings(realdb)


@pytest.mark.asyncio
async def test_set_replace_and_clear_round_trip_with_an_audit_row_each(realdb):
    default = format(app_settings.statement_recon_materiality_default, "f")
    unset = {
        "materiality": None,
        "currency": None,
        "reporting_currency": "USD",
        "platform_default": default,
    }
    async with realdb.client(key="a", role="admin") as c:
        assert (await c.get(URL)).json() == unset

        resp = await c.put(URL, json={"materiality": "1500", "currency": "usd"})
        assert resp.status_code == 200, resp.text
        assert resp.json() == {**unset, **STORED}
        assert (await c.get(URL)).json() == {**unset, **STORED}
        assert (await _settings(realdb))["close_readiness"] == STORED

        # The same figure in another spelling changes nothing and records nothing.
        assert (await c.put(URL, json={**STORED, "materiality": "1500.0"})).status_code == 200

        resp = await c.put(URL, json={"materiality": "0", "currency": "USD"})
        assert resp.json()["materiality"] == "0.00"

        resp = await c.put(URL, json={"materiality": None})
        assert resp.json() == unset
        assert "close_readiness" not in await _settings(realdb)
        # Clearing again is a no-op.
        assert (await c.put(URL, json={"materiality": None})).status_code == 200

    zero = {"materiality": "0.00", "currency": "USD"}
    assert await _details(realdb) == [
        {"setting": "close_readiness", "old": None, "new": STORED},
        {"setting": "close_readiness", "old": STORED, "new": zero},
        {"setting": "close_readiness", "old": zero, "new": None},
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        {},  # clearing is said, never implied
        {"materiality": "10"},  # a figure names its currency
        {"materiality": "-0.01", "currency": "USD"},
        {"materiality": 10.5, "currency": "USD"},  # a JSON float
        {"materiality": True, "currency": "USD"},
        {"materiality": "", "currency": "USD"},
        {"materiality": "NaN", "currency": "USD"},
        {"materiality": "1000000000000000", "currency": "USD"},  # wider than Numeric(18, 3)
        {"materiality": "1", "currency": "dollars"},
        {**STORED, "note": "x"},
    ],
)
async def test_an_invalid_body_is_refused_and_saves_nothing(realdb, body):
    await _seed(realdb, close_readiness=STORED)
    async with realdb.client(key="a", role="admin") as c:
        assert (await c.put(URL, json=body)).status_code == 422
    assert (await _settings(realdb))["close_readiness"] == STORED
    assert await _details(realdb) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("currency", "good", "stored", "bad", "places"),
    [
        ("JPY", "150000", "150000", "150000.5", 0),
        ("USD", "10.25", "10.25", "10.255", 2),
        ("KWD", "307.775", "307.775", None, 3),
    ],
)
async def test_the_figure_has_the_reporting_currencys_decimals(
    realdb, currency, good, stored, bad, places
):
    await _seed(realdb, reporting_currency=currency)
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.put(URL, json={"materiality": good, "currency": currency})
        assert resp.status_code == 200, resp.text
        assert resp.json()["materiality"] == stored
        if bad is not None:
            resp = await c.put(URL, json={"materiality": bad, "currency": currency})
            assert resp.status_code == 422
            assert resp.json()["detail"]["code"] == "close_materiality_places"
            assert resp.json()["detail"]["params"] == {"currency": currency, "places": places}
    assert (await _settings(realdb))["close_readiness"]["materiality"] == stored


@pytest.mark.asyncio
@pytest.mark.parametrize(("reporting", "resolved"), [("JPY", "JPY"), ("euros", "")])
async def test_a_figure_typed_for_another_currency_is_refused_not_relabelled(
    realdb, reporting, resolved
):
    await _seed(realdb, reporting_currency=reporting)
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.put(URL, json=STORED)
    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "close_materiality_currency_changed"
    assert resp.json()["detail"]["params"] == {"currency": "USD", "reporting_currency": resolved}
    assert "close_readiness" not in await _settings(realdb)


@pytest.mark.asyncio
async def test_the_read_states_both_currencies_after_the_reporting_currency_moved(realdb):
    await _seed(realdb, reporting_currency="JPY", close_readiness=STORED)
    async with realdb.client(key="a", role="admin") as c:
        body = (await c.get(URL)).json()
        assert (body["materiality"], body["currency"]) == ("1500.00", "USD")
        assert body["reporting_currency"] == "JPY"
        # Clearing needs no currency, so it works from here too.
        assert (await c.put(URL, json={"materiality": None})).status_code == 200
    assert "close_readiness" not in await _settings(realdb)


@pytest.mark.asyncio
async def test_no_audit_row_means_no_save(realdb, monkeypatch):
    async def boom(**_kwargs):
        raise RuntimeError("audit store down")

    monkeypatch.setattr("app.api.organization_close_materiality.record_auth_audit_or_raise", boom)
    async with realdb.client(key="a", role="admin") as c:
        assert (await c.put(URL, json=STORED)).status_code == 503
    assert "close_readiness" not in await _settings(realdb)


@pytest.mark.asyncio
async def test_a_settings_write_committed_while_this_one_waits_survives(realdb):
    """The save waits on the org row lock and merges into what the holder
    committed, not into the row it read before."""
    org_id = realdb.info("a").org_id
    async with realdb.client(key="a", role="admin") as c, realdb.control_sessionmaker()() as s:
        org = (
            await s.execute(select(Organization).where(Organization.id == org_id).with_for_update())
        ).scalar_one()
        save = asyncio.create_task(c.put(URL, json=STORED))
        await _until_waiting_on_a_lock(realdb)
        org.settings = {**(org.settings or {}), "company": {"legal_name": "Kept"}}
        flag_modified(org, "settings")
        await s.commit()
        assert (await save).status_code == 200
    stored = await _settings(realdb)
    assert stored["company"] == {"legal_name": "Kept"}
    assert stored["close_readiness"] == STORED


async def _until_waiting_on_a_lock(realdb) -> None:
    async with realdb.control_sessionmaker()() as probe:
        for _ in range(200):
            waiting = await probe.scalar(
                text(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                    "AND wait_event_type = 'Lock'"
                )
            )
            await probe.rollback()
            if waiting:
                return
            await asyncio.sleep(0.02)
    raise AssertionError("the save never waited on the organization row lock")


@pytest.mark.asyncio
async def test_the_generic_patch_neither_changes_nor_drops_the_figure(realdb):
    await _seed(realdb, close_readiness=STORED)
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.patch(
            "/api/organization",
            json={"settings": {"close_readiness": {**STORED, "materiality": "9.00"}}},
        )
        assert resp.status_code == 422
        assert resp.json()["detail"]["code"] == "close_materiality_owned"
        resp = await c.patch(
            "/api/organization",
            json={"settings": {"close_readiness": STORED, "reporting_currency": "EUR"}},
        )
        assert resp.status_code == 200, resp.text
    stored = await _settings(realdb)
    assert stored["close_readiness"] == STORED
    assert stored["reporting_currency"] == "EUR"
    assert await _details(realdb) == []
