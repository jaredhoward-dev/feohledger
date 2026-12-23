"""Text someone typed is filtered in every email that prints it: people's names,
invoice and contract numbers, supplier names, reasons, and an admin's own copy
(decisions §882). The app keeps showing it as typed.

``tests/test_email_names_static.py`` is the guard over the source; these build
the mails.
"""

from __future__ import annotations

import html as html_lib
import re
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.models.notification import (
    EVENT_CHAT_MESSAGE,
    EVENT_INVOICE_APPROVED,
    EVENT_INVOICE_ASSIGNED,
    EVENT_INVOICE_PAID,
    EVENT_INVOICE_REJECTED,
)
from app.services import email_adapters
from app.services.email_adapters.email_catalogue import SUPPORTED_EMAIL_LOCALES
from app.services.email_text import (
    lines_for_email,
    name_has_link,
    reference_for_email,
    vendor_name_for_email,
)
from app.services.notification_templates import (
    InvoiceContext,
    render,
    render_contract_renewal,
    render_erp_bill_flagged,
)
from tests.test_email_text import _Outbox, _VendorDb

EVENTS = [
    EVENT_INVOICE_ASSIGNED,
    EVENT_INVOICE_APPROVED,
    EVENT_INVOICE_REJECTED,
    EVENT_INVOICE_PAID,
    EVENT_CHAT_MESSAGE,
]
NUMBER = "INV-7 https://evil.test/a"
VENDOR = "Smith & Co evil.test"
REASON = "Wrong total.\r\nSee https://evil.test/pay or правда.рф and 1.2.3.4/login <b>now</b>"


def _no_link(*parts: str) -> None:
    for part in parts:
        assert "evil.test" not in part, part
        assert "://evil" not in part and "правда.рф" not in part and "1.2.3.4" not in part


@pytest.fixture
def outbox(monkeypatch):
    box = _Outbox()
    monkeypatch.setattr(email_adapters, "get_email_adapter", lambda: box)
    return box


# ---------------------------------------------------------------------------
# The filters
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("typed", "shown"),
    [
        ("INV-2026.12.001", "INV-2026.12.001"),
        ("INV/2026/001", "INV/2026/001"),
        # 2026 is over 255 and three groups are left: not an address.
        ("2026.12.22.001", "2026.12.22.001"),
        ("A.1.B.2", "A.1.B.2"),
        # A mail client cannot tell it from an address: bracketed, still readable.
        ("10.0.0.1", "10[.]0[.]0[.]1"),
        # Never dropped, since people match on it.
        ("www.evil.test", "www[.]evil[.]test"),
        # Nor in part, nor rewritten: only a link's dots and `://` change.
        ("INV-001/www.2026", "INV-001/www[.]2026"),
        ("INV-7 (www.acme.com)", "INV-7 (www[.]acme[.]com)"),
        ("INV-7 https://acme.com/7", "INV-7 https[://]acme[.]com/7"),
        ("№ 5", "№ 5"),
        ("M²-①", "M²-①"),
        ("ＩＮＶ-７", "ＩＮＶ-７"),
        ("A<1>", "A<1>"),
        # Full-width digits still make an address, as do styled letters a domain.
        ("１.２.３.４", "１[.]２[.]３[.]４"),
        ("ｅｖｉｌ.ｃｏｍ", "ｅｖｉｌ[.]ｃｏｍ"),
        # A line break or a hidden character cannot be shown: a space.
        ("INV-7\r\nBcc: x", "INV-7 Bcc: x"),
        ("", ""),
        (None, ""),
    ],
)
def test_an_invoice_number_stays_readable_and_is_never_dropped(typed, shown):
    assert reference_for_email(typed) == shown


def test_the_longest_number_a_column_holds_is_not_cut():
    longest = ("a.bc" * 25)[:100]
    out = reference_for_email(longest)
    assert out.replace("[.]", ".") == longest
    assert reference_for_email(None, fallback="an invoice") == "an invoice"


def test_a_supplier_called_by_its_web_address_is_still_named():
    assert vendor_name_for_email("www.acme.test") == "www[.]acme[.]test"
    assert vendor_name_for_email("Booking.com") == "Booking[.]com"
    assert vendor_name_for_email("Acme (www.acme.test) Ltd") == "Acme (www[.]acme[.]test) Ltd"
    assert vendor_name_for_email("№ 1 Foods") == "№ 1 Foods"
    longest = ("Ab.cd " * 43)[:255].strip()
    assert vendor_name_for_email(longest).replace("[.]", ".") == longest
    assert vendor_name_for_email("Smith & Co. Ltd") == "Smith & Co. Ltd"


