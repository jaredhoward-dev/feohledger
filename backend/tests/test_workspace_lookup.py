"""Self-service "email me my workspace address" — ``POST /api/workspace-lookup``
(`app/api/workspace_lookup.py`, decisions §518).

The properties pinned here are the ones that make a public lookup safe:

- every address gets the same status and body, and the response does not wait
  for anything only a known address does (lookup, send, audit);
- only an active account's own mailbox is emailed, with its own sign-in page;
- the per-IP budget, the captcha and the per-address budget refuse before any
  of that, in that order, so only a solved captcha spends an address's budget
  (decisions §553);
- the submitted address never reaches a log line.

Real HTTP surface + real Postgres via the `realdb` harness.
"""

from __future__ import annotations

import asyncio
import logging
import re
import unicodedata
import uuid
from contextlib import asynccontextmanager
from urllib.parse import quote

import pytest
from sqlalchemy import delete, select

from app.api import workspace_lookup as lookup_mod
from app.config import settings
from app.models.organization import Organization
from app.models.user import User
from app.models.workflow import AuditLog
from app.services.email_adapters.console_adapter import ConsoleAdapter
from app.utils.detached_tasks import drain_detached
from tests.members import add_member

TENANT = "a"
TEMPLATE = "https://{slug}.feohledger.test"


@pytest.fixture
def sent(monkeypatch):
    """Capture every outbound email instead of printing it."""
    box: list = []

    async def _fake_send(self, message):  # noqa: ANN001
        box.append(message)

    monkeypatch.setattr(ConsoleAdapter, "send", _fake_send, raising=True)
    monkeypatch.setattr(settings, "tenant_url_template", TEMPLATE, raising=True)
    return box


@pytest.fixture
async def account(realdb):
    """A throwaway control-plane user in tenant `a` (the seeded role users
    persist across the slot, so nothing here reuses one). Removed afterwards."""
    created: list[uuid.UUID] = []

    async def _make(
        *, active: bool = True, member_active: bool = True, locale: str | None = None
    ) -> User:
        user = User(
            id=uuid.uuid4(),
            email=f"lookup-{uuid.uuid4().hex[:10]}@example.test",
            full_name="Lookup Test User",
            hashed_password=None,
            is_active=active,
            organization_id=realdb.info(TENANT).org_id,
            must_change_password=False,
            locale=locale,
        )
        async with realdb.control_sessionmaker()() as s:
            s.add(user)
            await s.flush()
            # Its home membership (#614 Phase 2); the workspace ends THIS to
            # remove someone, leaving the account switched on.
            await add_member(s, user, is_active=member_active)
            await s.commit()
        created.append(user.id)
        return user

    yield _make
    if created:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(delete(User).where(User.id.in_(created)))
            await s.commit()


def _unknown() -> str:
    return f"nobody-{uuid.uuid4().hex[:8]}@nowhere.example"


async def _post(realdb, email: str, **extra):
    async with realdb.client(key=TENANT, role=None) as c:
        return await c.post("/api/workspace-lookup", json={"email": email, **extra})


async def _org_name(realdb) -> str:
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, realdb.info(TENANT).org_id)
        return org.name


@pytest.mark.asyncio
async def test_known_and_unknown_addresses_get_the_same_answer(realdb, sent, account):
    user = await account()
    known = await _post(realdb, user.email)
    unknown = await _post(realdb, _unknown())
    await drain_detached()

    assert known.status_code == unknown.status_code == 200
    assert known.json() == unknown.json()
    assert known.json()["status"] == "accepted"
    # Only the account's own mailbox is written to.
    assert [m.to for m in sent] == [user.email]


@pytest.mark.asyncio
async def test_the_email_carries_the_accounts_own_sign_in_page(realdb, sent, account):
    user = await account()
    resp = await _post(realdb, user.email.upper())  # case-insensitive, like sign-in
    await drain_detached()
    assert resp.status_code == 200

    slug = realdb.info(TENANT).slug
    url = f"https://{slug}.feohledger.test/login?email={quote(user.email)}"
    (msg,) = sent
    assert msg.to == user.email
    assert msg.subject == "Your FeohLedger workspace address"
    assert url in msg.body_text
    assert (await _org_name(realdb)) in msg.body_text
    assert "Lookup Test User" in msg.body_text
    assert msg.body_html and url.replace("&", "&amp;") in msg.body_html
    # The preheader names the workspace, never the link.
    assert url not in (msg.preheader or "")


