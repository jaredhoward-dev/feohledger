# ruff: noqa: F811 -- shared fixtures imported from test_membership_sessions
"""The workspace picker on a wrong-workspace sign-in, and whose audit trail a
failed sign-in is written to (#614 Phases 4 and 5, ``docs/decisions.md``
§718, §720, §722).

The fixture is the one at the centre of #614's test plan
(``tests/test_membership_sessions.py``): ONE account that is a clerk in its
home workspace ``a`` and an admin in ``b``. A third workspace, which the
account does not belong to, stands for the page it should not be signing in
on.

* After a CORRECT password on that page, an account with no second factor is
  shown the workspaces its password opens; an account with one is shown none.
* A wrong password, an unknown address and a deactivated account never get a
  list, and answer exactly as they did.
* A failed sign-in on a page of a workspace the account belongs to is that
  workspace's audit row; on any other page it is never the page's.
* A workspace that requires single sign-on refuses the shared account's
  password on its own page while the account's other workspace accepts it.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from urllib.parse import quote

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.orm.attributes import flag_modified

from app.config import settings
from app.models.organization import Organization
from app.models.user import User
from app.models.workflow import AuditLog
from app.services.audit_dispatch import drain_auth_audits
from app.utils.detached_tasks import drain_detached
from tests.test_membership_sessions import (  # noqa: F401
    PASSWORD,
    session_redis,
    two_workspace_clerk,
)

pytestmark = pytest.mark.asyncio

TEMPLATE = "https://{slug}.feohledger.test"


@pytest.fixture
def links(monkeypatch):
    monkeypatch.setattr(settings, "tenant_url_template", TEMPLATE, raising=True)


@pytest.fixture
async def third(realdb):
    """A workspace the account has no membership in: only its row exists
    (sign-in reads nothing else of it)."""
    slug = f"pytestc{uuid.uuid4().hex[:8]}"
    async with realdb.control_sessionmaker()() as s:
        s.add(Organization(name="Third", slug=slug, plan="free", db_name=f"feoh_{slug}"))
        await s.commit()
    yield slug
    async with realdb.control_sessionmaker()() as s:
        await s.execute(delete(Organization).where(Organization.slug == slug))
        await s.commit()


async def _login(realdb, slug_or_key: str, email: str, password: str = PASSWORD, *, key=None):
    """Sign in on a page. ``key`` names a harness workspace; otherwise
    ``slug_or_key`` is sent as the page's slug."""
    async with realdb.client(key=key or "a", role=None) as c:
        if key is None:
            c.headers["X-Tenant-Slug"] = slug_or_key
        return await c.post("/api/auth/login", json={"email": email, "password": password})


async def _org(realdb, key: str) -> Organization:
    async with realdb.control_sessionmaker()() as s:
        return await s.get(Organization, realdb.info(key).org_id)


@asynccontextmanager
async def _org_settings(realdb, key: str, **patch):
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, realdb.info(key).org_id)
        saved = dict(org.settings or {})
        org.settings = {**saved, **patch}
        flag_modified(org, "settings")
        await s.commit()
    try:
        yield
    finally:
        async with realdb.control_sessionmaker()() as s:
            org = await s.get(Organization, realdb.info(key).org_id)
            org.settings = saved
            flag_modified(org, "settings")
            await s.commit()


@asynccontextmanager
async def _account(realdb, user_id, **values):
    """Set columns on the account for one test, and put them back."""
    async with realdb.control_sessionmaker()() as s:
        user = await s.get(User, user_id)
        saved = {name: getattr(user, name) for name in values}
        await s.execute(update(User).where(User.id == user_id).values(**values))
        await s.commit()
    try:
        yield
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(update(User).where(User.id == user_id).values(**saved))
            await s.commit()


async def _failure_rows(realdb, key: str, email: str, since: int = 0) -> list[dict]:
    """`auth.login.failure` rows for ``email`` in workspace ``key``'s trail."""
    await drain_auth_audits()
    async with realdb.sessionmaker(key)() as s:
        rows = (
            (
                await s.execute(
                    select(AuditLog)
                    .where(AuditLog.action == "auth.login.failure")
                    .order_by(AuditLog.created_at)
                )
            )
            .scalars()
            .all()
        )
    mine = [dict(r.details or {}) for r in rows if (r.details or {}).get("email") == email]
    return mine[since:]