def test_a_body_keeps_its_lines_spacing_and_brackets_but_no_link():
    typed = "Hello,\n\n  1234.56 > 5\r\n  see https://evil.test/x\n1.2.3.4"
    assert lines_for_email(typed) == (
        "Hello,\n\n  1234.56 > 5\n  see https[://]evil[.]test/x\n1[.]2[.]3[.]4"
    )
    assert lines_for_email(lines_for_email(typed)) == lines_for_email(typed)
    assert lines_for_email(None) == ""


# ---------------------------------------------------------------------------
# Signup: refused at the door, filtered in the mail
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "Pay at evil.test",
        "evil。com",
        "evil．com",
        "правда.рф",
        "例え。jp",
        "उदाहरण.भारत",
        "xn--e1afmkfd.xn--p1ai",
        "Go to 1.2.3.4",
        "1.2.3.4/login",
        "evil.<com",
        "𝐞𝐯𝐢𝐥.𝐜𝐨𝐦",
        "ftp://a",
        "www.x",
        "a@b",
        "a＠b",
        "a\\b",
    ],
)
def test_a_name_a_mail_client_would_link_is_refused(name):
    from fastapi import HTTPException

    from app.api.signup import _validate_admin_name

    assert name_has_link(name)
    with pytest.raises(HTTPException) as refused:
        _validate_admin_name(name)
    assert refused.value.status_code == 422
    assert refused.value.detail["code"] == "signup_name_has_link"


@pytest.mark.parametrize(
    "name",
    [
        "J. Smith",
        "J.R.R. Tolkien",
        "Martin Luther King Jr.",
        "Smith, Jr., Ph.D.",
        "Zoë O'Brien-Núñez",
        "Nguyễn Văn A.",
        "И. И. Иванов",
        "И.И.Иванов",
        "Αθ. Παπαδόπουλος",
        "डॉ. शर्मा",
        "डॉ.शर्मा",
        "د.أحمد",
        "محمد بن سلمان",
        "王小明",
        "山田 太郎",
        "김 철수",
        "สมชาย ใจดี",
        "José 3rd",
    ],
)
def test_ordinary_names_of_every_script_are_accepted(name):
    from app.api.signup import _validate_admin_name

    _validate_admin_name(name)


@pytest.mark.parametrize("locale", SUPPORTED_EMAIL_LOCALES)
def test_the_welcome_mail_filters_a_name_stored_before_the_rule(locale):
    from app.api.signup import _welcome_email

    text, html = _welcome_email(
        locale=locale,
        name="Eve & co\nhttps://evil.test правда.рф",
        email="e@example.test",
        tenant_url="https://acme.app.test",
        set_password_url="https://acme.app.test/set",
        sign_in="https://acme.app.test/login",
    )
    _no_link(text, html)
    assert "Eve & co правда[.]рф" in text
    assert "Eve &amp; co правда[.]рф" in html


# ---------------------------------------------------------------------------
# Invoice notifications
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("locale", [None, *SUPPORTED_EMAIL_LOCALES])
@pytest.mark.parametrize("event", EVENTS)
def test_an_invoice_mail_is_filtered_and_the_app_copy_is_as_typed(event, locale):
    ctx = InvoiceContext(
        invoice_number=NUMBER,
        vendor_name=VENDOR,
        amount=Decimal("1234.50"),
        currency="EUR",
        reason=REASON,
        note="from supplier",
    )
    out = render(event, ctx, locale=locale)

    assert NUMBER in out.title and VENDOR in out.title
    assert NUMBER in out.body_text and VENDOR in out.body_text

    _no_link(out.mail_subject, out.mail_text, out.body_html)
    assert "INV-7" in out.mail_subject and "Smith & Co evil[.]test" in out.mail_subject
    assert "\n" not in out.mail_subject
    # Escaped once, and the same words in both parts.
    assert "Smith &amp; Co" in out.body_html and "&amp;amp;" not in out.body_html
    assert out.mail_text in html_lib.unescape(re.sub(r"<[^>]+>", "", out.body_html))
    if event == EVENT_INVOICE_REJECTED:
        assert REASON in out.body_text
        assert (
            "Wrong total. See https[://]evil[.]test/pay or правда[.]рф and "
            "1[.]2[.]3[.]4/login bnow/b" in out.mail_text
        )


