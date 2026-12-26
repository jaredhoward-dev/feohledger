"""Unit tests for the admin user-management privilege-escalation guards
(`app/api/admin.py::_authorize_role_grant` / `_authorize_target_mutation`) and
the admin password reset (`POST /api/admin/users/{id}/reset-password`).

Regression coverage for issue #158: a `user.manage`-only actor must not be able
to (a) grant a role carrying more authority than they hold — most importantly
the system `admin` role — or (b) set an account's password at all: since #566
the reset never takes a typed value, and since the set-password links
(decisions §283) it clears the password and emails the owner a single-use link
— the admin never holds a credential. The pure
guard tests take lightweight stand-ins for the caller (`.roles` /
`.effective_permissions`) and Role rows; the endpoint tests run on `realdb`.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.api.admin import (
    _authorize_role_grant,
    _authorize_target_mutation,
)
from app.api.deps import ROLE_ADMIN, ROLE_AP_CLERK, ROLE_AP_MANAGER, ROLE_CFO
from app.api.permissions import (
    ALL_PERMISSIONS,
    PERM_PAYMENT_EXECUTE,
    PERM_USER_MANAGE,
    ROLE_DEFAULT_PERMISSIONS,
    effective_permissions,
)
from app.models.workflow import AuditLog
from tests.set_password_mail import ACCEPT_CURRENT


def _sys_role(name: str) -> SimpleNamespace:
    return SimpleNamespace(name=name, organization_id=None, permissions=None)


def _custom_role(perms: list[str], name: str = "Custom") -> SimpleNamespace:
    return SimpleNamespace(name=name, organization_id=uuid.uuid4(), permissions=perms)


def _caller(roles: list[SimpleNamespace]) -> SimpleNamespace:
    return SimpleNamespace(roles=roles, effective_permissions=effective_permissions(roles))


# --------------------------------------------------------------------------
# _authorize_role_grant
# --------------------------------------------------------------------------


def test_admin_caller_may_grant_admin():
    admin = _caller([_sys_role(ROLE_ADMIN)])
    _authorize_role_grant(admin, [_sys_role(ROLE_ADMIN)])  # no raise


def test_user_manage_only_caller_cannot_grant_admin():
    """The core exploit: a custom 'User Admin' role carrying ONLY user.manage
    tries to grant the system admin role."""
    caller = _caller([_custom_role([PERM_USER_MANAGE], name="UserAdmin")])
    with pytest.raises(HTTPException) as exc:
        _authorize_role_grant(caller, [_sys_role(ROLE_ADMIN)])
    assert exc.value.status_code == 403


def test_full_catalog_non_admin_still_cannot_grant_admin():
    """Even a caller holding every *catalog* permission can't grant the admin
    system role — admin carries non-catalog superuser authority the subset
    check can't see."""
    caller = _caller([_custom_role(list(ALL_PERMISSIONS), name="Superuser")])
    assert caller.effective_permissions == frozenset(ALL_PERMISSIONS)
    with pytest.raises(HTTPException) as exc:
        _authorize_role_grant(caller, [_sys_role(ROLE_ADMIN)])
    assert exc.value.status_code == 403


def test_cannot_grant_permission_not_held():
    caller = _caller([_custom_role([PERM_USER_MANAGE], name="UserAdmin")])
    target = _custom_role([PERM_PAYMENT_EXECUTE], name="Payer")
    with pytest.raises(HTTPException) as exc:
        _authorize_role_grant(caller, [target])
    assert exc.value.status_code == 403


def test_can_grant_subset_role():
    """A caller may hand out a role whose catalog permissions are a subset of
    their own (and which isn't the admin system role)."""
    caller = _caller([_custom_role([PERM_USER_MANAGE], name="UserAdmin")])
    # ap_clerk confers no catalog permission — the empty set is a subset of any.
    _authorize_role_grant(caller, [_sys_role(ROLE_AP_CLERK)])
    # A custom role granting the same permission the caller holds is fine too.
    _authorize_role_grant(caller, [_custom_role([PERM_USER_MANAGE])])


def test_admin_caller_may_grant_any_role():
    admin = _caller([_sys_role(ROLE_ADMIN)])
    assert admin.effective_permissions == ROLE_DEFAULT_PERMISSIONS[ROLE_ADMIN]
    _authorize_role_grant(admin, [_custom_role([PERM_PAYMENT_EXECUTE])])  # no raise


def test_grant_guard_falls_back_when_effective_permissions_missing():
    """The guard recomputes from .roles if the caller has no cached
    effective_permissions attribute (defensive)."""
    caller = SimpleNamespace(roles=[_custom_role([PERM_USER_MANAGE], name="UserAdmin")])
    with pytest.raises(HTTPException):
        _authorize_role_grant(caller, [_sys_role(ROLE_ADMIN)])


# Name-gated system roles (decisions §661): `cfo` and `ap_manager` carry powers
# by role NAME (`RUN_APPROVE_ROLES`, the review CFO gate, exception decisions)
# that the catalog subset check cannot see, so they are admin-only to grant.


@pytest.mark.parametrize("role", [ROLE_CFO, ROLE_AP_MANAGER])
def test_full_catalog_non_admin_cannot_grant_a_name_gated_role(role):
    """A custom role holding user.manage AND every catalog permission still
    cannot hand out `cfo` / `ap_manager` — to itself or anyone."""
    caller = _caller([_custom_role(list(ALL_PERMISSIONS), name="Everything")])
    with pytest.raises(HTTPException) as exc:
        _authorize_role_grant(caller, [_sys_role(role)])
    assert exc.value.status_code == 403
    assert role in exc.value.detail


@pytest.mark.parametrize("role", [ROLE_CFO, ROLE_AP_MANAGER])
def test_holder_of_a_name_gated_role_still_cannot_grant_it(role):
    """Holding the role yourself is not enough — only an admin grants it."""
    caller = _caller([_sys_role(role), _custom_role([PERM_USER_MANAGE], name="UserAdmin")])
    with pytest.raises(HTTPException) as exc:
        _authorize_role_grant(caller, [_sys_role(role)])
    assert exc.value.status_code == 403


@pytest.mark.parametrize("role", [ROLE_CFO, ROLE_AP_MANAGER])
def test_admin_may_grant_a_name_gated_role(role):
    _authorize_role_grant(_caller([_sys_role(ROLE_ADMIN)]), [_sys_role(role)])


def test_custom_role_named_like_a_system_role_is_not_treated_as_one():
    """Only the SYSTEM row (organization_id None) carries name-gated power."""
    caller = _caller([_custom_role([PERM_USER_MANAGE], name="UserAdmin")])
    _authorize_role_grant(caller, [_custom_role([], name=ROLE_CFO)])


# --------------------------------------------------------------------------
# Issue #566 — the admin password reset is a dedicated action, never an
# admin-typed value via PATCH. Since decisions §283 it clears the password and
# emails the owner a single-use set-password link instead of a generated temp.
# The typed path let the admin permanently know the password, never forced a
# change, and — because the Edit form carried the field — let a browser
# autofill the admin's own saved password into it, so saving an unrelated edit
# silently reset the target's credential. Issue #160's forced logout rides
# along on the new endpoint.
# --------------------------------------------------------------------------


async def _throwaway_clerk(client, headers: dict | None = None) -> str:
    """A disposable ap_clerk — a password-mutating test must never touch one of
    the seeded role users, whose control-plane rows persist across the slot."""
    created = await client.post(
        "/api/admin/users",
        json={
            "email": f"reset-{uuid.uuid4().hex[:8]}@acme.test",
            "full_name": "Reset Target",
            "role_names": ["ap_clerk"],
        },
        headers=headers or {},
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


async def _stored_user(realdb, user_id):
    from app.models.user import User

    async with realdb.control_sessionmaker()() as s:
        return (
            await s.execute(select(User).where(User.id == uuid.UUID(str(user_id))))
        ).scalar_one()


@pytest.mark.asyncio
async def test_patch_with_a_password_is_refused_and_changes_nothing(realdb, monkeypatch):
    """Removed, not ignored: a client still sending `password` must learn the
    reset did not happen (coded 422), and nothing on the row may move — not the
    hash, not the name riding in the same body, and no session is revoked."""
    calls: list = []

    async def _fake_revoke(user_id):
        calls.append(user_id)
        return []

    monkeypatch.setattr("app.api.admin.revoke_user_sessions", _fake_revoke)

    async def _fake_revoke_membership(user_id, _organization_id):
        # Either scope counts: a workspace-scoped revocation (#614 Phase 2)
        # is still a revocation.
        return await _fake_revoke(user_id)

    monkeypatch.setattr("app.api.admin.revoke_membership_sessions", _fake_revoke_membership)

    async with realdb.client(key="a", role="admin") as c:
        target_id = await _throwaway_clerk(c)
        try:
            before = await _stored_user(realdb, target_id)
            resp = await c.patch(
                f"/api/admin/users/{target_id}",
                json={"full_name": "Should Not Apply", "password": "AdminTyped123"},
            )
            assert resp.status_code == 422, resp.text
            assert resp.json()["detail"]["code"] == "admin_password_field_removed"
            assert "AdminTyped123" not in resp.text

            after = await _stored_user(realdb, target_id)
            assert after.hashed_password == before.hashed_password
            assert after.full_name == "Reset Target"
            assert calls == []
        finally:
            await c.delete(f"/api/admin/users/{target_id}")


def test_update_user_request_schema_no_longer_publishes_password():
    """The field survives only so the handler can refuse it — it must not be
    advertised as part of the request contract."""
    from app.schemas.admin import UpdateUserRequest

    assert "password" not in UpdateUserRequest.model_json_schema()["properties"]


async def _give_password(realdb, user_id, password: str) -> None:
    from app.models.user import User
    from app.utils.passwords import hash_password

    async with realdb.control_sessionmaker()() as s:
        row = (await s.execute(select(User).where(User.id == uuid.UUID(str(user_id))))).scalar_one()
        row.hashed_password = await hash_password(password)
        # A person with a password of their own has used the account: their
        # membership is joined (#614 Phase 3 marks it on the first signed-in
        # request), so a reset resets rather than re-sending an invite link.
        from sqlalchemy import update as sa_update

        from app.models.membership import Membership

        await s.execute(
            sa_update(Membership)
            .where(Membership.user_id == row.id, Membership.accepted_at.is_(None))
            .values(accepted_at=func.now(), invite_expires_at=None)
        )
        await s.commit()


async def _reset_rows(realdb, target_id):
    async with realdb.sessionmaker("a")() as s:
        return (
            (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.action == "user.password_reset",
                        AuditLog.entity_id == uuid.UUID(str(target_id)),
                    )
                )
            )
            .scalars()
            .all()
        )


