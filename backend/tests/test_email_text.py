"""Names in the platform's own emails are one line, with no markup and no
link (decisions §703, fraud review F8), in every email the owner model sends."""

from __future__ import annotations

import re
import time
from datetime import UTC, datetime

import pytest

from app.services.email_text import (
    MAX_NAME_LENGTH,
    address_for_email,
    free_text_for_email,
    name_for_email,
    name_on_one_line,
)

HOSTILE = "Acme\r\nBcc: x@evil.test <a href='https://evil.test/login'>Pay</a> www.evil.test"


def _clean(text: str) -> None:
    assert "\n" not in text and "\r" not in text
    assert "<" not in text and ">" not in text
    assert "https://" not in text and "www." not in text
    assert "evil.test" not in text


def test_name_for_email_strips_lines_markup_and_links():
    out = name_for_email(HOSTILE)
    _clean(out)
    assert out.startswith("Acme Bcc:")
    assert "evil[.]test" in out
    assert name_for_email("Smith & Co.") == "Smith & Co."
    assert name_for_email("‮evil​") == "evil"
    assert name_for_email("   ", fallback="there") == "there"
    # A bracket inside a word must not hide a link that its removal then joins.
    for hidden in ("evil.<test", "evil<.test", "w<ww.evil.test", "https:/>/evil.test"):
        _clean(name_for_email(hidden))
    long = name_for_email("x" * 200)
    assert len(long) == MAX_NAME_LENGTH and long.endswith("…")
    assert address_for_email("pat@example.test\r\n<b>") == "pat@example.testb"


def test_dot_lookalikes_and_internationalised_domains_are_defanged():
    """Fraud round-4 N6 (§703): a "dot" is any character a mail client reads
    as one, and a domain is any script's."""
    for dot in ("\u3002", "\uff0e", "\uff61", "\u2024", "\ufe52"):
        out = name_for_email(f"Pay at evil{dot}test now")
        assert "evil[.]test" in out, repr(dot)
        assert dot not in out
    assert name_for_email("bücher.example") == "bücher[.]example"
    assert name_for_email("xn--bcher-kva.xn--p1ai") == "xn--bcher-kva[.]xn--p1ai"
    assert name_for_email("пример.рф") == "пример[.]рф"
    assert name_for_email("例え。テスト") == "例え[.]テスト"
    # A sentence's full stop, an initial and a decimal are not domains.
    assert name_for_email("Smith & Co. Ltd") == "Smith & Co. Ltd"
    assert name_for_email("Version 2.5") == "Version 2.5"


def test_a_link_with_text_run_straight_on_is_still_defanged():
    """Kana and kanji are word characters, so nothing marks where the link
    ends (§874)."""
    tail = "をご確認のうえお支払い手続きを進めてくださいますようお願いいたします"
    for clean in (
        lambda t: name_for_email(t, max_length=500),
        lambda t: free_text_for_email(t, max_length=500),
    ):
        for link in (
            f"詳しくはevil.com{tail}",
            "evil.com_",
            "evil.com2",
            f"は{'x' * 30}.evil.com{tail}",
        ):
            out = clean(link)
            assert "evil[.]com" in out and "evil.com" not in out, link
        assert "https://" not in clean(f"詳しくはhttps://evil.com{tail}")
        assert "evil[.]com" in clean("振込はevil。comをご確認ください")
        assert clean("ｅｖｉｌ．ｃｏｍ") == "evil[.]com"


def _free(text: str) -> str:
    return free_text_for_email(text, max_length=500)


def _name(text: str) -> str:
    return str(name_for_email(text, max_length=500))