@pytest.mark.asyncio
async def test_the_email_is_in_the_accounts_own_language_first(realdb, sent, account):
    user = await account(locale="de")
    await _post(realdb, user.email, locale="fr")
    await drain_detached()
    (msg,) = sent
    assert msg.locale == "de"
    assert msg.subject == "Die Adresse Ihres FeohLedger-Arbeitsbereichs"


@pytest.mark.asyncio
@pytest.mark.parametrize("ended", ["account", "membership"])
async def test_a_deactivated_account_is_answered_alike_and_not_emailed(
    realdb, sent, account, ended
):
    user = await (account(active=False) if ended == "account" else account(member_active=False))
    resp = await _post(realdb, user.email)
    await drain_detached()
    assert resp.status_code == 200
    assert resp.json() == (await _post(realdb, _unknown())).json()
    assert sent == []


@pytest.mark.asyncio
async def test_the_response_does_not_wait_for_the_lookup_or_send(
    realdb, sent, account, monkeypatch
):
    """Response time must not say the address exists: the send is held on a
    gate, and the 200 arrives with nothing sent and no audit row; releasing the
    gate produces both."""
    user = await account()
    gate = asyncio.Event()

    async def _gated_send(self, message):  # noqa: ANN001
        await gate.wait()
        sent.append(message)

    monkeypatch.setattr(ConsoleAdapter, "send", _gated_send, raising=True)

    async def _audit_rows() -> int:
        async with realdb.sessionmaker(TENANT)() as s:
            rows = await s.execute(
                select(AuditLog.id).where(
                    AuditLog.action == lookup_mod.AUDIT_ACTION,
                    AuditLog.entity_id == user.id,
                )
            )
            return len(rows.all())

    try:
        resp = await _post(realdb, user.email)
        assert resp.status_code == 200, resp.text
        assert sent == []
        assert await _audit_rows() == 0
    finally:
        gate.set()
        await drain_detached()

    assert [m.to for m in sent] == [user.email]
    assert await _audit_rows() == 1


@pytest.mark.asyncio
async def test_a_malformed_address_is_refused_before_any_budget(realdb, sent, monkeypatch):
    resp = await _post(realdb, "not-an-address")
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail["code"] == "signup_email_invalid"
    assert detail["params"] == {"field": "email"}
    await drain_detached()
    assert sent == []


@pytest.mark.asyncio
async def test_per_ip_budget(realdb, sent, monkeypatch):
    monkeypatch.setattr(settings, "workspace_lookup_rate_limit_per_hour", 2)
    statuses = []
    async with realdb.client(key=TENANT, role=None) as c:
        for _ in range(3):
            r = await c.post("/api/workspace-lookup", json={"email": _unknown()})
            statuses.append(r.status_code)
    assert statuses == [200, 200, 429]
    assert r.json()["detail"]["code"] == "rate_limited"


@pytest.mark.asyncio
async def test_per_address_budget_holds_across_ips(realdb, sent, account, monkeypatch):
    """One address is capped even when the per-IP budget is not the limit —
    and the cap is the same for a known address as for an unknown one."""
    monkeypatch.setattr(settings, "workspace_lookup_rate_limit_per_hour", 50)
    monkeypatch.setattr(settings, "workspace_lookup_email_rate_limit_per_hour", 2)
    user = await account()
    victim_unknown = _unknown()
    async with realdb.client(key=TENANT, role=None) as c:
        known = [
            (await c.post("/api/workspace-lookup", json={"email": user.email})).status_code
            for _ in range(3)
        ]
        unknown = [
            (await c.post("/api/workspace-lookup", json={"email": victim_unknown})).status_code
            for _ in range(3)
        ]
        # Case and padding do not open a fresh budget.
        padded = await c.post("/api/workspace-lookup", json={"email": f"  {user.email.upper()} "})
        other = await c.post("/api/workspace-lookup", json={"email": _unknown()})
    await drain_detached()
    assert known == unknown == [200, 200, 429]
    assert padded.status_code == 429
    assert other.status_code == 200
    assert len(sent) == 2