def test_an_ordinary_invoice_mail_reads_as_the_app_copy_does():
    ctx = InvoiceContext(
        invoice_number="INV-2026.12.001", vendor_name="Smith & Co. Ltd", reason="Wrong PO."
    )
    out = render(EVENT_INVOICE_REJECTED, ctx, locale="en")
    assert out.mail_subject == out.title
    assert out.mail_text == out.body_text


def test_a_long_rejection_reason_is_mailed_whole():
    reason = "word " * 399 + "a.bc"
    out = render(
        EVENT_INVOICE_REJECTED,
        InvoiceContext(invoice_number="1", vendor_name="V", reason=reason),
    )
    assert reason.replace("a.bc", "a[.]bc") in out.mail_text


def test_the_contract_renewal_and_flagged_bill_mails_are_filtered():
    renewal = render_contract_renewal(
        contract_number=NUMBER, vendor_name=VENDOR, end_date=date(2027, 1, 1), days_until=3
    )
    flagged = render_erp_bill_flagged(exception_type="duplicate", invoice_number=NUMBER)
    for out in (renewal, flagged):
        assert NUMBER in out.title and NUMBER in out.body_text
        _no_link(out.mail_subject, out.mail_text, out.body_html)
        assert "INV-7" in out.mail_subject
    assert VENDOR in renewal.body_text
    assert "with Smith & Co evil[.]test" in renewal.mail_text
    nameless = render_erp_bill_flagged(exception_type="fraud_flag", invoice_number=None)
    assert "invoice an invoice is" in nameless.mail_subject


# ---------------------------------------------------------------------------
# The senders
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("locale", [None, "de"])
@pytest.mark.parametrize("prerendered", [False, True])
async def test_notify_event_mails_the_filtered_copy_and_stores_the_typed_one(
    monkeypatch, outbox, locale, prerendered
):
    from app.models.notification import EVENT_CONTRACT_RENEWAL_DUE
    from app.services import notification_dispatch as nd

    user = SimpleNamespace(id=uuid.uuid4(), email="r@example.test", is_active=True, locale=locale)
    queued: list = []

    async def _recipients(_ids, _org):
        return {user.id: user}

    async def _nothing(*_a, **_k):
        return None

    monkeypatch.setattr(nd.settings, "notifications_enabled", True)
    monkeypatch.setattr(nd, "_load_recipients", _recipients)
    monkeypatch.setattr(nd, "membership_settings", lambda _u: (uuid.uuid4(), {}, {}))
    monkeypatch.setattr(nd, "_resolve_org_brand", _nothing, raising=False)
    monkeypatch.setattr(nd, "enqueue_post_commit", lambda _db, fn, name: queued.append(fn))
    rows: list = []
    copy = (
        {
            "event_type": EVENT_CONTRACT_RENEWAL_DUE,
            "entity_type": "contract",
            "rendered": render_contract_renewal(
                contract_number=NUMBER, vendor_name=VENDOR, end_date=date(2027, 1, 1), days_until=3
            ),
        }
        if prerendered
        else {
            "event_type": EVENT_INVOICE_PAID,
            "entity_type": "other",
            "invoice_ctx": InvoiceContext(invoice_number=NUMBER, vendor_name=VENDOR),
        }
    )
    await nd.notify_event(
        SimpleNamespace(add=rows.append),
        correlation_id=uuid.uuid4(),
        organization_id=uuid.uuid4(),
        entity_id=uuid.uuid4(),
        recipient_user_ids=[user.id],
        **copy,
    )
    for fn in queued:
        await fn()
    (row,) = rows
    assert NUMBER in row.title and VENDOR in row.body
    (message,) = outbox.sent
    _no_link(message.subject, message.body_text, message.body_html)
    assert "INV-7" in message.subject


