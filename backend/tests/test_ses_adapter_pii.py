"""SES adapter must keep PII out of its failure logs.

A send failure used to log `"SES send failed for %s: %s", message.to, exc` —
the recipient address plus the raw exception (AWS SDK errors can embed
sender/recipient addresses). The recipient is PII and must not reach the log
sink. The adapter now logs only the exception class name.

Also here, as the adapter's unit tests: the ``Source`` it hands SES
(``docs/decisions.md`` §964). SES takes 7-bit ASCII only, so a sender name
outside ASCII goes as RFC 2047 encoded words with the address as written, and
an ASCII sender goes exactly as before.

And the addresses themselves (§969): a domain outside ASCII goes as Punycode,
for the recipient and the sender alike, and a local part outside ASCII is
refused by name before SES is called, with no address in the log or the error.
"""

from __future__ import annotations

import asyncio
import logging
import re
from email.header import decode_header, make_header
from email.utils import parseaddr

import pytest
from botocore.exceptions import ClientError

from app.services.branding import brand_email_from, get_brand_context
from app.services.email_adapters.base import EmailMessage
from app.services.email_adapters.ses_adapter import (
    ADDRESS_DOMAIN_NOT_ENCODABLE,
    ADDRESS_NOT_ASCII,
    SesAdapter,
    SesAddressRefused,
    ses_address,
    ses_source,
)


def _adapter(monkeypatch):
    # Avoid constructing a real boto3 client / hitting AWS.
    adapter = SesAdapter.__new__(SesAdapter)
    adapter.config = {"from_address": "noreply@example.com"}

    class _BoomClient:
        def send_email(self, **kwargs):
            raise ClientError(
                {"Error": {"Code": "MessageRejected", "Message": "boom"}}, "SendEmail"
            )

    adapter._client = _BoomClient()
    return adapter


def test_send_failure_does_not_log_recipient(monkeypatch, caplog):
    adapter = _adapter(monkeypatch)
    msg = EmailMessage(
        to="vendor-secret@example.com",
        subject="Invoice paid",
        body_text="hello",
    )

    with caplog.at_level(logging.ERROR):
        with pytest.raises(ClientError):
            asyncio.run(adapter.send(msg))

    log_text = "\n".join(r.getMessage() for r in caplog.records)
    # The recipient address must NOT appear anywhere in the log output.
    assert "vendor-secret@example.com" not in log_text
    # Only the exception class name is recorded.
    assert "ClientError" in log_text


# --- the Source SES is sent (decisions §964) --------------------------------

ADDRESS = "no-reply@platform.test"
_ENCODED_WORD = re.compile(r"=\?utf-8\?b\?[A-Za-z0-9+/=]+\?=")


def _named(product_name: str):
    return get_brand_context({"brand": {"product_name": product_name}})


def _source_sent(from_address: str, product_name: str) -> str:
    """The ``Source`` of the one ``send_email`` call a send makes."""
    calls: list[dict] = []

    class _Client:
        def send_email(self, **kwargs):
            calls.append(kwargs)
            return {"MessageId": "m-1"}

    adapter = SesAdapter.__new__(SesAdapter)
    adapter.config = {"from_address": from_address}
    adapter._client = _Client()
    brand = _named(product_name)
    asyncio.run(
        adapter.send(EmailMessage(to="pat@example.com", subject="Hi", body_text="hi", brand=brand))
    )
    (call,) = calls
    return call["Source"]


def _decoded(source: str) -> tuple[str, str]:
    """(display name as a mail client shows it, address) of a ``Source``."""
    name, addr = parseaddr(source)
    return str(make_header(decode_header(name))), addr


@pytest.mark.parametrize(
    ("from_address", "product_name", "sent"),
    [
        (ADDRESS, "Acme Pay", f"Acme Pay <{ADDRESS}>"),
        # A name the From header has to quote stays the quoted string it was.
        (ADDRESS, "Acme, Inc", f'"Acme, Inc" <{ADDRESS}>'),
        (f"Ops <{ADDRESS}>", "Acme Pay", f"Ops <{ADDRESS}>"),
    ],
)
def test_an_ascii_sender_is_sent_exactly_as_before(from_address, product_name, sent):
    assert _source_sent(from_address, product_name) == sent
    assert ses_source(sent) == sent