@pytest.mark.asyncio
async def test_captcha_is_required_when_configured(realdb, sent, account, monkeypatch):
    """With a secret configured, a request with no token is refused 400
    `captcha_required` (the same `verify_captcha` as `/signup/start`) and
    nothing is looked up or sent."""
    monkeypatch.setattr(settings, "hcaptcha_secret", "0xtest-secret", raising=True)
    user = await account()
    resp = await _post(realdb, user.email)
    await drain_detached()
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "captcha_required"
    assert sent == []


@pytest.mark.asyncio
async def test_a_failed_captcha_is_refused(realdb, sent, account, monkeypatch):
    from app.utils.hcaptcha import CaptchaError

    async def _fail(token, ip):  # noqa: ARG001
        raise CaptchaError("Captcha verification failed. Please try again.")

    monkeypatch.setattr(lookup_mod, "verify_captcha", _fail)
    user = await account()
    resp = await _post(realdb, user.email, captcha_token="bad")
    await drain_detached()
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "captcha_failed"
    assert sent == []


def _captcha_that_fails(monkeypatch) -> list[str | None]:
    """Make every captcha fail; return the tokens it was asked to verify."""
    from app.utils.hcaptcha import CaptchaError

    seen: list[str | None] = []

    async def _fail(token, ip):  # noqa: ARG001
        seen.append(token)
        raise CaptchaError("Captcha verification failed. Please try again.")

    monkeypatch.setattr(lookup_mod, "verify_captcha", _fail)
    return seen


@pytest.mark.asyncio
async def test_a_failed_captcha_spends_no_per_address_budget(realdb, sent, account, monkeypatch):
    """§553: the per-address budget is checked AFTER the captcha, so a caller
    who cannot solve it (rotating IPs, unsolved requests) cannot exhaust a
    stranger's hourly lookups. Once solved, the owner still gets the full
    budget, and the budget still caps them."""
    monkeypatch.setattr(settings, "workspace_lookup_rate_limit_per_hour", 50)
    monkeypatch.setattr(settings, "workspace_lookup_email_rate_limit_per_hour", 2)
    user = await account()
    with monkeypatch.context() as m:
        _captcha_that_fails(m)
        async with realdb.client(key=TENANT, role=None) as c:
            failed = [
                (
                    await c.post(
                        "/api/workspace-lookup", json={"email": user.email, "captcha_token": "x"}
                    )
                ).status_code
                for _ in range(5)
            ]
    assert failed == [400] * 5
    # The captcha passes now (no secret configured in the test env).
    async with realdb.client(key=TENANT, role=None) as c:
        solved = [
            (await c.post("/api/workspace-lookup", json={"email": user.email})).status_code
            for _ in range(3)
        ]
    await drain_detached()
    assert solved == [200, 200, 429]
    assert len(sent) == 2


@pytest.mark.asyncio
async def test_the_per_ip_budget_refuses_before_the_captcha(realdb, sent, monkeypatch):
    """The per-IP budget stays first: a flood from one source is refused 429
    without a captcha verification (an outbound hCaptcha call) per request."""
    monkeypatch.setattr(settings, "workspace_lookup_rate_limit_per_hour", 2)
    seen = _captcha_that_fails(monkeypatch)
    async with realdb.client(key=TENANT, role=None) as c:
        statuses = [
            (
                await c.post(
                    "/api/workspace-lookup", json={"email": _unknown(), "captcha_token": "x"}
                )
            ).status_code
            for _ in range(4)
        ]
    assert statuses == [400, 400, 429, 429]
    assert seen == ["x", "x"]


