"""AP-admin-triggered supplier-portal user password reset, the portal
set-password link it and the invite send, and deactivating / reactivating a
portal login (the only way AP removes one, decisions §715).

Before `POST /api/vendors/{vendor_id}/portal-users/{vendor_user_id}/reset-password`
existed, the only recovery for a locked-out vendor portal user was AP deleting
and re-inviting them — a new `VendorUser.id` that breaks anything referencing
the old one (chat authorship, audit rows, notification-preferences).

Neither invite nor reset hands out a temporary password any more (decisions
§283): each leaves the account with no password and emails the supplier a
single-use, expiring link bound to this tenant, redeemed by `POST
/api/portal/auth/reset-password`. The link is read out of the **delivered
email**, never the HTTP response — returning a credential for a caller-supplied
address is what let one `ap_manager` mint a supplier login they controlled and
complete a bank redirect alone (`test_vendor_bank_change_provisioner_sod.py`).
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.models.vendor_user import VendorUser
from app.models.workflow import AuditLog
from tests.set_password_mail import (
    ACK_PRIVACY,
    capture_outbox,
    link_mode,
    link_token,
    set_password_link,
)
from tests.test_session_management import FakeRedis

TENANT = "a"


@pytest.fixture
def mk(realdb):
    return realdb.sessionmaker(TENANT)


@pytest.fixture
def sent_mail(monkeypatch):
    """Capture what the (dev-default `console`) email adapter would send —
    the only channel a supplier-portal set-password link travels on."""
    return capture_outbox(monkeypatch)


@pytest.fixture
def fake_redis(monkeypatch):
    """A real portal login goes through `session_management.register_session`,
    which needs the richer zset+hash Redis stand-in (`FakeRedis`), not the
    key/value-only stub the autouse `_autouse_fake_redis` fixture installs —
    that one has no `zadd`. A test-requested fixture overrides the autouse one
    (fixtures requested by name run after autouse ones)."""
    fake = FakeRedis()

    async def _get_redis():
        return fake

    monkeypatch.setattr("app.redis.get_redis", _get_redis)
    return fake


async def _create_vendor(client) -> str:
    resp = await client.post(
        "/api/vendors",
        json={"name": f"Reset Test Vendor {uuid.uuid4().hex[:8]}"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _invite_portal_user(client, vendor_id: str, email: str) -> dict:
    resp = await client.post(
        f"/api/vendors/{vendor_id}/portal-users",
        json={"email": email, "full_name": "Locked Out Vendor"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _set_password(anon_client, token: str, password: str):
    """Redeem as the page does once its Privacy Policy box is ticked (§499) —
    an invited account has no password yet, so the acknowledgement is required.
    The refusal without it is `test_portal_legal_acceptance.py`'s."""
    return await anon_client.post(
        "/api/portal/auth/reset-password",
        json={"token": token, "new_password": password, **ACK_PRIVACY},
    )


@pytest.mark.asyncio
async def test_invite_mails_a_tenant_bound_set_link_and_no_password(realdb, mk, sent_mail):
    email = f"invited-{uuid.uuid4().hex[:8]}@vendor.test"
    async with realdb.client(key=TENANT, role="admin") as client:
        vendor_id = await _create_vendor(client)
        invited = await _invite_portal_user(client, vendor_id, email)
    vendor_user_id = invited["user"]["id"]

    assert len(sent_mail) == 1
    msg = sent_mail[0]
    assert msg.to == email
    assert "/portal/reset-password?token=" in set_password_link(msg)
    assert link_mode(msg) == "set"
    assert "Password:" not in msg.body_text
    assert link_token(msg) not in str(invited)

    async with mk() as s:
        vu = (
            await s.execute(select(VendorUser).where(VendorUser.id == uuid.UUID(vendor_user_id)))
        ).scalar_one()
    assert vu.hashed_password is None
    assert vu.must_change_password is False
    assert invited["user"]["must_change_password"] is False


