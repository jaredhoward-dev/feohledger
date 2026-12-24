"""`settings.mfa.required` vs the platform master switch `FEOH_MFA_ENABLED`.

Saving "Require two-factor authentication for all users" used to be a silent
no-op whenever `FEOH_MFA_ENABLED` is off (the shipped local-dev default) — no
signal anywhere that the toggle was inert. `PATCH`/`GET /api/organization` now
compute `settings.mfa.enforcement_active` fresh on every read (never
persisted) and the PATCH handler logs a warning when it accepts a
`required=true` save that can't currently take effect. See decisions.md §58.
"""

from __future__ import annotations

import pytest

from app.config import settings as app_settings


async def _reset_mfa(realdb, key: str) -> None:
    async with realdb.client(key=key, role="admin") as c:
        await c.patch("/api/organization", json={"settings": {"mfa": {"required": False}}})


@pytest.mark.asyncio
async def test_mfa_required_true_reports_enforcement_inactive_when_switch_off(realdb):
    """FEOH_MFA_ENABLED is off in the test env (the committed local-dev
    default) — saving required=true must be ACCEPTED (200), but the response
    must say enforcement is not actually active, not pretend it is."""
    assert app_settings.mfa_enabled is False  # sanity: the scenario this guards

    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.patch(
                "/api/organization", json={"settings": {"mfa": {"required": True}}}
            )
        assert resp.status_code == 200, resp.text
        mfa = resp.json()["settings"]["mfa"]
        assert mfa["required"] is True
        assert mfa["enforcement_active"] is False

        # GET agrees with what PATCH just returned — computed the same way.
        async with realdb.client(key="a", role="admin") as c:
            get_resp = await c.get("/api/organization")
        assert get_resp.status_code == 200, get_resp.text
        mfa_get = get_resp.json()["settings"]["mfa"]
        assert mfa_get["required"] is True
        assert mfa_get["enforcement_active"] is False
    finally:
        await _reset_mfa(realdb, "a")


@pytest.mark.asyncio
async def test_mfa_required_true_reports_enforcement_active_when_switch_on(realdb, monkeypatch):
    """With the platform switch on, the same save reports enforcement as
    actually active — the field tracks reality, not just the stored flag."""
    monkeypatch.setattr(app_settings, "mfa_enabled", True)
    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.patch(
                "/api/organization", json={"settings": {"mfa": {"required": True}}}
            )
        assert resp.status_code == 200, resp.text
        mfa = resp.json()["settings"]["mfa"]
        assert mfa["required"] is True
        assert mfa["enforcement_active"] is True
    finally:
        await _reset_mfa(realdb, "a")


@pytest.mark.asyncio
async def test_mfa_required_false_reports_enforcement_inactive_regardless(realdb):
    """required=false ⇒ enforcement_active=false even if the platform switch
    is on — nothing is being enforced when the org opted out."""
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.patch("/api/organization", json={"settings": {"mfa": {"required": False}}})
    assert resp.status_code == 200, resp.text
    mfa = resp.json()["settings"]["mfa"]
    assert mfa["required"] is False
    assert mfa["enforcement_active"] is False


# ---------------------------------------------------------------------------
# Turning the requirement on ends the workspace's password-only sessions
# (decisions §961)
# ---------------------------------------------------------------------------


def _capture(monkeypatch, *, fail_for=None):
    """Record the revocation calls and the audit rows the PATCH makes; the
    revocation itself is `revoke_password_only_membership_sessions`, covered
    against a Redis stand-in in `test_session_management.py`."""
    calls: list[tuple] = []
    audits: list[dict] = []

    async def _revoke(user_id, organization_id, keep_jti=None):
        if fail_for is not None and user_id == fail_for:
            raise ConnectionError("redis down")
        calls.append((user_id, organization_id, keep_jti))
        return ["one-session"]

    async def _audit(**kwargs):
        audits.append(kwargs)

    monkeypatch.setattr("app.api.organization.revoke_password_only_membership_sessions", _revoke)
    monkeypatch.setattr("app.api.organization.dispatch_auth_audit", _audit)
    return calls, audits


def _switch_audits(audits):
    return [a for a in audits if a["action"] == "organization.mfa_requirement_enabled"]


