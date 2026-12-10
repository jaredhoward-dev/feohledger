# ruff: noqa: F811 -- shared fixtures imported from test_membership_sessions
"""``GET /api/auth/memberships``: the workspaces the signed-in account may act
in (#614 Phase 4, ``docs/decisions.md`` §NEW-A-1).

The fixture is ONE account that is a clerk in its home workspace ``a`` and an
admin in ``b`` (``tests/test_membership_sessions.py``). What is pinned:

* a session the account itself established (its password) is told every
  workspace; a session a workspace's identity provider established is told
  the current one alone, in the same shape;
* a workspace that ended the membership is not listed;
* roles are named for the current workspace only, never for another.
"""

from __future__ import annotations

from urllib.parse import quote

import pytest
from sqlalchemy import select, update

from app.config import settings
from app.models.membership import Membership
from app.models.organization import Organization
from app.models.user import User
from tests.test_membership_sessions import (  # noqa: F401
    PASSWORD,
    _client_with,
    _idp_session,
    _sign_in,
    session_redis,
    two_workspace_clerk,
)

pytestmark = pytest.mark.asyncio

FIELDS = {"name", "slug", "sign_in_url", "current", "is_owner", "role_names"}


@pytest.fixture
def links(monkeypatch):
    monkeypatch.setattr(settings, "tenant_url_template", "https://{slug}.feohledger.test")


async def _listed(realdb, key: str, token: str):
    async with _client_with(realdb, key, token) as c:
        r = await c.get("/api/auth/memberships")
    assert r.status_code == 200, r.text
    return r.json()


async def _name(realdb, key: str) -> str:
    async with realdb.control_sessionmaker()() as s:
        return (await s.get(Organization, realdb.info(key).org_id)).name


def _link(realdb, key: str, email: str) -> str:
    return f"https://{realdb.info(key).slug}.feohledger.test/login?email={quote(email)}"


async def test_a_password_session_lists_every_workspace_current_first(
    realdb, two_workspace_clerk, session_redis, links
):
    f = two_workspace_clerk
    on_b = await _listed(realdb, "b", await _sign_in(realdb, "b", f))

    assert on_b == [
        {
            "name": await _name(realdb, "b"),
            "slug": realdb.info("b").slug,
            "sign_in_url": _link(realdb, "b", f["email"]),
            "current": True,
            "is_owner": False,
            "role_names": ["admin"],
        },
        {
            "name": await _name(realdb, "a"),
            "slug": realdb.info("a").slug,
            "sign_in_url": _link(realdb, "a", f["email"]),
            "current": False,
            "is_owner": False,
            # A clerk in a: never said from a session in b.
            "role_names": [],
        },
    ]

    on_a = await _listed(realdb, "a", await _sign_in(realdb, "a", f))
    assert [(w["slug"], w["current"], w["role_names"]) for w in on_a] == [
        (realdb.info("a").slug, True, ["ap_clerk"]),
        (realdb.info("b").slug, False, []),
    ]
    # "admin" (held in b) appears nowhere in what a's session is told.
    assert "admin" not in str(on_a)


async def test_an_identity_provider_session_is_told_its_own_workspace_only(
    realdb, two_workspace_clerk, session_redis, links
):
    """a's admin controls a's IdP and could have it assert this address. The
    session it yields learns nothing of b, and the answer has the shape of an
    account that simply has one workspace."""
    f = two_workspace_clerk
    via_idp = await _listed(realdb, "a", await _idp_session(f, "a"))

    assert [w["slug"] for w in via_idp] == [realdb.info("a").slug]
    assert via_idp[0]["current"] is True and via_idp[0]["role_names"] == ["ap_clerk"]
    assert realdb.info("b").slug not in str(via_idp)

    # Exactly what an account with one workspace gets from a password session.
    sole_email = realdb.email("a", "ap_manager")
    async with realdb.client(key="a", role=None) as c:
        token = (
            await c.post("/api/auth/login", json={"email": sole_email, "password": PASSWORD})
        ).json()["access_token"]
    sole = await _listed(realdb, "a", token)
    assert len(sole) == len(via_idp) == 1
    assert set(sole[0]) == set(via_idp[0]) == FIELDS