@pytest.mark.asyncio
async def test_admin_reset_clears_the_password_mails_a_link_and_revokes(realdb, monkeypatch):
    """The whole contract: the old password dies at once, no credential is on
    the response, the owner is mailed a single-use link to the plain reset page,
    every session of the target is revoked, and a PII-free audit row."""
    from tests.set_password_mail import capture_outbox, link_mode, link_token

    calls: list = []

    async def _fake_revoke(user_id):
        calls.append(user_id)
        return ["jti-1"]

    monkeypatch.setattr("app.api.admin.revoke_user_sessions", _fake_revoke)

    async with realdb.client(key="a", role="admin") as c:
        target_id = await _throwaway_clerk(c)
        try:
            await _give_password(realdb, target_id, "Previously-Set9")
            sent = capture_outbox(monkeypatch)

            resp = await c.post(f"/api/admin/users/{target_id}/reset-password")
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["id"] == target_id
            assert "temporary_password" not in body
            assert body["set_password_link_expires_at"]
            assert body["sessions_revoked"] is True

            stored = await _stored_user(realdb, target_id)
            assert stored.hashed_password is None
            assert stored.must_change_password is False
            assert calls == [uuid.UUID(target_id)]

            assert len(sent) == 1
            assert sent[0].to == stored.email
            token = link_token(sent[0])
            assert link_mode(sent[0]) is None  # "set a new password" copy
            assert token not in resp.text

            (row,) = await _reset_rows(realdb, target_id)
            assert row.actor_id == realdb.info("a").users["admin"]
            assert row.details == {
                "changed_fields": ["password"],
                "delivery": "set_password_link",
                "sessions_revoked": 1,
            }
            assert token not in str(row.details)
        finally:
            await c.delete(f"/api/admin/users/{target_id}")


@pytest.fixture
def session_redis(monkeypatch):
    """A role change ends the membership's sessions (#614 Phase 2), which
    reads each session's metadata: the zset + hash stand-in, not the
    key/value-only autouse stub."""
    from tests.test_session_management import FakeRedis

    fake = FakeRedis()

    async def _get_redis():
        return fake

    monkeypatch.setattr("app.redis.get_redis", _get_redis)
    return fake


@pytest.mark.asyncio
async def test_admin_reset_link_sets_a_new_password_and_the_old_one_is_dead(realdb, monkeypatch):
    """End to end through the real login: the old password stops working at
    the reset, the link sets the owner's own password once, and they sign in
    with no forced change."""
    from tests.set_password_mail import capture_outbox, link_token
    from tests.test_session_management import FakeRedis

    fake = FakeRedis()

    async def _get_redis():
        return fake

    monkeypatch.setattr("app.redis.get_redis", _get_redis)

    async with realdb.client(key="a", role="admin") as c:
        target_id = await _throwaway_clerk(c)
        await _give_password(realdb, target_id, "Previously-Set9")
        email = (await _stored_user(realdb, target_id)).email
        sent = capture_outbox(monkeypatch)
        reset = await c.post(f"/api/admin/users/{target_id}/reset-password")
        assert reset.status_code == 200, reset.text
    token = link_token(sent[0])

    try:
        async with realdb.client(key="a", role=None) as anon:
            stale = await anon.post(
                "/api/auth/login", json={"email": email, "password": "Previously-Set9"}
            )
            assert stale.status_code == 401

            done = await anon.post(
                "/api/auth/reset-password",
                json={"token": token, "new_password": "OwnerChosen-Pass9", **ACCEPT_CURRENT},
            )
            assert done.status_code == 200, done.text
            replay = await anon.post(
                "/api/auth/reset-password",
                json={"token": token, "new_password": "Another-Chosen9"},
            )
            assert replay.status_code == 400

            fresh = await anon.post(
                "/api/auth/login", json={"email": email, "password": "OwnerChosen-Pass9"}
            )
            assert fresh.status_code == 200, fresh.text
            assert fresh.json()["must_change_password"] is False
    finally:
        async with realdb.client(key="a", role="admin") as c:
            await c.delete(f"/api/admin/users/{target_id}")


@pytest.mark.asyncio
async def test_admin_reset_supersedes_earlier_links_and_a_redemption_kills_siblings(
    realdb, monkeypatch
):
    """No link outlives the password it was for: a reset kills the unused
    invite link, and redeeming one link kills every other outstanding one."""
    from app.services import password_reset
    from tests.set_password_mail import capture_outbox, link_token

    sent = capture_outbox(monkeypatch)
    async with realdb.client(key="a", role="admin") as c:
        target_id = await _throwaway_clerk(c)
        try:
            invite_token = link_token(sent[0])
            reset = await c.post(f"/api/admin/users/{target_id}/reset-password")
            assert reset.status_code == 200, reset.text
            reset_token = link_token(sent[1])
            sibling = await password_reset.issue_reset_token(uuid.UUID(target_id))

            async with realdb.client(key="a", role=None) as anon:
                stale = await anon.post(
                    "/api/auth/reset-password",
                    json={"token": invite_token, "new_password": "Stale-Link-Pass9"},
                )
                assert stale.status_code == 400
                done = await anon.post(
                    "/api/auth/reset-password",
                    json={
                        "token": reset_token,
                        "new_password": "Fresh-Link-Pass9",
                        **ACCEPT_CURRENT,
                    },
                )
                assert done.status_code == 200, done.text
                gone = await anon.post("/api/auth/reset-password/check", json={"token": sibling})
                assert gone.status_code == 400
        finally:
            await c.delete(f"/api/admin/users/{target_id}")


@pytest.mark.asyncio
async def test_admin_reset_survives_a_failed_session_revoke(realdb, monkeypatch):
    """The password is already cleared and the link already mailed when the
    revoke runs — so a Redis failure there must not become a 500 that hides a
    reset that happened. It is reported instead."""

    async def _broken_revoke(user_id):
        raise ConnectionError("redis unreachable")

    monkeypatch.setattr("app.api.admin.revoke_user_sessions", _broken_revoke)

    async with realdb.client(key="a", role="admin") as c:
        target_id = await _throwaway_clerk(c)
        try:
            await _give_password(realdb, target_id, "Previously-Set9")
            resp = await c.post(f"/api/admin/users/{target_id}/reset-password")
            assert resp.status_code == 200, resp.text
            assert resp.json()["sessions_revoked"] is False

            (row,) = await _reset_rows(realdb, target_id)
            assert row.details["sessions_revoked"] is None
        finally:
            # DELETE revokes sessions too — give cleanup a working one. (Not
            # `monkeypatch.undo()`: that would also undo the autouse Redis stub.)
            async def _ok_revoke(user_id):
                return []

            monkeypatch.setattr("app.api.admin.revoke_user_sessions", _ok_revoke)
            await c.delete(f"/api/admin/users/{target_id}")


@pytest.mark.asyncio
async def test_admin_reset_email_failure_changes_nothing(realdb, monkeypatch):
    """The email is the link's only channel: a failed send is a 502, the old
    password keeps working, no session is revoked and nothing is audited."""
    from app.utils.passwords import verify_password
    from tests.set_password_mail import capture_outbox

    calls: list = []

    async def _fake_revoke(user_id):
        calls.append(user_id)
        return []

    monkeypatch.setattr("app.api.admin.revoke_user_sessions", _fake_revoke)

    async with realdb.client(key="a", role="admin") as c:
        target_id = await _throwaway_clerk(c)
        try:
            await _give_password(realdb, target_id, "Previously-Set9")
            capture_outbox(monkeypatch, fail=True)
            resp = await c.post(f"/api/admin/users/{target_id}/reset-password")
            assert resp.status_code == 502, resp.text
            assert resp.json()["detail"]["code"] == "set_password_email_failed"

            stored = await _stored_user(realdb, target_id)
            assert await verify_password("Previously-Set9", stored.hashed_password)
            assert calls == []
            assert await _reset_rows(realdb, target_id) == []
        finally:
            capture_outbox(monkeypatch)
            await c.delete(f"/api/admin/users/{target_id}")


