"""Self-service password recovery — the main AP app's "forgot password" flow
(``POST /api/auth/forgot-password`` + ``POST /api/auth/reset-password``).

Before this, the only way to recover a forgotten password was an authenticated
admin resetting another user's password (`POST /api/admin/users/{id}` with a
`password` field) — a brand-new user or a solo admin locked out of their own
account had no self-service path on either front door. The supplier portal is
deliberately out of scope (a separate `VendorUser` surface); this covers only
the main app's `User` (control-plane) login.

Exercised through the real HTTP surface + real Postgres via the `realdb`
harness. Uses the richer zset+hash `FakeRedis` (not the key/value-only
autouse stub) because the happy path logs in via `/auth/login` (which calls
`register_session` -> `track_session`, needing `hset`) and
`/auth/reset-password` calls `revoke_user_sessions` (needing `zrange`/`hdel`
to actually walk and clear tracked sessions).

Tests that actually CHANGE a password mint their own throwaway control-plane
`User` row rather than reusing one of the four seeded role users
(`realdb.email("a", <role>)`) — those rows are NOT truncated between tests
(only tenant business tables are; control-plane `users` persist across the
whole slot, even across separate pytest invocations), so overwriting a seeded
role's password would leave every other test — and every later run against
this slot — locked out of the seed credential.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import delete, select

from app.models.user import User
from app.models.workflow import AuditLog
from app.services.legal_acceptance import CURRENT_LEGAL_VERSIONS
from app.utils.detached_tasks import drain_detached
from app.utils.passwords import pwd_context
from tests.conftest import role_email
from tests.members import add_member
from tests.test_session_management import FakeRedis

TENANT = "a"
SEED_PASSWORD = "Passw0rd!xyz"


@pytest.fixture
def fake_redis(monkeypatch):
    """Overrides the autouse key/value-only stub with the richer zset+hash
    fake (fixtures requested by name run after autouse ones) — same pattern
    as `test_vendor_portal_user_password_reset.py::fake_redis`."""
    fake = FakeRedis()

    async def _get_redis():
        return fake

    monkeypatch.setattr("app.redis.get_redis", _get_redis)
    return fake


async def _login(client, email: str, password: str):
    return await client.post("/api/auth/login", json={"email": email, "password": password})


#: Throwaway accounts the running test minted (`_create_throwaway_user`), for
#: `_remove_throwaway_users` to delete.
_THROWAWAY: list[tuple[object, uuid.UUID]] = []


@pytest.fixture(autouse=True)
async def _remove_throwaway_users():
    """Delete every account a test here minted, with its membership.

    Control-plane rows outlive the per-test reset (it empties the tenant
    tables only), so each one stayed a member of workspace `a` for the rest of
    the pytest process. They are not inert there: one test switches its
    account off while its membership is still in force, and a later file that
    counted `a`'s members by membership alone then disagreed with the roster,
    which rightly leaves a switched-off account out
    (`test_membership_invitations`' partner members listing, failing only
    when it ran after this file).
    """
    yield
    minted, _THROWAWAY[:] = list(_THROWAWAY), []
    for realdb, user_id in minted:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(delete(User).where(User.id == user_id))
            await s.commit()


async def _create_throwaway_user(realdb, key: str, *, password: str | None) -> str:
    """Insert a standalone control-plane User with a role-less home membership
    (plain password login reads no role) so a password-mutating test never
    touches one of the four persistent seeded role accounts. Returns the
    email. Removed again when the test ends (`_remove_throwaway_users`)."""
    email = f"pwreset-{uuid.uuid4().hex[:10]}@{realdb.info(key).slug}.test"
    mk = realdb.control_sessionmaker()
    async with mk() as s:
        user = User(
            id=uuid.uuid4(),
            email=email,
            full_name="Reset Test User",
            hashed_password=pwd_context.hash(password) if password is not None else None,
            is_active=True,
            organization_id=realdb.info(key).org_id,
            must_change_password=False,
        )
        s.add(user)
        await s.flush()
        # Sign-in enters a workspace through a membership (#614 Phase 2).
        await add_member(s, user)
        await s.commit()
    _THROWAWAY.append((realdb, user.id))
    return email


@pytest.mark.asyncio
async def test_forgot_password_happy_path_and_old_password_stops_working(
    realdb, fake_redis, monkeypatch
):
    """Full round trip: request a reset link for a real user, extract the
    token from the (mocked) email, redeem it, and confirm the login surface
    now accepts the new password and rejects the old one."""
    from app.config import settings as cfg

    monkeypatch.setattr(cfg, "tenant_url_template", "https://{slug}.feohledger.test", raising=True)

    sent: list = []

    async def _fake_send(self, message):  # noqa: ANN001
        sent.append(message)

    from app.services.email_adapters.console_adapter import ConsoleAdapter

    monkeypatch.setattr(ConsoleAdapter, "send", _fake_send, raising=True)

    slug = realdb.info(TENANT).slug
    email = await _create_throwaway_user(realdb, TENANT, password=SEED_PASSWORD)

    async with realdb.client(key=TENANT, role=None) as c:
        # Prove the seed password works before the reset.
        pre_resp = await _login(c, email, SEED_PASSWORD)
        assert pre_resp.status_code == 200, pre_resp.text

        resp = await c.post("/api/auth/forgot-password", json={"email": email})
        assert resp.status_code == 200, resp.text
        assert "sent password reset instructions" in resp.json()["detail"].lower()

        await drain_detached()
        assert len(sent) == 1
        msg = sent[0]
        assert msg.to == email
        assert f"https://{slug}.feohledger.test/login/reset-password?token=" in msg.body_text

        token = msg.body_text.split("token=")[1].split("\n")[0].strip()
        assert token

        new_password = "BrandNewPassw0rd!42"
        reset_resp = await c.post(
            "/api/auth/reset-password",
            json={"token": token, "new_password": new_password},
        )
        assert reset_resp.status_code == 200, reset_resp.text
        assert "reset" in reset_resp.json()["detail"].lower()

        # Old password no longer works.
        old_resp = await _login(c, email, SEED_PASSWORD)
        assert old_resp.status_code == 401

        # New password works.
        new_resp = await _login(c, email, new_password)
        assert new_resp.status_code == 200, new_resp.text

    # Both halves of the credential change are on the tenant trail, PII-free:
    # `{ip}` only — never the token, the new password, or the address.
    from sqlalchemy import select

    from app.models.workflow import AuditLog

    async with realdb.control_sessionmaker()() as s:
        user_id = (await s.execute(select(User.id).where(User.email == email))).scalar_one()
    async with realdb.sessionmaker(TENANT)() as s:
        rows = (
            (
                await s.execute(
                    select(AuditLog)
                    .where(
                        AuditLog.entity_id == user_id,
                        AuditLog.action.like("auth.password_reset.%"),
                    )
                    .order_by(AuditLog.created_at)
                )
            )
            .scalars()
            .all()
        )
    assert [r.action for r in rows] == [
        "auth.password_reset.requested",
        "auth.password_reset.completed",
    ]
    assert rows[0].actor_id is None  # the requester is not authenticated
    assert rows[1].actor_id == user_id
    for row in rows:
        assert set((row.details or {}).keys()) <= {"ip"}
        blob = repr(row.details)
        assert token not in blob and new_password not in blob and email not in blob


@pytest.mark.asyncio
@pytest.mark.legal_unaccepted  # the set-password link must carry acceptance (§495)
async def test_a_passwordless_sso_user_can_set_a_password_once_the_plan_drops_sso(
    realdb, fake_redis, monkeypatch
):
    """Decisions §258: when a tenant's plan stops granting SSO the password
    reopens. An account the IdP provisioned (JIT or SCIM) has NO password, so
    "reopens" only holds if forgot-password can give it one. The harness org
    holds no subscription — the plan a cancelled tenant falls back to."""
    from sqlalchemy.orm.attributes import flag_modified

    from app.config import settings as cfg
    from app.models.organization import Organization
    from app.services.email_adapters.console_adapter import ConsoleAdapter

    monkeypatch.setattr(cfg, "tenant_url_template", "https://{slug}.feohledger.test", raising=True)
    sent: list = []

    async def _fake_send(self, message):  # noqa: ANN001
        sent.append(message)

    monkeypatch.setattr(ConsoleAdapter, "send", _fake_send, raising=True)

    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, realdb.info(TENANT).org_id)
        org.settings = {
            **(org.settings or {}),
            "sso": {
                "enabled": True,
                "sso_only": True,
                "provider": "entra",
                "discovery_url": "https://login.example.com/.well-known/openid-configuration",
                "client_id": "feoh",
                "client_secret_configured": True,
            },
        }
        flag_modified(org, "settings")
        await s.commit()
    email = await _create_throwaway_user(realdb, TENANT, password=None)

    async with realdb.client(key=TENANT, role=None) as c:
        assert (await c.post("/api/auth/forgot-password", json={"email": email})).status_code == 200
        await drain_detached()
        assert len(sent) == 1
        token = sent[0].body_text.split("token=")[1].split("\n")[0].strip()
        new_password = "BrandNewPassw0rd!42"
        # No password yet, so this link SETS the account's first one: its page
        # shows the Terms / Privacy box (decisions §495) and redeeming it
        # without the versions in force is refused, leaving the token usable.
        check = await c.post("/api/auth/reset-password/check", json={"token": token})
        assert check.status_code == 200, check.text
        assert check.json() == {"email": email, "legal_acceptance_required": True}
        unaccepted = await c.post(
            "/api/auth/reset-password", json={"token": token, "new_password": new_password}
        )
        assert unaccepted.status_code == 422, unaccepted.text
        assert unaccepted.json()["detail"]["code"] == "legal_acceptance_required"
        reset = await c.post(
            "/api/auth/reset-password",
            json={
                "token": token,
                "new_password": new_password,
                "accepted_terms_version": CURRENT_LEGAL_VERSIONS["terms"],
                "accepted_privacy_version": CURRENT_LEGAL_VERSIONS["privacy"],
            },
        )
        assert reset.status_code == 200, reset.text
        signed_in = await _login(c, email, new_password)
    assert signed_in.status_code == 200, signed_in.text


@pytest.mark.asyncio
async def test_forgot_password_unknown_email_same_response_no_email_sent(
    realdb, fake_redis, monkeypatch
):
    """Enumeration resistance: an email that matches no account gets the exact
    same response shape as one that does, and never triggers a send."""
    sent: list = []

    async def _fake_send(self, message):  # noqa: ANN001
        sent.append(message)

    from app.services.email_adapters.console_adapter import ConsoleAdapter

    monkeypatch.setattr(ConsoleAdapter, "send", _fake_send, raising=True)

    slug = realdb.info(TENANT).slug
    real_email = role_email(slug, "ap_manager")
    fake_email = f"nobody-{uuid.uuid4().hex[:8]}@nowhere.example"

    async with realdb.client(key=TENANT, role=None) as c:
        real_resp = await c.post("/api/auth/forgot-password", json={"email": real_email})
        fake_resp = await c.post("/api/auth/forgot-password", json={"email": fake_email})
    await drain_detached()

    assert real_resp.status_code == fake_resp.status_code == 200
    assert real_resp.json() == fake_resp.json()
    # Only the real account triggers an outbound send.
    assert len(sent) == 1
    assert sent[0].to == real_email


@pytest.mark.asyncio
async def test_the_response_does_not_wait_for_the_mint_send_or_audit(
    realdb, fake_redis, monkeypatch
):
    """Response time must not say the address exists (decisions §451's shape,
    now on the employee route). The token mint is held on a gate: the 200 has
    to arrive while it is still held, with no mail sent and no audit row
    written, and only releasing the gate produces them."""
    from app.config import settings as cfg
    from app.services import password_reset
    from app.services.email_adapters.console_adapter import ConsoleAdapter

    monkeypatch.setattr(cfg, "tenant_url_template", "https://{slug}.feohledger.test", raising=True)
    sent: list = []

    async def _fake_send(self, message):  # noqa: ANN001
        sent.append(message)

    monkeypatch.setattr(ConsoleAdapter, "send", _fake_send, raising=True)

    gate = asyncio.Event()
    minting = asyncio.Event()
    real_issue = password_reset.issue_reset_token

    async def _gated_issue(user_id, **kwargs):  # noqa: ANN001, ANN003
        minting.set()
        await gate.wait()
        return await real_issue(user_id, **kwargs)

    monkeypatch.setattr(password_reset, "issue_reset_token", _gated_issue)

    email = await _create_throwaway_user(realdb, TENANT, password=SEED_PASSWORD)
    user_id = await _user_id_for(realdb, email)

    async def _audit_rows() -> int:
        async with realdb.sessionmaker(TENANT)() as s:
            rows = await s.execute(
                select(AuditLog.id).where(
                    AuditLog.action == "auth.password_reset.requested",
                    AuditLog.entity_id == user_id,
                )
            )
            return len(rows.all())

    try:
        async with realdb.client(key=TENANT, role=None) as c:
            resp = await c.post("/api/auth/forgot-password", json={"email": email})
        assert resp.status_code == 200, resp.text
        assert not gate.is_set()
        assert sent == []
        assert await _audit_rows() == 0
    finally:
        gate.set()
        await drain_detached()

    assert minting.is_set()
    assert [m.to for m in sent] == [email]
    assert await _audit_rows() == 1


@pytest.mark.asyncio
async def test_a_token_store_failure_answers_like_any_other_request(
    realdb, fake_redis, monkeypatch
):
    """Only a real address reaches the token store, so a 500 there would say
    the address exists. The detached task logs it and the route answers the
    generic 200, sending nothing."""
    from app.services import password_reset
    from app.services.email_adapters.console_adapter import ConsoleAdapter

    sent: list = []

    async def _fake_send(self, message):  # noqa: ANN001
        sent.append(message)

    monkeypatch.setattr(ConsoleAdapter, "send", _fake_send, raising=True)

    async def _down(*args, **kwargs):  # noqa: ANN002, ANN003
        raise ConnectionError("redis down")

    monkeypatch.setattr(password_reset, "issue_reset_token", _down)
    email = await _create_throwaway_user(realdb, TENANT, password=SEED_PASSWORD)
    async with realdb.client(key=TENANT, role=None) as c:
        resp = await c.post("/api/auth/forgot-password", json={"email": email})
    await drain_detached()
    assert resp.status_code == 200
    assert sent == []


@pytest.mark.asyncio
async def test_reset_password_token_is_single_use(realdb, fake_redis, monkeypatch):
    email = await _create_throwaway_user(realdb, TENANT, password=SEED_PASSWORD)

    sent: list = []

    async def _fake_send(self, message):  # noqa: ANN001
        sent.append(message)

    from app.services.email_adapters.console_adapter import ConsoleAdapter

    monkeypatch.setattr(ConsoleAdapter, "send", _fake_send, raising=True)

    async with realdb.client(key=TENANT, role=None) as c:
        resp = await c.post("/api/auth/forgot-password", json={"email": email})
        assert resp.status_code == 200
        await drain_detached()
        token = sent[0].body_text.split("token=")[1].split("\n")[0].strip()

        first = await c.post(
            "/api/auth/reset-password",
            json={"token": token, "new_password": "FirstUseOnly!42"},
        )
        assert first.status_code == 200, first.text

        second = await c.post(
            "/api/auth/reset-password",
            json={"token": token, "new_password": "SecondUseNope!42"},
        )
        assert second.status_code == 400


@pytest.mark.asyncio
async def test_reset_password_expired_token_rejected(realdb, fake_redis):
    """The fake Redis doesn't enforce TTL (same caveat the shared conftest
    stub documents), so expiry is simulated the way the token's OWN
    consumer sees it: the mapping is simply gone — indistinguishable from a
    genuine TTL eviction, which is the point (`consume_reset_token`'s
    docstring: expired and unknown are deliberately the same outcome)."""
    from app.services import password_reset

    # A REAL user: with a random id the reset 400s on the user lookup whether
    # or not the token was evicted, and the test proves nothing about expiry.
    email = await _create_throwaway_user(realdb, TENANT, password=SEED_PASSWORD)
    mk = realdb.control_sessionmaker()
    async with mk() as s:
        from sqlalchemy import select

        user_id = (await s.execute(select(User.id).where(User.email == email))).scalar_one()
    token = await password_reset.issue_reset_token(user_id)
    # Simulate the Redis-side TTL eviction on the store `password_reset`
    # actually reads (the autouse stub — `fake_redis` backs only the session
    # tracking), first proving the token was live.
    store = await password_reset.get_redis()
    assert await password_reset.peek_reset_token(token) == user_id
    await store.delete(password_reset._reset_key(token))

    async with realdb.client(key=TENANT, role=None) as c:
        resp = await c.post(
            "/api/auth/reset-password",
            json={"token": token, "new_password": "WontBeApplied!42"},
        )
    assert resp.status_code == 400


@pytest.mark.asyncio
async def test_reset_password_unknown_token_rejected(realdb, fake_redis):
    async with realdb.client(key=TENANT, role=None) as c:
        resp = await c.post(
            "/api/auth/reset-password",
            json={"token": "not-a-real-token", "new_password": "WontBeApplied!42"},
        )
    assert resp.status_code == 400


@pytest.mark.asyncio
async def test_reset_password_weak_password_rejected(realdb, fake_redis, monkeypatch):
    email = await _create_throwaway_user(realdb, TENANT, password=SEED_PASSWORD)

    sent: list = []

    async def _fake_send(self, message):  # noqa: ANN001
        sent.append(message)

    from app.services.email_adapters.console_adapter import ConsoleAdapter

    monkeypatch.setattr(ConsoleAdapter, "send", _fake_send, raising=True)

    async with realdb.client(key=TENANT, role=None) as c:
        resp = await c.post("/api/auth/forgot-password", json={"email": email})
        assert resp.status_code == 200
        await drain_detached()
        token = sent[0].body_text.split("token=")[1].split("\n")[0].strip()

        weak_resp = await c.post(
            "/api/auth/reset-password",
            json={"token": token, "new_password": "short"},
        )
    assert weak_resp.status_code == 422
    # The broken rule as a coded refusal the page localizes (with its figure),
    # not the validator's English sentence.
    assert weak_resp.json()["detail"]["code"] == "password_too_short"
    assert weak_resp.json()["detail"]["params"] == {"min_length": 12}


async def _user_id_for(realdb, email: str) -> uuid.UUID:
    from sqlalchemy import select

    mk = realdb.control_sessionmaker()
    async with mk() as s:
        return (await s.execute(select(User.id).where(User.email == email))).scalar_one()


@pytest.mark.asyncio
async def test_check_refuses_a_deactivated_account_without_spending_the_token(realdb, fake_redis):
    """`/reset-password/check` mirrors the reset's refusal for an account
    deactivated after the link was issued — and, being a read, leaves the
    token in the store either way."""
    from sqlalchemy import update

    from app.services import password_reset

    email = await _create_throwaway_user(realdb, TENANT, password=SEED_PASSWORD)
    user_id = await _user_id_for(realdb, email)
    token = await password_reset.issue_reset_token(user_id)

    async with realdb.client(key=TENANT, role=None) as c:
        live = await c.post("/api/auth/reset-password/check", json={"token": token})
        assert live.status_code == 200
        # The account has a password, so this is a reset, not a set: no
        # accept box (decisions §495). The refusal below carries no flag at all.
        assert live.json() == {"email": email, "legal_acceptance_required": False}

        mk = realdb.control_sessionmaker()
        async with mk() as s:
            await s.execute(update(User).where(User.id == user_id).values(is_active=False))
            await s.commit()

        refused = await c.post("/api/auth/reset-password/check", json={"token": token})
    assert refused.status_code == 400
    assert refused.json()["detail"] == "Invalid or expired reset link."
    assert await password_reset.peek_reset_token(token) == user_id


@pytest.mark.asyncio
async def test_check_has_its_own_rate_limit_budget(realdb, fake_redis, monkeypatch):
    """20 checks a minute per IP, and spending them does not spend the
    redemption budget — loading the page can never lock out the submit."""
    from app.config import settings as cfg
    from app.services import password_reset

    monkeypatch.setattr(cfg, "rate_limit_enabled", True)
    email = await _create_throwaway_user(realdb, TENANT, password=SEED_PASSWORD)
    token = await password_reset.issue_reset_token(await _user_id_for(realdb, email))

    async with realdb.client(key=TENANT, role=None) as c:
        codes = [
            (await c.post("/api/auth/reset-password/check", json={"token": token})).status_code
            for _ in range(21)
        ]
        assert codes[:20] == [200] * 20
        assert codes[20] == 429

        redeemed = await c.post(
            "/api/auth/reset-password",
            json={"token": token, "new_password": "StillAllowed!42"},
        )
    assert redeemed.status_code == 200, redeemed.text


@pytest.mark.asyncio
async def test_a_removed_member_cannot_reset_a_password(realdb, fake_redis, monkeypatch):
    """Removing someone from a workspace ends their MEMBERSHIP; the account
    stays on (#614 Phase 2, decisions §698). A reset must still be refused at
    all three steps (request, link check, redeem), exactly as it was for a
    deactivated account before the move."""
    from sqlalchemy import update

    from app.models.membership import Membership
    from app.services import password_reset

    sent: list = []

    async def _fake_send(self, message):  # noqa: ANN001
        sent.append(message)

    from app.services.email_adapters.console_adapter import ConsoleAdapter

    monkeypatch.setattr(ConsoleAdapter, "send", _fake_send, raising=True)

    email = await _create_throwaway_user(realdb, TENANT, password=SEED_PASSWORD)
    user_id = await _user_id_for(realdb, email)
    # A link minted while they were still a member...
    token = await password_reset.issue_reset_token(user_id)
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership).where(Membership.user_id == user_id).values(is_active=False)
        )
        await s.commit()

    async with realdb.client(key=TENANT, role=None) as c:
        requested = await c.post("/api/auth/forgot-password", json={"email": email})
        checked = await c.post("/api/auth/reset-password/check", json={"token": token})
        redeemed = await c.post(
            "/api/auth/reset-password",
            json={"token": token, "new_password": "An0ther-Passw0rd!x"},
        )
    await drain_detached()

    # The request answers as for any address, and sends nothing.
    assert requested.status_code == 200
    assert sent == []
    # ...is dead once the membership has ended.
    assert checked.status_code == 400
    assert redeemed.status_code == 400


# ---------------------------------------------------------------------------
# A shared account: the completion is audited where the link was issued
# (#614, decisions §753)
# ---------------------------------------------------------------------------

OTHER = "b"
ACCEPT_CURRENT = {
    "accepted_terms_version": CURRENT_LEGAL_VERSIONS["terms"],
    "accepted_privacy_version": CURRENT_LEGAL_VERSIONS["privacy"],
}


async def _shared_throwaway_user(realdb, *, password: str | None) -> tuple[str, uuid.UUID]:
    """A throwaway account whose OLDEST workspace is `a` and which later
    joined `b` as well. ``(email, user_id)``; removed with its memberships
    when the test ends, like every `_create_throwaway_user` account."""
    from app.models.membership import Membership

    email = await _create_throwaway_user(realdb, TENANT, password=password)
    user_id = await _user_id_for(realdb, email)
    async with realdb.control_sessionmaker()() as s:
        s.add(
            Membership(id=uuid.uuid4(), user_id=user_id, organization_id=realdb.info(OTHER).org_id)
        )
        await s.commit()
    return email, user_id


async def _auth_rows(realdb, key: str, user_id: uuid.UUID) -> list[AuditLog]:
    """Every `auth.*` row about the account in workspace ``key``'s trail."""
    async with realdb.sessionmaker(key)() as s:
        return list(
            (
                await s.execute(
                    select(AuditLog)
                    .where(AuditLog.entity_id == user_id, AuditLog.action.like("auth.%"))
                    .order_by(AuditLog.created_at)
                )
            )
            .scalars()
            .all()
        )


async def _acceptance_workspaces(realdb, user_id: uuid.UUID) -> set[uuid.UUID]:
    """The workspaces the account's acceptance records name. The tests that
    read it are marked `legal_unaccepted`, so the harness has not accepted for
    the account and every record is one the redemption wrote."""
    from app.models.legal_acceptance import LegalAcceptance

    async with realdb.control_sessionmaker()() as s:
        return set(
            (
                await s.execute(
                    select(LegalAcceptance.organization_id).where(
                        LegalAcceptance.user_id == user_id
                    )
                )
            )
            .scalars()
            .all()
        )


async def _request_link_on(realdb, monkeypatch, key: str, email: str) -> str:
    """Ask for a reset on workspace ``key``'s page; the token from the mail."""
    from app.config import settings as cfg
    from app.services.email_adapters.console_adapter import ConsoleAdapter

    monkeypatch.setattr(cfg, "tenant_url_template", "https://{slug}.feohledger.test", raising=True)
    sent: list = []

    async def _fake_send(self, message):  # noqa: ANN001
        sent.append(message)

    monkeypatch.setattr(ConsoleAdapter, "send", _fake_send, raising=True)
    async with realdb.client(key=key, role=None) as c:
        resp = await c.post("/api/auth/forgot-password", json={"email": email})
        assert resp.status_code == 200, resp.text
        await drain_detached()
    assert len(sent) == 1
    assert f"https://{realdb.info(key).slug}.feohledger.test/" in sent[0].body_text
    return sent[0].body_text.split("token=")[1].split("\n")[0].strip()


def _names_nothing_of(rows: list[AuditLog], info) -> None:
    """No row says anything about workspace ``info``: not its id, not its slug."""
    for row in rows:
        blob = repr(row.details)
        assert str(info.org_id) not in blob and info.slug not in blob, blob


@pytest.mark.asyncio
@pytest.mark.legal_unaccepted
async def test_a_shared_accounts_reset_is_audited_in_the_workspace_that_issued_the_link(
    realdb, fake_redis, monkeypatch
):
    """The link is asked for on `b`'s page by an account whose oldest
    workspace is `a`. The completion, and the Terms / Privacy acceptance
    recorded with it, belong to `b`'s trail; `a` learns nothing of either.

    It is REDEEMED through `a`'s page on purpose: the host and headers of the
    redeeming request are whatever the holder of the link sends, so they must
    not choose the trail. The token's own record does.
    """
    a, b = realdb.info(TENANT), realdb.info(OTHER)
    # No password yet, so the link is a set-password and carries acceptance.
    email, user_id = await _shared_throwaway_user(realdb, password=None)
    token = await _request_link_on(realdb, monkeypatch, OTHER, email)

    async with realdb.client(key=TENANT, role=None) as c:
        done = await c.post(
            "/api/auth/reset-password",
            json={"token": token, "new_password": "Sh4red-Account!x", **ACCEPT_CURRENT},
        )
    assert done.status_code == 200, done.text

    in_b = await _auth_rows(realdb, OTHER, user_id)
    assert sorted(r.action for r in in_b) == [
        "auth.legal.accepted",
        "auth.password_reset.completed",
        "auth.password_reset.requested",
    ]
    assert await _auth_rows(realdb, TENANT, user_id) == []
    assert await _acceptance_workspaces(realdb, user_id) == {b.org_id}

    # What the rows hold: the address the request came from, and for the
    # acceptance the versions and where it was given. Nothing of `a`.
    by_action = {r.action: r for r in in_b}
    assert set(by_action["auth.password_reset.completed"].details) == {"ip"}
    assert set(by_action["auth.legal.accepted"].details) == {"versions", "source", "ip"}
    _names_nothing_of(in_b, a)


@pytest.mark.asyncio
@pytest.mark.legal_unaccepted
async def test_a_reset_falls_back_once_the_issuing_workspace_has_ended_the_membership(
    realdb, fake_redis, monkeypatch
):
    """`b` removes the person between the request and the redemption. `b`
    holds no such member any more, so nothing more is written there: the
    completion goes to the account's oldest active workspace (decisions §720's
    rule), and says nothing about `b`."""
    from sqlalchemy import update

    from app.models.membership import Membership

    a, b = realdb.info(TENANT), realdb.info(OTHER)
    email, user_id = await _shared_throwaway_user(realdb, password=None)
    token = await _request_link_on(realdb, monkeypatch, OTHER, email)
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership)
            .where(Membership.user_id == user_id, Membership.organization_id == b.org_id)
            .values(is_active=False)
        )
        await s.commit()

    # Redeemed on `b`'s page: the page does not bring the row back either.
    async with realdb.client(key=OTHER, role=None) as c:
        done = await c.post(
            "/api/auth/reset-password",
            json={"token": token, "new_password": "Sh4red-Account!y", **ACCEPT_CURRENT},
        )
    assert done.status_code == 200, done.text

    assert [r.action for r in await _auth_rows(realdb, OTHER, user_id)] == [
        "auth.password_reset.requested"
    ]
    in_a = await _auth_rows(realdb, TENANT, user_id)
    assert sorted(r.action for r in in_a) == [
        "auth.legal.accepted",
        "auth.password_reset.completed",
    ]
    assert await _acceptance_workspaces(realdb, user_id) == {a.org_id}
    _names_nothing_of(in_a, b)