@pytest.mark.asyncio
async def test_the_address_never_reaches_a_log_line(realdb, account, monkeypatch, caplog):
    """Neither a send that fails with the address in its message, nor a
    successful send, nor an unknown address logs what was submitted."""
    monkeypatch.setattr(settings, "tenant_url_template", TEMPLATE, raising=True)
    user = await account()
    unknown = _unknown()

    async def _refuse(self, message):  # noqa: ANN001
        raise RuntimeError(f"recipient refused: {message.to}")

    monkeypatch.setattr(ConsoleAdapter, "send", _refuse, raising=True)
    caplog.set_level(logging.DEBUG)
    assert (await _post(realdb, user.email)).status_code == 200
    assert (await _post(realdb, unknown)).status_code == 200
    await drain_detached()

    assert "RuntimeError" in caplog.text  # the failure was logged, by class
    assert user.email not in caplog.text
    assert unknown not in caplog.text
    assert user.email.split("@")[0] not in caplog.text


@pytest.mark.asyncio
async def test_the_email_is_built_on_the_platform_host_not_an_unverified_one(realdb, sent, account):
    """A mailed link reads only the platform template or one the operator set
    (decisions §703): not a registered custom domain, not an unmarked
    template."""
    user = await account()
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, realdb.info(TENANT).org_id)
        saved = dict(org.settings or {})
        org.settings = {
            **saved,
            "brand": {
                **(saved.get("brand") or {}),
                "custom_domains": ["ap.unverified.example"],
                "tenant_url_template": "https://links.unverified.example",
            },
        }
        await s.commit()
    try:
        resp = await _post(realdb, user.email)
        await drain_detached()
        assert resp.status_code == 200
        (msg,) = sent
        slug = realdb.info(TENANT).slug
        assert f"https://{slug}.feohledger.test/login" in msg.body_text
        assert "unverified.example" not in msg.body_text
        assert "unverified.example" not in (msg.body_html or "")
    finally:
        async with realdb.control_sessionmaker()() as s:
            org = await s.get(Organization, realdb.info(TENANT).org_id)
            org.settings = saved
            await s.commit()


# ---------------------------------------------------------------------------
# An account in several workspaces is mailed every one (decisions §719)
# ---------------------------------------------------------------------------


async def _join(realdb, user: User, key: str, *, is_active: bool = True) -> None:
    async with realdb.control_sessionmaker()() as s:
        member = await s.get(User, user.id)
        await add_member(s, member, organization_id=realdb.info(key).org_id, is_active=is_active)
        await s.commit()


async def _lookup_rows(realdb, key: str, user_id) -> list[dict]:
    async with realdb.sessionmaker(key)() as s:
        rows = await s.execute(
            select(AuditLog.details).where(
                AuditLog.action == lookup_mod.AUDIT_ACTION, AuditLog.entity_id == user_id
            )
        )
        return [dict(d or {}) for d in rows.scalars()]


@pytest.mark.asyncio
async def test_an_account_in_two_workspaces_is_mailed_both(realdb, sent, account):
    user = await account()
    await _join(realdb, user, "b")
    single = await account()

    resp = await _post(realdb, user.email)
    same = await _post(realdb, single.email)
    unknown = await _post(realdb, _unknown())
    await drain_detached()

    # One answer whether the address has no workspace, one or two.
    assert resp.status_code == same.status_code == unknown.status_code == 200
    assert resp.json() == same.json() == unknown.json()

    (msg,) = [m for m in sent if m.to == user.email]
    a, b = realdb.info("a"), realdb.info("b")
    async with realdb.control_sessionmaker()() as s:
        names = {
            key: (await s.get(Organization, info.org_id)).name for key, info in (("a", a), ("b", b))
        }
    for info, name in ((a, names["a"]), (b, names["b"])):
        url = f"https://{info.slug}.feohledger.test/login?email={quote(user.email)}"
        assert url in msg.body_text
        assert url.replace("&", "&amp;") in msg.body_html
        assert name in msg.body_text
    # Oldest membership first.
    assert msg.body_text.index(a.slug) < msg.body_text.index(b.slug)
    assert msg.subject == "Your FeohLedger workspace address"
    assert "more than one workspace" in msg.body_text
    # The preheader never carries a link.
    assert "https://" not in (msg.preheader or "")

    # Each workspace's trail records its own address being mailed, with the
    # requester's IP and nothing about the other workspace.
    for key in ("a", "b"):
        (row,) = await _lookup_rows(realdb, key, user.id)
        assert set(row) == {"ip"}