@pytest.mark.asyncio
async def test_admin_reset_without_a_tenant_url_changes_nothing(realdb, monkeypatch):
    from app.config import settings as cfg
    from app.utils.passwords import verify_password
    from tests.set_password_mail import capture_outbox

    async with realdb.client(key="a", role="admin") as c:
        target_id = await _throwaway_clerk(c)
        try:
            await _give_password(realdb, target_id, "Previously-Set9")
            sent = capture_outbox(monkeypatch)
            monkeypatch.setattr(cfg, "tenant_url_template", "", raising=True)
            resp = await c.post(f"/api/admin/users/{target_id}/reset-password")
            assert resp.status_code == 503, resp.text
            assert resp.json()["detail"]["code"] == "set_password_link_unavailable"
            assert sent == []
            stored = await _stored_user(realdb, target_id)
            assert await verify_password("Previously-Set9", stored.hashed_password)
        finally:
            await c.delete(f"/api/admin/users/{target_id}")


@pytest.mark.asyncio
async def test_admin_reset_refuses_own_account(realdb, monkeypatch):
    calls: list = []

    async def _fake_revoke(user_id):
        calls.append(user_id)
        return []

    monkeypatch.setattr("app.api.admin.revoke_user_sessions", _fake_revoke)
    admin_id = realdb.info("a").users["admin"]
    before = (await _stored_user(realdb, admin_id)).hashed_password
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(f"/api/admin/users/{admin_id}/reset-password")
    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"]["code"] == "admin_password_reset_self"
    assert (await _stored_user(realdb, admin_id)).hashed_password == before
    assert calls == []


@pytest.mark.asyncio
async def test_admin_reset_is_org_scoped_and_needs_user_manage(realdb, monkeypatch):
    calls: list = []

    async def _fake_revoke(user_id):
        calls.append(user_id)
        return []

    monkeypatch.setattr("app.api.admin.revoke_user_sessions", _fake_revoke)
    foreign_id = realdb.info("b").users["ap_clerk"]
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(f"/api/admin/users/{foreign_id}/reset-password")
        assert resp.status_code == 404, resp.text

        clerk = {"Authorization": f"Bearer {realdb.token('a', 'ap_clerk')}"}
        target = realdb.info("a").users["ap_manager"]
        resp = await c.post(f"/api/admin/users/{target}/reset-password", headers=clerk)
        assert resp.status_code == 403, resp.text
    assert calls == []


# --------------------------------------------------------------------------
# #566 — the SOX trail must name only fields whose value actually changed.
# The Edit form sends every field on every save; recording a field because the
# body carried it logged changes that never happened.
# --------------------------------------------------------------------------


async def _user_updated_rows(realdb, target_id):
    async with realdb.sessionmaker("a")() as s:
        return (
            (
                await s.execute(
                    select(AuditLog)
                    .where(
                        AuditLog.action == "user.updated",
                        AuditLog.entity_id == uuid.UUID(str(target_id)),
                    )
                    .order_by(AuditLog.created_at)
                )
            )
            .scalars()
            .all()
        )


@pytest.mark.asyncio
async def test_resubmitting_unchanged_fields_records_no_change(realdb):
    """The Edit modal's save with nothing edited: every field resent at its
    current value is not a change and writes no audit row."""
    async with realdb.client(key="a", role="admin") as c:
        target_id = await _throwaway_clerk(c)
        try:
            current = await _stored_user(realdb, target_id)
            resp = await c.patch(
                f"/api/admin/users/{target_id}",
                json={
                    "full_name": current.full_name,
                    "email": current.email.upper(),  # same identity, different case
                    "is_active": True,
                    "role_names": ["ap_clerk"],
                },
            )
            assert resp.status_code == 200, resp.text
            assert await _user_updated_rows(realdb, target_id) == []
        finally:
            await c.delete(f"/api/admin/users/{target_id}")


@pytest.mark.asyncio
async def test_a_rename_by_an_admin_stamps_the_change_and_ends_the_links_mailed_before_it(realdb):
    """`users.email_changed_at` is what refuses an approve / reject link minted
    before a change of address (decisions §952). An administrator's rename of
    another member sets it as the person's own change does (decisions §973);
    the same address resent, in any case, sets nothing."""
    from datetime import UTC, datetime

    from app.api.email_actions import _load_reviewer
    from app.services.email_action_token import build_action_token, verify_action_token

    org_id = realdb.info("a").org_id

    def _minted(at: float):
        token = build_action_token(
            tenant_slug="x",
            invoice_id=uuid.uuid4(),
            actor_id=uuid.UUID(target_id),
            action="approve",
            facts="f",
            signing_key="k",
            ttl_hours=72,
            now=at,
        )
        return verify_action_token(token, "k")

    async with realdb.client(key="a", role="admin") as c:
        target_id = await _throwaway_clerk(c)
        try:
            current = await _stored_user(realdb, target_id)
            assert current.email_changed_at is None
            resent = await c.patch(
                f"/api/admin/users/{target_id}", json={"email": current.email.upper()}
            )
            assert resent.status_code == 200, resent.text
            assert (await _stored_user(realdb, target_id)).email_changed_at is None

            asked = datetime.now(UTC)
            new_email = f"moved-{uuid.uuid4().hex[:8]}@acme.test"
            resp = await c.patch(f"/api/admin/users/{target_id}", json={"email": new_email})
            assert resp.status_code == 200, resp.text
            after = await _stored_user(realdb, target_id)
            assert after.email == new_email
            assert after.email_changed_at is not None and after.email_changed_at >= asked

            at = after.email_changed_at.timestamp()
            async with realdb.control_sessionmaker()() as s:
                assert await _load_reviewer(s, _minted(at - 60), org_id) is None
                assert await _load_reviewer(s, _minted(at + 60), org_id) is not None
        finally:
            await c.delete(f"/api/admin/users/{target_id}")


@pytest.mark.asyncio
async def test_an_admin_changing_their_own_address_is_sent_to_their_profile(realdb):
    """Nobody moves their OWN address through the admin route: it asks the new
    mailbox nothing. The coded 409 points at the profile's confirmed change
    (decisions §952, §973), before the address is looked up, and nothing is
    written. Saving the form with the address untouched still works."""
    admin_id = realdb.info("a").users["admin"]
    current = await _stored_user(realdb, admin_id)
    async with realdb.client(key="a", role="admin") as c:
        for address in (
            f"mine-{uuid.uuid4().hex[:8]}@acme.test",
            realdb.email("b", "admin"),  # held elsewhere: the same answer
        ):
            resp = await c.patch(f"/api/admin/users/{admin_id}", json={"email": address})
            assert resp.status_code == 409, resp.text
            assert resp.json()["detail"]["code"] == "own_email_change_elsewhere"
        untouched = await c.patch(
            f"/api/admin/users/{admin_id}", json={"email": current.email.upper()}
        )
        assert untouched.status_code == 200, untouched.text
    after = await _stored_user(realdb, admin_id)
    assert after.email == current.email
    assert after.email_changed_at == current.email_changed_at


@pytest.mark.asyncio
async def test_full_form_save_records_only_the_field_that_differs(realdb):
    async with realdb.client(key="a", role="admin") as c:
        target_id = await _throwaway_clerk(c)
        try:
            current = await _stored_user(realdb, target_id)
            resp = await c.patch(
                f"/api/admin/users/{target_id}",
                json={
                    "full_name": "Actually Renamed",
                    "email": current.email,
                    "is_active": True,
                    "role_names": ["ap_clerk"],
                },
            )
            assert resp.status_code == 200, resp.text
            rows = await _user_updated_rows(realdb, target_id)
            assert len(rows) == 1
            assert rows[0].details["changed_fields"] == ["full_name"]
        finally:
            await c.delete(f"/api/admin/users/{target_id}")


@pytest.mark.asyncio
async def test_admin_update_user_other_field_change_does_not_revoke(realdb, monkeypatch):
    """A plain field edit (no role change, no deactivation, no password reset)
    must not force-logout the target — only the sensitive branches should."""
    calls: list = []

    async def _fake_revoke(user_id):
        calls.append(user_id)
        return []

    monkeypatch.setattr("app.api.admin.revoke_user_sessions", _fake_revoke)

    async def _fake_revoke_membership(user_id, _organization_id):
        # Either scope counts: a workspace-scoped revocation (#614 Phase 2)
        # is still a revocation.
        return await _fake_revoke(user_id)

    monkeypatch.setattr("app.api.admin.revoke_membership_sessions", _fake_revoke_membership)

    target_id = realdb.info("a").users["ap_clerk"]
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.patch(
            f"/api/admin/users/{target_id}",
            json={"full_name": "Renamed Clerk"},
        )
    assert resp.status_code == 200
    assert calls == []


# --------------------------------------------------------------------------
# Issue #161 — no audit trail for admin user/role mutations. Role grants,
# permission edits, password resets, and user deletions were invisible in the
# SOX trail, compounding the privilege-escalation exposure #158 already
# guards against: a takeover left zero trace in AuditLog.
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_admin_update_user_noop_writes_no_audit_row(realdb):
    """An empty PATCH (nothing actually changed) must not write a spurious
    audit row — only a real change should."""
    target_id = realdb.info("a").users["ap_clerk"]
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.patch(f"/api/admin/users/{target_id}", json={})
    assert resp.status_code == 200

    tmk = realdb.sessionmaker("a")
    async with tmk() as s:
        rows = (
            (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.action == "user.updated", AuditLog.entity_id == target_id
                    )
                )
            )
            .scalars()
            .all()
        )
    assert rows == []


@pytest.mark.asyncio
@pytest.mark.parametrize("body_roles", [{"role_names": []}, {}])
async def test_admin_create_user_refuses_an_invite_with_no_role(realdb, body_roles):
    """A role-less account signs in to a workspace where every page refuses
    it. The invite form requires a role; the API holds the same rule, with a
    coded 422, before anything is created or mailed."""
    from app.models.user import User

    email = f"no-role-{uuid.uuid4().hex[:8]}@acme.test"
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/admin/users", json={"email": email, "full_name": "No Role", **body_roles}
        )
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "user_roles_required"
    async with realdb.control_sessionmaker()() as s:
        found = (await s.execute(select(User).where(User.email == email))).scalar_one_or_none()
    assert found is None


