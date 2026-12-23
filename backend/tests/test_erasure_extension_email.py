# ruff: noqa: F811 -- shared fixtures imported from the extension tests
"""The email that tells a person the time to answer their own erasure request
was extended (``docs/decisions.md`` §874; GDPR Art. 12(3)).

Pinned: it goes to the account's address, in its language, after the extension
has committed, with the workspace, the new date, the reason and the right to
complain; the request says it was sent only once the adapter took it; a failure
leaves the extension standing and the request unmarked; a workspace's own
request, an erased account and an address nobody has are mailed nothing; and
neither the address nor the reason reaches a log or the trail.
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import update

from app.models.data_subject_request import DataSubjectRequest
from app.models.user import User
from app.services import email_adapters, erasure_deferral_notices
from app.services.email_adapters.email_catalogue import (
    SUPPORTED_EMAIL_LOCALES,
    catalogue_for,
    translate,
)
from app.services.email_text import free_text_for_email
from app.services.erasure_deferral_notices import answer_due, email_erasure_extended
from app.services.notification_templates import long_date, render_erasure_extended
from app.services.post_commit import drain_post_commit
from tests.test_erasure_extension import (  # noqa: F401
    REASON,
    _asked,
    _ceiling,
    _extend,
    _shown,
    pat,
    session_redis,
)
from tests.test_erasure_open_records import _admin_erase, _audit, _deferrals

_WEB = Path(__file__).resolve().parents[2] / "frontend/src/lib/i18n/locales/workspaces"


class _Outbox:
    def __init__(self):
        self.sent = []
        self.before = None

    async def send(self, message):
        if self.before is not None:
            await self.before()
        self.sent.append(message)


@pytest.fixture
def outbox(monkeypatch):
    box = _Outbox()
    monkeypatch.setattr(email_adapters, "get_email_adapter", lambda: box)
    return box


async def _asked_and_noticed(realdb, person, outbox):
    """P asks; the admins' own notice of it (§866) is sent and set aside, so
    what the outbox holds afterwards is what the extension sent."""
    asked = await _asked(realdb, person)
    await drain_post_commit()
    outbox.sent.clear()
    return asked


async def _set_account(realdb, person, **values) -> None:
    async with realdb.control_sessionmaker()() as s:
        await s.execute(update(User).where(User.id == person["user_id"]).values(**values))
        await s.commit()


# ---------------------------------------------------------------------------
# The text
# ---------------------------------------------------------------------------


def _render(locale, *, reason=REASON, name="Acme Freight"):
    return render_erasure_extended(
        org=SimpleNamespace(name=name, slug="acme", settings={}),
        base_url="https://acme.example.com",
        received=date(2026, 12, 12),
        due=date(2027, 3, 12),
        reason=reason,
        locale=locale,
    )


@pytest.mark.parametrize("locale", SUPPORTED_EMAIL_LOCALES)
def test_every_locale_says_which_workspace_when_why_and_the_right_to_complain(locale):
    subject, text, html, _brand = _render(locale)
    assert "Acme Freight" in subject
    for part in (
        "Acme Freight (acme.example.com)",
        long_date(date(2026, 12, 12), locale),
        long_date(date(2027, 3, 12), locale),
        REASON,
        translate("erasure_extended.rights", locale),
    ):
        assert part in text
    assert long_date(date(2027, 3, 12), locale) in html
    assert not re.search(r"[{}]", subject + text)
    # Its own words, not the English fallback.
    keys = [k for k in catalogue_for("en") if k.startswith("erasure_extended.")]
    assert len(keys) == 4
    assert all(catalogue_for(locale).get(k) for k in keys)
    if locale != "en":
        assert text != _render("en")[1]


@pytest.mark.parametrize("locale", SUPPORTED_EMAIL_LOCALES)
def test_the_rights_are_worded_as_on_the_profile_card(locale):
    web = (_WEB / f"{locale}.ts").read_text()
    (card,) = re.findall(r"'workspaces\.account\.deferral\.rights': \"([^\"]*)\"", web)
    assert translate("erasure_extended.rights", locale) == card


def test_the_reason_and_the_name_are_escaped_and_carry_no_link():
    reason = 'See <a href="https://pay.example/x">here</a> & www.evil.example\nBcc: b@evil.example'
    subject, text, html, _brand = _render("en", reason=reason, name="Acme <b>x</b> pay.example")
    assert "<a" not in html
    assert "<b" not in html
    assert "&quot;https[://]pay[.]example/x&quot;" in html
    assert "&amp; www[.]evil[.]example" in html
    assert "://" not in text.replace("[://]", "")
    assert "\n" not in subject
    # One line: a typed line break starts no line of its own in the mail.
    assert "\nBcc" not in text
    assert "Bcc: b@evil[.]example" in text


def test_free_text_keeps_its_words():
    ja = "請求書を審査中です。運送会社の回答を待っています。PDF を確認します。"
    assert free_text_for_email(ja, max_length=500) == ja
    assert free_text_for_email("Wait: 1.5 weeks. Then done.", max_length=500) == (
        "Wait: 1.5 weeks. Then done."
    )
    assert free_text_for_email("evil\u3002com", max_length=500) == "evil[.]com"
    # A bracket inside an address does not hide it from the filter.
    assert free_text_for_email("evil.<com http:/</x", max_length=500) == "evil[.]com http[://]x"
    assert free_text_for_email("a\u202eb\x00c", max_length=500) == "a b c"


def test_a_reason_s_ip_address_or_other_script_domain_is_no_link_in_either_part():
    """Decisions §881: some mail clients link both."""
    _subject, text, html, _brand = _render(
        "ja", reason="確認中です。правда。рф と 1.2.3.4/login を参照"
    )
    for part in (text, html):
        assert "確認中です。правда[.]рф と 1[.]2[.]3[.]4/login を参照" in part


def test_the_longest_reason_is_sent_whole():
    reason = ("a.bc " * 100).strip()
    assert _render("en", reason=reason)[1].count("a[.]bc") == 100


# ---------------------------------------------------------------------------
# The route
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_person_is_emailed_after_the_commit_and_the_request_says_when(
    realdb, pat, session_redis, outbox, caplog
):
    _token, row = await _asked_and_noticed(realdb, pat, outbox)
    await _set_account(realdb, pat, locale="de")
    due = _ceiling(row.created_at)
    seen = []

    async def _look():
        # Another session already reads the extension, not yet told.
        (stored,) = await _deferrals(realdb, pat["user_id"])
        seen.append((stored.extended_due, stored.extension_emailed_at))

    outbox.before = _look
    caplog.set_level(logging.DEBUG)
    r = await _extend(realdb, row.id, due)

    assert r.status_code == 200, r.text
    assert seen == [(due, None)]
    (message,) = outbox.sent
    assert (message.to, message.locale) == (pat["email"], "de")
    assert long_date(due, "de") in message.body_text
    assert REASON in message.body_text
    assert r.json()["extension_emailed_at"]
    assert await _shown(realdb, row.id) == r.json()
    # Neither is in a log line or on the trail.
    assert pat["email"] not in caplog.text
    assert REASON not in caplog.text
    (audit,) = await _audit(realdb, "privacy.erasure.extended", entity_id=row.id)
    assert REASON not in str(audit.details)


@pytest.mark.asyncio
async def test_a_workspace_s_own_request_emails_nobody(realdb, pat, session_redis, outbox):
    _token, own = await _asked_and_noticed(realdb, pat, outbox)
    assert (await _admin_erase(realdb, pat["email"])).status_code == 409
    (theirs,) = [d for d in await _deferrals(realdb, pat["user_id"]) if d.id != own.id]

    r = await _extend(realdb, theirs.id, _ceiling(theirs.created_at))

    assert r.status_code == 200, r.text
    assert r.json()["extension_emailed_at"] is None
    assert outbox.sent == []


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["refused", "hangs"])
async def test_a_failed_email_leaves_the_extension_and_says_it_was_not_sent(
    realdb, pat, session_redis, outbox, monkeypatch, caplog, how
):
    import asyncio

    _token, row = await _asked_and_noticed(realdb, pat, outbox)
    due = _ceiling(row.created_at)

    async def _fail():
        if how == "hangs":
            await asyncio.Event().wait()
        raise RuntimeError(f"550 refused {pat['email']}")

    monkeypatch.setattr(erasure_deferral_notices, "EXTENSION_EMAIL_TIMEOUT_SECONDS", 0.2)
    outbox.before = _fail
    r = await _extend(realdb, row.id, due)

    assert r.status_code == 200, r.text
    shown = await _shown(realdb, row.id)
    assert shown == r.json()
    assert (shown["extended_due"], shown["extension_emailed_at"]) == (due.isoformat(), None)
    assert len(await _audit(realdb, "privacy.erasure.extended", entity_id=row.id)) == 1
    assert "erasure-extended email failed" in caplog.text
    assert pat["email"] not in caplog.text


@pytest.mark.asyncio
async def test_a_second_extension_is_emailed_again_and_judged_on_its_own(
    realdb, pat, session_redis, outbox
):
    _token, row = await _asked_and_noticed(realdb, pat, outbox)
    first = answer_due(row.created_at)
    once, twice = first + timedelta(days=10), first + timedelta(days=20)
    assert (await _extend(realdb, row.id, once)).json()["extension_emailed_at"]

    async def _fail():
        raise RuntimeError("down")

    outbox.before = _fail
    r = await _extend(realdb, row.id, twice, reason="The bank has not answered yet.")
    # The first email does not count for the second date.
    assert r.json()["extension_emailed_at"] is None

    outbox.before = None
    r = await _extend(realdb, row.id, _ceiling(row.created_at), reason="Still no answer from them.")
    assert r.json()["extension_emailed_at"]
    assert [REASON in m.body_text for m in outbox.sent] == [True, False]
    assert "Still no answer from them." in outbox.sent[-1].body_text


@pytest.mark.asyncio
async def test_an_email_overtaken_by_another_extension_marks_nothing(
    realdb, pat, session_redis, outbox
):
    _token, row = await _asked_and_noticed(realdb, pat, outbox)
    newer = datetime.now(UTC) + timedelta(minutes=1)

    async def _overtake():
        async with realdb.sessionmaker("a")() as s:
            await s.execute(
                update(DataSubjectRequest)
                .where(DataSubjectRequest.id == row.id)
                .values(extended_at=newer)
            )
            await s.commit()

    outbox.before = _overtake
    r = await _extend(realdb, row.id, _ceiling(row.created_at))
    assert r.status_code == 200, r.text
    assert r.json()["extension_emailed_at"] is None
    (stored,) = await _deferrals(realdb, pat["user_id"])
    assert stored.extension_emailed_at is None


@pytest.mark.asyncio
async def test_a_deactivated_person_is_still_emailed(realdb, pat, session_redis, outbox):
    """They cannot sign in to read their card: the email is all they get."""
    _token, row = await _asked_and_noticed(realdb, pat, outbox)
    await _set_account(realdb, pat, is_active=False)
    r = await _extend(realdb, row.id, _ceiling(row.created_at))
    assert r.json()["extension_emailed_at"]
    assert [m.to for m in outbox.sent] == [pat["email"]]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "account",
    [
        {"email": f"erased+{uuid.uuid4()}@redacted.invalid"},
        {"email": f"no-address-{uuid.uuid4().hex}"},
        {"erased_at": datetime(2026, 12, 1, tzinfo=UTC)},
    ],
    ids=["erasure-address", "no-address", "erased"],
)
async def test_nobody_is_emailed_at_an_account_that_cannot_be_reached(
    realdb, pat, session_redis, outbox, account
):
    """The erased case is an erasure landing after the extension committed:
    the route itself refuses one that was erased before."""
    _token, row = await _asked_and_noticed(realdb, pat, outbox)
    due, at = _ceiling(row.created_at), datetime.now(UTC)
    async with realdb.sessionmaker("a")() as s:
        await s.execute(
            update(DataSubjectRequest)
            .where(DataSubjectRequest.id == row.id)
            .values(extended_due=due, extension_reason=REASON, extended_at=at)
        )
        await s.commit()
    await _set_account(realdb, pat, **account)
    a = realdb.info("a")

    told = await email_erasure_extended(
        organization_id=a.org_id, db_name=a.db_name, request_id=row.id, extended_at=at
    )

    assert told is None
    assert outbox.sent == []
    (stored,) = await _deferrals(realdb, pat["user_id"])
    assert stored.extension_emailed_at is None