def _link(realdb, key: str, email: str) -> str:
    return f"https://{realdb.info(key).slug}.feohledger.test/login?email={quote(email)}"


async def _choice(realdb, key: str, email: str) -> dict:
    """One entry of the picker for harness workspace ``key``."""
    return {
        "name": (await _org(realdb, key)).name,
        "slug": realdb.info(key).slug,
        "sign_in_url": _link(realdb, key, email),
    }


# ---------------------------------------------------------------------------
# The picker (decisions §718)
# ---------------------------------------------------------------------------


async def test_a_correct_password_with_no_second_factor_lists_the_workspaces(
    realdb, two_workspace_clerk, links, third
):
    f = two_workspace_clerk
    r = await _login(realdb, third, f["email"])

    assert r.status_code == 403
    detail = r.json()["detail"]
    assert detail["code"] == "wrong_workspace"
    # Several workspaces: the single link stays empty, the list carries them,
    # oldest membership first, each with its own sign-in page and nothing else.
    assert detail["params"]["sign_in_url"] is None
    assert detail["params"]["workspaces"] == [
        await _choice(realdb, "a", f["email"]),
        await _choice(realdb, "b", f["email"]),
    ]
    # The slug a client names the workspace by (decisions §750), and no
    # role or id field beside it. No single link, so no single slug.
    assert [w["slug"] for w in detail["params"]["workspaces"]] == [f["a"].slug, f["b"].slug]
    assert all(set(w) == {"name", "slug", "sign_in_url"} for w in detail["params"]["workspaces"])
    assert detail["params"]["slug"] is None


async def test_a_listed_name_is_one_bounded_line_of_visible_text(
    realdb, two_workspace_clerk, links, third
):
    """A workspace's name is its admin's text, shown here on another
    workspace's sign-in page: line breaks and direction characters go, and a
    long name is cut."""
    f = two_workspace_clerk
    b_id = f["b"].org_id
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, b_id)
        saved = org.name
        org.name = "Northwind\n\u202eTraders " + "x" * 200
        await s.commit()
    try:
        r = await _login(realdb, third, f["email"])
    finally:
        async with realdb.control_sessionmaker()() as s:
            (await s.get(Organization, b_id)).name = saved
            await s.commit()

    listed = r.json()["detail"]["params"]["workspaces"][1]
    assert listed["slug"] == f["b"].slug
    assert listed["name"].startswith("Northwind Traders xxx")
    assert len(listed["name"]) == 80 and listed["name"].endswith("…")


@pytest.mark.parametrize("factor", ["totp", "passkey"])
async def test_an_account_with_a_second_factor_is_shown_no_workspace(
    realdb, two_workspace_clerk, links, third, monkeypatch, factor
):
    f = two_workspace_clerk
    values = {"mfa_enabled": True} if factor == "totp" else {}
    if factor == "passkey":
        from app.api import auth as auth_mod

        async def _one_passkey(db, user_id):
            return [object()]

        monkeypatch.setattr(auth_mod, "_user_passkeys", _one_passkey)
    async with _account(realdb, f["user_id"], **values):
        r = await _login(realdb, third, f["email"])

    assert r.status_code == 403
    detail = r.json()["detail"]
    assert detail["code"] == "wrong_workspace"
    assert detail["params"] == {"sign_in_url": None, "slug": None, "workspaces": []}
    for key in ("a", "b"):
        assert realdb.info(key).slug not in r.text
        assert (await _org(realdb, key)).name not in r.text


async def test_no_list_without_the_right_password(realdb, two_workspace_clerk, links, third):
    """A wrong password, an unknown address and a deactivated account get the
    one answer they always got, on the wrong page and on the right one."""
    f = two_workspace_clerk
    unknown = f"nobody-{uuid.uuid4().hex[:8]}@nowhere.example"

    wrong = await _login(realdb, third, f["email"], "not-the-password")
    ghost = await _login(realdb, third, unknown)
    async with _account(realdb, f["user_id"], is_active=False):
        inactive = await _login(realdb, third, f["email"])
    on_own_page = await _login(realdb, "b", f["email"], "not-the-password", key="b")

    for r in (wrong, ghost, inactive, on_own_page):
        assert r.status_code == 401
        assert r.json() == {"detail": "Invalid credentials"}
        assert r.headers.get("content-length") == wrong.headers.get("content-length")