async def test_a_session_with_no_record_of_how_it_signed_in_is_told_one_workspace(
    realdb, two_workspace_clerk, session_redis
):
    """Fail closed: a token whose session is not tracked (so nothing says the
    account's own password established it) is answered like an IdP session."""
    from app.api.deps import create_access_token

    f = two_workspace_clerk
    untracked = create_access_token(f["user_id"], f["a"].org_id, f["membership_a"])
    assert [w["slug"] for w in await _listed(realdb, "a", untracked)] == [realdb.info("a").slug]


async def test_a_workspace_that_ended_the_membership_is_not_listed(
    realdb, two_workspace_clerk, session_redis
):
    f = two_workspace_clerk
    token = await _sign_in(realdb, "a", f)
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership).where(Membership.id == f["membership_b"]).values(is_active=False)
        )
        await s.commit()

    assert [w["slug"] for w in await _listed(realdb, "a", token)] == [realdb.info("a").slug]


async def test_the_owner_flag_is_the_memberships(realdb, two_workspace_clerk, session_redis):
    f = two_workspace_clerk
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, f["b"].org_id)
        saved = org.owner_membership_id
        org.owner_membership_id = f["membership_b"]
        await s.commit()
    try:
        listed = await _listed(realdb, "a", await _sign_in(realdb, "a", f))
        assert {w["slug"]: w["is_owner"] for w in listed} == {
            realdb.info("a").slug: False,
            realdb.info("b").slug: True,
        }
    finally:
        async with realdb.control_sessionmaker()() as s:
            org = await s.get(Organization, f["b"].org_id)
            org.owner_membership_id = saved
            await s.commit()


async def test_a_password_session_is_told_one_workspace_once_a_second_factor_is_due(
    realdb, two_workspace_clerk, session_redis, monkeypatch
):
    """A bare password session on an account that has since enrolled a second
    factor no longer speaks for the account (a sign-in now would demand it)."""
    f = two_workspace_clerk
    token = await _sign_in(realdb, "a", f)
    assert len(await _listed(realdb, "a", token)) == 2
    monkeypatch.setattr(settings, "mfa_enabled", True)
    async with realdb.control_sessionmaker()() as s:
        await s.execute(update(User).where(User.id == f["user_id"]).values(mfa_enabled=True))
        await s.commit()
    try:
        assert len(await _listed(realdb, "a", token)) == 1
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(update(User).where(User.id == f["user_id"]).values(mfa_enabled=False))
            await s.commit()


async def test_the_list_needs_a_session_and_refuses_another_workspaces_token(
    realdb, two_workspace_clerk, session_redis
):
    f = two_workspace_clerk
    async with realdb.client(key="a", role=None) as c:
        assert (await c.get("/api/auth/memberships")).status_code == 401
    token_a = await _sign_in(realdb, "a", f)
    async with _client_with(realdb, "b", token_a) as c:
        r = await c.get("/api/auth/memberships")
        assert r.status_code == 403
        assert "token_tenant_mismatch" in r.text


async def test_a_pending_invitation_is_not_listed(
    realdb, two_workspace_clerk, session_redis, links, monkeypatch
):
    """An invitation grants nothing until the invited account accepts it, and
    names nothing here either: a workspace appears once it is joined."""
    from sqlalchemy import delete

    from app.models.membership_invitation import MembershipInvitation
    from tests.set_password_mail import capture_outbox

    capture_outbox(monkeypatch)
    f = two_workspace_clerk
    invitee = realdb.email("b", "ap_manager")
    try:
        async with realdb.client(key="a", role="admin") as c:
            r = await c.post(
                "/api/admin/users",
                json={"email": invitee, "full_name": "Invited", "role_names": ["ap_clerk"]},
            )
            assert r.status_code == 201, r.text
        async with realdb.control_sessionmaker()() as s:
            pending = (
                await s.execute(
                    select(MembershipInvitation.id).where(
                        MembershipInvitation.organization_id == f["a"].org_id
                    )
                )
            ).all()
        assert len(pending) == 1
        async with realdb.client(key="b", role=None) as c:
            token = (
                await c.post("/api/auth/login", json={"email": invitee, "password": PASSWORD})
            ).json()["access_token"]
        assert [w["slug"] for w in await _listed(realdb, "b", token)] == [realdb.info("b").slug]
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                delete(MembershipInvitation).where(
                    MembershipInvitation.organization_id == f["a"].org_id
                )
            )
            await s.commit()