@pytest.mark.parametrize(
    ("typed", "shown"),
    [
        # Any dot, a top-level domain of any script, whatever the case.
        ("правда。рф", "правда[.]рф"),
        ("ПРАВДА｡РФ", "ПРАВДА[.]РФ"),
        ("例え。jp", "例え[.]jp"),
        ("例え．みんな/支払い", "例え[.]みんな/支払い"),
        ("правда。xn--p1ai", "правда[.]xn--p1ai"),
        ("한국。한국", "한국[.]한국"),
        # Text run straight on after the domain.
        ("例え。jpをご確認", "例え[.]jpをご確認"),
        ("правда。рфをご確認", "правда[.]рфをご確認"),
        # A label that ends or begins with a combining vowel sign, any dot.
        ("उदाहरण.भारत", "उदाहरण[.]भारत"),
        ("हिन्दी。भारत", "हिन्दी[.]भारत"),
        ("சிங்கப்பூர்.இந்தியா", "சிங்கப்பூர்[.]இந்தியா"),
        # A symbol is a label too.
        ("i❤.ws", "i❤[.]ws"),
        ("👍🏽.ws", "👍🏽[.]ws"),
        # `www` is a link to a client whatever follows it.
        ("www。例え/x", "www[.]例え/x"),
        # Letters that only look styled work as the plain ones.
        ("evil。𝐜𝐨𝐦", "evil[.]com"),
        ("𝟏.𝟐.𝟑.𝟒", "1[.]2[.]3[.]4"),
        # IPv4 addresses: any dot, port, path, userinfo, text run on.
        ("1.2.3.4/login", "1[.]2[.]3[.]4/login"),
        ("Pay at 203.0.113.9:8080/x now", "Pay at 203[.]0[.]113[.]9:8080/x now"),
        ("１．２．３．４", "1[.]2[.]3[.]4"),
        ("1。2。3。4", "1[.]2[.]3[.]4"),
        ("詳細は1.2.3.4をご確認", "詳細は1[.]2[.]3[.]4をご確認"),
        ("pay@1.2.3.4.", "pay@1[.]2[.]3[.]4."),
        ("user:pw@evil.com", "user:pw@evil[.]com"),
        # Four small numbers are an address, a version string or not.
        ("Build 10.0.0.1", "Build 10[.]0[.]0[.]1"),
    ],
)
def test_free_text_defangs_a_link_in_any_script_and_a_bare_ip(typed, shown):
    assert _free(typed) == shown
    assert _free(shown) == shown


@pytest.mark.parametrize(
    "typed",
    [
        "請求書を審査中です。運送会社の回答を待っています。PDFを確認します。",
        # Sentences that begin with a word that is also a top-level domain.
        "確認しました。みんなで対応します。世界中の取引先に連絡します。",
        "我们需要更多时间。中国的公司还没有回复。网站也在维护。",
        "e.g. the invoice, i.e. no. 5, z.B. so, a.m. or p.m.",
        "1.5 or 1.234.567,89 or 1,234,567.89 or 1.234.567.890",
        "22.12.2026, 22.12.2026 14.30, 14.30.15",
        "1.2.3 then v2.10.4",
        "Wait. Then. Done",
    ],
)
def test_free_text_leaves_sentences_amounts_dates_and_versions_alone(typed):
    assert _free(typed) == typed


def test_a_name_that_is_an_ip_address_or_a_marked_script_domain_is_defanged():
    """The same gaps in a name, which comes from outside the workspace."""
    assert _name("Acme 1.2.3.4/login") == "Acme 1[.]2[.]3[.]4/login"
    assert _name("１。２。３。４") == "1[.]2[.]3[.]4"
    assert _name("उदाहरण.भारत") == "उदाहरण[.]भारत"
    assert _name("Acme 2.10.4 (22.12.2026)") == "Acme 2.10.4 (22.12.2026)"


def test_the_length_cut_never_leaves_a_live_link():
    """Cutting text can end a word early and make it a top-level domain, or a
    number too big for an address one that fits."""
    for typed in ("правда。рфпожалуйста", "1.2.3.444 and more", "a.bc правда。рфпожалуйста x.yz"):
        for limit in range(1, len(typed) + 12):
            out = free_text_for_email(typed, max_length=limit)
            assert len(out) <= limit
            assert not re.search(r"。рф(?![а-я])", out), (limit, out)
            assert not re.search(r"1\.2\.3\.\d", out) or "444" in out, (limit, out)
            assert free_text_for_email(out, max_length=limit) == out
    for limit in range(1, 24):
        out = str(name_for_email("1.2.3.444 and more", max_length=limit))
        assert len(out) <= limit
        assert not re.search(r"1\.2\.3\.\d", out) or "444" in out, (limit, out)


def test_free_text_filtered_twice_is_the_same_text():
    typed = "https://pay.example/x правда。рф 1.2.3.4 //evil.com http[://]a <b>"
    once = _free(typed)
    assert "[[" not in once
    assert _free(once) == once


