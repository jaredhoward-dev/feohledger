"""The operator-granted partner capability (decisions §574).

``Organization.is_partner`` is what every ``/api/partner`` route requires. These
pin the parts outside that router: ``/api/auth/me`` reports it, the one writer
(``services/partner_capability`` via ``scripts/set_partner_capability.py``)
audits before it changes anything, is idempotent, and refuses to strand a
partner's children by revoking while any are linked.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import select, update

from app.models.organization import Organization
from app.models.workflow import AuditLog
from app.services import audit_dispatch
from app.services.partner_capability import (
    ACTION_GRANTED,
    ACTION_REVOKED,
    AuditWriteFailed,
    PartnerHasChildren,
    TenantNotFound,
    set_partner_capability,
)
from tests.partner_capability_helpers import granted_partner, set_is_partner


async def _is_partner(realdb, key: str) -> bool:
    async with realdb.control_sessionmaker()() as s:
        return (
            await s.execute(
                select(Organization.is_partner).where(Organization.id == realdb.info(key).org_id)
            )
        ).scalar_one()


async def _audit_rows(realdb, key: str, action: str) -> list:
    async with realdb.sessionmaker(key)() as s:
        return (await s.execute(select(AuditLog).where(AuditLog.action == action))).scalars().all()


async def _set_parent(realdb, child_key: str, parent_key: str | None) -> None:
    parent_id = realdb.info(parent_key).org_id if parent_key else None
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Organization)
            .where(Organization.id == realdb.info(child_key).org_id)
            .values(parent_org_id=parent_id)
        )
        await s.commit()


@pytest.mark.asyncio
async def test_auth_me_reports_the_capability(realdb):
    async with realdb.client(key="b", role="admin") as c:
        assert (await c.get("/api/auth/me")).json()["is_partner"] is False
    async with granted_partner(realdb, "b"):
        async with realdb.client(key="b", role="ap_clerk") as c:
            # A property of the workspace, reported to every role; the routes
            # still require admin on top of it.
            assert (await c.get("/api/auth/me")).json()["is_partner"] is True


@pytest.mark.asyncio
async def test_grant_and_revoke_are_audited_and_idempotent(realdb):
    slug = realdb.info("b").slug
    granted_before = len(await _audit_rows(realdb, "b", ACTION_GRANTED))
    revoked_before = len(await _audit_rows(realdb, "b", ACTION_REVOKED))
    try:
        async with realdb.control_sessionmaker()() as s:
            result = await set_partner_capability(s, slug, enabled=True, reason=" CTR-1 ")
        assert result.changed and result.is_partner
        assert await _is_partner(realdb, "b") is True
        rows = await _audit_rows(realdb, "b", ACTION_GRANTED)
        assert len(rows) == granted_before + 1
        assert any(r.details == {"source": "operator", "reason": "CTR-1"} for r in rows)

        async with realdb.control_sessionmaker()() as s:
            again = await set_partner_capability(s, slug, enabled=True)
        assert not again.changed
        assert len(await _audit_rows(realdb, "b", ACTION_GRANTED)) == granted_before + 1

        async with realdb.control_sessionmaker()() as s:
            revoked = await set_partner_capability(s, slug, enabled=False)
        assert revoked.changed and not revoked.is_partner
        assert await _is_partner(realdb, "b") is False
        assert len(await _audit_rows(realdb, "b", ACTION_REVOKED)) == revoked_before + 1
    finally:
        await set_is_partner(realdb, "b", False)


@pytest.mark.asyncio
async def test_revoke_is_refused_while_children_are_linked(realdb):
    await _set_parent(realdb, "b", "a")
    try:
        async with granted_partner(realdb, "a"):
            async with realdb.control_sessionmaker()() as s:
                with pytest.raises(PartnerHasChildren) as exc:
                    await set_partner_capability(s, realdb.info("a").slug, enabled=False)
            assert exc.value.count == 1
            assert await _is_partner(realdb, "a") is True
    finally:
        await _set_parent(realdb, "b", None)


@pytest.mark.asyncio
async def test_unknown_slug(realdb):
    async with realdb.control_sessionmaker()() as s:
        with pytest.raises(TenantNotFound):
            await set_partner_capability(s, "no-such-tenant-zz", enabled=True)


@pytest.mark.asyncio
async def test_no_audit_row_means_no_change(realdb, monkeypatch):
    async def _fail(**_kwargs):
        raise ConnectionError("audit store down")

    monkeypatch.setattr(audit_dispatch, "_write_auth_audit", _fail)
    async with realdb.control_sessionmaker()() as s:
        with pytest.raises(AuditWriteFailed):
            await set_partner_capability(s, realdb.info("b").slug, enabled=True)
    assert await _is_partner(realdb, "b") is False


def _load_script():
    path = Path(__file__).resolve().parent.parent / "scripts" / "set_partner_capability.py"
    spec = importlib.util.spec_from_file_location("set_partner_capability_script", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.asyncio
async def test_script_exit_codes(realdb, capsys):
    script = _load_script()
    parser = script.build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["--slug", "x"])  # --grant or --revoke is required
    with pytest.raises(SystemExit):
        parser.parse_args(["--slug", "x", "--grant", "--revoke"])

    slug = realdb.info("b").slug
    try:
        assert await script.run(slug, enabled=True, reason="T-1") == 0
        assert "now a partner" in capsys.readouterr().out
        assert await script.run(slug, enabled=True, reason=None) == 0
        assert "Nothing changed" in capsys.readouterr().out
        assert await script.run("no-such-tenant-zz", enabled=True, reason=None) == 1

        await _set_parent(realdb, "a", "b")
        try:
            assert await script.run(slug, enabled=False, reason=None) == 3
            assert "still parents 1" in capsys.readouterr().err
        finally:
            await _set_parent(realdb, "a", None)
        assert await script.run(slug, enabled=False, reason=None) == 0
    finally:
        await set_is_partner(realdb, "b", False)


# ---------------------------------------------------------------------------
# Self-service grant from Organization settings (decisions §679)
# ---------------------------------------------------------------------------


def _step_up_spy(monkeypatch, *, refuse: bool) -> list[str]:
    """Stand in for `require_sensitive_step_up` on the partner-access door."""
    from fastapi import HTTPException

    from app.api import organization_partner_link as link_api

    seen: list[str] = []

    async def _spy(caller, step_up, *, db, operation, host):
        seen.append(operation)
        if refuse:
            raise HTTPException(status_code=403, detail={"code": "sensitive_step_up_required"})
        return "totp"

    monkeypatch.setattr(link_api, "require_sensitive_step_up", _spy)
    return seen


@pytest.mark.asyncio
async def test_settings_grant_needs_a_second_factor(realdb, monkeypatch):
    seen = _step_up_spy(monkeypatch, refuse=True)
    before = len(await _audit_rows(realdb, "b", ACTION_GRANTED))
    async with realdb.client(key="b", role="admin") as c:
        resp = await c.post("/api/organization/partner-access", json={})
    assert resp.status_code == 403
    assert seen == ["partner_access_grant"]
    assert await _is_partner(realdb, "b") is False
    assert len(await _audit_rows(realdb, "b", ACTION_GRANTED)) == before


@pytest.mark.asyncio
async def test_settings_grant_turns_partner_access_on_audited_as_self_service(realdb, monkeypatch):
    seen = _step_up_spy(monkeypatch, refuse=False)
    before = len(await _audit_rows(realdb, "b", ACTION_GRANTED))
    try:
        async with realdb.client(key="b", role="admin") as c:
            assert (await c.get("/api/partner")).status_code == 403
            resp = await c.post(
                "/api/organization/partner-access", json={"step_up": {"code": "123456"}}
            )
            assert resp.status_code == 200, resp.text
            assert resp.json() == {"is_partner": True, "changed": True}
            # `/me` says so, so the Partner Admin row appears on refresh, and
            # every `/api/partner` route now answers.
            assert (await c.get("/api/auth/me")).json()["is_partner"] is True
            assert (await c.get("/api/partner")).status_code == 200

            # Again: already on, nothing to authorize or record.
            again = await c.post("/api/organization/partner-access", json={})
            assert again.json() == {"is_partner": True, "changed": False}
        assert seen == ["partner_access_grant"]

        rows = await _audit_rows(realdb, "b", ACTION_GRANTED)
        assert len(rows) == before + 1
        row = rows[-1]
        assert row.details == {"source": "self_service", "via": "settings", "step_up": "totp"}
        # The actor is the admin who turned it on (the operator's grant has none).
        assert row.actor_id is not None
    finally:
        await set_is_partner(realdb, "b", False)


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["ap_manager", "ap_clerk", "cfo"])
async def test_settings_grant_is_admin_only(realdb, monkeypatch, role):
    seen = _step_up_spy(monkeypatch, refuse=False)
    async with realdb.client(key="b", role=role) as c:
        resp = await c.post("/api/organization/partner-access", json={})
    assert resp.status_code == 403
    assert seen == []
    assert await _is_partner(realdb, "b") is False


@pytest.mark.asyncio
async def test_settings_grant_with_no_audit_row_changes_nothing(realdb, monkeypatch):
    _step_up_spy(monkeypatch, refuse=False)

    async def _fail(**_kwargs):
        raise ConnectionError("audit store down")

    monkeypatch.setattr(audit_dispatch, "_write_auth_audit", _fail)
    async with realdb.client(key="b", role="admin") as c:
        resp = await c.post("/api/organization/partner-access", json={})
    assert resp.status_code == 503
    assert await _is_partner(realdb, "b") is False


@pytest.mark.asyncio
async def test_there_is_no_self_service_revoke(realdb):
    """Revoking stays the operator's (decisions §679): no route takes it away."""
    async with granted_partner(realdb, "b"):
        async with realdb.client(key="b", role="admin") as c:
            for method in ("delete", "put", "patch"):
                resp = await getattr(c, method)("/api/organization/partner-access")
                assert resp.status_code in (404, 405), (method, resp.status_code)
        assert await _is_partner(realdb, "b") is True