@pytest.mark.parametrize(
    ("product_name", "several_words"),
    [
        ("Müller", False),
        ("Müller Zahlungen", False),
        ("日本語の会社", False),
        # Quoted in the header (a comma); the encoded word carries it instead.
        ("Müller, GmbH", False),
        # Longer than one encoded word may be.
        ("Müller Zahlungen und Rechnungen " * 3 + "GmbH", True),
        ("株式会社" * 25, True),
    ],
)
def test_a_sender_name_outside_ascii_is_sent_as_encoded_words(product_name, several_words):
    source = _source_sent(ADDRESS, product_name)
    # What every other adapter puts in From for this brand (§937's filter applied).
    shown, _ = parseaddr(brand_email_from(_named(product_name), ADDRESS))
    assert shown and not shown.isascii()

    assert source.isascii()
    assert "\n" not in source and "\r" not in source
    # The address is untouched, and is the only thing in angle brackets.
    assert source.endswith(f" <{ADDRESS}>")
    words = source[: -len(f" <{ADDRESS}>")].split(" ")
    assert words and all(_ENCODED_WORD.fullmatch(w) and len(w) <= 75 for w in words)
    assert (len(words) > 1) is several_words
    # It reads back as the name mail shows for this brand.
    assert _decoded(source) == (shown, ADDRESS)


@pytest.mark.parametrize("product_name", ["Müller", "Müller Zahlungen", "日本語の会社"])
def test_a_plain_name_outside_ascii_reads_back_as_typed(product_name):
    assert _decoded(_source_sent(ADDRESS, product_name)) == (product_name, ADDRESS)


def test_muller_is_the_encoded_word_ses_documents():
    assert _source_sent(ADDRESS, "Müller") == f"=?utf-8?b?TcO8bGxlcg==?= <{ADDRESS}>"


def test_a_configured_sender_name_outside_ascii_is_encoded_too():
    # FEOH from-address already carrying a display name: the brand is not
    # applied, and the name still has to reach SES in ASCII.
    source = _source_sent(f"Zahlungen Müller <{ADDRESS}>", "Acme Pay")
    assert source.isascii()
    assert _decoded(source) == ("Zahlungen Müller", ADDRESS)


def test_a_name_that_is_itself_an_encoded_word_is_not_decoded_twice():
    # §937 splits "=?" in the name; one decoding gives that text and no more.
    source = _source_sent(ADDRESS, "Mü =?utf-8?b?ZXZpbA==?=")
    name, addr = _decoded(source)
    assert addr == ADDRESS
    assert "evil" not in name and "= ?" in name


# --- addresses outside ASCII (decisions §969) -------------------------------


class _Recorder:
    def __init__(self):
        self.calls: list[dict] = []

    def send_email(self, **kwargs):
        self.calls.append(kwargs)
        return {"MessageId": "m-1"}


def _send(to: str, from_address: str = ADDRESS, product_name: str | None = None):
    """(the recording client, the send's result or the exception it raised)."""
    client = _Recorder()
    adapter = SesAdapter.__new__(SesAdapter)
    adapter.config = {"from_address": from_address}
    adapter._client = client
    brand = _named(product_name) if product_name else None
    message = EmailMessage(to=to, subject="Hi", body_text="hi", brand=brand)
    try:
        return client, asyncio.run(adapter.send(message))
    except SesAddressRefused as exc:
        return client, exc


@pytest.mark.parametrize(
    ("to", "sent"),
    [
        ("pat@müller.example", "pat@xn--mller-kva.example"),
        ("pat@日本語.example", "pat@xn--wgv71a119e.example"),
        # Only the labels outside ASCII change; the rest is as written.
        ("Pat.Smith+ap@Mail.Müller.Example", "Pat.Smith+ap@Mail.xn--mller-kva.Example"),
        # The ideographic full stop separates labels like a dot.
        ("pat@例え。example", "pat@xn--r8jz45g.example"),
    ],
)
def test_a_recipient_domain_outside_ascii_goes_to_ses_as_punycode(to, sent):
    client, result = _send(to)
    assert result == "m-1"
    (call,) = client.calls
    assert call["Destination"] == {"ToAddresses": [sent]}
    assert ses_address(to) == sent


@pytest.mark.parametrize(
    "address",
    [
        "pat@example.com",
        "Pat.O'Neil+ap_2@Sub.Example.COM",
        # Already Punycode: not encoded a second time.
        "pat@xn--mller-kva.example",
        '"odd local"@example.com',
    ],
)
def test_an_ascii_address_is_sent_byte_for_byte(address):
    # A configured name, so the default brand adds nothing to the sender.
    client, _ = _send(address, f"Ops <{ADDRESS}>")
    (call,) = client.calls
    assert call["Destination"] == {"ToAddresses": [address]}
    assert call["Source"] == f"Ops <{ADDRESS}>"
    assert ses_address(address) is address


def test_a_sender_domain_outside_ascii_goes_as_punycode_with_the_encoded_name():
    client, _ = _send("pat@example.com", "no-reply@müller.example", "Müller")
    (call,) = client.calls
    source = call["Source"]
    assert source == "=?utf-8?b?TcO8bGxlcg==?= <no-reply@xn--mller-kva.example>"
    assert _decoded(source) == ("Müller", "no-reply@xn--mller-kva.example")