async def _member_ids(realdb, key: str) -> set:
    from sqlalchemy import select

    from app.models.membership import Membership

    async with realdb.control_sessionmaker()() as s:
        rows = await s.execute(
            select(Membership.user_id).where(Membership.organization_id == realdb.info(key).org_id)
        )
        return set(rows.scalars().all())


@pytest.mark.asyncio
async def test_turning_the_requirement_on_ends_password_only_sessions_here(realdb, monkeypatch):
    """false → true asks every member of THIS workspace, and no other, to end
    their password-only sessions here, sparing only the acting admin's own
    session, and writes one audit row with the count (no ids)."""
    monkeypatch.setattr(app_settings, "mfa_enabled", True)
    await _reset_mfa(realdb, "a")
    calls, audits = _capture(monkeypatch)
    a = realdb.info("a")
    admin_id = a.users["admin"]
    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.patch(
                "/api/organization", json={"settings": {"mfa": {"required": True}}}
            )
        assert resp.status_code == 200, resp.text

        assert {user_id for user_id, _, _ in calls} == await _member_ids(realdb, "a")
        assert len(calls) == len({user_id for user_id, _, _ in calls})
        assert all(org_id == a.org_id for _, org_id, _ in calls)
        # Only the caller's own session is spared, and only for the caller.
        assert all(keep is None for user_id, _, keep in calls if user_id != admin_id)

        switch = _switch_audits(audits)
        assert len(switch) == 1
        row = switch[0]
        assert row["organization_id"] == a.org_id
        assert row["actor_id"] == admin_id
        assert row["details"] == {"sessions_ended": len(calls)}
    finally:
        await _reset_mfa(realdb, "a")


@pytest.mark.asyncio
async def test_a_save_that_leaves_the_requirement_on_ends_nothing(realdb, monkeypatch):
    """Only the false → true turn ends sessions: re-saving an already-on
    requirement (or any other save) does not sign the workspace out again."""
    monkeypatch.setattr(app_settings, "mfa_enabled", True)
    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.patch(
                "/api/organization", json={"settings": {"mfa": {"required": True}}}
            )
        assert resp.status_code == 200, resp.text
        calls, audits = _capture(monkeypatch)
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.patch(
                "/api/organization", json={"settings": {"mfa": {"required": True}}}
            )
        assert resp.status_code == 200, resp.text
        assert calls == []
        assert _switch_audits(audits) == []
    finally:
        await _reset_mfa(realdb, "a")


@pytest.mark.asyncio
async def test_the_requirement_saved_with_the_platform_switch_off_ends_nothing(realdb, monkeypatch):
    """With `FEOH_MFA_ENABLED` off the stored flag requires nothing, so no
    session is ended (the renewal rule reads the same predicate)."""
    assert app_settings.mfa_enabled is False
    await _reset_mfa(realdb, "a")
    calls, audits = _capture(monkeypatch)
    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.patch(
                "/api/organization", json={"settings": {"mfa": {"required": True}}}
            )
        assert resp.status_code == 200, resp.text
        assert calls == []
        assert _switch_audits(audits) == []
    finally:
        await _reset_mfa(realdb, "a")


@pytest.mark.asyncio
async def test_a_revocation_failure_keeps_the_saved_requirement(realdb, monkeypatch):
    """The revocation is best-effort after the commit: a Redis failure leaves
    the requirement stored (200), and the audit row says the sweep was
    incomplete. The renewal rule refuses whatever it missed."""
    monkeypatch.setattr(app_settings, "mfa_enabled", True)
    await _reset_mfa(realdb, "a")
    a = realdb.info("a")
    calls, audits = _capture(monkeypatch, fail_for=a.users["admin"])
    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.patch(
                "/api/organization", json={"settings": {"mfa": {"required": True}}}
            )
            assert resp.status_code == 200, resp.text
            assert resp.json()["settings"]["mfa"]["required"] is True
            got = await c.get("/api/organization")
        assert got.json()["settings"]["mfa"]["required"] is True
        switch = _switch_audits(audits)
        assert len(switch) == 1
        assert switch[0]["details"]["incomplete"] is True
        assert switch[0]["details"]["sessions_ended"] == len(calls)
    finally:
        await _reset_mfa(realdb, "a")