@pytest.mark.asyncio
async def test_operator_child_limit_is_audited_and_idempotent(realdb, capsys):
    from app.services.partner_capability import ACTION_CHILD_LIMIT_SET, set_child_limit

    slug = realdb.info("b").slug
    before = len(await _audit_rows(realdb, "b", ACTION_CHILD_LIMIT_SET))
    try:
        async with realdb.control_sessionmaker()() as s:
            result = await set_child_limit(s, slug, limit=60, reason="T-9")
        assert result.changed and result.limit == 60 and result.effective_limit == 60
        rows = await _audit_rows(realdb, "b", ACTION_CHILD_LIMIT_SET)
        assert len(rows) == before + 1
        assert rows[-1].details == {
            "source": "operator",
            "limit": 60,
            "previous_limit": None,
            "reason": "T-9",
        }
        async with realdb.control_sessionmaker()() as s:
            again = await set_child_limit(s, slug, limit=60)
        assert not again.changed
        assert len(await _audit_rows(realdb, "b", ACTION_CHILD_LIMIT_SET)) == before + 1

        script = _load_script()
        assert (
            script.build_parser().parse_args(["--slug", slug, "--child-limit", "0"]).child_limit
            == 0
        )
        with pytest.raises(SystemExit):
            script.build_parser().parse_args(["--slug", slug, "--child-limit", "-1"])
        with pytest.raises(SystemExit):
            script.build_parser().parse_args(["--slug", slug, "--grant", "--child-limit", "3"])
        assert await script.run_child_limit(slug, limit=None, reason=None) == 0
        assert "platform default" in capsys.readouterr().out
        assert await script.run_child_limit("no-such-tenant-zz", limit=3, reason=None) == 1
    finally:
        async with realdb.control_sessionmaker()() as s:
            await set_child_limit(s, slug, limit=None)