@pytest.mark.asyncio
async def test_invite_link_sets_the_password_once_and_the_supplier_signs_in(
    realdb, fake_redis, sent_mail
):
    email = f"invited-{uuid.uuid4().hex[:8]}@vendor.test"
    async with realdb.client(key=TENANT, role="admin") as client:
        vendor_id = await _create_vendor(client)
        await _invite_portal_user(client, vendor_id, email)
    token = link_token(sent_mail[0])

    async with realdb.client(key=TENANT, role=None) as anon:
        refused = await anon.post(
            "/api/portal/auth/login", json={"email": email, "password": "Anything-Goes1"}
        )
        assert refused.status_code == 401

        # The page's load is a read: it does not spend the link.
        for _ in range(2):
            check = await anon.post("/api/portal/auth/reset-password/check", json={"token": token})
            assert check.status_code == 200, check.text
            assert check.json()["email"] == email

        weak = await _set_password(anon, token, "short")
        assert weak.status_code == 422
        done = await _set_password(anon, token, "Supplier-Chosen9")
        assert done.status_code == 200, done.text

        assert (await _set_password(anon, token, "Another-Chosen9")).status_code == 400
        gone = await anon.post("/api/portal/auth/reset-password/check", json={"token": token})
        assert gone.status_code == 400

        login = await anon.post(
            "/api/portal/auth/login", json={"email": email, "password": "Supplier-Chosen9"}
        )
    assert login.status_code == 200, login.text
    assert login.json()["must_change_password"] is False


@pytest.mark.asyncio
async def test_a_portal_link_is_refused_on_another_tenant_and_not_spent(
    realdb, fake_redis, sent_mail
):
    """The token is bound to the tenant that minted it: presented on another
    tenant's host it is the same 400 as an unknown link, and it still works
    where it belongs."""
    email = f"invited-{uuid.uuid4().hex[:8]}@vendor.test"
    async with realdb.client(key=TENANT, role="admin") as client:
        vendor_id = await _create_vendor(client)
        await _invite_portal_user(client, vendor_id, email)
    token = link_token(sent_mail[0])

    async with realdb.client(key="b", role=None) as other:
        check = await other.post("/api/portal/auth/reset-password/check", json={"token": token})
        assert check.status_code == 400
        assert (await _set_password(other, token, "Supplier-Chosen9")).status_code == 400

    async with realdb.client(key=TENANT, role=None) as anon:
        assert (await _set_password(anon, token, "Supplier-Chosen9")).status_code == 200


@pytest.mark.asyncio
async def test_an_employee_reset_token_is_not_a_portal_token(realdb, sent_mail):
    """Two token families under two key prefixes: neither redemption endpoint
    accepts the other's token, whatever the ids."""
    from app.services import password_reset

    async with realdb.client(key=TENANT, role="admin") as client:
        vendor_id = await _create_vendor(client)
        invited = await _invite_portal_user(
            client, vendor_id, f"invited-{uuid.uuid4().hex[:8]}@vendor.test"
        )
    vu_id = uuid.UUID(invited["user"]["id"])
    employee_token = await password_reset.issue_reset_token(vu_id)
    portal_token = link_token(sent_mail[0])

    async with realdb.client(key=TENANT, role=None) as anon:
        assert (await _set_password(anon, employee_token, "Supplier-Chosen9")).status_code == 400
        employee_side = await anon.post(
            "/api/auth/reset-password",
            json={"token": portal_token, "new_password": "Supplier-Chosen9"},
        )
        assert employee_side.status_code == 400