@pytest.mark.asyncio
async def test_admin_create_user_refuses_role_names_that_are_no_role(realdb):
    """Names that resolve to none of this workspace's roles grant no role:
    refused like an empty list, not created role-less."""
    from app.models.user import User

    email = f"no-role-{uuid.uuid4().hex[:8]}@acme.test"
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/admin/users",
            json={"email": email, "full_name": "No Role", "role_names": ["no_such_role"]},
        )
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "user_roles_required"
    async with realdb.control_sessionmaker()() as s:
        found = (await s.execute(select(User).where(User.email == email))).scalar_one_or_none()
    assert found is None


@pytest.mark.asyncio
@pytest.mark.parametrize("role_names", [[], ["no_such_role"]])
async def test_admin_update_user_refuses_removing_every_role(realdb, role_names):
    """The edit is held to the invite's rule: a member left with no role
    signs in to a workspace where every page refuses them. Coded 422, and
    the roles they held are untouched."""
    target_id = realdb.info("a").users["ap_clerk"]
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.patch(f"/api/admin/users/{target_id}", json={"role_names": role_names})
        assert resp.status_code == 422, resp.text
        assert resp.json()["detail"]["code"] == "user_roles_required"
        roster = (await c.get("/api/admin/users", params={"page_size": 100})).json()
    row = next(u for u in roster["items"] if u["id"] == str(target_id))
    assert [r["name"] for r in row["roles"]] == ["ap_clerk"]


@pytest.mark.asyncio
async def test_admin_create_user_audits_role_names(realdb):
    # Control-plane Users aren't truncated between tests (only tenant tables
    # are) — a unique email avoids colliding with a leftover row from a prior
    # run, and the test deletes what it creates.
    email = f"new-hire-{uuid.uuid4().hex[:8]}@acme.test"
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/admin/users",
            json={"email": email, "full_name": "New Hire", "role_names": ["ap_clerk"]},
        )
        assert resp.status_code == 201
        new_id = resp.json()["id"]
        try:
            tmk = realdb.sessionmaker("a")
            async with tmk() as s:
                row = (
                    await s.execute(
                        select(AuditLog).where(
                            AuditLog.action == "user.invited",
                            AuditLog.entity_id == uuid.UUID(new_id),
                        )
                    )
                ).scalar_one()
            assert row.details["role_names"] == ["ap_clerk"]
        finally:
            await c.delete(f"/api/admin/users/{new_id}")


@pytest.mark.asyncio
async def test_admin_update_user_audits_changed_fields(realdb):
    """A rename is an ordinary field change — no forced logout, but it must
    still land as a PII-free audit row. `is_active: true` on an already-active
    account rides along unchanged and must NOT be named (#566)."""
    target_id = realdb.info("a").users["ap_clerk"]
    # Unique per run: the seeded clerk's control-plane row persists across the
    # slot, so a fixed name would be a no-op rename on the second run.
    new_name = f"Renamed Clerk {uuid.uuid4().hex[:6]}"
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.patch(
            f"/api/admin/users/{target_id}",
            json={"full_name": new_name, "is_active": True},
        )
    assert resp.status_code == 200

    tmk = realdb.sessionmaker("a")
    async with tmk() as s:
        rows = (
            (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.action == "user.updated", AuditLog.entity_id == target_id
                    )
                )
            )
            .scalars()
            .all()
        )
    assert rows
    details = rows[-1].details
    assert details["changed_fields"] == ["full_name"]
    # PII-free: no full_name value leaks into the audit trail.
    assert new_name not in str(details)
    assert details["is_active"] is None
    assert details["role_names"] is None


@pytest.mark.asyncio
async def test_admin_delete_user_audits(realdb):
    email = f"to-delete-{uuid.uuid4().hex[:8]}@acme.test"
    async with realdb.client(key="a", role="admin") as c:
        created = await c.post(
            "/api/admin/users",
            json={"email": email, "full_name": "To Delete", "role_names": ["ap_clerk"]},
        )
        target_id = created.json()["id"]
        resp = await c.delete(f"/api/admin/users/{target_id}")
    assert resp.status_code == 204

    tmk = realdb.sessionmaker("a")
    async with tmk() as s:
        row = (
            await s.execute(
                select(AuditLog).where(
                    AuditLog.action == "user.deleted",
                    AuditLog.entity_id == uuid.UUID(target_id),
                )
            )
        ).scalar_one()
    assert row.actor_id == realdb.info("a").users["admin"]


@pytest.mark.asyncio
async def test_admin_role_crud_audits(realdb):
    role_name = f"Custom Auditor {uuid.uuid4().hex[:8]}"
    async with realdb.client(key="a", role="admin") as c:
        created = await c.post(
            "/api/admin/roles",
            json={"name": role_name, "description": "d1", "permissions": []},
        )
        assert created.status_code == 201
        role_id = created.json()["id"]

        updated = await c.patch(
            f"/api/admin/roles/{role_id}",
            json={"description": "d2"},
        )
        assert updated.status_code == 200

        deleted = await c.delete(f"/api/admin/roles/{role_id}")
        assert deleted.status_code == 204

    tmk = realdb.sessionmaker("a")
    async with tmk() as s:
        rows = (
            (
                await s.execute(
                    select(AuditLog)
                    .where(AuditLog.entity_id == uuid.UUID(role_id))
                    .order_by(AuditLog.created_at)
                )
            )
            .scalars()
            .all()
        )
    actions = [r.action for r in rows]
    assert actions == ["role.created", "role.updated", "role.deleted"]
    assert rows[1].details["changed_fields"] == ["description"]
    assert rows[2].details["name"] == role_name


@pytest.mark.asyncio
async def test_role_update_names_only_the_fields_that_differ(realdb):
    """The role editor resends description + permissions on every save; the
    trail names a field only when its value changed (#575), and a save that
    changes nothing writes no row at all. Permission ORDER is not a change."""
    role_name = f"Custom Diff {uuid.uuid4().hex[:8]}"
    perms = ["invoice.approve", "vendor.manage"]
    async with realdb.client(key="a", role="admin") as c:
        created = await c.post(
            "/api/admin/roles",
            json={"name": role_name, "description": "same", "permissions": perms},
        )
        assert created.status_code == 201, created.text
        role_id = created.json()["id"]
        try:
            # Full-form save, nothing changed (permissions re-sent reordered).
            noop = await c.patch(
                f"/api/admin/roles/{role_id}",
                json={"description": "same", "permissions": list(reversed(perms))},
            )
            assert noop.status_code == 200, noop.text
            # Full-form save, only the grants changed.
            grants = await c.patch(
                f"/api/admin/roles/{role_id}",
                json={"description": "same", "permissions": ["invoice.approve"]},
            )
            assert grants.status_code == 200, grants.text
        finally:
            await c.delete(f"/api/admin/roles/{role_id}")

    async with realdb.sessionmaker("a")() as s:
        rows = (
            (
                await s.execute(
                    select(AuditLog)
                    .where(
                        AuditLog.entity_id == uuid.UUID(role_id),
                        AuditLog.action == "role.updated",
                    )
                    .order_by(AuditLog.created_at)
                )
            )
            .scalars()
            .all()
        )
    assert [r.details["changed_fields"] for r in rows] == [["permissions"]]
    assert rows[0].details["permissions"] == ["invoice.approve"]


# --------------------------------------------------------------------------
# Standalone force-logout — `POST /api/admin/users/{id}/revoke-sessions`.
# Forced logout already rides along with a role change / password reset /
# deactivation, but incident response needs it on its own: keep the account,
# kill the sessions. Without this an admin has to deactivate-and-reactivate,
# locking the user out and recording a suspension that never happened.
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_admin_revoke_sessions_endpoint_forces_logout(realdb, monkeypatch):
    calls: list = []

    async def _fake_revoke(user_id, organization_id):
        # This workspace's sessions only (#614 Phase 2): the admin ends the
        # membership's sessions, never the account's sessions elsewhere.
        assert organization_id == realdb.info("a").org_id
        calls.append(user_id)
        return ["jti-1", "jti-2"]

    monkeypatch.setattr("app.api.admin.revoke_membership_sessions", _fake_revoke)

    target_id = realdb.info("a").users["ap_clerk"]
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(f"/api/admin/users/{target_id}/revoke-sessions")

    assert resp.status_code == 200
    assert resp.json() == {"revoked": 2}
    assert calls == [target_id]

    tmk = realdb.sessionmaker("a")
    async with tmk() as s:
        row = (
            await s.execute(
                select(AuditLog).where(
                    AuditLog.action == "user.sessions_revoked",
                    AuditLog.entity_id == target_id,
                )
            )
        ).scalar_one()
    assert row.actor_id == realdb.info("a").users["admin"]
    assert row.details == {"revoked": 2}


@pytest.mark.asyncio
async def test_admin_revoke_sessions_refuses_a_user_from_another_org(realdb, monkeypatch):
    """Org-scoped: tenant B's user is a 404 to tenant A's admin, and no
    revocation runs — otherwise the endpoint would be a cross-tenant kill switch."""
    calls: list = []

    async def _fake_revoke(user_id):
        calls.append(user_id)
        return []

    monkeypatch.setattr("app.api.admin.revoke_user_sessions", _fake_revoke)

    async def _fake_revoke_membership(user_id, _organization_id):
        # Either scope counts: a workspace-scoped revocation (#614 Phase 2)
        # is still a revocation.
        return await _fake_revoke(user_id)

    monkeypatch.setattr("app.api.admin.revoke_membership_sessions", _fake_revoke_membership)

    foreign_id = realdb.info("b").users["admin"]
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(f"/api/admin/users/{foreign_id}/revoke-sessions")

    assert resp.status_code == 404
    assert calls == []


