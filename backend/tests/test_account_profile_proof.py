"""The account's name and email language are changed only from a session the
person opened themselves (#614, design rule 5: account-level changes are the
person's own act).

``PATCH /api/auth/me`` writes ``users.full_name`` and ``users.locale``. Both
belong to the account, which several workspaces may share: each of them shows
the name beside its records, and mail from all of them is written in the
language. The rule (``api/auth._may_change_account_profile``):

* a session a workspace's identity provider established never changes them,
  on any account, with one answer that does not depend on the account's other
  workspaces;
* a session the account's password established changes them on an account
  with one membership, and on a shared account only while it is the account's
  own proof in full.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select, update

from app.models.membership import Membership
from app.models.user import User
from tests._session_records import (
    client_with,
    idp_session,
    install_session_store,
    password_session,
)
from tests._two_workspace import two_workspace_account

pytestmark = pytest.mark.asyncio

REFUSAL = {
    "code": "account_proof_required",
    "message": "Sign in with your own password or passkey to change your name or language.",
    "params": {},
}


@pytest.fixture
def session_redis(monkeypatch):
    return install_session_store(monkeypatch)


async def _account(realdb, user_id) -> tuple[str, str | None]:
    async with realdb.control_sessionmaker()() as s:
        return (
            await s.execute(select(User.full_name, User.locale).where(User.id == user_id))
        ).one()


@pytest.fixture
async def shared(realdb):
    """The two-workspace account, its name and language put back afterwards
    (control-plane rows outlive a test)."""
    async with two_workspace_account(realdb) as account:
        name, locale = await _account(realdb, account.user_id)
        try:
            yield account
        finally:
            async with realdb.control_sessionmaker()() as s:
                await s.execute(
                    update(User)
                    .where(User.id == account.user_id)
                    .values(full_name=name, locale=locale, mfa_enabled=False)
                )
                await s.commit()


@pytest.fixture
async def sole(realdb):
    """An account only workspace `a` uses, restored afterwards."""
    user_id = realdb.info("a").users["ap_manager"]
    name, locale = await _account(realdb, user_id)
    try:
        yield user_id, realdb.email("a", "ap_manager")
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(User)
                .where(User.id == user_id)
                .values(full_name=name, locale=locale, mfa_enabled=False)
            )
            await s.commit()


async def test_an_idp_session_does_not_change_a_shared_accounts_name_or_language(
    realdb, shared, session_redis
):
    before = await _account(realdb, shared.user_id)
    token = await idp_session(realdb, "a", shared.user_id, membership=shared.membership_a)
    async with client_with(realdb, "a", token) as c:
        for body in (
            {"full_name": "Written From A"},
            {"locale": "de"},
            {"locale": ""},
            {"full_name": "Written From A", "locale": "fr"},
        ):
            r = await c.patch("/api/auth/me", json=body)
            assert r.status_code == 403, r.text
            assert r.json() == {"detail": REFUSAL}
        # The session still reads its own profile, unchanged.
        me = (await c.get("/api/auth/me")).json()
        assert (me["full_name"], me["locale"]) == tuple(before)
    assert await _account(realdb, shared.user_id) == before
    # The other workspace reads the same account row: nothing reached it.
    b_token = await password_session(realdb, "b", shared.email)
    async with client_with(realdb, "b", b_token) as c:
        me = (await c.get("/api/auth/me")).json()
        assert (me["full_name"], me["locale"]) == tuple(before)


async def test_a_saml_session_is_refused_like_an_oidc_one(realdb, shared, session_redis):
    token = await idp_session(
        realdb, "a", shared.user_id, method="saml:corp", membership=shared.membership_a
    )
    async with client_with(realdb, "a", token) as c:
        r = await c.patch("/api/auth/me", json={"full_name": "Written From A"})
    assert r.status_code == 403 and r.json() == {"detail": REFUSAL}


async def test_an_idp_session_gets_the_same_answer_on_an_account_no_other_workspace_uses(
    realdb, shared, sole, session_redis
):
    """The refusal depends only on how the session signed in. Were a sole
    account's identity-provider session allowed, the answer would say whether
    the account has another workspace, to whoever controls that provider."""
    sole_id, _ = sole
    before = await _account(realdb, sole_id)
    answers = []
    for user_id in (sole_id, shared.user_id):
        token = await idp_session(realdb, "a", user_id)
        async with client_with(realdb, "a", token) as c:
            r = await c.patch("/api/auth/me", json={"full_name": "Asked By A", "locale": "de"})
            answers.append((r.status_code, r.json(), r.headers.get("content-type")))
    assert answers[0] == answers[1] == (403, {"detail": REFUSAL}, "application/json")
    assert await _account(realdb, sole_id) == before


async def test_the_persons_own_password_session_changes_a_shared_account(
    realdb, shared, session_redis
):
    token = await password_session(realdb, "a", shared.email)
    async with client_with(realdb, "a", token) as c:
        r = await c.patch("/api/auth/me", json={"full_name": "Chosen Myself", "locale": "de"})
        assert r.status_code == 200, r.text
        assert (r.json()["full_name"], r.json()["locale"]) == ("Chosen Myself", "de")
        cleared = await c.patch("/api/auth/me", json={"locale": ""})
        assert cleared.status_code == 200 and cleared.json()["locale"] is None
    assert await _account(realdb, shared.user_id) == ("Chosen Myself", None)


async def test_a_password_session_on_a_sole_account_is_unchanged(realdb, sole, session_redis):
    user_id, email = sole
    token = await password_session(realdb, "a", email)
    async with client_with(realdb, "a", token) as c:
        r = await c.patch("/api/auth/me", json={"full_name": "Sole Renamed", "locale": "es"})
        assert r.status_code == 200, r.text
        assert (r.json()["full_name"], r.json()["locale"]) == ("Sole Renamed", "es")
        # An unsupported language is still the 422 it was.
        bad = await c.patch("/api/auth/me", json={"locale": "zz-ZZ"})
        assert bad.status_code == 422
    assert await _account(realdb, user_id) == ("Sole Renamed", "es")


async def test_a_password_session_from_before_a_second_factor_was_due(
    realdb, shared, sole, session_redis, monkeypatch
):
    """A session signed in on the password alone stops being the account's own
    proof once a second factor is enrolled. On a shared account it then
    changes nothing; on a sole account it still does, as before."""
    from app.config import settings

    monkeypatch.setattr(settings, "mfa_enabled", True)
    sole_id, sole_email = sole
    shared_token = await password_session(realdb, "a", shared.email)
    sole_token = await password_session(realdb, "a", sole_email)
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(User).where(User.id.in_([shared.user_id, sole_id])).values(mfa_enabled=True)
        )
        await s.commit()
    before = await _account(realdb, shared.user_id)
    async with client_with(realdb, "a", shared_token) as c:
        r = await c.patch("/api/auth/me", json={"full_name": "Stale Session"})
        assert r.status_code == 403 and r.json() == {"detail": REFUSAL}
    assert await _account(realdb, shared.user_id) == before
    async with client_with(realdb, "a", sole_token) as c:
        r = await c.patch("/api/auth/me", json={"full_name": "Sole Still Mine"})
        assert r.status_code == 200 and r.json()["full_name"] == "Sole Still Mine"


async def test_a_membership_another_workspace_ended_still_counts(
    realdb, shared, session_redis, monkeypatch
):
    """A workspace the person left still shows their name beside its old
    records, so the account is still shared for this rule."""
    from app.config import settings

    monkeypatch.setattr(settings, "mfa_enabled", True)
    token = await password_session(realdb, "a", shared.email)
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership).where(Membership.id == shared.membership_b).values(is_active=False)
        )
        await s.execute(update(User).where(User.id == shared.user_id).values(mfa_enabled=True))
        await s.commit()
    before = await _account(realdb, shared.user_id)
    async with client_with(realdb, "a", token) as c:
        r = await c.patch("/api/auth/me", json={"full_name": "After Leaving B"})
    assert r.status_code == 403 and r.json() == {"detail": REFUSAL}
    assert await _account(realdb, shared.user_id) == before


async def test_a_session_with_no_record_is_refused(realdb, shared):
    """Nothing says how an untracked session signed in: not the account's own
    proof (the harness token carries no session record)."""
    before = await _account(realdb, shared.user_id)
    async with client_with(realdb, "a", shared.token_a) as c:
        r = await c.patch("/api/auth/me", json={"full_name": "No Record"})
    assert r.status_code == 403 and r.json() == {"detail": REFUSAL}
    assert await _account(realdb, shared.user_id) == before


async def test_the_password_change_is_not_this_rules(realdb, shared, session_redis):
    """Changing the password takes the current password, whatever the session:
    an identity-provider session that does not know it gets the password
    refusal, not this one, and one that sends no profile field is not asked
    for the account's own session."""
    token = await idp_session(realdb, "a", shared.user_id, membership=shared.membership_a)
    async with client_with(realdb, "a", token) as c:
        r = await c.patch(
            "/api/auth/me",
            json={"current_password": "not-the-password", "password": "An0ther!Passw0rd"},
        )
    assert r.status_code == 400, r.text
    assert r.json() == {"detail": "Current password is incorrect"}