@pytest.mark.asyncio
@pytest.mark.legal_unaccepted
async def test_an_invites_set_password_is_audited_in_the_inviting_workspace(
    realdb, fake_redis, monkeypatch
):
    """Every set-password link (an admin's invite or reset, a partner's
    provisioning, the operator's script) is minted by `mint_employee_link`,
    which records the sending workspace the same way."""
    from app.api.set_password_links import mint_employee_link
    from app.config import settings as cfg

    monkeypatch.setattr(cfg, "tenant_url_template", "https://{slug}.feohledger.test", raising=True)
    a, b = realdb.info(TENANT), realdb.info(OTHER)
    _, user_id = await _shared_throwaway_user(realdb, password=None)
    link = await mint_employee_link(
        b.slug, None, user_id, organization_id=b.org_id, set_password=True
    )
    token = link.split("token=")[1].split("&")[0]

    async with realdb.client(key=TENANT, role=None) as c:
        done = await c.post(
            "/api/auth/reset-password",
            json={"token": token, "new_password": "Inv1ted-Account!x", **ACCEPT_CURRENT},
        )
    assert done.status_code == 200, done.text

    in_b = await _auth_rows(realdb, OTHER, user_id)
    assert sorted(r.action for r in in_b) == [
        "auth.legal.accepted",
        "auth.password_reset.completed",
    ]
    assert await _auth_rows(realdb, TENANT, user_id) == []
    assert await _acceptance_workspaces(realdb, user_id) == {b.org_id}
    _names_nothing_of(in_b, a)