async def test_no_workspace_is_listed_once_one_of_them_requires_a_second_factor(
    realdb, two_workspace_clerk, links, third, monkeypatch
):
    """b requires a second factor of its members. That is asked of the
    account on every page (decisions §768), so the password alone opens
    neither workspace and names neither."""
    f = two_workspace_clerk
    monkeypatch.setattr(settings, "mfa_enabled", True)
    async with _org_settings(realdb, "b", mfa={"required": True}):
        r = await _login(realdb, third, f["email"])

    assert r.status_code == 403
    assert r.json()["detail"]["params"] == {"sign_in_url": None, "slug": None, "workspaces": []}
    for key in ("a", "b"):
        assert realdb.info(key).slug not in r.text


async def test_a_workspace_that_closed_password_sign_in_is_not_listed(
    realdb, two_workspace_clerk, links, third, monkeypatch
):
    """b signs in through its identity provider only, so the password does
    not open it and does not name it; a still is."""
    from app.api import auth as auth_mod

    f = two_workspace_clerk
    b_id = f["b"].org_id
    monkeypatch.setattr(
        auth_mod, "_org_closes_password_sign_in", lambda org, entitlements: org.id == b_id
    )
    r = await _login(realdb, third, f["email"])

    assert r.status_code == 403
    assert r.json()["detail"]["params"]["workspaces"] == [await _choice(realdb, "a", f["email"])]
    assert realdb.info("b").slug not in r.text


async def test_the_list_is_capped(realdb, two_workspace_clerk, links, third, monkeypatch):
    from app.api import auth as auth_mod

    f = two_workspace_clerk
    monkeypatch.setattr(auth_mod, "WRONG_WORKSPACE_MAX_LISTED", 1)
    r = await _login(realdb, third, f["email"])
    assert [w["sign_in_url"] for w in r.json()["detail"]["params"]["workspaces"]] == [
        _link(realdb, "a", f["email"])
    ]


async def test_one_workspace_keeps_its_single_link(realdb, links, third):
    """An account with one workspace is answered as before the picker: the
    link, and an empty list."""
    email = realdb.email("b", "ap_manager")
    r = await _login(realdb, third, email)

    assert r.status_code == 403
    detail = r.json()["detail"]
    assert detail["code"] == "wrong_workspace"
    assert detail["params"] == {
        "sign_in_url": _link(realdb, "b", email),
        "slug": realdb.info("b").slug,
        "workspaces": [],
    }


async def test_one_workspace_on_its_own_domain_is_linked_but_not_named_by_slug(
    realdb, links, third
):
    """The single link prefers the workspace's custom domain (decisions §288)
    and is shown whatever the account's second factor. The slug is a second
    name the link does not show there, so it is left out (§750)."""
    email = realdb.email("b", "ap_manager")
    host = f"ap.{uuid.uuid4().hex[:8]}.example"
    async with _org_settings(realdb, "b", brand={"custom_domains": [host]}):
        r = await _login(realdb, third, email)

    assert r.status_code == 403
    assert r.json()["detail"]["params"] == {
        "sign_in_url": f"https://{host}/login?email={quote(email)}",
        "slug": None,
        "workspaces": [],
    }