async def test_a_session_store_that_cannot_answer_reads_as_not_the_accounts_own_proof(
    realdb, two_workspace_clerk
):
    """With the session store unable to say how the session signed in (here
    the key/value-only stub, which has no session records at all), the list is
    still served, with the current workspace only: never a 500, never a guess."""
    from app.api.deps import create_access_token

    f = two_workspace_clerk
    token = create_access_token(f["user_id"], f["b"].org_id, f["membership_b"])
    assert [w["slug"] for w in await _listed(realdb, "b", token)] == [realdb.info("b").slug]


async def test_a_workspace_with_no_sign_in_page_configured_is_listed_without_a_link(
    realdb, two_workspace_clerk, session_redis, monkeypatch
):
    """No tenant URL template for a workspace (the deployment sets none, and
    the operator set none for it): the workspace is still listed, with a null
    `sign_in_url`. b alone has an operator-set template, so only b links."""
    f = two_workspace_clerk
    monkeypatch.setattr(settings, "tenant_url_template", "")
    token = await _sign_in(realdb, "a", f)

    neither = await _listed(realdb, "a", token)
    assert [(w["slug"], w["sign_in_url"]) for w in neither] == [
        (realdb.info("a").slug, None),
        (realdb.info("b").slug, None),
    ]
    assert all(set(w) == FIELDS for w in neither)

    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, f["b"].org_id)
        saved = dict(org.settings or {})
        org.settings = {
            **saved,
            "brand": {
                "tenant_url_template": "https://b.operator.example",
                "tenant_url_template_operator_set": True,
            },
        }
        await s.commit()
    try:
        assert [(w["slug"], w["sign_in_url"]) for w in await _listed(realdb, "a", token)] == [
            (realdb.info("a").slug, None),
            (realdb.info("b").slug, f"https://b.operator.example/login?email={quote(f['email'])}"),
        ]
    finally:
        async with realdb.control_sessionmaker()() as s:
            org = await s.get(Organization, f["b"].org_id)
            org.settings = saved
            await s.commit()


async def test_the_list_is_rate_limited_per_membership_not_per_account(
    realdb, two_workspace_clerk, session_redis, monkeypatch
):
    """30 a minute, counted per membership: the account's session in a spends
    a's budget to the end and is refused, while the same account's session in
    b is still served (and has its own 30)."""
    from app.api.memberships import MEMBERSHIP_LIST_RATE_LIMIT_PER_MINUTE

    assert MEMBERSHIP_LIST_RATE_LIMIT_PER_MINUTE == 30
    f = two_workspace_clerk
    # Signed in first: sign-in has a budget of its own once the limiter is on.
    token_a = await _sign_in(realdb, "a", f)
    token_b = await _sign_in(realdb, "b", f)
    monkeypatch.setattr(settings, "rate_limit_enabled", True)

    async with _client_with(realdb, "a", token_a) as c:
        on_a = [(await c.get("/api/auth/memberships")).status_code for _ in range(31)]
        refused = await c.get("/api/auth/memberships")
    assert on_a == [200] * 30 + [429]
    assert refused.status_code == 429
    assert refused.json()["detail"]["code"] == "rate_limited"

    async with _client_with(realdb, "b", token_b) as c:
        on_b = [(await c.get("/api/auth/memberships")).status_code for _ in range(31)]
    assert on_b == [200] * 30 + [429]