@pytest.mark.asyncio
async def test_a_workspace_that_ended_the_membership_is_not_listed(realdb, sent, account):
    user = await account()
    await _join(realdb, user, "b", is_active=False)

    await _post(realdb, user.email)
    await drain_detached()

    (msg,) = sent
    assert realdb.info("a").slug in msg.body_text
    assert realdb.info("b").slug not in msg.body_text
    assert realdb.info("b").slug not in (msg.body_html or "")
    assert "more than one workspace" not in msg.body_text
    assert await _lookup_rows(realdb, "b", user.id) == []


@pytest.mark.asyncio
async def test_an_account_removed_from_its_home_is_mailed_the_workspace_it_still_has(
    realdb, sent, account
):
    """The list is the memberships in force, not the account's home column."""
    user = await account(member_active=False)
    await _join(realdb, user, "b")

    await _post(realdb, user.email)
    await drain_detached()

    (msg,) = sent
    assert realdb.info("b").slug in msg.body_text
    assert realdb.info("a").slug not in msg.body_text


@pytest.mark.asyncio
async def test_the_mail_lists_at_most_the_cap_oldest_first(realdb, sent, account, monkeypatch):
    """The mail is bounded at 50 workspaces. With the bound lowered to one, an
    account in two is mailed its oldest only, in the one-workspace wording,
    and the workspace left out records nothing."""
    assert lookup_mod.MAX_WORKSPACES_LISTED == 50
    user = await account()
    await _join(realdb, user, "b")
    monkeypatch.setattr(lookup_mod, "MAX_WORKSPACES_LISTED", 1)

    resp = await _post(realdb, user.email)
    await drain_detached()

    assert resp.status_code == 200
    (msg,) = sent
    assert realdb.info("a").slug in msg.body_text
    assert realdb.info("b").slug not in msg.body_text
    assert realdb.info("b").slug not in (msg.body_html or "")
    assert "more than one workspace" not in msg.body_text
    assert len(await _lookup_rows(realdb, "a", user.id)) == 1
    assert await _lookup_rows(realdb, "b", user.id) == []


@asynccontextmanager
async def _operator_template(realdb, key: str, template: str):
    """Give workspace ``key`` a tenant URL template the operator set."""
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, realdb.info(key).org_id)
        saved = dict(org.settings or {})
        org.settings = {
            **saved,
            "brand": {
                "tenant_url_template": template,
                "tenant_url_template_operator_set": True,
            },
        }
        await s.commit()
    try:
        yield
    finally:
        async with realdb.control_sessionmaker()() as s:
            org = await s.get(Organization, realdb.info(key).org_id)
            org.settings = saved
            await s.commit()


@pytest.mark.asyncio
async def test_a_workspace_with_no_sign_in_page_configured_is_left_out_of_the_mail(
    realdb, sent, account, monkeypatch, caplog
):
    """No tenant URL template for a workspace means no link to mail. That
    workspace is left out, with no audit row and a warning that names the
    workspace by id, never the address; with none linked, nothing is sent.
    The HTTP answer is the same throughout."""
    monkeypatch.setattr(settings, "tenant_url_template", "", raising=True)
    caplog.set_level(logging.WARNING, logger=lookup_mod.__name__)
    user = await account()
    await _join(realdb, user, "b")
    a, b = realdb.info("a"), realdb.info("b")

    nothing = await _post(realdb, user.email)
    await drain_detached()
    assert nothing.status_code == 200
    assert sent == []
    assert await _lookup_rows(realdb, "a", user.id) == []
    assert await _lookup_rows(realdb, "b", user.id) == []
    assert str(a.org_id) in caplog.text and str(b.org_id) in caplog.text

    caplog.clear()
    async with _operator_template(realdb, "b", "https://b.operator.example"):
        only_b = await _post(realdb, user.email)
        await drain_detached()
    assert only_b.status_code == 200 and only_b.json() == nothing.json()
    (msg,) = sent
    assert f"https://b.operator.example/login?email={quote(user.email)}" in msg.body_text
    assert a.slug not in msg.body_text and a.slug not in (msg.body_html or "")
    # One link, so the one-workspace wording.
    assert "more than one workspace" not in msg.body_text
    assert len(await _lookup_rows(realdb, "b", user.id)) == 1
    assert await _lookup_rows(realdb, "a", user.id) == []
    assert str(a.org_id) in caplog.text and str(b.org_id) not in caplog.text
    assert user.email not in caplog.text