@pytest.mark.asyncio
async def test_admin_revoke_sessions_requires_user_manage(realdb, monkeypatch):
    """Ending someone else's session is a user-administration action, not
    something any authenticated employee may do to a colleague."""
    calls: list = []

    async def _fake_revoke(user_id):
        calls.append(user_id)
        return []

    monkeypatch.setattr("app.api.admin.revoke_user_sessions", _fake_revoke)

    async def _fake_revoke_membership(user_id, _organization_id):
        # Either scope counts: a workspace-scoped revocation (#614 Phase 2)
        # is still a revocation.
        return await _fake_revoke(user_id)

    monkeypatch.setattr("app.api.admin.revoke_membership_sessions", _fake_revoke_membership)

    target_id = realdb.info("a").users["admin"]
    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.post(f"/api/admin/users/{target_id}/revoke-sessions")

    assert resp.status_code == 403
    assert calls == []


# --------------------------------------------------------------------------
# _authorize_target_mutation — the other half of the escalation guard.
#
# `_authorize_role_grant` stops a `user.manage` holder from handing OUT
# authority they don't hold. It never inspected the TARGET, so the same actor
# could reset an org admin's password (they choose the value, so the complexity
# check above is no obstacle), deactivate them, move their email, strip their
# roles, delete them, or force-log them out — every one of which is a takeover
# or lock-out of an account that outranks them.
# --------------------------------------------------------------------------


def _target(roles: list[SimpleNamespace]) -> SimpleNamespace:
    return SimpleNamespace(roles=roles)


def test_target_mutation_admin_caller_may_touch_an_admin():
    caller = _caller([_sys_role(ROLE_ADMIN)])
    _authorize_target_mutation(caller, _target([_sys_role(ROLE_ADMIN)]))  # no raise


def test_target_mutation_user_manage_only_caller_cannot_touch_an_admin():
    """The exploit: a custom 'User Admin' role carrying ONLY user.manage aims
    at the org admin's account."""
    caller = _caller([_custom_role([PERM_USER_MANAGE], name="UserAdmin")])
    with pytest.raises(HTTPException) as exc:
        _authorize_target_mutation(caller, _target([_sys_role(ROLE_ADMIN)]))
    assert exc.value.status_code == 403


def test_target_mutation_full_catalog_non_admin_still_cannot_touch_an_admin():
    """Holding every catalog permission is still not `admin` — the system role
    carries non-catalog authority the subset check can't see."""
    caller = _caller([_custom_role(list(ALL_PERMISSIONS), name="Everything")])
    with pytest.raises(HTTPException) as exc:
        _authorize_target_mutation(caller, _target([_sys_role(ROLE_ADMIN)]))
    assert exc.value.status_code == 403


def test_target_mutation_refuses_target_holding_a_permission_caller_lacks():
    """No admin role on either side — a user.manage-only caller still can't
    seize an account that can execute payments."""
    caller = _caller([_custom_role([PERM_USER_MANAGE], name="UserAdmin")])
    target = _target([_custom_role([PERM_USER_MANAGE, PERM_PAYMENT_EXECUTE], name="Payer")])
    with pytest.raises(HTTPException) as exc:
        _authorize_target_mutation(caller, target)
    assert exc.value.status_code == 403


def test_target_mutation_allows_a_strictly_lesser_target():
    caller = _caller([_custom_role([PERM_USER_MANAGE, PERM_PAYMENT_EXECUTE], name="Ops")])
    _authorize_target_mutation(caller, _target([_sys_role(ROLE_AP_CLERK)]))  # no raise


def test_target_mutation_allows_self():
    """A user is trivially a subset of themselves — editing your own account
    must not be blocked by the guard."""
    roles = [_custom_role([PERM_USER_MANAGE], name="UserAdmin")]
    caller = _caller(roles)
    _authorize_target_mutation(caller, _target(roles))


@pytest.mark.parametrize("role", [ROLE_CFO, ROLE_AP_MANAGER])
def test_target_mutation_full_catalog_non_admin_cannot_touch_a_name_gated_holder(role):
    """A CFO's account IS the CFO sign-off: a non-admin holding every catalog
    permission still cannot reset, deactivate, re-email or strip it."""
    caller = _caller([_custom_role(list(ALL_PERMISSIONS), name="Everything")])
    with pytest.raises(HTTPException) as exc:
        _authorize_target_mutation(caller, _target([_sys_role(role)]))
    assert exc.value.status_code == 403
    assert role in exc.value.detail


def test_target_mutation_peer_cfo_cannot_touch_another_cfo():
    caller = _caller([_sys_role(ROLE_CFO), _custom_role([PERM_USER_MANAGE], name="UserAdmin")])
    with pytest.raises(HTTPException):
        _authorize_target_mutation(caller, _target([_sys_role(ROLE_CFO)]))


def test_target_mutation_admin_may_touch_a_cfo():
    _authorize_target_mutation(_caller([_sys_role(ROLE_ADMIN)]), _target([_sys_role(ROLE_CFO)]))


def test_target_mutation_cfo_user_manager_may_act_on_self():
    """Self passes even when the caller holds a name-gated role."""
    roles = [_sys_role(ROLE_CFO), _custom_role([PERM_USER_MANAGE], name="UserAdmin")]
    caller = SimpleNamespace(
        id=uuid.uuid4(), roles=roles, effective_permissions=effective_permissions(roles)
    )
    _authorize_target_mutation(caller, SimpleNamespace(id=caller.id, roles=roles))


def test_target_mutation_falls_back_when_effective_permissions_missing():
    """Mirrors the grant guard: a caller object without the transient
    `effective_permissions` attribute is resolved from its roles instead."""
    caller = SimpleNamespace(roles=[_sys_role(ROLE_ADMIN)])
    _authorize_target_mutation(caller, _target([_sys_role(ROLE_ADMIN)]))


# --------------------------------------------------------------------------
# End-to-end: a `user.manage`-only principal against the real endpoints.
# --------------------------------------------------------------------------


async def _make_user_manage_principal(client, org_id):
    """Create a custom role granting ONLY user.manage + a user holding it.

    Returns (token, user_id, role_id) — the caller cleans both rows up.
    """
    from app.api.deps import create_access_token

    suffix = uuid.uuid4().hex[:8]
    role_resp = await client.post(
        "/api/admin/roles",
        json={"name": f"UserAdmin-{suffix}", "permissions": [PERM_USER_MANAGE]},
    )
    assert role_resp.status_code == 201, role_resp.text
    role_id = role_resp.json()["id"]

    user_resp = await client.post(
        "/api/admin/users",
        json={
            "email": f"useradmin-{suffix}@acme.test",
            "full_name": "User Admin",
            "role_names": [f"UserAdmin-{suffix}"],
        },
    )
    assert user_resp.status_code == 201, user_resp.text
    user_id = user_resp.json()["id"]
    return create_access_token(uuid.UUID(user_id), org_id), user_id, role_id