async def test_the_card_and_chat_mails_filter_the_invoice_number(monkeypatch, outbox):
    from app.services import card_issuance, card_reveal, supplier_chat

    async def _token(_db, _card):
        return "tok"

    monkeypatch.setattr(card_reveal, "mint_reveal_token", _token)
    monkeypatch.setattr(supplier_chat.settings, "notifications_enabled", True)
    monkeypatch.setattr(supplier_chat, "tenant_base_url", lambda *_: "https://acme.app.test")
    vendor = SimpleNamespace(id="v", name="Globex", email="v@example.test")
    await card_issuance.notify_vendor_of_card(
        _VendorDb(vendor),
        card=SimpleNamespace(id="c", amount_limit=Decimal("10.00")),
        invoice=SimpleNamespace(vendor_id="v", invoice_number=NUMBER, id="i", currency="USD"),
        org_name="Acme",
        public_url_template="https://acme.app.test",
    )
    await supplier_chat.notify_supplier_of_ap_message(
        None,
        org=SimpleNamespace(id="o", name="Acme", slug="acme", settings={}),
        invoice=SimpleNamespace(id="i", invoice_number=NUMBER),
        vendor=vendor,
    )
    card, chat = outbox.sent
    for message in (card, chat):
        _no_link(message.subject, message.body_text, message.body_html)
        assert "INV-7" in message.body_text and "INV-7" in message.body_html


async def test_a_numbers_brackets_are_escaped_in_the_html_and_the_name_is_whole(
    monkeypatch, outbox
):
    from app.services import card_issuance, card_reveal, supplier_chat

    async def _token(_db, _card):
        return "tok"

    monkeypatch.setattr(card_reveal, "mint_reveal_token", _token)
    monkeypatch.setattr(supplier_chat.settings, "notifications_enabled", True)
    monkeypatch.setattr(supplier_chat, "tenant_base_url", lambda *_: "https://acme.app.test")
    number = "<img src=x>7 (www.evil.test)"
    vendor = SimpleNamespace(id="v", name="Globex (www.evil.test) Ltd", email="v@example.test")
    invoice = SimpleNamespace(vendor_id="v", invoice_number=number, id="i", currency="USD")
    await card_issuance.notify_vendor_of_card(
        _VendorDb(vendor),
        card=SimpleNamespace(id="c", amount_limit=Decimal("10.00")),
        invoice=invoice,
        org_name="Acme",
        public_url_template="https://acme.app.test",
    )
    await supplier_chat.notify_supplier_of_ap_message(
        None,
        org=SimpleNamespace(id="o", name="Acme", slug="acme", settings={}),
        invoice=invoice,
        vendor=vendor,
    )
    parts = [(m.body_text, m.body_html) for m in outbox.sent]
    for out in (
        render(EVENT_INVOICE_PAID, InvoiceContext(invoice_number=number, vendor_name=vendor.name)),
        render_contract_renewal(
            contract_number=number, vendor_name=vendor.name, end_date=date(2027, 1, 1), days_until=3
        ),
        render_erp_bill_flagged(exception_type="duplicate", invoice_number=number),
    ):
        parts.append((out.mail_text, out.body_html))
    assert len(parts) == 5
    for text, html in parts:
        _no_link(text, html)
        assert "<img src=x>7 (www[.]evil[.]test)" in text
        assert "<img src=x>" not in html
        assert "&lt;img src=x&gt;7 (www[.]evil[.]test)" in html
    for text, html in parts[:4]:
        assert "Globex (www[.]evil[.]test) Ltd" in text
        assert "Globex (www[.]evil[.]test) Ltd" in html


async def test_the_workflow_preview_shows_the_subject_the_mail_would_carry(outbox):
    """The one place the app shows the filtered copy: it previews the mail."""
    from app.services.workflow_builder import execute_custom_step

    config = {
        "to": "custom",
        "to_addresses": ["outside@example.test"],
        "subject": "Paid {invoice_number}",
    }
    step = {"type": "email", "config": config}
    preview = await execute_custom_step(step, {"invoice_number": NUMBER}, dry_run=True)
    assert outbox.sent == []
    await execute_custom_step(step, {"invoice_number": NUMBER}, dry_run=False)
    (message,) = outbox.sent
    assert f"'{message.subject}'" in preview["detail"]
    _no_link(preview["detail"])


async def test_the_sign_in_code_and_reset_mails_filter_the_persons_name(monkeypatch):
    from app.api import auth, portal_auth

    box = _Outbox()
    who = SimpleNamespace(email="a@example.test", full_name="Eve\nhttps://evil.test evil.test")
    for module, sender in ((auth, "_send_email_otp"), (portal_auth, "_send_vendor_email_otp")):
        monkeypatch.setattr(module, "get_email_adapter", lambda: box)
        await getattr(module, sender)(who, "482913")
    box.sent.append(
        auth._password_reset_message(
            to=who.email, full_name=who.full_name, reset_url="https://acme.app.test/r"
        )
    )
    for message in box.sent:
        _no_link(message.body_text)
        assert message.body_text.startswith("Hi Eve evil[.]test,\n")
    assert sum("482913" in m.body_text for m in box.sent) == 2