async def test_one_workspace_whose_domain_is_suspended_is_linked_by_its_own_address(
    realdb, links, third
):
    """A custom domain the workspace suspended (decisions §703: registered
    by an admin who has since left) is treated as unregistered by every link
    that signs someone in. The single-membership refusal links the
    workspace's ordinary address instead, and so names its slug."""
    from datetime import UTC, datetime

    from app.models.workspace_config_write import WorkspaceConfigWrite
    from app.services.config_suspension import KIND_CUSTOM_DOMAIN, REASON_MEMBER_ENDED

    email = realdb.email("b", "ap_manager")
    host = f"ap.{uuid.uuid4().hex[:8]}.example"
    org_id = realdb.info("b").org_id
    async with realdb.control_sessionmaker()() as s:
        s.add(
            WorkspaceConfigWrite(
                organization_id=org_id,
                kind=KIND_CUSTOM_DOMAIN,
                item_key=host,
                suspended_at=datetime.now(UTC),
                suspended_reason=REASON_MEMBER_ENDED,
            )
        )
        await s.commit()
    try:
        async with _org_settings(realdb, "b", brand={"custom_domains": [host]}):
            r = await _login(realdb, third, email)
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                delete(WorkspaceConfigWrite).where(
                    WorkspaceConfigWrite.organization_id == org_id,
                    WorkspaceConfigWrite.item_key == host,
                )
            )
            await s.commit()

    assert r.status_code == 403
    assert r.json()["detail"]["params"] == {
        "sign_in_url": _link(realdb, "b", email),
        "slug": realdb.info("b").slug,
        "workspaces": [],
    }
    assert host not in r.text


async def test_one_workspace_on_an_address_without_its_slug_is_not_named_by_slug(
    realdb, links, third
):
    """An operator-set address carries no slug. The single link is given to
    anyone holding the password, second factor or not, so the slug the link
    does not show is not added to it (§750)."""
    email = realdb.email("b", "ap_manager")
    brand = {
        "tenant_url_template": "https://books.operator.example",
        "tenant_url_template_operator_set": True,
    }
    async with _org_settings(realdb, "b", brand=brand):
        r = await _login(realdb, third, email)

    assert r.status_code == 403
    assert r.json()["detail"]["params"] == {
        "sign_in_url": f"https://books.operator.example/login?email={quote(email)}",
        "slug": None,
        "workspaces": [],
    }


async def test_a_workspace_with_no_sign_in_page_configured_is_not_offered(
    realdb, two_workspace_clerk, third, monkeypatch
):
    """The picker is a list of links. With no tenant URL template there is no
    page to send anyone to, so a workspace without one is left out rather than
    listed with an empty link; the refusal keeps its code and its shape."""
    f = two_workspace_clerk
    monkeypatch.setattr(settings, "tenant_url_template", "", raising=True)

    none_linked = await _login(realdb, third, f["email"])
    assert none_linked.status_code == 403
    detail = none_linked.json()["detail"]
    assert detail["code"] == "wrong_workspace"
    assert detail["params"] == {"sign_in_url": None, "slug": None, "workspaces": []}

    # One workspace, no template: no link either, and the same shape.
    sole = await _login(realdb, third, realdb.email("b", "ap_manager"))
    assert sole.status_code == 403
    assert sole.json()["detail"]["code"] == "wrong_workspace"
    # No link, so no slug: the two are given together or not at all.
    assert sole.json()["detail"]["params"] == {"sign_in_url": None, "slug": None, "workspaces": []}

    # b alone has a template (operator-set): b alone is offered.
    brand = {
        "tenant_url_template": "https://b.operator.example",
        "tenant_url_template_operator_set": True,
    }
    async with _org_settings(realdb, "b", brand=brand):
        r = await _login(realdb, third, f["email"])
    assert r.json()["detail"]["params"] == {
        "sign_in_url": None,
        "slug": None,
        "workspaces": [
            {
                "name": (await _org(realdb, "b")).name,
                # The operator's host does not carry the slug, which is why
                # the client is handed it instead of reading the hostname.
                "slug": realdb.info("b").slug,
                "sign_in_url": f"https://b.operator.example/login?email={quote(f['email'])}",
            }
        ],
    }


# ---------------------------------------------------------------------------
# A page that names its workspace by Host alone (a vanity domain)
# ---------------------------------------------------------------------------


async def _login_on_host(realdb, host: str, email: str, password: str = PASSWORD):
    """Sign in on a vanity-domain page: the workspace is named by ``Host``
    and no ``X-Tenant-Slug`` is sent."""
    async with realdb.client(key="a", role=None) as c:
        del c.headers["X-Tenant-Slug"]
        c.headers["Host"] = host
        return await c.post("/api/auth/login", json={"email": email, "password": password})