@pytest.mark.parametrize(
    ("from_value", "source"),
    [
        ("no-reply@müller.example", "no-reply@xn--mller-kva.example"),
        ("Acme Pay <no-reply@müller.example>", "Acme Pay <no-reply@xn--mller-kva.example>"),
        # An ASCII name the header has to quote is still quoted.
        ('"Acme, Inc" <no-reply@müller.example>', '"Acme, Inc" <no-reply@xn--mller-kva.example>'),
        (
            "Zahlungen Müller <no-reply@müller.example>",
            "=?utf-8?b?WmFobHVuZ2VuIE3DvGxsZXI=?= <no-reply@xn--mller-kva.example>",
        ),
    ],
)
def test_a_configured_sender_on_a_domain_outside_ascii(from_value, source):
    assert ses_source(from_value) == source
    assert source.isascii()


@pytest.mark.parametrize(
    ("to", "from_address", "party"),
    [
        ("müller@example.com", ADDRESS, "recipient"),
        ("müller@müller.example", ADDRESS, "recipient"),
        ("日本語@example.com", ADDRESS, "recipient"),
        ("pat@example.com", "müller@platform.test", "sender"),
        ("pat@example.com", "Acme <müller@platform.test>", "sender"),
        # No address can be read from it at all.
        ("pat@example.com", "müller", "sender"),
    ],
)
def test_a_local_part_outside_ascii_is_refused_by_name_before_any_call(
    to, from_address, party, caplog
):
    with caplog.at_level(logging.DEBUG):
        client, exc = _send(to, from_address)

    assert isinstance(exc, SesAddressRefused)
    assert isinstance(exc, ValueError)
    assert (exc.reason, exc.party) == (ADDRESS_NOT_ASCII, party)
    assert exc.reason == "address_not_ascii"
    assert client.calls == []

    # The reason and the side are recorded; no part of either address is.
    said = "\n".join(r.getMessage() for r in caplog.records) + "\n" + str(exc) + repr(exc)
    assert "address_not_ascii" in said and party in said
    for secret in ("müller", "日本語", "example.com", "platform.test", "@"):
        assert secret not in said
    assert exc.__cause__ is None and exc.__context__ is None


@pytest.mark.parametrize(
    "domain",
    [
        # IDNA 2003 (the standard library's codec) maps these to ANOTHER domain
        # than IDNA 2008 does: fass.example, not xn--fa-hia.example.
        "faß.example",
        "ὀδός.example",  # final sigma
        "a\u200db.example",
        "a\u200cb.example",
        # Not assigned in Unicode 3.2, so the 2003 codec passes it on unmapped.
        "😀.example",
        "Ⱡ.example",
        # A label the codec cannot encode: empty, or over 63 octets.
        "müller..example",
        "ü" * 70 + ".example",
    ],
)
def test_a_domain_the_codec_cannot_be_trusted_with_is_refused_not_guessed(domain, caplog):
    with caplog.at_level(logging.DEBUG):
        client, exc = _send(f"pat@{domain}")

    assert isinstance(exc, SesAddressRefused)
    assert (exc.reason, exc.party) == (ADDRESS_DOMAIN_NOT_ENCODABLE, "recipient")
    assert client.calls == []
    said = "\n".join(r.getMessage() for r in caplog.records) + "\n" + str(exc)
    assert "address_domain_not_encodable" in said
    assert domain.split(".")[0] not in said and "pat" not in said
    # The codec's own error quotes the label; it is not chained to ours.
    assert exc.__cause__ is None

    with pytest.raises(SesAddressRefused) as sender:
        ses_source(f"no-reply@{domain}")
    assert (sender.value.reason, sender.value.party) == (ADDRESS_DOMAIN_NOT_ENCODABLE, "sender")


def test_each_send_carries_one_recipient_and_is_judged_alone():
    # EmailMessage.to is one address and the adapter sends one Destination, so
    # "several recipients" is several sends: one refusal stops only its own.
    client = _Recorder()
    adapter = SesAdapter.__new__(SesAdapter)
    adapter.config = {"from_address": ADDRESS}
    adapter._client = client
    refused = []
    for to in ("a@example.com", "müller@example.com", "c@müller.example"):
        try:
            asyncio.run(adapter.send(EmailMessage(to=to, subject="Hi", body_text="hi")))
        except SesAddressRefused as exc:
            refused.append(exc.reason)
    assert refused == [ADDRESS_NOT_ASCII]
    assert [c["Destination"]["ToAddresses"] for c in client.calls] == [
        ["a@example.com"],
        ["c@xn--mller-kva.example"],
    ]