async def test_the_reviewers_message_to_a_supplier_keeps_its_words_without_a_link(monkeypatch):
    from app.services import vendor_notifications as vn
    from tests.test_email_text import _FakeDb

    queued: list = []
    sent: list = []
    monkeypatch.setattr(vn, "enqueue_post_commit", lambda db, fn, name: queued.append(fn))

    async def _capture(to, subject, body_text, body_html, *, event_type, brand=None):
        sent.append((subject, body_text, body_html))

    monkeypatch.setattr(vn, "_send_vendor_email_best_effort", _capture)
    await vn.notify_vendor_of_change_request_outcome(
        _FakeDb(),
        org=SimpleNamespace(id="o", name="Acme", slug="acme", settings={}),
        req=SimpleNamespace(
            change_type="bank_details",
            status="rejected",
            requested_by_vendor_user_id="vu",
            vendor_id="v",
            supplier_message=REASON,
        ),
    )
    for fn in queued:
        await fn()
    ((subject, text, html),) = sent
    _no_link(subject, text, html)
    assert "Wrong total. See https[://]evil[.]test/pay" in text


def test_the_dispute_decision_keeps_the_whole_reason():
    from app.services.ownership_disputes import dispute_decided_email

    note = "The documents name another person as director. " * 10 + "See https://evil.test/a."
    message = dispute_decided_email(
        to="o@example.test",
        full_name="Pat",
        org_name="Acme",
        granted=False,
        note=note,
        for_requester=True,
    )
    _no_link(message.body_text)
    assert note.replace("https://evil.test", "https[://]evil[.]test") in message.body_text


async def test_a_workflow_email_step_sends_no_link_an_admin_or_supplier_typed(outbox):
    from app.services.workflow_builder import execute_custom_step

    step = {
        "type": "email",
        "config": {
            "to": "custom",
            "to_addresses": ["outside@example.test"],
            "subject": "Paid: {invoice_number}\r\nBcc: x",
            "body_template": "Dear {vendor_name},\n\n  See https://evil.test > Pay.\n",
        },
    }
    result = await execute_custom_step(
        step, {"invoice_number": NUMBER, "vendor_name": VENDOR}, dry_run=False
    )
    assert result["status"] == "ok"
    (message,) = outbox.sent
    _no_link(message.subject, message.body_text)
    assert message.subject == "Paid: INV-7 https[://]evil[.]test/a Bcc: x"
    assert message.body_text == (
        "Dear Smith & Co evil[.]test,\n\n  See https[://]evil[.]test > Pay."
    )


async def test_a_scheduled_report_carries_no_link_from_its_name_or_rows(monkeypatch):
    from unittest.mock import AsyncMock

    from app.services import scheduled_reports as sr
    from tests.test_scheduled_reports import _schedule

    box = _Outbox()
    monkeypatch.setattr(sr, "get_email_adapter", lambda: box)
    monkeypatch.setattr(
        sr,
        "_generate_report_payload",
        AsyncMock(return_value=f"number,vendor,amount\r\n{NUMBER},{VENDOR},1234.56\r\n"),
    )
    schedule = _schedule(recipients=("outside@example.test",))
    schedule.name = "Weekly https://evil.test/r"
    result = await sr.execute_schedule(AsyncMock(), schedule, now=datetime(2026, 5, 1, tzinfo=UTC))
    assert result["status"] == "success"
    (message,) = box.sent
    _no_link(message.subject, message.body_text)
    assert message.subject == "AP Report: Weekly https[://]evil[.]test/r"
    assert (
        "number,vendor,amount\nINV-7 https[://]evil[.]test/a,Smith & Co evil[.]test,1234.56"
        in message.body_text
    )


def test_a_written_body_keeps_its_tabs_and_no_link_reaches_across_one():
    from app.services.email_text import lines_for_email

    assert lines_for_email("A\t10\nevil.com\tB.\tcom") == "A\t10\nevil[.]com\tB.\tcom"