async def _name_by_host(realdb, slug: str, host: str) -> None:
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Organization)
            .where(Organization.slug == slug)
            .values(settings={"brand": {"custom_domains": [host]}})
        )
        await s.commit()


async def test_a_page_named_by_host_alone_gets_the_same_picker(
    realdb, two_workspace_clerk, links, third
):
    """The same refusal, list and audit row whether the page names its
    workspace by `X-Tenant-Slug` or, on a vanity domain, by its Host."""
    f = two_workspace_clerk
    host = f"ap.{third}.example"
    await _name_by_host(realdb, third, host)
    before = len(await _failure_rows(realdb, "a", f["email"]))

    by_slug = await _login(realdb, third, f["email"])
    by_host = await _login_on_host(realdb, f"{host.upper()}:443", f["email"])

    assert by_host.status_code == by_slug.status_code == 403
    assert by_host.json() == by_slug.json()
    assert [w["sign_in_url"] for w in by_host.json()["detail"]["params"]["workspaces"]] == [
        _link(realdb, "a", f["email"]),
        _link(realdb, "b", f["email"]),
    ]
    # Both are the account's rows, naming the same attempted workspace.
    rows = await _failure_rows(realdb, "a", f["email"], before)
    assert [(row["reason"], row["attempted_workspace"]) for row in rows] == [
        ("wrong_workspace", third),
        ("wrong_workspace", third),
    ]

    # A wrong password on that host gets the answer it gets anywhere.
    wrong = await _login_on_host(realdb, host, f["email"], "not-the-password")
    assert wrong.status_code == 401
    assert wrong.json() == {"detail": "Invalid credentials"}

    # One workspace: its single link, as by slug.
    sole = realdb.email("b", "ap_manager")
    assert (await _login_on_host(realdb, host, sole)).json() == (
        await _login(realdb, third, sole)
    ).json()


async def test_a_host_no_workspace_registered_names_no_page(realdb, two_workspace_clerk, links):
    """A Host that is nobody's vanity domain names no workspace, so the
    request is the API client's: two workspaces and none named."""
    f = two_workspace_clerk
    r = await _login_on_host(realdb, "ap.nobody.example", f["email"])
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "workspace_required"


async def test_a_members_own_vanity_host_signs_in_to_that_workspace(
    realdb, two_workspace_clerk, session_redis
):
    from app.utils import jwt_hs256

    f = two_workspace_clerk
    host = f"ap.{uuid.uuid4().hex[:8]}.example"
    async with _org_settings(realdb, "b", brand={"custom_domains": [host]}):
        r = await _login_on_host(realdb, host, f["email"])
    assert r.status_code == 200, r.text
    claims = jwt_hs256.decode(r.json()["access_token"])
    assert claims["org"] == str(f["b"].org_id)
    assert claims["mid"] == str(f["membership_b"])


# ---------------------------------------------------------------------------
# Whose audit trail a failure is written to (decisions §720)
# ---------------------------------------------------------------------------


async def test_a_failure_on_a_members_page_is_that_workspaces_row(realdb, two_workspace_clerk):
    f = two_workspace_clerk
    before_a = len(await _failure_rows(realdb, "a", f["email"]))
    before_b = len(await _failure_rows(realdb, "b", f["email"]))

    r = await _login(realdb, "b", f["email"], "not-the-password", key="b")
    assert r.status_code == 401

    # b's page, b's member: b's row. The account's older workspace hears nothing.
    (row,) = await _failure_rows(realdb, "b", f["email"], before_b)
    assert row["reason"] == "bad_password"
    assert await _failure_rows(realdb, "a", f["email"], before_a) == []