@pytest.mark.asyncio
async def test_reset_clears_the_password_and_mails_a_new_link(realdb, mk, fake_redis, sent_mail):
    """Reset lands on the SAME VendorUser id, kills the old password at once,
    and mails a fresh link (never returned to the AP caller) that sets a new
    one."""
    email = f"locked-{uuid.uuid4().hex[:8]}@vendor.test"
    async with realdb.client(key=TENANT, role="admin") as admin_client:
        vendor_id = await _create_vendor(admin_client)
        invited = await _invite_portal_user(admin_client, vendor_id, email)
        vendor_user_id = invited["user"]["id"]
        async with realdb.client(key=TENANT, role=None) as anon:
            assert (
                await _set_password(anon, link_token(sent_mail[0]), "Original-Pass9")
            ).status_code == 200
            pre = await anon.post(
                "/api/portal/auth/login", json={"email": email, "password": "Original-Pass9"}
            )
            assert pre.status_code == 200, pre.text

        listed = await admin_client.get(f"/api/vendors/{vendor_id}/portal-users")
        assert listed.status_code == 200, listed.text
        assert [(u["id"], u["password_set"]) for u in listed.json()] == [(vendor_user_id, True)]

        resp = await admin_client.post(
            f"/api/vendors/{vendor_id}/portal-users/{vendor_user_id}/reset-password"
        )
        # The vendors page's Portal users list states the reset: no password
        # until the supplier redeems the new link.
        relisted = await admin_client.get(f"/api/vendors/{vendor_id}/portal-users")
        assert [u["password_set"] for u in relisted.json()] == [False]
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["user"]["id"] == vendor_user_id
    assert body["user"]["password_set"] is False
    assert body["user"]["must_change_password"] is False
    assert "temp_password" not in body
    assert len(sent_mail) == 2
    assert sent_mail[1].to == email
    new_token = link_token(sent_mail[1])
    assert link_mode(sent_mail[1]) is None
    assert new_token not in resp.text

    async with mk() as s:
        vu = (
            await s.execute(select(VendorUser).where(VendorUser.id == uuid.UUID(vendor_user_id)))
        ).scalar_one()
    assert vu.hashed_password is None

    async with realdb.client(key=TENANT, role=None) as anon:
        old = await anon.post(
            "/api/portal/auth/login", json={"email": email, "password": "Original-Pass9"}
        )
        assert old.status_code == 401
        assert (await _set_password(anon, new_token, "Replaced-Pass9")).status_code == 200
        new = await anon.post(
            "/api/portal/auth/login", json={"email": email, "password": "Replaced-Pass9"}
        )
    assert new.status_code == 200, new.text


@pytest.mark.asyncio
async def test_reset_email_failure_leaves_the_old_password_working(realdb, mk, monkeypatch):
    from app.utils.passwords import hash_password, verify_password

    capture_outbox(monkeypatch)
    email = f"locked-{uuid.uuid4().hex[:8]}@vendor.test"
    async with realdb.client(key=TENANT, role="admin") as client:
        vendor_id = await _create_vendor(client)
        invited = await _invite_portal_user(client, vendor_id, email)
        vendor_user_id = uuid.UUID(invited["user"]["id"])
        async with mk() as s:
            vu = (
                await s.execute(select(VendorUser).where(VendorUser.id == vendor_user_id))
            ).scalar_one()
            vu.hashed_password = await hash_password("Original-Pass9")
            await s.commit()

        capture_outbox(monkeypatch, fail=True)
        resp = await client.post(
            f"/api/vendors/{vendor_id}/portal-users/{vendor_user_id}/reset-password"
        )
    assert resp.status_code == 502, resp.text
    assert resp.json()["detail"]["code"] == "set_password_email_failed"
    async with mk() as s:
        vu = (
            await s.execute(select(VendorUser).where(VendorUser.id == vendor_user_id))
        ).scalar_one()
    assert await verify_password("Original-Pass9", vu.hashed_password)


