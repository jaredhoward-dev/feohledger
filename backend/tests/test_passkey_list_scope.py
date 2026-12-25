"""Which of an account's passkeys a session is told about (#614).

A passkey row carries the host it is bound to (which may be another
workspace's own domain), the label the person gave it and when it was last
used. To a session the account itself established, all of them are listed.
Any other session is shown the passkeys the current host can use and no
others, in the same shape, and nothing else it can ask says more exist: a
removal by id and the passkey step-up answer as they would for an account
without them (``api/auth._passkeys_shown_to``).
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import delete, select

from app.models.webauthn_credential import WebAuthnCredential
from app.services import webauthn_rp
from app.services.passkey_workspaces import registration
from tests._session_records import (
    client_with,
    idp_session,
    install_session_store,
    membership_id,
    password_session,
)
from tests._two_workspace import two_workspace_account

pytestmark = pytest.mark.asyncio

#: A host only the OTHER workspace would have: its own sign-in domain.
ELSEWHERE_HOST = "ap.zkb614-elsewhere.test"
ELSEWHERE_NAME = "ZKB614-OFFICE-KEY"
HERE_NAME = "QXA614-LAPTOP-KEY"


@pytest.fixture
def session_redis(monkeypatch):
    return install_session_store(monkeypatch)


async def _add_passkeys(realdb, user_id, *, here: bool = True) -> dict[str, uuid.UUID]:
    ids = {"elsewhere": uuid.uuid4()}
    async with realdb.control_sessionmaker()() as s:
        s.add(
            WebAuthnCredential(
                id=ids["elsewhere"],
                user_id=user_id,
                credential_id=f"handle-elsewhere-{uuid.uuid4().hex}",
                public_key="PUBLIC-KEY-MATERIAL",
                rp_id=ELSEWHERE_HOST,
                name=ELSEWHERE_NAME,
            )
        )
        if here:
            ids["here"] = uuid.uuid4()
            s.add(
                WebAuthnCredential(
                    id=ids["here"],
                    user_id=user_id,
                    credential_id=f"handle-here-{uuid.uuid4().hex}",
                    public_key="PUBLIC-KEY-MATERIAL",
                    rp_id=webauthn_rp.platform_rp_id(),
                    name=HERE_NAME,
                )
            )
            # Registered from this workspace, so its label is shown here
            # (decisions §951, `test_passkey_workspaces.py`).
            home = await membership_id(realdb, "a", user_id)
            s.add(registration(credential_id=ids["here"], membership_id=home))
        await s.commit()
    return ids


async def _drop_passkeys(realdb, user_id) -> None:
    async with realdb.control_sessionmaker()() as s:
        await s.execute(delete(WebAuthnCredential).where(WebAuthnCredential.user_id == user_id))
        await s.commit()


async def _passkey_ids(realdb, user_id) -> set[uuid.UUID]:
    async with realdb.control_sessionmaker()() as s:
        return set(
            (
                await s.execute(
                    select(WebAuthnCredential.id).where(WebAuthnCredential.user_id == user_id)
                )
            ).scalars()
        )


@pytest.fixture
async def shared(realdb):
    async with two_workspace_account(realdb) as account:
        try:
            yield account
        finally:
            await _drop_passkeys(realdb, account.user_id)


async def test_the_accounts_own_session_lists_every_passkey(realdb, shared, session_redis):
    ids = await _add_passkeys(realdb, shared.user_id)
    token = await password_session(realdb, "a", shared.email)
    async with client_with(realdb, "a", token) as c:
        r = await c.get("/api/auth/mfa/passkey")
    assert r.status_code == 200, r.text
    listed = {row["id"]: row for row in r.json()}
    assert set(listed) == {str(ids["here"]), str(ids["elsewhere"])}
    elsewhere = listed[str(ids["elsewhere"])]
    assert (elsewhere["name"], elsewhere["rp_id"], elsewhere["usable_here"]) == (
        ELSEWHERE_NAME,
        ELSEWHERE_HOST,
        False,
    )
    assert listed[str(ids["here"])]["usable_here"] is True


async def test_an_idp_session_is_shown_only_the_passkeys_this_host_can_use(
    realdb, shared, session_redis
):
    ids = await _add_passkeys(realdb, shared.user_id)
    token = await idp_session(realdb, "a", shared.user_id, membership=shared.membership_a)
    async with client_with(realdb, "a", token) as c:
        r = await c.get("/api/auth/mfa/passkey")
    assert r.status_code == 200, r.text
    rows = r.json()
    # One row, in the list's own shape, and nothing about the other anywhere.
    assert [(row["id"], row["name"], row["usable_here"]) for row in rows] == [
        (str(ids["here"]), HERE_NAME, True)
    ]
    assert set(rows[0]) == {
        "id",
        "name",
        "transports",
        "created_at",
        "last_used_at",
        "rp_id",
        "usable_here",
    }
    assert ELSEWHERE_HOST not in r.text and ELSEWHERE_NAME not in r.text
    assert str(ids["elsewhere"]) not in r.text


async def test_an_idp_session_with_nothing_usable_here_reads_an_empty_list(
    realdb, shared, session_redis
):
    """The same answer as an account with no passkey at all."""
    token = await idp_session(realdb, "a", shared.user_id, membership=shared.membership_a)
    async with client_with(realdb, "a", token) as c:
        none_at_all = await c.get("/api/auth/mfa/passkey")
        await _add_passkeys(realdb, shared.user_id, here=False)
        only_elsewhere = await c.get("/api/auth/mfa/passkey")
    assert none_at_all.status_code == only_elsewhere.status_code == 200
    assert none_at_all.json() == only_elsewhere.json() == []


async def test_the_narrowing_does_not_depend_on_the_accounts_other_workspaces(
    realdb, session_redis
):
    """An account only this workspace uses is answered the same way: the rule
    reads how the session signed in, nothing else."""
    user_id = realdb.info("a").users["ap_manager"]
    try:
        ids = await _add_passkeys(realdb, user_id)
        token = await idp_session(realdb, "a", user_id)
        async with client_with(realdb, "a", token) as c:
            r = await c.get("/api/auth/mfa/passkey")
        assert [row["id"] for row in r.json()] == [str(ids["here"])]
        assert ELSEWHERE_HOST not in r.text
    finally:
        await _drop_passkeys(realdb, user_id)


async def test_an_idp_session_cannot_remove_a_passkey_it_is_not_shown(
    realdb, shared, session_redis
):
    """The same 404 as an id that does not exist, before any step-up."""
    ids = await _add_passkeys(realdb, shared.user_id)
    token = await idp_session(realdb, "a", shared.user_id, membership=shared.membership_a)
    async with client_with(realdb, "a", token) as c:
        hidden = await c.request(
            "DELETE", f"/api/auth/mfa/passkey/{ids['elsewhere']}", json={"password": "anything"}
        )
        unknown = await c.request(
            "DELETE", f"/api/auth/mfa/passkey/{uuid.uuid4()}", json={"password": "anything"}
        )
    assert hidden.status_code == unknown.status_code == 404
    assert hidden.json() == unknown.json() == {"detail": "Passkey not found"}
    assert await _passkey_ids(realdb, shared.user_id) == set(ids.values())


async def test_the_passkey_step_up_names_no_other_host_to_an_idp_session(
    realdb, shared, session_redis, monkeypatch
):
    """With a passkey only on another host, the step-up ceremony has nothing
    to offer here. The account's own session is told where the passkey lives;
    an identity-provider session gets the answer of an account with none."""
    from app.config import settings

    monkeypatch.setattr(settings, "mfa_enabled", True)
    token = await idp_session(realdb, "a", shared.user_id, membership=shared.membership_a)
    async with client_with(realdb, "a", token) as c:
        none_at_all = await c.post(
            "/api/auth/mfa/step-up/passkey", json={"operation": "passkey_register"}
        )
        await _add_passkeys(realdb, shared.user_id, here=False)
        only_elsewhere = await c.post(
            "/api/auth/mfa/step-up/passkey", json={"operation": "passkey_register"}
        )
    assert none_at_all.status_code == only_elsewhere.status_code == 400
    assert (
        none_at_all.json()
        == only_elsewhere.json()
        == {
            "detail": {
                "code": "passkey_not_registered",
                "message": "No passkey registered",
                "params": {},
            }
        }
    )
