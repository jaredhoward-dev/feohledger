"""What each workspace is told of an account's passkeys (decisions §951).

Every workspace on a platform subdomain can use the same passkeys, so a
passkey's label, dates and last use reached all of them. Here one account in
two workspaces signs in and steps up with a software authenticator over the
real routes, and each workspace's identity-provider session is shown what
happened in that workspace and nothing that happened in the other.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select, text, update

from app.models.webauthn_credential import WebAuthnCredential
from app.models.webauthn_credential_workspace import WebAuthnCredentialWorkspace
from app.services import passkey_workspaces, webauthn_rp
from tests._session_records import (
    PASSWORD,
    client_with,
    idp_session,
    install_session_store,
    password_session,
)
from tests._two_workspace import two_workspace_account
from tests.test_webauthn import SoftAuthenticator

pytestmark = pytest.mark.asyncio

LABEL = "ZKB614-OFFICE-KEY"
LONG_AGO = datetime(2025, 1, 2, tzinfo=UTC)


@pytest.fixture
def session_redis(monkeypatch):
    fake = install_session_store(monkeypatch)

    async def _get_redis():
        return fake

    # The ceremony module holds its own reference; the shared client belongs to
    # whichever event loop opened it.
    monkeypatch.setattr("app.services.webauthn.get_redis", _get_redis)
    return fake


@pytest.fixture
def mfa_on(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "mfa_enabled", True)


@pytest.fixture
async def shared(realdb, session_redis):
    async with two_workspace_account(realdb) as account:
        try:
            yield account
        finally:
            async with realdb.control_sessionmaker()() as s:
                await s.execute(
                    delete(WebAuthnCredential).where(WebAuthnCredential.user_id == account.user_id)
                )
                await s.commit()


async def _add_passkey(realdb, user_id, *, name=LABEL, last_used_at=None) -> uuid.UUID:
    """A passkey on the platform host that predates the per-workspace rows."""
    cred_id = uuid.uuid4()
    async with realdb.control_sessionmaker()() as s:
        s.add(
            WebAuthnCredential(
                id=cred_id,
                user_id=user_id,
                credential_id=f"handle-{uuid.uuid4().hex}",
                public_key="PUBLIC-KEY-MATERIAL",
                rp_id=webauthn_rp.platform_rp_id(),
                name=name,
                last_used_at=last_used_at,
            )
        )
        await s.commit()
    return cred_id


async def _row(realdb, cred_id, membership_id) -> WebAuthnCredentialWorkspace | None:
    async with realdb.control_sessionmaker()() as s:
        return await s.get(WebAuthnCredentialWorkspace, (cred_id, membership_id))


async def _account_last_use(realdb, cred_id) -> datetime | None:
    async with realdb.control_sessionmaker()() as s:
        return (
            await s.execute(
                select(WebAuthnCredential.last_used_at).where(WebAuthnCredential.id == cred_id)
            )
        ).scalar_one()


async def _use(realdb, cred_id, membership_id, at) -> None:
    async with realdb.control_sessionmaker()() as s:
        await passkey_workspaces.record_use(
            s, credential_id=cred_id, membership_id=membership_id, at=at
        )


async def _listed(realdb, key: str, token: str) -> list[dict]:
    async with client_with(realdb, key, token) as c:
        r = await c.get("/api/auth/mfa/passkey")
    assert r.status_code == 200, r.text
    return r.json()


async def _register(realdb, key: str, token: str, name: str) -> tuple[SoftAuthenticator, dict]:
    soft = SoftAuthenticator()
    async with client_with(realdb, key, token) as c:
        start = await c.post("/api/auth/mfa/passkey/register", json={"password": PASSWORD})
        assert start.status_code == 200, start.text
        created = soft.create(start.json()["options"]["challenge"])
        done = await c.post(
            "/api/auth/mfa/passkey/register/verify",
            json={"credential": json.loads(created), "name": name},
        )
    assert done.status_code == 200, done.text
    return soft, done.json()


async def _sign_in(realdb, key: str, email: str, soft: SoftAuthenticator) -> str:
    async with realdb.client(key=key, role=None) as c:
        login = await c.post("/api/auth/login", json={"email": email, "password": PASSWORD})
        assert login.status_code == 200, login.text
        challenge = login.json()["mfa_challenge_token"]
        start = await c.post(
            "/api/auth/mfa/passkey/authenticate", json={"challenge_token": challenge}
        )
        assert start.status_code == 200, start.text
        assertion = soft.get(start.json()["options"]["challenge"])
        done = await c.post(
            "/api/auth/mfa/passkey/authenticate/verify",
            json={"challenge_token": challenge, "credential": json.loads(assertion)},
        )
    assert done.status_code == 200, done.text
    return done.json()["access_token"]


async def test_a_sign_in_is_a_last_use_in_its_own_workspace_only(realdb, shared, mfa_on):
    """Registered and used in `b`: `a` is told of a passkey nobody named and
    nobody has used, and `b` of its own sign-in. The person's session is told
    everything, from either workspace."""
    own_b = await password_session(realdb, "b", shared.email)
    soft, saved = await _register(realdb, "b", own_b, LABEL)
    cred_id = uuid.UUID(saved["id"])
    assert (saved["name"], saved["last_used_at"]) == (LABEL, None)
    assert (await _row(realdb, cred_id, shared.membership_b)).registered_here is True
    assert await _row(realdb, cred_id, shared.membership_a) is None

    own_b = await _sign_in(realdb, "b", shared.email, soft)
    used_at = await _account_last_use(realdb, cred_id)
    assert used_at is not None
    assert (await _row(realdb, cred_id, shared.membership_b)).last_used_at == used_at
    assert await _row(realdb, cred_id, shared.membership_a) is None

    idp_a = await idp_session(realdb, "a", shared.user_id, membership=shared.membership_a)
    idp_b = await idp_session(realdb, "b", shared.user_id, membership=shared.membership_b)
    [in_a] = await _listed(realdb, "a", idp_a)
    assert in_a == {
        "id": str(cred_id),
        "name": passkey_workspaces.UNNAMED,
        "transports": saved["transports"],
        "created_at": None,
        "last_used_at": None,
        "rp_id": webauthn_rp.platform_rp_id(),
        "usable_here": True,
    }
    [in_b] = await _listed(realdb, "b", idp_b)
    assert (in_b["name"], in_b["created_at"]) == (LABEL, None)
    assert datetime.fromisoformat(in_b["last_used_at"]) == used_at

    # The full picture, and a use in `a` now shows there.
    own_a = await _sign_in(realdb, "a", shared.email, soft)
    latest = await _account_last_use(realdb, cred_id)
    assert latest > used_at
    for key, token in (("a", own_a), ("b", own_b)):
        [mine] = await _listed(realdb, key, token)
        assert mine["name"] == LABEL and mine["created_at"] is not None
        assert datetime.fromisoformat(mine["last_used_at"]) == latest
    [in_a] = await _listed(realdb, "a", idp_a)
    assert datetime.fromisoformat(in_a["last_used_at"]) == latest
    assert in_a["name"] == passkey_workspaces.UNNAMED
    [in_b] = await _listed(realdb, "b", idp_b)
    assert datetime.fromisoformat(in_b["last_used_at"]) == used_at


async def test_a_step_up_is_a_use_in_the_workspace_it_was_made_in(realdb, shared, mfa_on):
    own_b = await password_session(realdb, "b", shared.email)
    soft, saved = await _register(realdb, "b", own_b, LABEL)
    cred_id = uuid.UUID(saved["id"])
    idp_a = await idp_session(realdb, "a", shared.user_id, membership=shared.membership_a)
    async with client_with(realdb, "a", idp_a) as c:
        start = await c.post("/api/auth/mfa/step-up/passkey", json={"operation": "totp_enroll"})
        assert start.status_code == 200, start.text
        assertion = soft.get(start.json()["options"]["challenge"])
        done = await c.post("/api/auth/mfa/enroll", json={"assertion": json.loads(assertion)})
        assert done.status_code == 200, done.text
    here = await _row(realdb, cred_id, shared.membership_a)
    assert here.last_used_at == await _account_last_use(realdb, cred_id)
    assert here.registered_here is False
    assert (await _row(realdb, cred_id, shared.membership_b)).last_used_at is None


async def test_a_use_that_cannot_be_recorded_does_not_fail_the_sign_in(
    realdb, shared, mfa_on, caplog
):
    """The membership row is held elsewhere, as a workspace closure holds it:
    the write gives up on its bounded wait and says so, the sign-in succeeds,
    the counter has moved, and the bound is not left on the connection."""
    own_b = await password_session(realdb, "b", shared.email)
    soft, saved = await _register(realdb, "b", own_b, LABEL)
    cred_id = uuid.UUID(saved["id"])
    async with realdb.control_sessionmaker()() as blocker:
        await blocker.execute(
            text("SELECT 1 FROM memberships WHERE id = :m FOR UPDATE"), {"m": shared.membership_a}
        )
        with caplog.at_level(logging.WARNING, logger="app.services.passkey_workspaces"):
            assert await _sign_in(realdb, "a", shared.email, soft)
        await blocker.rollback()
    assert await _row(realdb, cred_id, shared.membership_a) is None
    async with realdb.control_sessionmaker()() as s:
        cred = await s.get(WebAuthnCredential, cred_id)
        assert cred.sign_count == soft.sign_count == 1
        assert cred.last_used_at is not None
    [record] = [r for r in caplog.records if r.name == "app.services.passkey_workspaces"]
    assert "was not recorded" in record.getMessage()
    assert str(shared.membership_a) not in record.getMessage()


async def test_the_session_is_usable_and_unbounded_after_a_failed_record(realdb, shared):
    cred_id = await _add_passkey(realdb, shared.user_id)
    async with realdb.control_sessionmaker()() as s:
        loaded = await s.get(WebAuthnCredential, cred_id)
        # No such membership: the foreign key refuses it.
        await passkey_workspaces.record_use(
            s, credential_id=cred_id, membership_id=uuid.uuid4(), at=LONG_AGO
        )
        assert loaded.name == LABEL
        assert (await s.execute(text("SHOW lock_timeout"))).scalar_one() == "0"


async def test_only_a_database_error_is_swallowed(realdb, shared, monkeypatch):
    def _broken(*_a, **_k):
        raise RuntimeError("a bug, not an outage")

    cred_id = await _add_passkey(realdb, shared.user_id)
    async with realdb.control_sessionmaker()() as s:
        monkeypatch.setattr(s, "begin_nested", _broken)
        with pytest.raises(RuntimeError):
            await passkey_workspaces.record_use(
                s, credential_id=cred_id, membership_id=shared.membership_a, at=LONG_AGO
            )


async def test_an_earlier_use_never_replaces_a_later_one(realdb, shared):
    cred_id = await _add_passkey(realdb, shared.user_id)
    later = LONG_AGO + timedelta(hours=1)
    await _use(realdb, cred_id, shared.membership_a, later)
    await _use(realdb, cred_id, shared.membership_a, LONG_AGO)
    assert (await _row(realdb, cred_id, shared.membership_a)).last_used_at == later


async def test_a_passkey_from_before_the_table_shows_no_last_use(realdb, shared):
    """Its last use is known, but not where: only the person is told it."""
    cred_id = await _add_passkey(realdb, shared.user_id, last_used_at=LONG_AGO)
    idp_a = await idp_session(realdb, "a", shared.user_id, membership=shared.membership_a)
    [told] = await _listed(realdb, "a", idp_a)
    assert (told["name"], told["created_at"], told["last_used_at"]) == ("Passkey", None, None)
    own_a = await password_session(realdb, "a", shared.email)
    [mine] = await _listed(realdb, "a", own_a)
    assert (mine["id"], mine["name"]) == (str(cred_id), LABEL)
    assert datetime.fromisoformat(mine["last_used_at"]) == LONG_AGO


async def test_a_use_elsewhere_changes_nothing_a_workspace_session_reads(realdb, shared, mfa_on):
    """Not the rows, not their order, not the order the step-up offers them
    in. Rewriting a row moves it in an unordered read."""
    ids = [await _add_passkey(realdb, shared.user_id, name=f"{LABEL}-{n}") for n in range(4)]
    idp_a = await idp_session(realdb, "a", shared.user_id, membership=shared.membership_a)

    async def _offered() -> list[str]:
        async with client_with(realdb, "a", idp_a) as c:
            r = await c.post("/api/auth/mfa/step-up/passkey", json={"operation": "totp_enroll"})
        assert r.status_code == 200, r.text
        return [c["id"] for c in r.json()["options"]["allowCredentials"]]

    before, offered = await _listed(realdb, "a", idp_a), await _offered()
    assert [row["id"] for row in before] == sorted(str(i) for i in ids)
    for cred_id in (ids[0], ids[2]):
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(WebAuthnCredential)
                .where(WebAuthnCredential.id == cred_id)
                .values(last_used_at=datetime.now(UTC), sign_count=5)
            )
            await s.commit()
        await _use(realdb, cred_id, shared.membership_b, datetime.now(UTC))
    assert await _listed(realdb, "a", idp_a) == before
    assert await _offered() == offered


@pytest.mark.parametrize("removed_from", ["a", "b"])
async def test_the_removal_row_carries_the_label_only_where_it_was_typed(
    realdb, shared, mfa_on, monkeypatch, removed_from
):
    from app.api import auth as auth_api

    own_b = await password_session(realdb, "b", shared.email)
    soft, saved = await _register(realdb, "b", own_b, LABEL)
    token = await _sign_in(realdb, removed_from, shared.email, soft)
    rows: list[dict] = []

    async def _record(**kwargs):
        rows.append(kwargs)

    monkeypatch.setattr(auth_api, "dispatch_auth_audit", _record)
    async with client_with(realdb, removed_from, token) as c:
        r = await c.request(
            "DELETE", f"/api/auth/mfa/passkey/{saved['id']}", json={"password": PASSWORD}
        )
    assert r.status_code == 204, r.text
    [details] = [x["details"] for x in rows if x["action"] == "auth.mfa.passkey.removed"]
    expected = {"factor": "passkey", "credential": saved["id"]}
    assert details == (expected | {"name": LABEL} if removed_from == "b" else expected)
    # The rows went with the passkey.
    for membership in (shared.membership_a, shared.membership_b):
        assert await _row(realdb, uuid.UUID(saved["id"]), membership) is None


async def test_leaving_a_workspace_takes_its_row_and_no_other(realdb, shared):
    from app.models.membership import Membership
    from app.models.user import User
    from app.services.memberships import remove_membership

    cred_id = await _add_passkey(realdb, shared.user_id)
    await _use(realdb, cred_id, shared.membership_a, LONG_AGO)
    await _use(realdb, cred_id, shared.membership_b, LONG_AGO)
    async with realdb.control_sessionmaker()() as s:
        await remove_membership(
            s,
            await s.get(User, shared.user_id),
            await s.get(Membership, shared.membership_b),
        )
        await s.commit()
    assert await _row(realdb, cred_id, shared.membership_b) is None
    assert await _row(realdb, cred_id, shared.membership_a) is not None


async def test_an_erasure_takes_every_row(realdb, shared):
    from app.services.privacy_erasure import ErasureResult, _erase_auth_material

    cred_id = await _add_passkey(realdb, shared.user_id)
    await _use(realdb, cred_id, shared.membership_a, LONG_AGO)
    await _use(realdb, cred_id, shared.membership_b, LONG_AGO)
    async with realdb.control_sessionmaker()() as s:
        await _erase_auth_material(subject_id=shared.user_id, control_db=s, result=ErasureResult())
        await s.commit()
    assert await _row(realdb, cred_id, shared.membership_a) is None
    assert await _row(realdb, cred_id, shared.membership_b) is None


async def test_deleting_a_workspace_takes_its_rows_and_leaves_the_passkey(realdb, shared):
    """By the statement the deletion runs, for a member homed elsewhere."""
    from app.services.tenant_deletion import CONTROL_DELETIONS

    cred_id = await _add_passkey(realdb, shared.user_id)
    await _use(realdb, cred_id, shared.membership_a, LONG_AGO)
    await _use(realdb, cred_id, shared.membership_b, LONG_AGO)
    sql = dict(CONTROL_DELETIONS)["webauthn_credential_workspaces"]
    async with realdb.control_sessionmaker()() as s:
        await s.execute(text(sql), {"org": shared.b.org_id})
        await s.commit()
    assert await _row(realdb, cred_id, shared.membership_b) is None
    assert await _row(realdb, cred_id, shared.membership_a) is not None
    assert await _account_last_use(realdb, cred_id) is None


async def test_the_persons_own_export_says_where_each_passkey_was_used(realdb, shared):
    cred_id = await _add_passkey(realdb, shared.user_id, last_used_at=LONG_AGO)
    await _use(realdb, cred_id, shared.membership_a, LONG_AGO)
    async with realdb.control_sessionmaker()() as s:
        s.add(
            passkey_workspaces.registration(
                credential_id=cred_id, membership_id=shared.membership_b
            )
        )
        await s.commit()
    token = await password_session(realdb, "a", shared.email)
    async with client_with(realdb, "a", token) as c:
        r = await c.post("/api/auth/account/export", json={"step_up": {"password": PASSWORD}})
    assert r.status_code == 200, r.text
    [passkey] = r.json()["data"]["passkeys"]
    assert passkey["name"] == LABEL
    assert sorted(passkey["workspaces"], key=lambda w: w["workspace"]) == sorted(
        [
            {
                "workspace": shared.a.slug,
                "registered_here": False,
                "last_used_at": passkey["last_used_at"],
            },
            {"workspace": shared.b.slug, "registered_here": True, "last_used_at": None},
        ],
        key=lambda w: w["workspace"],
    )