async def _editable(realdb, token: str) -> bool:
    async with client_with(realdb, "a", token) as c:
        me = await c.get("/api/auth/me")
        assert me.status_code == 200, me.text
        return me.json()["account_profile_editable"]


async def test_me_says_beforehand_what_the_patch_would_answer(
    realdb, shared, sole, session_redis, monkeypatch
):
    """`GET /api/auth/me` carries the PATCH's own verdict for this session
    (`account_profile_editable`), so the profile form shows who can change the
    name instead of a Save that would be refused. An identity-provider session
    reads False on a sole account and a shared one alike: the flag says no
    more about the account's other workspaces than the refusal does."""
    from app.config import settings

    sole_id, sole_email = sole
    for user_id in (sole_id, shared.user_id):
        assert await _editable(realdb, await idp_session(realdb, "a", user_id)) is False
    assert (
        await _editable(realdb, await idp_session(realdb, "a", sole_id, method="saml:corp"))
        is False
    )

    shared_token = await password_session(realdb, "a", shared.email)
    sole_token = await password_session(realdb, "a", sole_email)
    assert await _editable(realdb, shared_token) is True
    assert await _editable(realdb, sole_token) is True

    # A password-only session from before a second factor became due: the
    # flag follows the PATCH on each account.
    monkeypatch.setattr(settings, "mfa_enabled", True)
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(User).where(User.id.in_([shared.user_id, sole_id])).values(mfa_enabled=True)
        )
        await s.commit()
    assert await _editable(realdb, shared_token) is False
    assert await _editable(realdb, sole_token) is True
    async with client_with(realdb, "a", shared_token) as c:
        r = await c.patch("/api/auth/me", json={"full_name": "Stale Session"})
        assert r.status_code == 403 and r.json() == {"detail": REFUSAL}
        # The refusal itself still answers with the profile unchanged.
        assert (await c.get("/api/auth/me")).json()["account_profile_editable"] is False