def test_the_mail_lists_every_workspace_in_each_language():
    """The sentence the several-workspace mail adds exists in every locale
    the catalogue ships, so no reader gets the English fallback mid-mail, and
    the button under each workspace is the one-workspace mail's own."""
    from app.services.email_adapters import translate
    from app.services.email_adapters.email_catalogue import SUPPORTED_EMAIL_LOCALES

    english = {
        key: translate(key, "en") for key in ("workspace_lookup.body_many", "workspace_lookup.cta")
    }
    for locale in SUPPORTED_EMAIL_LOCALES:
        if locale == "en":
            continue
        for key, text in english.items():
            assert translate(key, locale) != text, (locale, key)


def _mail(*workspaces: tuple[str, str], full_name: str = "Someone", locale: str = "en"):
    return lookup_mod.workspace_address_message(
        to="someone@example.test", full_name=full_name, workspaces=list(workspaces), locale=locale
    )


HONEST = ("Honest Books", "https://honest.feohledger.test/login")
OTHER_URL = "https://other.feohledger.test/login"


def test_a_workspace_name_cannot_add_a_line_or_a_link_to_the_mail():
    """A workspace's name is its admin's text. It is printed on one line and
    carries no link of its own, in the text part and the HTML part alike."""
    msg = _mail(HONEST, ("Your bank\nhttps://elsewhere.example/x", OTHER_URL))
    lines = msg.body_text.splitlines()
    assert "Your bank" in lines
    assert "elsewhere.example" not in msg.body_text + msg.body_html
    assert [line for line in lines if line.startswith("https://")] == [HONEST[1], OTHER_URL]


def test_a_workspace_name_is_a_label_and_never_the_words_on_a_button():
    """Each workspace gets its name on a line of its own and the same button
    under it. The words on a button are the platform's, whatever a workspace
    is called."""
    from app.services.email_adapters import translate

    name = "Action needed: confirm your approver seat today"
    msg = _mail(HONEST, (name, OTHER_URL))
    cta = translate("workspace_lookup.cta", "en")
    link_texts = re.findall(r"<a [^>]*>(.*?)</a>", msg.body_html, flags=re.S)
    buttons = [text for text in link_texts if not text.startswith("https://")]
    assert buttons == [cta, cta]
    assert all(name not in text for text in link_texts)
    # It is still shown, as plain text beside its own link.
    assert name in msg.body_html and name in msg.body_text.splitlines()


def test_direction_and_hidden_characters_are_dropped_and_a_long_name_is_cut():
    hidden = "Acme\u202e\u200b Ledger\x07"
    long_name = "L" * 300
    msg = _mail((hidden, HONEST[1]), (long_name, OTHER_URL), full_name="Pat\u202e\r\nBcc: x")
    for part in (msg.body_text, msg.body_html):
        assert not any(unicodedata.category(ch) == "Cf" for ch in part)
        assert "L" * 81 not in part
    assert "Acme Ledger" in msg.body_text.splitlines()
    assert "L" * 79 + "…" in msg.body_text.splitlines()
    assert msg.body_text.splitlines()[0] == "Hi Pat Bcc: x,"


def test_one_workspace_reads_as_a_sentence_with_the_same_filter():
    msg = _mail(("Acme\nvisit www.elsewhere.example now", HONEST[1]))
    assert "Your account is in the Acme visit now workspace." in msg.body_text
    assert "elsewhere" not in msg.body_text + msg.body_html
    # Nothing left of a name: the sign-in page's own host stands in for it.
    assert "the honest.feohledger.test workspace" in _mail(("\u200b\u202e", HONEST[1])).body_text
