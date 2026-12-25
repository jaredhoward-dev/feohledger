"""SES adapter must keep PII out of its failure logs.

A send failure used to log `"SES send failed for %s: %s", message.to, exc` —
the recipient address plus the raw exception (AWS SDK errors can embed
sender/recipient addresses). The recipient is PII and must not reach the log
sink. The adapter now logs only the exception class name.

Also here, as the adapter's unit tests: the ``Source`` it hands SES
(``docs/decisions.md`` §964). SES takes 7-bit ASCII only, so a sender name
outside ASCII goes as RFC 2047 encoded words with the address as written, and
an ASCII sender goes exactly as before.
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
from app.services.email_adapters.ses_adapter import SesAdapter, ses_source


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


@pytest.mark.parametrize("value", ["müller@platform.test", "Acme <müller@platform.test>"])
def test_an_address_outside_ascii_is_left_for_ses_to_refuse(value):
    # No encoding SES accepts exists for the local part; nothing is guessed.
    assert ses_source(value) == value