@pytest.mark.asyncio
async def test_a_link_that_records_no_workspace_is_audited_in_the_oldest(realdb, fake_redis):
    """A token stored before the workspace was recorded (or minted without
    one) still redeems, and is audited as every reset was before."""
    from app.services import password_reset

    _, user_id = await _shared_throwaway_user(realdb, password=SEED_PASSWORD)
    token = await password_reset.issue_reset_token(user_id)
    async with realdb.client(key=OTHER, role=None) as c:
        done = await c.post(
            "/api/auth/reset-password", json={"token": token, "new_password": "L3gacy-Link!xyz"}
        )
    assert done.status_code == 200, done.text
    assert [r.action for r in await _auth_rows(realdb, TENANT, user_id)] == [
        "auth.password_reset.completed"
    ]
    assert await _auth_rows(realdb, OTHER, user_id) == []


@pytest.mark.asyncio
async def test_the_token_record_carries_its_workspace_and_reads_the_old_shape():
    from app.services import password_reset

    user_id, org_id = uuid.uuid4(), uuid.uuid4()
    r = await password_reset.get_redis()

    token = await password_reset.issue_reset_token(user_id, organization_id=org_id)
    stored = await r.get(password_reset._reset_key(token))
    # Account cleanup finds the link by its account whatever else it names.
    assert password_reset.stored_owner(stored) == str(user_id)
    assert await password_reset.peek_reset_token(token) == user_id
    assert await password_reset.consume_reset_token(token) == (user_id, org_id)
    assert await password_reset.consume_reset_token(token) is None  # single-use

    # The shape every link had before: the account alone.
    bare = await password_reset.issue_reset_token(user_id)
    assert await password_reset.consume_reset_token(bare) == (user_id, None)

    # A workspace part that is not an id voids the record; it is not dropped
    # to leave a usable link. Nor does a portal-shaped or doubled value read.
    gen = await password_reset._current_gen(r, password_reset.PASSWORD_RESET_PREFIX, str(user_id))
    for subject in (
        f"not-an-id:{user_id}",
        f"{org_id}:{org_id}:{user_id}",
        f"some-slug:{user_id}",
        f":{user_id}",
    ):
        forged = await password_reset.issue_reset_token(user_id)
        await r.setex(password_reset._reset_key(forged), 60, f"{subject}#{gen}")
        assert await password_reset.peek_reset_token(forged) is None, subject
        assert await password_reset.consume_reset_token(forged) is None, subject


def test_every_minter_names_the_workspace_its_link_is_issued_for():
    """`issue_reset_token` takes the workspace as an optional keyword (a token
    stored without one must stay readable), so leaving it out is silent: the
    completion would go back to the account's oldest workspace. Every call
    under `app/` and `scripts/` passes it."""
    import ast
    from pathlib import Path

    backend = Path(__file__).resolve().parents[1]
    calls: list[str] = []
    missing: list[str] = []
    for root in (backend / "app", backend / "scripts"):
        for source in sorted(root.rglob("*.py")):
            for node in ast.walk(ast.parse(source.read_text())):
                if not isinstance(node, ast.Call):
                    continue
                name = getattr(node.func, "attr", None) or getattr(node.func, "id", None)
                if name not in ("issue_reset_token", "mint_employee_link"):
                    continue
                where = f"{source.relative_to(backend)}:{node.lineno}"
                calls.append(where)
                if "organization_id" not in {kw.arg for kw in node.keywords}:
                    missing.append(where)
    assert len(calls) >= 11, calls  # the walk found the call sites it is about
    assert missing == []