async def test_a_failure_on_any_other_page_never_reaches_that_page(
    realdb, two_workspace_clerk, links, third
):
    """On a page of a workspace the account is not in, the rows go to the
    account's oldest workspace, as before: a wrong password, and the
    wrong-workspace refusal after a right one. b hears nothing either."""
    f = two_workspace_clerk
    before_a = len(await _failure_rows(realdb, "a", f["email"]))
    before_b = len(await _failure_rows(realdb, "b", f["email"]))

    assert (await _login(realdb, third, f["email"], "not-the-password")).status_code == 401
    assert (await _login(realdb, third, f["email"])).status_code == 403

    rows = await _failure_rows(realdb, "a", f["email"], before_a)
    assert [row["reason"] for row in rows] == ["bad_password", "wrong_workspace"]
    assert rows[1]["attempted_workspace"] == third
    assert await _failure_rows(realdb, "b", f["email"], before_b) == []


async def test_a_reset_request_is_audited_in_the_workspace_whose_page_asked(
    realdb, two_workspace_clerk, links, third, monkeypatch
):
    from app.services.email_adapters.console_adapter import ConsoleAdapter

    f = two_workspace_clerk
    sent: list = []

    async def _fake_send(self, message):  # noqa: ANN001
        sent.append(message)

    monkeypatch.setattr(ConsoleAdapter, "send", _fake_send, raising=True)

    async def _requested(key: str) -> int:
        async with realdb.sessionmaker(key)() as s:
            rows = await s.execute(
                select(AuditLog.id).where(
                    AuditLog.action == "auth.password_reset.requested",
                    AuditLog.entity_id == f["user_id"],
                )
            )
            return len(rows.all())

    before = {key: await _requested(key) for key in ("a", "b")}

    # On b's page: b's link (on the platform host, the account being shared)
    # and b's row.
    async with realdb.client(key="b", role=None) as c:
        r = await c.post("/api/auth/forgot-password", json={"email": f["email"]})
        assert r.status_code == 200
    await drain_detached()
    assert await _requested("b") == before["b"] + 1
    assert await _requested("a") == before["a"]
    assert f"https://{realdb.info('b').slug}.feohledger.test/" in sent[-1].body_text

    # On a page the account is not in: the oldest workspace's, never the page's.
    async with realdb.client(key="a", role=None) as c:
        c.headers["X-Tenant-Slug"] = third
        same = await c.post("/api/auth/forgot-password", json={"email": f["email"]})
    await drain_detached()
    assert same.status_code == 200 and same.json() == r.json()
    assert await _requested("a") == before["a"] + 1
    assert await _requested("b") == before["b"] + 1
    assert f"https://{realdb.info('a').slug}.feohledger.test/" in sent[-1].body_text


# ---------------------------------------------------------------------------
# A workspace's sign-in policy applies on its own page (decisions §722)
# ---------------------------------------------------------------------------


# Only Scale grants `sso_enforcement`; without it `sso_only` closes nothing
# (decisions §258).
@pytest.mark.plan("scale")
async def test_an_sso_only_workspace_refuses_the_shared_password_on_its_own_page(
    realdb, two_workspace_clerk, links, third, session_redis
):
    """The SSO-only twin of the MFA case in `test_membership_invitations`:
    the password is the account's, the requirement is the workspace's. b has
    closed password sign-in; the same account still signs in with its
    password on a, and b is not offered on the picker either."""
    f = two_workspace_clerk
    sso = {
        "enabled": True,
        "sso_only": True,
        "provider": "entra",
        "discovery_url": "https://login.example.com/.well-known/openid-configuration",
        "client_id": "feoh",
        "client_secret_configured": True,
    }
    before_b = len(await _failure_rows(realdb, "b", f["email"]))
    async with _org_settings(realdb, "b", sso=sso):
        on_b = await _login(realdb, "b", f["email"], key="b")
        on_a = await _login(realdb, "a", f["email"], key="a")
        elsewhere = await _login(realdb, third, f["email"])

    assert on_b.status_code == 403
    assert "single sign-on" in on_b.json()["detail"]
    assert "access_token" not in on_b.text
    assert on_a.status_code == 200 and "access_token" in on_a.json()
    # The refusal is b's own row.
    (row,) = await _failure_rows(realdb, "b", f["email"], before_b)
    assert row["reason"] == "sso_only"
    assert [w["sign_in_url"] for w in elsewhere.json()["detail"]["params"]["workspaces"]] == [
        _link(realdb, "a", f["email"])
    ]