@pytest.mark.asyncio
async def test_a_client_workspace_cannot_make_itself_a_partner(realdb, monkeypatch):
    """Decisions §679: a workspace a partner parents is refused, before the
    second factor and again under the lock — otherwise each client could mint
    its own capped set of workspaces and the cap would bound one org, not the
    tree."""
    from app.services.partner_capability import ChildWorkspaceRefused, grant_self_service

    seen = _step_up_spy(monkeypatch, refuse=False)
    before = len(await _audit_rows(realdb, "b", ACTION_GRANTED))
    await _set_parent(realdb, "b", "a")
    try:
        async with realdb.client(key="b", role="admin") as c:
            resp = await c.post("/api/organization/partner-access", json={})
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"]["code"] == "partner_access_child_workspace"
        assert seen == []

        # The service refuses on its own too (the door's check is unlocked).
        async with realdb.control_sessionmaker()() as s:
            with pytest.raises(ChildWorkspaceRefused):
                await grant_self_service(
                    s, realdb.info("b").org_id, actor_id=realdb.info("a").org_id, via="settings"
                )
        assert await _is_partner(realdb, "b") is False
        assert len(await _audit_rows(realdb, "b", ACTION_GRANTED)) == before
    finally:
        await _set_parent(realdb, "b", None)


def test_the_shipped_child_limit_default_is_small():
    """Decisions §679: self-service partners start with room for a handful of
    free client workspaces (5); the operator raises a firm's limit after
    talking to it. Pins the shipped default, not whatever an env sets."""
    from app.config import Settings
    from app.models.organization import Organization
    from app.services.partner_capability import effective_child_limit

    assert Settings.model_fields["partner_child_limit_default"].default == 5
    assert effective_child_limit(Organization(partner_child_limit=60)) == 60


@pytest.mark.asyncio
async def test_a_workspace_another_partner_created_cannot_make_itself_a_partner(
    realdb, monkeypatch
):
    """Decisions §679: provenance outlives a detach. "b" was created by "a"
    (``provisioned_by_org_id``) and is no longer linked; the settings door and
    the service both refuse, the operator still can."""
    from app.services.partner_capability import (
        ProvisionedWorkspaceRefused,
        grant_self_service,
    )

    seen = _step_up_spy(monkeypatch, refuse=False)
    b_id = realdb.info("b").org_id

    async def _provenance(value):
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Organization)
                .where(Organization.id == b_id)
                .values(provisioned_by_org_id=value)
            )
            await s.commit()

    await _provenance(realdb.info("a").org_id)
    try:
        async with realdb.client(key="b", role="admin") as c:
            resp = await c.post("/api/organization/partner-access", json={})
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"]["code"] == "partner_access_provisioned_workspace"
        assert seen == []
        async with realdb.control_sessionmaker()() as s:
            with pytest.raises(ProvisionedWorkspaceRefused):
                await grant_self_service(s, b_id, actor_id=b_id, via="settings")
        assert await _is_partner(realdb, "b") is False

        async with realdb.control_sessionmaker()() as s:
            granted = await set_partner_capability(s, realdb.info("b").slug, enabled=True)
        assert granted.changed and granted.is_partner
    finally:
        await set_is_partner(realdb, "b", False)
        await _provenance(None)