@pytest.mark.asyncio
async def test_user_manage_only_caller_cannot_reset_an_admins_password(realdb):
    """The headline takeover: reset the org admin's password, then steer the
    account. Must be 403, and the admin's stored hash must be untouched."""
    from app.models.user import User

    info = realdb.info("a")
    admin_id = info.users["admin"]
    async with realdb.client(key="a", role="admin") as c:
        token, actor_id, role_id = await _make_user_manage_principal(c, info.org_id)
        try:
            ctrl = realdb.control_sessionmaker()
            async with ctrl() as s:
                before = (
                    (await s.execute(select(User).where(User.id == admin_id)))
                    .scalar_one()
                    .hashed_password
                )

            resp = await c.post(
                f"/api/admin/users/{admin_id}/reset-password",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert resp.status_code == 403, resp.text

            async with ctrl() as s:
                after = (
                    (await s.execute(select(User).where(User.id == admin_id)))
                    .scalar_one()
                    .hashed_password
                )
            assert after == before
        finally:
            await c.delete(f"/api/admin/users/{actor_id}")
            await c.delete(f"/api/admin/roles/{role_id}")


@pytest.mark.asyncio
async def test_user_manage_only_caller_cannot_deactivate_or_delete_an_admin(realdb):
    info = realdb.info("a")
    admin_id = info.users["admin"]
    async with realdb.client(key="a", role="admin") as c:
        token, actor_id, role_id = await _make_user_manage_principal(c, info.org_id)
        auth = {"Authorization": f"Bearer {token}"}
        try:
            deactivate = await c.patch(
                f"/api/admin/users/{admin_id}", json={"is_active": False}, headers=auth
            )
            assert deactivate.status_code == 403, deactivate.text

            steal_email = await c.patch(
                f"/api/admin/users/{admin_id}",
                json={"email": f"attacker-{uuid.uuid4().hex[:6]}@evil.test"},
                headers=auth,
            )
            assert steal_email.status_code == 403, steal_email.text

            demote = await c.patch(
                f"/api/admin/users/{admin_id}", json={"role_names": []}, headers=auth
            )
            assert demote.status_code == 403, demote.text

            delete = await c.delete(f"/api/admin/users/{admin_id}", headers=auth)
            assert delete.status_code == 403, delete.text

            revoke = await c.post(
                f"/api/admin/users/{admin_id}/revoke-sessions", json={}, headers=auth
            )
            assert revoke.status_code == 403, revoke.text

            bulk = await c.post(
                "/api/admin/users/bulk-delete", json={"user_ids": [str(admin_id)]}, headers=auth
            )
            assert bulk.status_code == 200, bulk.text
            assert bulk.json()["deleted"] == []
            assert [f["reason"] for f in bulk.json()["failed"]] == ["forbidden"]
        finally:
            await c.delete(f"/api/admin/users/{actor_id}")
            await c.delete(f"/api/admin/roles/{role_id}")


@pytest.mark.asyncio
async def test_user_manage_only_caller_may_still_manage_a_lesser_user(realdb):
    """The guard must not break the legitimate use it was built for: a
    user.manage holder administering an ordinary clerk."""
    info = realdb.info("a")
    async with realdb.client(key="a", role="admin") as c:
        token, actor_id, role_id = await _make_user_manage_principal(c, info.org_id)
        auth = {"Authorization": f"Bearer {token}"}
        suffix = uuid.uuid4().hex[:8]
        created = await c.post(
            "/api/admin/users",
            json={
                "email": f"clerk-{suffix}@acme.test",
                "full_name": "A Clerk",
                "role_names": ["ap_clerk"],
            },
            headers=auth,
        )
        assert created.status_code == 201, created.text
        clerk_id = created.json()["id"]
        try:
            resp = await c.post(f"/api/admin/users/{clerk_id}/reset-password", headers=auth)
            assert resp.status_code == 200, resp.text
            assert resp.json()["set_password_link_expires_at"]
        finally:
            await c.delete(f"/api/admin/users/{clerk_id}")
            await c.delete(f"/api/admin/users/{actor_id}")
            await c.delete(f"/api/admin/roles/{role_id}")


@pytest.mark.asyncio
async def test_user_manage_only_caller_can_read_the_supporting_endpoints(realdb):
    """Persona-panel finding — `GET /admin/users`, `/admin/roles` and
    `/admin/permissions` were still `require_roles(ROLE_ADMIN)` even after the
    mutating `/admin/users` routes moved to `require_permission(user.manage)`,
    so a custom role holding ONLY user.manage could grant/manage users but
    couldn't SEE the roster or the role picker it needs to do it. All three
    are now `require_permission(PERM_USER_MANAGE)` (role CRUD itself —
    `POST`/`PATCH`/`DELETE /admin/roles` — deliberately was not moved)."""
    info = realdb.info("a")
    async with realdb.client(key="a", role="admin") as c:
        token, actor_id, role_id = await _make_user_manage_principal(c, info.org_id)
        auth = {"Authorization": f"Bearer {token}"}
        try:
            users_resp = await c.get("/api/admin/users", headers=auth)
            assert users_resp.status_code == 200, users_resp.text

            roles_resp = await c.get("/api/admin/roles", headers=auth)
            assert roles_resp.status_code == 200, roles_resp.text
            # The picker POST/PATCH /admin/users reads role_names from.
            assert any(r["name"] == "ap_clerk" for r in roles_resp.json())

            perms_resp = await c.get("/api/admin/permissions", headers=auth)
            assert perms_resp.status_code == 200, perms_resp.text
            assert any(p["key"] == PERM_USER_MANAGE for p in perms_resp.json())
        finally:
            await c.delete(f"/api/admin/users/{actor_id}")
            await c.delete(f"/api/admin/roles/{role_id}")


@pytest.mark.asyncio
async def test_user_manage_only_caller_can_create_update_delete_a_user(realdb):
    """The full lifecycle the permission is FOR: a custom role holding ONLY
    user.manage can create a lesser user, update it, and delete it — end to
    end through the real endpoints, not just the pure guard functions."""
    info = realdb.info("a")
    async with realdb.client(key="a", role="admin") as c:
        token, actor_id, role_id = await _make_user_manage_principal(c, info.org_id)
        auth = {"Authorization": f"Bearer {token}"}
        suffix = uuid.uuid4().hex[:8]
        try:
            created = await c.post(
                "/api/admin/users",
                json={
                    "email": f"lifecycle-{suffix}@acme.test",
                    "full_name": "Lifecycle Clerk",
                    "role_names": ["ap_clerk"],
                },
                headers=auth,
            )
            assert created.status_code == 201, created.text
            lesser_id = created.json()["id"]

            updated = await c.patch(
                f"/api/admin/users/{lesser_id}",
                json={"full_name": "Lifecycle Clerk Renamed"},
                headers=auth,
            )
            assert updated.status_code == 200, updated.text
            assert updated.json()["full_name"] == "Lifecycle Clerk Renamed"

            deleted = await c.delete(f"/api/admin/users/{lesser_id}", headers=auth)
            assert deleted.status_code == 204, deleted.text

            # Confirmed gone — a follow-up read via the admin client 404s.
            gone = await c.get("/api/admin/users", params={"search": f"lifecycle-{suffix}"})
            assert gone.json()["total"] == 0
        finally:
            await c.delete(f"/api/admin/users/{actor_id}")
            await c.delete(f"/api/admin/roles/{role_id}")


@pytest.mark.asyncio
async def test_without_user_manage_every_admin_users_route_is_refused(realdb):
    """The other half: a role that does NOT hold user.manage (a plain
    ap_clerk — none of the four system roles except admin default-hold it,
    see `ROLE_DEFAULT_PERMISSIONS`) is refused on every user.manage-gated
    route, including the three read endpoints this finding wired up."""
    info = realdb.info("a")
    auth = {"Authorization": f"Bearer {realdb.token('a', 'ap_clerk')}"}
    async with realdb.client(key="a", role="admin") as c:
        assert (await c.get("/api/admin/users", headers=auth)).status_code == 403
        assert (await c.get("/api/admin/roles", headers=auth)).status_code == 403
        assert (await c.get("/api/admin/permissions", headers=auth)).status_code == 403
        assert (
            await c.post(
                "/api/admin/users",
                json={"email": "nope@acme.test", "full_name": "Nope", "role_names": []},
                headers=auth,
            )
        ).status_code == 403
        admin_id = info.users["admin"]
        assert (
            await c.patch(f"/api/admin/users/{admin_id}", json={"full_name": "x"}, headers=auth)
        ).status_code == 403
        assert (await c.delete(f"/api/admin/users/{admin_id}", headers=auth)).status_code == 403
        # Role CRUD stays admin-only regardless — a user.manage grant (which
        # this clerk doesn't even hold) still wouldn't reach it.
        assert (
            await c.post(
                "/api/admin/roles", json={"name": f"nope-{uuid.uuid4().hex[:6]}"}, headers=auth
            )
        ).status_code == 403


# --------------------------------------------------------------------------
# Persona-panel finding #328 — the sole org admin could self-demote or
# self-deactivate with no recovery short of a DB fix. `_authorize_target_mutation`
# only stops a caller from touching someone ELSE's account with more authority
# than they hold; self-mutation always passed it. These pin the last-admin
# lockout guard end-to-end against the real endpoint.
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sole_admin_cannot_self_deactivate(realdb):
    info = realdb.info("a")
    admin_id = info.users["admin"]
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.patch(f"/api/admin/users/{admin_id}", json={"is_active": False})
        assert resp.status_code == 409, resp.text
        assert "last active admin" in resp.json()["detail"].lower()

        # Confirm nothing was mutated by the refused request.
        check = await c.get("/api/admin/users")
        me = next(u for u in check.json()["items"] if u["id"] == str(admin_id))
        assert me["is_active"] is True


@pytest.mark.asyncio
async def test_sole_admin_cannot_self_demote(realdb):
    info = realdb.info("a")
    admin_id = info.users["admin"]
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.patch(f"/api/admin/users/{admin_id}", json={"role_names": ["ap_clerk"]})
        assert resp.status_code == 409, resp.text
        assert "last active admin" in resp.json()["detail"].lower()

        check = await c.get("/api/admin/users")
        me = next(u for u in check.json()["items"] if u["id"] == str(admin_id))
        assert any(r["name"] == "admin" for r in me["roles"])


@pytest.mark.asyncio
async def test_sole_admin_cannot_self_demote_and_deactivate_together(realdb):
    """Both fields changed in one PATCH — still refused, and still nothing
    partially applied (the guard runs before any field is mutated)."""
    info = realdb.info("a")
    admin_id = info.users["admin"]
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.patch(
            f"/api/admin/users/{admin_id}",
            json={"role_names": ["ap_clerk"], "is_active": False},
        )
        assert resp.status_code == 409, resp.text

        check = await c.get("/api/admin/users")
        me = next(u for u in check.json()["items"] if u["id"] == str(admin_id))
        assert me["is_active"] is True
        assert any(r["name"] == "admin" for r in me["roles"])


@pytest.mark.asyncio
async def test_admin_can_self_demote_when_another_active_admin_exists(realdb, session_redis):
    """The guard only blocks the LAST admin — with a second active admin in
    place, self-demotion is a legitimate handoff and must succeed."""
    from app.api.deps import create_access_token

    info = realdb.info("a")
    admin_id = info.users["admin"]
    suffix = uuid.uuid4().hex[:8]
    async with realdb.client(key="a", role="admin") as c:
        second = await c.post(
            "/api/admin/users",
            json={
                "email": f"second-admin-{suffix}@acme.test",
                "full_name": "Second Admin",
                "role_names": ["admin"],
            },
        )
        assert second.status_code == 201, second.text
        second_id = second.json()["id"]
        second_auth = {
            "Authorization": f"Bearer {create_access_token(uuid.UUID(second_id), info.org_id)}"
        }
        try:
            demote = await c.patch(
                f"/api/admin/users/{admin_id}", json={"role_names": ["ap_clerk"]}
            )
            assert demote.status_code == 200, demote.text
            assert [r["name"] for r in demote.json()["roles"]] == ["ap_clerk"]
        finally:
            # Restore the seeded admin's role (via the second admin — the
            # original's token no longer clears an admin-gated route) so
            # later tests in this session see the fixture unchanged, then
            # remove the second admin this test created.
            restore = await c.patch(
                f"/api/admin/users/{admin_id}",
                json={"role_names": ["admin"]},
                headers=second_auth,
            )
            assert restore.status_code == 200, restore.text
            # As the restored original admin: the second admin deleting
            # itself is "Cannot delete yourself" (409), which this cleanup
            # used to send unchecked — leaking an active admin into org A and
            # silently defeating every later sole-admin test in the session.
            cleanup = await c.delete(f"/api/admin/users/{second_id}")
            assert cleanup.status_code == 204, cleanup.text


# --------------------------------------------------------------------------
# Persona-admin finding: who was deleted, and what a change was FROM. The
# `user.deleted` row used to carry only the bare id of a row that no longer
# exists, the bulk path wrote it after the commit (a failed write lost it while
# the delete stood), and `user.updated` recorded only the new role list.
# --------------------------------------------------------------------------


async def _audit_rows(realdb, action, entity_id):
    async with realdb.sessionmaker("a")() as s:
        return (
            (
                await s.execute(
                    select(AuditLog)
                    .where(
                        AuditLog.action == action,
                        AuditLog.entity_id == uuid.UUID(str(entity_id)),
                    )
                    .order_by(AuditLog.created_at)
                )
            )
            .scalars()
            .all()
        )


async def _user_exists(realdb, user_id) -> bool:
    from app.models.user import User

    async with realdb.control_sessionmaker()() as s:
        return await s.get(User, uuid.UUID(str(user_id))) is not None


async def _invite(c, *, roles):
    email = f"audit-{uuid.uuid4().hex[:8]}@acme.test"
    resp = await c.post(
        "/api/admin/users", json={"email": email, "full_name": "Audit Subject", "role_names": roles}
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"], email


@pytest.mark.asyncio
async def test_user_deleted_row_says_who_the_account_was(realdb):
    async with realdb.client(key="a", role="admin") as c:
        target_id, email = await _invite(c, roles=["ap_clerk"])
        assert (await c.delete(f"/api/admin/users/{target_id}")).status_code == 204

    (row,) = await _audit_rows(realdb, "user.deleted", target_id)
    assert row.details == {"email": email, "role_names": ["ap_clerk"], "was_active": True}


@pytest.mark.asyncio
async def test_a_delete_the_trail_cannot_record_is_not_made(realdb):
    """The record is written before the delete commits; a failed write refuses it."""

    async def _down(**_kwargs):
        raise RuntimeError("tenant DB unavailable")

    async with realdb.client(key="a", role="admin") as c:
        target_id, _ = await _invite(c, roles=["ap_clerk"])
        # Scoped patches, never `monkeypatch.undo()`: that would also undo the
        # autouse Redis stub, and the next request would reach a real client.
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr("app.api.admin.record_auth_audit_or_raise", _down)
            resp = await c.delete(f"/api/admin/users/{target_id}")
        assert resp.status_code == 503, resp.text
        assert await _user_exists(realdb, target_id)
        assert await _audit_rows(realdb, "user.deleted", target_id) == []
        assert (await c.delete(f"/api/admin/users/{target_id}")).status_code == 204


@pytest.mark.asyncio
async def test_bulk_delete_records_each_row_with_its_identity(realdb):
    async with realdb.client(key="a", role="admin") as c:
        first_id, first_email = await _invite(c, roles=["ap_clerk"])
        second_id, second_email = await _invite(c, roles=["ap_clerk"])
        resp = await c.post(
            "/api/admin/users/bulk-delete", json={"user_ids": [first_id, second_id]}
        )
    assert resp.status_code == 200, resp.text
    assert sorted(resp.json()["deleted"]) == sorted([first_id, second_id])

    (first,) = await _audit_rows(realdb, "user.deleted", first_id)
    (second,) = await _audit_rows(realdb, "user.deleted", second_id)
    assert first.details == {"email": first_email, "role_names": ["ap_clerk"], "was_active": True}
    assert second.details == {
        "email": second_email,
        "role_names": ["ap_clerk"],
        "was_active": True,
    }


@pytest.mark.asyncio
async def test_bulk_delete_keeps_a_row_whose_record_cannot_be_written(realdb):
    """Each row's delete and its record stand or fall together: a failed write
    undoes only that row's delete, and the rest of the batch still lands."""
    from app.services import audit_dispatch

    real_write = audit_dispatch.record_auth_audit_or_raise

    async with realdb.client(key="a", role="admin") as c:
        kept_id, _ = await _invite(c, roles=["ap_clerk"])
        gone_id, _ = await _invite(c, roles=["ap_clerk"])

        async def _fail_for_kept(**kwargs):
            if str(kwargs["entity_id"]) == kept_id:
                raise RuntimeError("tenant DB unavailable")
            await real_write(**kwargs)

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr("app.api.admin.record_auth_audit_or_raise", _fail_for_kept)
            resp = await c.post(
                "/api/admin/users/bulk-delete", json={"user_ids": [kept_id, gone_id]}
            )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["deleted"] == [gone_id]
        assert body["failed"] == [
            {"user_id": kept_id, "reason": "audit_unavailable", "references": None}
        ]
        assert await _user_exists(realdb, kept_id)
        assert not await _user_exists(realdb, gone_id)
        assert (await c.delete(f"/api/admin/users/{kept_id}")).status_code == 204


@pytest.mark.asyncio
async def test_user_updated_records_roles_active_and_email_before_and_after(realdb, monkeypatch):
    async def _fake_revoke(_user_id, _organization_id):
        return []

    monkeypatch.setattr("app.api.admin.revoke_membership_sessions", _fake_revoke)
    async with realdb.client(key="a", role="admin") as c:
        target_id, email = await _invite(c, roles=["ap_clerk"])
        new_email = f"renamed-{uuid.uuid4().hex[:8]}@acme.test"
        resp = await c.patch(
            f"/api/admin/users/{target_id}",
            json={"role_names": ["ap_manager"], "is_active": False, "email": new_email},
        )
        assert resp.status_code == 200, resp.text
        await c.delete(f"/api/admin/users/{target_id}")

    (row,) = await _audit_rows(realdb, "user.updated", target_id)
    details = row.details
    assert sorted(details["changed_fields"]) == ["email", "is_active", "role_names"]
    assert details["previous_role_names"] == ["ap_clerk"]
    assert details["role_names"] == ["ap_manager"]
    assert details["previous_is_active"] is True
    assert details["is_active"] is False
    assert details["previous_email"] == email
    assert details["email"] == new_email


@pytest.mark.asyncio
async def test_bulk_delete_reports_a_last_admin_refusal_per_row(realdb):
    """Through HTTP a bulk delete can only hit the last-admin guard under
    concurrency (the caller is an admin and is never deleted), which
    `tests/test_admin_lockout.py` drives for real. Here the guard's verdict is
    forced so the per-row mapping is pinned: that row fails as `last_admin`,
    is not deleted, and the rest of the batch still lands."""
    from app.services.admin_lockout import LastAdminLockout

    async with realdb.client(key="a", role="admin") as c:
        refused_id, _ = await _invite(c, roles=["admin"])
        gone_id, _ = await _invite(c, roles=["ap_clerk"])

        async def _refuse_one(_db, *, target_id, **_kwargs):
            if str(target_id) == refused_id:
                raise LastAdminLockout()

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr("app.api.admin.guard_against_last_admin_lockout", _refuse_one)
            resp = await c.post(
                "/api/admin/users/bulk-delete", json={"user_ids": [refused_id, gone_id]}
            )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["deleted"] == [gone_id]
        assert body["failed"] == [
            {"user_id": refused_id, "reason": "last_admin", "references": None}
        ]
        assert await _user_exists(realdb, refused_id)
        assert (await c.delete(f"/api/admin/users/{refused_id}")).status_code == 204


# --------------------------------------------------------------------------
# Granting a name-gated system role demands a second-factor step-up
# (decisions §678). `ADMIN_ONLY_SYSTEM_ROLES` (admin, ap_manager, cfo) carry
# authority by role NAME, so an admin access token alone must not be enough to
# hand one out — on create, or on an update that ADDS one the account lacks.
# --------------------------------------------------------------------------


async def _users_by_email(realdb, email: str) -> list:
    from app.models.user import User

    async with realdb.control_sessionmaker()() as s:
        return (await s.execute(select(User).where(User.email == email))).scalars().all()


async def _role_names(realdb, user_id) -> list[str]:
    """The roles of the user's membership in tenant A (#614 Phase 2)."""
    from app.services.memberships import membership_in

    async with realdb.control_sessionmaker()() as s:
        membership = await membership_in(
            s, uuid.UUID(str(user_id)), realdb.info("a").org_id, active_only=False
        )
        return sorted(r.name for r in membership.roles)


async def _user_audit(realdb, action: str, user_id) -> list:
    async with realdb.sessionmaker("a")() as s:
        return (
            (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.action == action,
                        AuditLog.entity_id == uuid.UUID(str(user_id)),
                    )
                )
            )
            .scalars()
            .all()
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("role", [ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_CFO])
async def test_creating_a_user_with_a_name_gated_role_needs_a_second_factor(
    realdb, monkeypatch, role
):
    from tests.step_up_totp import admin_totp

    email = f"grant-{uuid.uuid4().hex[:8]}@acme.test"
    body = {"email": email, "full_name": "Grant Target", "role_names": [role]}
    async with admin_totp(realdb, monkeypatch) as totp:
        async with realdb.client(key="a", role="admin") as c:
            bare = await c.post("/api/admin/users", json=body)
            password_only = await c.post(
                "/api/admin/users", json={**body, "step_up": {"password": "not-a-factor"}}
            )
            wrong = await c.post("/api/admin/users", json={**body, "step_up": {"code": "000000"}})
            for resp in (bare, password_only):
                assert resp.status_code == 403, resp.text
                assert resp.json()["detail"]["code"] == "sensitive_step_up_required"
            assert wrong.status_code == 400, wrong.text
            assert wrong.json()["detail"]["code"] == "sensitive_step_up_failed"
            # No refusal left an account behind.
            assert await _users_by_email(realdb, email) == []

            ok = await c.post("/api/admin/users", json={**body, "step_up": {"code": totp.now()}})
            assert ok.status_code == 201, ok.text
            try:
                assert await _role_names(realdb, ok.json()["id"]) == [role]
                rows = await _user_audit(realdb, "user.invited", ok.json()["id"])
                assert [r.details["step_up"] for r in rows] == ["totp"]
            finally:
                await c.delete(f"/api/admin/users/{ok.json()['id']}")


@pytest.mark.asyncio
async def test_creating_a_clerk_needs_no_step_up(realdb, monkeypatch):
    """`ap_clerk` is the baseline role any user-manager may grant (§661): it
    carries no name-gated authority, so onboarding clerks stays one call."""
    from tests.step_up_totp import admin_totp

    async with admin_totp(realdb, monkeypatch):
        async with realdb.client(key="a", role="admin") as c:
            target_id = await _throwaway_clerk(c)
            try:
                rows = await _user_audit(realdb, "user.invited", target_id)
                assert len(rows) == 1
                assert "step_up" not in rows[0].details
            finally:
                await c.delete(f"/api/admin/users/{target_id}")


@pytest.mark.asyncio
async def test_adding_a_name_gated_role_on_update_needs_a_second_factor(
    realdb, monkeypatch, session_redis
):
    from tests.step_up_totp import admin_totp

    async with admin_totp(realdb, monkeypatch) as totp:
        async with realdb.client(key="a", role="admin") as c:
            target_id = await _throwaway_clerk(c)
            url = f"/api/admin/users/{target_id}"
            try:
                bare = await c.patch(url, json={"role_names": ["ap_clerk", "cfo"]})
                assert bare.status_code == 403, bare.text
                assert bare.json()["detail"]["code"] == "sensitive_step_up_required"
                # Refused before anything moved, the rename in the same body too.
                named = await c.patch(
                    url, json={"full_name": "Renamed", "role_names": ["ap_manager"]}
                )
                assert named.status_code == 403, named.text
                assert await _role_names(realdb, target_id) == ["ap_clerk"]
                assert (await _stored_user(realdb, target_id)).full_name == "Reset Target"

                ok = await c.patch(
                    url,
                    json={"role_names": ["ap_manager"], "step_up": {"code": totp.now()}},
                )
                assert ok.status_code == 200, ok.text
                assert await _role_names(realdb, target_id) == ["ap_manager"]
                rows = await _user_audit(realdb, "user.updated", target_id)
                assert [r.details.get("step_up") for r in rows] == ["totp"]

                # Re-saving a role the account already holds grants nothing.
                resave = await c.patch(
                    url, json={"full_name": "Renamed", "role_names": ["ap_manager"]}
                )
                assert resave.status_code == 200, resave.text
                # Removing one grants nothing either.
                demote = await c.patch(url, json={"role_names": ["ap_clerk"]})
                assert demote.status_code == 200, demote.text
                assert await _role_names(realdb, target_id) == ["ap_clerk"]
            finally:
                await c.delete(url)


async def _seed_custom_role(realdb, permissions: list[str]):
    """A custom role on tenant `a`, written straight to the control plane: the
    role API would itself ask for a second factor (and spend this step's
    one-time code) for a role holding permissions."""
    from app.models.user import Role, User

    async with realdb.control_sessionmaker()() as s:
        admin = await s.get(User, realdb.info("a").users["admin"])
        role = Role(
            name=f"Custom-{uuid.uuid4().hex[:8]}",
            organization_id=admin.organization_id,
            permissions=permissions,
        )
        s.add(role)
        await s.commit()
        return role.id, role.name


async def _drop_role(realdb, role_id) -> None:
    from app.models.user import Role

    async with realdb.control_sessionmaker()() as s:
        row = await s.get(Role, role_id)
        if row is not None:
            await s.delete(row)
            await s.commit()


@pytest.mark.asyncio
async def test_granting_a_custom_role_with_permissions_needs_a_second_factor(
    realdb, monkeypatch, session_redis
):
    """A custom role holding catalog permissions is a gated grant like the
    three system roles (decisions §678): otherwise a custom "Payments" role
    would hand out `payment.execute` on an admin token alone. Only a grant the
    account does not already hold asks."""
    from tests.step_up_totp import admin_totp

    role_id, role_name = await _seed_custom_role(realdb, [PERM_PAYMENT_EXECUTE])
    try:
        async with admin_totp(realdb, monkeypatch) as totp:
            async with realdb.client(key="a", role="admin") as c:
                email = f"grant-{uuid.uuid4().hex[:8]}@acme.test"
                body = {"email": email, "full_name": "Custom Grant", "role_names": [role_name]}
                bare = await c.post("/api/admin/users", json=body)
                assert bare.status_code == 403, bare.text
                assert bare.json()["detail"]["code"] == "sensitive_step_up_required"
                assert await _users_by_email(realdb, email) == []

                target_id = await _throwaway_clerk(c)
                url = f"/api/admin/users/{target_id}"
                try:
                    add = await c.patch(url, json={"role_names": ["ap_clerk", role_name]})
                    assert add.status_code == 403, add.text
                    assert add.json()["detail"]["code"] == "sensitive_step_up_required"
                    assert await _role_names(realdb, target_id) == ["ap_clerk"]

                    ok = await c.patch(
                        url,
                        json={
                            "role_names": ["ap_clerk", role_name],
                            "step_up": {"code": totp.now()},
                        },
                    )
                    assert ok.status_code == 200, ok.text
                    rows = await _user_audit(realdb, "user.updated", target_id)
                    assert [r.details.get("step_up") for r in rows] == ["totp"]

                    # Re-saving the held custom role grants nothing.
                    resave = await c.patch(url, json={"role_names": [role_name, "ap_clerk"]})
                    assert resave.status_code == 200, resave.text
                finally:
                    await c.delete(url)
    finally:
        await _drop_role(realdb, role_id)


@pytest.mark.asyncio
async def test_granting_a_permissionless_custom_role_needs_no_step_up(
    realdb, monkeypatch, session_redis
):
    """An inert custom label confers nothing, so assigning it asks for nothing."""
    from tests.step_up_totp import admin_totp

    role_id, role_name = await _seed_custom_role(realdb, [])
    try:
        async with admin_totp(realdb, monkeypatch):
            async with realdb.client(key="a", role="admin") as c:
                target_id = await _throwaway_clerk(c)
                url = f"/api/admin/users/{target_id}"
                try:
                    resp = await c.patch(url, json={"role_names": ["ap_clerk", role_name]})
                    assert resp.status_code == 200, resp.text
                finally:
                    await c.delete(url)
    finally:
        await _drop_role(realdb, role_id)


def test_step_up_gated_roles_names_system_and_permissioned_custom_roles():
    """The pure set the grant step-up subtracts: the three name-gated system
    roles and any custom role holding a catalog permission; never `ap_clerk`,
    a permission-less label, or one whose only entries are not in the catalog."""
    from app.api.admin import _step_up_gated_roles

    roles = [
        _sys_role(ROLE_ADMIN),
        _sys_role(ROLE_AP_MANAGER),
        _sys_role(ROLE_CFO),
        _sys_role(ROLE_AP_CLERK),
        _custom_role([PERM_USER_MANAGE], name="Users"),
        _custom_role([], name="Label"),
        _custom_role(["not.a.permission"], name="Stale"),
    ]
    assert _step_up_gated_roles(roles) == {ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_CFO, "Users"}
    assert _step_up_gated_roles(None) == frozenset()


@pytest.mark.asyncio
async def test_a_user_manager_who_may_not_grant_is_refused_not_prompted(realdb, monkeypatch):
    """The grant guard runs first: a caller who may not grant `admin` at all is
    told so (403, the §661 sentence), never asked for a second factor."""
    from app.api import admin as admin_api

    seen: list = []

    async def _spy(*args, **kwargs):
        seen.append(kwargs.get("operation"))
        return "totp"

    monkeypatch.setattr(admin_api, "require_sensitive_step_up", _spy)
    caller = _caller([_custom_role([PERM_USER_MANAGE])])
    with pytest.raises(HTTPException) as exc:
        _authorize_role_grant(caller, [_sys_role(ROLE_ADMIN)])
    assert exc.value.status_code == 403
    # And with nothing name-gated in the grant, no step-up is asked for.
    assert (
        await admin_api._require_role_grant_step_up(caller, None, frozenset(), db=None, host=None)
        is None
    )
    assert seen == []