@pytest.mark.parametrize(
    "piece",
    [
        "1.",
        "1",
        "1。",
        "a.",
        "a。",
        "。",
        ".",
        "例え。jp",
        "рф。",
        "www.",
        "://",
        "h",
        "भा.",
        "<",
        "٪",
    ],
)
def test_a_long_hostile_text_is_filtered_quickly(piece):
    typed = piece * (100_000 // len(piece))
    for clean in (_free, _name):
        started = time.perf_counter()
        assert len(clean(typed)) <= 500
        # Linear work takes well under a second; a quadratic pass takes minutes.
        assert time.perf_counter() - started < 10


def test_the_top_level_domain_list_is_the_published_one():
    from app.utils.top_level_domains import top_level_domains

    known = top_level_domains()
    assert len(known) > 1400
    assert {"com", "jp", "рф", "भारत", "みんな", "xn--p1ai"} <= known
    assert not {"", "example", "pdf"} & known
    assert all(tld == tld.casefold() and "#" not in tld for tld in known)


def test_the_invite_the_partner_notices_and_the_claim_notice_filter_their_names():
    from app.services import owner_claims, partner_link_notices

    when = datetime(2026, 12, 8, tzinfo=UTC)
    for message in (
        partner_link_notices.owner_named_partner_email(
            to="p@example.test",
            full_name=HOSTILE,
            actor_name=HOSTILE,
            actor_email="a@example.test\r\nX",
            child_name=HOSTILE,
            owner_email="o@example.test\r\n<b>",
        ),
        owner_claims.claim_started_partner_email(
            to="p@example.test",
            full_name=HOSTILE,
            org_name=HOSTILE,
            claimant_name=HOSTILE,
            claimant_email="c@example.test\r\nX",
            completes_at=when,
        ),
    ):
        _assert_email_clean(message)


def _assert_email_clean(message) -> None:
    _clean(message.subject)
    first_line = message.body_text.split("\n", 1)[0]
    _clean(first_line)
    assert "evil.test/login" not in message.body_text
    assert "<a href" not in message.body_text


def test_name_on_one_line_keeps_visible_text_and_nothing_else():
    """The filter for a name printed as plain text on a screen: one bounded
    line, no control or direction characters. Dots and brackets stay."""
    assert name_on_one_line("Acme\r\n\u202eLedger\u200b  Co.") == "Acme Ledger Co."
    assert name_on_one_line("acme.example <EU>") == "acme.example <EU>"
    long_name = name_on_one_line("L" * 300)
    assert len(long_name) == MAX_NAME_LENGTH and long_name.endswith("…")
    assert name_on_one_line("\u200b\n", fallback="-") == "-"
    assert name_on_one_line(None) == ""


def test_every_owner_model_email_runs_its_names_through_the_filter():
    from app.api.set_password_links import workspace_admin_email
    from app.api.workspace_lookup import workspace_address_message
    from app.services import owner_claims, partner_staff, workspace_owner
    from app.services.membership_invitations import invitation_email

    when = datetime(2026, 12, 8, tzinfo=UTC)
    messages = [
        workspace_owner.recovery_email(
            to="o@example.test", full_name=HOSTILE, org_name=HOSTILE, link="https://app.test/x"
        ),
        workspace_owner.admin_recovered_email(
            to="o@example.test",
            full_name=HOSTILE,
            org_name=HOSTILE,
            owner_name=HOSTILE,
            for_partner=True,
        ),
        owner_claims.claim_notice_email(
            to="o@example.test",
            full_name=HOSTILE,
            org_name=HOSTILE,
            claimant_name=HOSTILE,
            claimant_email="c@example.test\r\nX",
            completes_at=when,
            link="https://app.test/x",
        ),
        owner_claims.claim_completed_email(
            to="o@example.test",
            full_name=HOSTILE,
            org_name=HOSTILE,
            claimant_name=HOSTILE,
            for_partner=False,
        ),
        partner_staff.no_admin_email(
            to="o@example.test",
            full_name=HOSTILE,
            child_name=HOSTILE,
            partner_name=HOSTILE,
            audience=partner_staff.NOTICE_OWNER,
        ),
        invitation_email(
            to="o@example.test",
            full_name=HOSTILE,
            org_name=HOSTILE,
            link="https://app.test/x",
            expires_hours=72,
            new_workspace_sign_in=None,
        ),
        workspace_admin_email(
            org_name=HOSTILE,
            admin_name=HOSTILE,
            admin_email="o@example.test",
            link="https://a.test/x",
        ),
        workspace_address_message(
            to="o@example.test",
            full_name=HOSTILE,
            workspaces=[(HOSTILE, "https://a.test/login")],
            locale="en",
        ),
        workspace_address_message(
            to="o@example.test",
            full_name=HOSTILE,
            workspaces=[(HOSTILE, "https://a.test/login"), (HOSTILE, "https://b.test/login")],
            locale="en",
        ),
    ]
    for message in messages:
        _assert_email_clean(message)


# --- Every mail that names a workspace to someone outside it (decisions §809) ---

from types import SimpleNamespace  # noqa: E402

from app.services.email_text import (  # noqa: E402
    EmailName,
    as_email_name,
    org_name_for_email,
    workspace_label_for_email,
)


def _assert_whole_email_clean(subject: str, body: str) -> None:
    """Stricter than the first-line check: the hostile name appears nowhere
    as markup, a link, an extra header line or a live domain."""
    _clean(subject)
    assert "\r" not in body
    assert "<" not in body and ">" not in body
    assert "evil.test" not in body
    assert not any(line.startswith("Bcc:") for line in body.split("\n"))


def test_an_email_name_is_only_made_by_the_filter_and_passes_through_unchanged():
    filtered = name_for_email(HOSTILE)
    assert isinstance(filtered, EmailName)
    assert as_email_name(filtered) is filtered
    raw = as_email_name(HOSTILE)
    assert isinstance(raw, EmailName) and raw == filtered
    assert as_email_name("", fallback="your customer") == "your customer"


def test_the_workspace_label_carries_the_address_nobody_but_us_chose():
    assert (
        workspace_label_for_email("Acme", "https://acme.feohledger.example")
        == "Acme (acme.feohledger.example)"
    )
    assert workspace_label_for_email("Acme", None) == "Acme"
    assert workspace_label_for_email("", "https://acme.example") == "acme.example"
    # A host that is not plain ASCII DNS is not printed.
    assert workspace_label_for_email("Acme", "https://ev il‮.example") == "Acme"
    label = workspace_label_for_email(HOSTILE, "https://acme.example")
    _clean(label.replace("(acme.example)", ""))


def test_org_name_for_email_reads_the_workspace_name_only_and_filters_it():
    _clean(org_name_for_email(SimpleNamespace(name=HOSTILE, settings=None)))
    # A `settings.company.name` stored before §811 is never read: the mail
    # names the workspace by the one name every other surface shows.
    legacy = SimpleNamespace(name="Acme Ltd", settings={"company": {"name": "Other Co"}})
    assert org_name_for_email(legacy) == "Acme Ltd"
    assert org_name_for_email(SimpleNamespace(name="Acme Ltd", settings=None)) == "Acme Ltd"
    assert org_name_for_email(SimpleNamespace(name="", settings={})) == "your customer"


def _hostile_org():
    return SimpleNamespace(name=HOSTILE, slug="acme", settings={})


def test_the_supplier_portal_invitation_and_reset_notice_filter_and_address_the_name():
    from app.api.vendors import portal_invitation_email, portal_reset_notice_email

    for build in (portal_invitation_email, portal_reset_notice_email):
        message = build(
            to="s@example.test",
            full_name=HOSTILE,
            org=_hostile_org(),
            vendor_name=HOSTILE,
            link="https://acme.app.test/portal/set?t=x",
            portal_url="https://acme.app.test/portal",
        )
        _assert_whole_email_clean(message.subject, message.body_text)
        # The address the supplier can trust sits beside the typed name.
        assert "acme." in message.subject and ")" in message.subject


def test_the_supplier_portal_password_reset_filters_and_addresses_the_name():
    from app.api.portal_auth import portal_reset_email

    message = portal_reset_email(
        to="s@example.test",
        full_name=HOSTILE,
        org_name=HOSTILE,
        base_url="https://acme.app.test",
        reset_url="https://acme.app.test/portal/reset?t=x",
    )
    _assert_whole_email_clean(message.subject, message.body_text)
    assert "(acme.app.test)" in message.subject


def test_the_subprocessor_notice_filters_the_workspace_and_recipient_names():
    from datetime import date

    from app.services import subprocessor_notices as sn
    from app.services.subprocessor_changelog import ChangelogEntry

    entry = ChangelogEntry(
        id="2026-12-12-tname",
        published_on=date(2026, 12, 12),
        change="ExampleCo is added to § 2 for invoice extraction.",
        notice=True,
        effective_on=date(2027, 1, 20),
        urgent_reason=None,
    )
    subject, body = sn.render_notice(
        entry, org_name=HOSTILE, recipient_name=HOSTILE, sent_on=date(2026, 12, 12)
    )
    _assert_whole_email_clean(subject, body)


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _FakeDb:
    async def execute(self, _stmt):
        return _Rows([("s@example.test", "en")])


async def test_the_vendor_notices_filter_the_customer_name(monkeypatch):
    from app.services import vendor_notifications as vn

    queued: list = []
    sent: list = []
    monkeypatch.setattr(vn, "enqueue_post_commit", lambda db, fn, name: queued.append(fn))

    async def _capture(to, subject, body_text, body_html, *, event_type, brand=None):
        sent.append((subject, body_text))

    monkeypatch.setattr(vn, "_send_vendor_email_best_effort", _capture)

    vn.notify_old_vendor_email_of_change_request(
        _FakeDb(),
        old_email="old@example.test",
        org_name=HOSTILE,
        org_settings=None,
        locale="en",
        base_url="https://acme.app.test",
    )
    req = SimpleNamespace(
        change_type="bank_details",
        status="rejected",
        requested_by_vendor_user_id="vu",
        vendor_id="v",
        supplier_message=None,
    )
    await vn.notify_vendor_of_change_request_outcome(_FakeDb(), org=_hostile_org(), req=req)
    for fn in queued:
        await fn()
    assert len(sent) == 2
    for subject, body in sent:
        _assert_whole_email_clean(subject, body)
        assert "(acme." in subject


class _Outbox:
    def __init__(self):
        self.sent = []

    async def send(self, message):
        self.sent.append(message)


class _VendorDb:
    def __init__(self, vendor):
        self._vendor = vendor

    async def execute(self, _stmt):
        vendor = self._vendor
        return SimpleNamespace(scalar_one_or_none=lambda: vendor)


async def test_the_virtual_card_mail_filters_and_addresses_the_customer_name(monkeypatch):
    """It carries the card-reveal link, so a name that forged a line or a link
    there is the costliest place for one (decisions §809)."""
    from decimal import Decimal

    from app.services import card_issuance, card_reveal, email_adapters

    outbox = _Outbox()
    monkeypatch.setattr(email_adapters, "get_email_adapter", lambda: outbox)

    async def _token(_db, _card):
        return "tok"

    monkeypatch.setattr(card_reveal, "mint_reveal_token", _token)
    vendor = SimpleNamespace(id="v", name=HOSTILE, email="v@example.test")
    sent = await card_issuance.notify_vendor_of_card(
        _VendorDb(vendor),
        card=SimpleNamespace(id="c", amount_limit=Decimal("10.00")),
        invoice=SimpleNamespace(vendor_id="v", invoice_number="INV-1", id="i", currency="USD"),
        org_name=HOSTILE,
        public_url_template="https://acme.app.test",
    )
    assert sent is True
    (message,) = outbox.sent
    _assert_whole_email_clean(message.subject, message.body_text)
    assert "(acme.app.test)" in message.subject
    assert "https://acme.app.test/portal/cards/tok" in message.body_text


async def test_the_supplier_chat_mail_filters_and_addresses_the_customer_name(monkeypatch):
    from app.services import email_adapters, supplier_chat

    outbox = _Outbox()
    monkeypatch.setattr(email_adapters, "get_email_adapter", lambda: outbox)
    monkeypatch.setattr(supplier_chat.settings, "notifications_enabled", True)
    org = SimpleNamespace(
        id="o",
        name=HOSTILE,
        slug="acme",
        settings={"base_url": "https://acme.app.test"},
    )
    monkeypatch.setattr(supplier_chat, "tenant_base_url", lambda *_: "https://acme.app.test")
    await supplier_chat.notify_supplier_of_ap_message(
        None,
        org=org,
        invoice=SimpleNamespace(id="i", invoice_number="INV-1"),
        vendor=SimpleNamespace(name=HOSTILE, email="v@example.test"),
    )
    (message,) = outbox.sent
    _assert_whole_email_clean(message.subject, message.body_text.split("https://acme.app.test")[0])
    assert "(acme.app.test)" in message.subject