@pytest.mark.asyncio
async def test_reset_writes_an_audit_row(realdb, mk, sent_mail):
    """Status/credential changes on a supplier-portal identity are audited
    like every other vendor mutation (project invariant — append-only audit
    trail on state changes)."""
    email = f"locked-{uuid.uuid4().hex[:8]}@vendor.test"
    async with realdb.client(key=TENANT, role="admin") as client:
        vendor_id = await _create_vendor(client)
        invited = await _invite_portal_user(client, vendor_id, email)
        vendor_user_id = invited["user"]["id"]

        resp = await client.post(
            f"/api/vendors/{vendor_id}/portal-users/{vendor_user_id}/reset-password"
        )
    assert resp.status_code == 200, resp.text

    async with mk() as s:
        rows = (
            (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.entity_type == "vendor_user",
                        AuditLog.entity_id == uuid.UUID(vendor_user_id),
                        AuditLog.action == "vendor_portal_user.password_reset",
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(rows) == 1
    details = rows[0].details or {}
    assert details.get("vendor_id") == vendor_id
    assert details.get("delivery") == "set_password_link"
    # PII-lean: never the link or the vendor user's email.
    assert link_token(sent_mail[-1]) not in str(details)
    assert email not in str(details)


@pytest.mark.asyncio
async def test_reset_unknown_vendor_user_is_404(realdb, sent_mail):
    async with realdb.client(key=TENANT, role="admin") as client:
        vendor_id = await _create_vendor(client)
        resp = await client.post(
            f"/api/vendors/{vendor_id}/portal-users/{uuid.uuid4()}/reset-password"
        )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_reset_requires_admin_or_ap_manager_role(realdb, sent_mail):
    """Same permission gate as invite/delete — an ap_clerk cannot reset a
    supplier's credential."""
    email = f"locked-{uuid.uuid4().hex[:8]}@vendor.test"
    async with realdb.client(key=TENANT, role="admin") as admin_client:
        vendor_id = await _create_vendor(admin_client)
        invited = await _invite_portal_user(admin_client, vendor_id, email)
    vendor_user_id = invited["user"]["id"]

    async with realdb.client(key=TENANT, role="ap_clerk") as clerk_client:
        resp = await clerk_client.post(
            f"/api/vendors/{vendor_id}/portal-users/{vendor_user_id}/reset-password"
        )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_reset_supersedes_the_unused_invite_link(realdb, fake_redis, sent_mail):
    """A 72-hour invite link must not outlive a reset: the reset kills every
    earlier link, so only the newest one sets a password."""
    email = f"locked-{uuid.uuid4().hex[:8]}@vendor.test"
    async with realdb.client(key=TENANT, role="admin") as client:
        vendor_id = await _create_vendor(client)
        invited = await _invite_portal_user(client, vendor_id, email)
        resp = await client.post(
            f"/api/vendors/{vendor_id}/portal-users/{invited['user']['id']}/reset-password"
        )
    assert resp.status_code == 200, resp.text
    invite_token, reset_token = link_token(sent_mail[0]), link_token(sent_mail[1])

    async with realdb.client(key=TENANT, role=None) as anon:
        stale = await anon.post(
            "/api/portal/auth/reset-password/check", json={"token": invite_token}
        )
        assert stale.status_code == 400
        assert (await _set_password(anon, invite_token, "Stale-Link-Pass9")).status_code == 400
        assert (await _set_password(anon, reset_token, "Fresh-Link-Pass9")).status_code == 200


@pytest.mark.asyncio
async def test_a_session_revoke_failure_does_not_fail_a_completed_set_password(
    realdb, mk, fake_redis, sent_mail, monkeypatch
):
    """The token is spent and the password committed before sessions are
    ended, so a Redis failure there must not 500 the redemption (the supplier
    would retry a link that no longer works). The password is set, the change
    is still audited, and no `portal.session.revoked` row claims a revoke that
    did not happen."""
    email = f"invited-{uuid.uuid4().hex[:8]}@vendor.test"
    async with realdb.client(key=TENANT, role="admin") as client:
        vendor_id = await _create_vendor(client)
        invited = await _invite_portal_user(client, vendor_id, email)
    vu_id = uuid.UUID(invited["user"]["id"])
    token = link_token(sent_mail[0])

    async def _redis_down(user_id):  # noqa: ARG001
        raise ConnectionError("redis down")

    monkeypatch.setattr("app.api.portal_auth.revoke_user_sessions", _redis_down)

    async with realdb.client(key=TENANT, role=None) as anon:
        done = await _set_password(anon, token, "Supplier-Chosen9")
        assert done.status_code == 200, done.text
        login = await anon.post(
            "/api/portal/auth/login", json={"email": email, "password": "Supplier-Chosen9"}
        )
    assert login.status_code == 200, login.text

    async with mk() as s:
        actions = (
            (await s.execute(select(AuditLog.action).where(AuditLog.entity_id == vu_id)))
            .scalars()
            .all()
        )
    assert "portal.password.changed" in actions
    assert "portal.session.revoked" not in actions


# ---------------------------------------------------------------------------
# Deactivate / reactivate: how AP removes a portal login (decisions §715)
# ---------------------------------------------------------------------------


async def _signed_in_supplier(realdb, sent_mail, *, email: str, password: str = "Original-Pass9"):
    """Invite a supplier, redeem the link, sign in. Returns ids and the token."""
    async with realdb.client(key=TENANT, role="admin") as admin_client:
        vendor_id = await _create_vendor(admin_client)
        invited = await _invite_portal_user(admin_client, vendor_id, email)
    async with realdb.client(key=TENANT, role=None) as anon:
        assert (await _set_password(anon, link_token(sent_mail[-1]), password)).status_code == 200
        login = await anon.post(
            "/api/portal/auth/login", json={"email": email, "password": password}
        )
    assert login.status_code == 200, login.text
    return vendor_id, invited["user"]["id"], login.json()["access_token"]


async def _portal_me(realdb, token: str):
    async with realdb.client(key=TENANT, role=None) as anon:
        return await anon.get("/api/portal/auth/me", headers={"Authorization": f"Bearer {token}"})


async def _vendor_user_audit(mk, vendor_user_id: str) -> list[AuditLog]:
    async with mk() as s:
        rows = (
            (
                await s.execute(
                    select(AuditLog)
                    .where(AuditLog.action.like("vendor_user.%"))
                    .order_by(AuditLog.created_at)
                )
            )
            .scalars()
            .all()
        )
    return [r for r in rows if r.details.get("vendor_user_id") == vendor_user_id]


@pytest.mark.asyncio
async def test_deactivating_ends_the_session_and_the_sign_in_and_keeps_the_row(
    realdb, mk, fake_redis, sent_mail
):
    email = f"leaver-{uuid.uuid4().hex[:8]}@vendor.test"
    vendor_id, vendor_user_id, token = await _signed_in_supplier(realdb, sent_mail, email=email)
    assert (await _portal_me(realdb, token)).status_code == 200

    async with realdb.client(key=TENANT, role="ap_manager") as client:
        resp = await client.post(
            f"/api/vendors/{vendor_id}/portal-users/{vendor_user_id}/deactivate"
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["id"] == vendor_user_id
        assert resp.json()["is_active"] is False
        # Idempotent: the same answer, and no second audit row (below).
        again = await client.post(
            f"/api/vendors/{vendor_id}/portal-users/{vendor_user_id}/deactivate"
        )
        assert again.status_code == 200, again.text
        listed = await client.get(f"/api/vendors/{vendor_id}/portal-users")
    assert [(u["id"], u["is_active"], u["erased"]) for u in listed.json()] == [
        (vendor_user_id, False, False)
    ]

    # The live session is refused on its next request, and so is a new sign-in.
    assert (await _portal_me(realdb, token)).status_code == 401
    async with realdb.client(key=TENANT, role=None) as anon:
        login = await anon.post(
            "/api/portal/auth/login", json={"email": email, "password": "Original-Pass9"}
        )
    assert login.status_code == 401

    # The row survives with its address and password: history still names it.
    async with mk() as s:
        vu = (
            await s.execute(select(VendorUser).where(VendorUser.id == uuid.UUID(vendor_user_id)))
        ).scalar_one()
    assert vu.email == email
    assert vu.hashed_password is not None

    trail = await _vendor_user_audit(mk, vendor_user_id)
    assert [r.action for r in trail] == ["vendor_user.invited", "vendor_user.deactivated"]
    row = trail[-1]
    assert (row.entity_type, str(row.entity_id)) == ("vendor", vendor_id)
    assert row.actor_id is not None
    # PII-free: the id, never the supplier's login address.
    assert email not in str(row.details)


@pytest.mark.asyncio
async def test_reactivating_restores_the_sign_in_but_nothing_minted_before(
    realdb, mk, fake_redis, sent_mail
):
    email = f"returner-{uuid.uuid4().hex[:8]}@vendor.test"
    vendor_id, vendor_user_id, token = await _signed_in_supplier(realdb, sent_mail, email=email)
    base = f"/api/vendors/{vendor_id}/portal-users/{vendor_user_id}"

    async with realdb.client(key=TENANT, role="admin") as client:
        assert (await client.post(f"{base}/deactivate")).status_code == 200
        resp = await client.post(f"{base}/reactivate")
        assert resp.status_code == 200, resp.text
        assert resp.json()["is_active"] is True
        assert (await client.post(f"{base}/reactivate")).status_code == 200

    # The session from before the deactivation stays dead; the password works.
    assert (await _portal_me(realdb, token)).status_code == 401
    async with realdb.client(key=TENANT, role=None) as anon:
        login = await anon.post(
            "/api/portal/auth/login", json={"email": email, "password": "Original-Pass9"}
        )
    assert login.status_code == 200, login.text
    assert (await _portal_me(realdb, login.json()["access_token"])).status_code == 200

    trail = await _vendor_user_audit(mk, vendor_user_id)
    assert [r.action for r in trail] == [
        "vendor_user.invited",
        "vendor_user.deactivated",
        "vendor_user.reactivated",
    ]
    assert email not in str(trail[-1].details)


@pytest.mark.asyncio
async def test_a_link_mailed_before_deactivation_never_works_again(realdb, fake_redis, sent_mail):
    """An invite's set-password link is refused while the login is deactivated
    and stays dead after a reactivation: AP sends a new one with a reset."""
    email = f"pending-{uuid.uuid4().hex[:8]}@vendor.test"
    async with realdb.client(key=TENANT, role="admin") as client:
        vendor_id = await _create_vendor(client)
        invited = await _invite_portal_user(client, vendor_id, email)
        base = f"/api/vendors/{vendor_id}/portal-users/{invited['user']['id']}"
        token = link_token(sent_mail[0])
        assert (await client.post(f"{base}/deactivate")).status_code == 200

        async with realdb.client(key=TENANT, role=None) as anon:
            check = await anon.post("/api/portal/auth/reset-password/check", json={"token": token})
            assert check.status_code == 400
            assert (await _set_password(anon, token, "Supplier-Chosen9")).status_code == 400

        # A reset would mail a link the login cannot redeem: refused, coded.
        reset = await client.post(f"{base}/reset-password")
        assert reset.status_code == 409, reset.text
        assert reset.json()["detail"]["code"] == "portal_user_deactivated"
        assert len(sent_mail) == 1

        assert (await client.post(f"{base}/reactivate")).status_code == 200
        async with realdb.client(key=TENANT, role=None) as anon:
            assert (await _set_password(anon, token, "Supplier-Chosen9")).status_code == 400

        assert (await client.post(f"{base}/reset-password")).status_code == 200
    async with realdb.client(key=TENANT, role=None) as anon:
        assert (
            await _set_password(anon, link_token(sent_mail[-1]), "Supplier-Chosen9")
        ).status_code == 200


@pytest.mark.asyncio
async def test_reactivation_is_refused_when_earlier_links_cannot_be_ended(
    realdb, mk, sent_mail, monkeypatch
):
    """The reactivation's cleanup is required: if it fails, the login stays
    deactivated and nothing is audited."""
    async with realdb.client(key=TENANT, role="admin") as client:
        vendor_id = await _create_vendor(client)
        invited = await _invite_portal_user(
            client, vendor_id, f"stuck-{uuid.uuid4().hex[:8]}@vendor.test"
        )
        vendor_user_id = invited["user"]["id"]
        base = f"/api/vendors/{vendor_id}/portal-users/{vendor_user_id}"
        assert (await client.post(f"{base}/deactivate")).status_code == 200

        async def _down(_vendor_user_id):
            raise RuntimeError("redis down")

        monkeypatch.setattr("app.services.password_reset.revoke_outstanding_portal", _down)
        resp = await client.post(f"{base}/reactivate")
    assert resp.status_code == 503, resp.text
    assert resp.json()["detail"]["code"] == "portal_user_reactivate_unavailable"

    async with mk() as s:
        vu = (
            await s.execute(select(VendorUser).where(VendorUser.id == uuid.UUID(vendor_user_id)))
        ).scalar_one()
    assert vu.is_active is False
    assert [r.action for r in await _vendor_user_audit(mk, vendor_user_id)][-1] == (
        "vendor_user.deactivated"
    )


@pytest.mark.asyncio
async def test_an_erased_login_cannot_be_reactivated(realdb, mk, sent_mail):
    from app.services.privacy_erasure import _redact_vendor_user

    async with realdb.client(key=TENANT, role="admin") as client:
        vendor_id = await _create_vendor(client)
        invited = await _invite_portal_user(
            client, vendor_id, f"erased-{uuid.uuid4().hex[:8]}@vendor.test"
        )
        vendor_user_id = invited["user"]["id"]
        async with mk() as s:
            vu = (
                await s.execute(
                    select(VendorUser).where(VendorUser.id == uuid.UUID(vendor_user_id))
                )
            ).scalar_one()
            assert _redact_vendor_user(vu) is True
            # The erasure's mark is the column (decisions §839), set once.
            stamped = vu.erased_at
            assert stamped is not None
            assert _redact_vendor_user(vu) is False
            assert vu.erased_at == stamped
            await s.commit()

        resp = await client.post(
            f"/api/vendors/{vendor_id}/portal-users/{vendor_user_id}/reactivate"
        )
        listed = await client.get(f"/api/vendors/{vendor_id}/portal-users")
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "portal_user_erased"
    assert [(u["is_active"], u["erased"]) for u in listed.json()] == [(False, True)]
    assert "vendor_user.reactivated" not in [
        r.action for r in await _vendor_user_audit(mk, vendor_user_id)
    ]


@pytest.mark.asyncio
async def test_a_tombstone_shaped_address_alone_is_not_an_erased_login(
    realdb, mk, sent_mail, fake_redis
):
    """Erased is ``vendor_users.erased_at``, never the address (decisions
    §839): a deactivated login whose address merely has the tombstone shape is
    listed as not erased, comes back on reactivate, and is still fully
    redacted by an erasure that then runs."""
    from app.services.privacy_erasure import _redact_vendor_user, vendor_user_is_erased

    async with realdb.client(key=TENANT, role="admin") as client:
        vendor_id = await _create_vendor(client)
        invited = await _invite_portal_user(
            client, vendor_id, f"shape-{uuid.uuid4().hex[:8]}@vendor.test"
        )
        vendor_user_id = invited["user"]["id"]
        base = f"/api/vendors/{vendor_id}/portal-users/{vendor_user_id}"
        assert (await client.post(f"{base}/deactivate")).status_code == 200
        # No route writes this address any more (the invite refuses it), so
        # the row is given the shape directly, as a row from before §839.
        async with mk() as s:
            vu = await s.get(VendorUser, uuid.UUID(vendor_user_id))
            vu.email = f"erased+{vendor_user_id}@redacted.invalid"
            await s.commit()

        listed = await client.get(f"/api/vendors/{vendor_id}/portal-users")
        assert [(u["is_active"], u["erased"]) for u in listed.json()] == [(False, False)]
        resp = await client.post(f"{base}/reactivate")
    assert resp.status_code == 200, resp.text
    assert (resp.json()["is_active"], resp.json()["erased"]) == (True, False)

    async with mk() as s:
        vu = await s.get(VendorUser, uuid.UUID(vendor_user_id))
        assert vu.erased_at is None and not vendor_user_is_erased(vu)
        # The address does not make the erasure think its work is done.
        assert _redact_vendor_user(vu) is True
        assert vu.erased_at is not None and vu.is_active is False
        assert vu.full_name == "[redacted]"
        await s.rollback()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "address",
    [
        "erased+{id}@redacted.invalid",
        "someone@redacted.invalid",
        "  Someone@Redacted.INVALID ",
    ],
)
async def test_an_invite_refuses_the_erasure_domain(realdb, mk, sent_mail, address):
    """Only an erasure writes a portal login on ``redacted.invalid``
    (decisions §839): 422, no row and no mail."""
    email = address.format(id=uuid.uuid4())
    async with realdb.client(key=TENANT, role="admin") as client:
        vendor_id = await _create_vendor(client)
        resp = await client.post(
            f"/api/vendors/{vendor_id}/portal-users",
            json={"email": email, "full_name": "Reserved Shape"},
        )
        listed = await client.get(f"/api/vendors/{vendor_id}/portal-users")
    assert resp.status_code == 422, resp.text
    assert "This address is reserved" in resp.text
    assert listed.json() == []
    assert sent_mail == []


@pytest.mark.asyncio
async def test_inviting_a_deactivated_address_points_at_reactivate_for_its_own_vendor_only(
    realdb, sent_mail
):
    email = f"again-{uuid.uuid4().hex[:8]}@vendor.test"
    async with realdb.client(key=TENANT, role="admin") as client:
        vendor_id = await _create_vendor(client)
        other_vendor_id = await _create_vendor(client)
        invited = await _invite_portal_user(client, vendor_id, email)
        deactivated = await client.post(
            f"/api/vendors/{vendor_id}/portal-users/{invited['user']['id']}/deactivate"
        )
        assert deactivated.status_code == 200

        same = await client.post(
            f"/api/vendors/{vendor_id}/portal-users",
            # Any case: the address is the login.
            json={"email": email.upper(), "full_name": "Back Again"},
        )
        other = await client.post(
            f"/api/vendors/{other_vendor_id}/portal-users",
            json={"email": email, "full_name": "Back Again"},
        )
    assert same.status_code == 409, same.text
    assert same.json()["detail"]["code"] == "portal_user_address_deactivated"
    # Under another vendor the answer is the one an active login gets: it says
    # nothing about the state of a login the caller did not ask about.
    assert other.status_code == 409, other.text
    assert other.json()["detail"] == "A portal user with this email already exists."
    assert len(sent_mail) == 1


@pytest.mark.asyncio
async def test_deactivate_and_reactivate_are_scoped_to_the_vendor_and_the_role(realdb, sent_mail):
    async with realdb.client(key=TENANT, role="admin") as client:
        vendor_id = await _create_vendor(client)
        other_vendor_id = await _create_vendor(client)
        invited = await _invite_portal_user(
            client, vendor_id, f"scoped-{uuid.uuid4().hex[:8]}@vendor.test"
        )
        vendor_user_id = invited["user"]["id"]
        for action in ("deactivate", "reactivate"):
            wrong_vendor = await client.post(
                f"/api/vendors/{other_vendor_id}/portal-users/{vendor_user_id}/{action}"
            )
            assert wrong_vendor.status_code == 404, wrong_vendor.text
            unknown = await client.post(
                f"/api/vendors/{vendor_id}/portal-users/{uuid.uuid4()}/{action}"
            )
            assert unknown.status_code == 404
    for role in ("ap_clerk", "cfo"):
        async with realdb.client(key=TENANT, role=role) as client:
            for action in ("deactivate", "reactivate"):
                resp = await client.post(
                    f"/api/vendors/{vendor_id}/portal-users/{vendor_user_id}/{action}"
                )
                assert resp.status_code == 403, (role, action, resp.text)
