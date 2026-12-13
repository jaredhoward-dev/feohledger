"""A workspace's device-session policy (`settings.security.device_sessions`,
decisions §818): how it is read (`services/device_session_policy`) and how it
is written (the audited `PATCH /api/organization`).

The sign-in, trade and renewal that read it are pinned in
`test_device_session.py`.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from sqlalchemy import select

from app.config import settings
from app.services.device_session_policy import (
    clamped_block,
    device_session_policy,
    validate_policy,
)

DAY = 86400


def _ws(**block) -> dict:
    return {"security": {"device_sessions": block}}


def test_no_block_is_the_platform_policy():
    for org_settings in ({}, {"security": {}}, None):
        p = device_session_policy(org_settings)
        assert p.enabled
        assert p.idle_seconds == settings.device_session_idle_days * DAY
        assert p.absolute_seconds == settings.device_session_absolute_days * DAY


def test_a_shorter_limit_is_read_and_a_longer_one_is_clamped():
    p = device_session_policy(_ws(enabled=True, idle_days=3, absolute_days=10))
    assert (p.idle_seconds, p.absolute_seconds) == (3 * DAY, 10 * DAY)
    p = device_session_policy(_ws(enabled=True, idle_days=10_000))
    assert p.idle_seconds == settings.device_session_idle_days * DAY


@pytest.mark.parametrize(
    "stored",
    [
        {"security": "on"},
        _ws(enabled="true"),
        _ws(enabled=True, idle_days=0),
        _ws(enabled=True, idle_days=1.5),
        _ws(enabled=True, absolute_days="7"),
        _ws(enabled=True, extra=1),
        {"security": {"device_sessions": []}},
    ],
)
def test_an_unreadable_block_reads_as_off(stored):
    assert not device_session_policy(stored).enabled


def test_off_is_off():
    assert not device_session_policy(_ws(enabled=False, idle_days=3)).enabled


def test_validate_policy_canonicalises():
    assert validate_policy({"enabled": False}) == {
        "enabled": False,
        "idle_days": None,
        "absolute_days": None,
    }


@pytest.mark.parametrize(
    "raw",
    [
        {"enabled": "yes"},
        {"idle_days": 0},
        {"idle_days": True},
        {"absolute_days": -1},
        {"unknown": 1},
        "off",
    ],
)
def test_validate_policy_refuses_malformed(raw):
    with pytest.raises(ValueError):
        validate_policy(raw)


def test_validate_policy_refuses_lengthening():
    with patch.object(settings, "device_session_idle_days", 30):
        with pytest.raises(ValueError, match="idle_days"):
            validate_policy({"idle_days": 31})
        assert validate_policy({"idle_days": 30})["idle_days"] == 30
    with patch.object(settings, "device_session_absolute_days", 90):
        with pytest.raises(ValueError, match="absolute_days"):
            validate_policy({"absolute_days": 91})


def test_a_stored_limit_above_a_lowered_platform_limit_is_kept_as_the_platform_s():
    """The operator lowered the platform limit after the save: the same value
    resent is not a lengthening, and is stored as the platform's. A new value
    above it, or one above it that differs from the stored one, is refused."""
    stored = {"enabled": True, "idle_days": 20, "absolute_days": 60}
    with (
        patch.object(settings, "device_session_idle_days", 10),
        patch.object(settings, "device_session_absolute_days", 45),
    ):
        assert validate_policy(dict(stored), stored) == {
            "enabled": True,
            "idle_days": 10,
            "absolute_days": 45,
        }
        with pytest.raises(ValueError, match="idle_days"):
            validate_policy({**stored, "idle_days": 21}, stored)
        with pytest.raises(ValueError, match="absolute_days"):
            validate_policy({"enabled": True, "absolute_days": 60}, None)
        # The read shows the stored block capped the same way.
        assert clamped_block(stored) == {"enabled": True, "idle_days": 10, "absolute_days": 45}
        # An unreadable block is shown as it is (and read as off).
        assert clamped_block({"enabled": "no"}) == {"enabled": "no"}


# ---------------------------------------------------------------------------
# PATCH /api/organization (real database)
# ---------------------------------------------------------------------------


async def _audit_rows(realdb, action: str):
    from app.models.workflow import AuditLog

    async with realdb.sessionmaker("a")() as s:
        return list(
            (await s.execute(select(AuditLog).where(AuditLog.action == action))).scalars().all()
        )


async def _clear(realdb) -> None:
    from app.models.organization import Organization

    async with realdb.control_sessionmaker()() as s:
        org = (
            await s.execute(select(Organization).where(Organization.id == realdb.info("a").org_id))
        ).scalar_one()
        stored = dict(org.settings or {})
        stored.pop("security", None)
        org.settings = stored
        await s.commit()


@pytest.mark.asyncio
async def test_patch_stores_and_audits_a_shorter_policy(realdb):
    try:
        before = len(await _audit_rows(realdb, "organization.device_sessions_updated"))
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.patch(
                "/api/organization",
                json={
                    "settings": {"security": {"device_sessions": {"enabled": True, "idle_days": 7}}}
                },
            )
        assert resp.status_code == 200, resp.text
        security = resp.json()["settings"]["security"]
        assert security["device_sessions"] == {
            "enabled": True,
            "idle_days": 7,
            "absolute_days": None,
        }
        # The advisory platform limits ride on the admin read.
        assert security["device_session_limits"] == {
            "idle_days": settings.device_session_idle_days,
            "absolute_days": settings.device_session_absolute_days,
        }
        rows = await _audit_rows(realdb, "organization.device_sessions_updated")
        assert len(rows) == before + 1
        assert rows[-1].details["after"]["idle_days"] == 7

        # A re-save of the same policy writes no second row, and the advisory
        # block sent back is not stored.
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.patch("/api/organization", json={"settings": {"security": security}})
        assert resp.status_code == 200, resp.text
        assert len(await _audit_rows(realdb, "organization.device_sessions_updated")) == before + 1
        from app.models.organization import Organization

        async with realdb.control_sessionmaker()() as s:
            org = (
                await s.execute(
                    select(Organization).where(Organization.id == realdb.info("a").org_id)
                )
            ).scalar_one()
            assert "device_session_limits" not in org.settings["security"]
    finally:
        await _clear(realdb)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("block", "field"),
    [
        ({"enabled": True, "idle_days": 10_000}, "idle_days"),
        ({"enabled": True, "absolute_days": 0}, "absolute_days"),
        ({"enabled": "no"}, "device_sessions"),
    ],
)
async def test_patch_refuses_a_longer_or_malformed_policy(realdb, block, field):
    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.patch(
                "/api/organization", json={"settings": {"security": {"device_sessions": block}}}
            )
        assert resp.status_code == 422, resp.text
        # A coded refusal naming the limit at fault, never the exception's text
        # (`test_no_exception_text_in_detail`).
        detail = resp.json()["detail"]
        assert detail["code"] == "organization_device_sessions_invalid"
        assert detail["params"]["field"] == field
        if field == "device_sessions":
            assert "max_days" not in detail["params"]
        else:
            assert isinstance(detail["params"]["max_days"], int)
    finally:
        await _clear(realdb)


@pytest.mark.asyncio
async def test_patch_of_the_policy_is_admin_only(realdb):
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.patch(
            "/api/organization",
            json={"settings": {"security": {"device_sessions": {"enabled": False}}}},
        )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_a_save_resending_a_limit_the_platform_has_since_lowered_succeeds(realdb):
    """A policy saved at 20 idle days, then the operator lowers the platform's
    to 10: the admin read shows 10, and a Security save that resends the block
    unchanged (an MFA toggle) is a 200 storing 10, not a 422 (decisions §818)."""
    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.patch(
                "/api/organization",
                json={
                    "settings": {
                        "security": {"device_sessions": {"enabled": True, "idle_days": 20}}
                    }
                },
            )
            assert resp.status_code == 200, resp.text
        with patch.object(settings, "device_session_idle_days", 10):
            async with realdb.client(key="a", role="admin") as c:
                read = await c.get("/api/organization")
                assert read.status_code == 200, read.text
                shown = read.json()["settings"]["security"]["device_sessions"]
                assert shown["idle_days"] == 10
                # An older client resending the stored value itself.
                resp = await c.patch(
                    "/api/organization",
                    json={
                        "settings": {
                            "security": {"device_sessions": {"enabled": True, "idle_days": 20}},
                        }
                    },
                )
                assert resp.status_code == 200, resp.text
                assert resp.json()["settings"]["security"]["device_sessions"]["idle_days"] == 10
                # A new value above the platform's is still refused.
                resp = await c.patch(
                    "/api/organization",
                    json={
                        "settings": {
                            "security": {"device_sessions": {"enabled": True, "idle_days": 11}}
                        }
                    },
                )
                assert resp.status_code == 422, resp.text
        from app.models.organization import Organization

        async with realdb.control_sessionmaker()() as s:
            org = (
                await s.execute(
                    select(Organization).where(Organization.id == realdb.info("a").org_id)
                )
            ).scalar_one()
            assert org.settings["security"]["device_sessions"]["idle_days"] == 10
    finally:
        await _clear(realdb)
