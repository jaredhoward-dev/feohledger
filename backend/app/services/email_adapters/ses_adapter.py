"""Amazon SES email adapter (boto3).

Production default. Requires the sending domain to be verified in SES and
the deployed environment to have IAM permission for ses:SendEmail. Costs
$0.10 per 1k emails.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import stringprep
from email.utils import formataddr, parseaddr

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from app.config import settings
from app.services.email_adapters.base import EmailAdapter, EmailMessage
from app.services.email_adapters.dispatcher import register_email_adapter

logger = logging.getLogger(__name__)

# An RFC 2047 encoded word is at most 75 characters. "=?utf-8?b?" and "?=" take
# 12, which leaves 60 of base64: 45 bytes of text per word.
_ENCODED_WORD_BYTES = 45


def _encoded_words(text: str) -> str:
    """``text`` as RFC 2047 base64 encoded words, UTF-8, joined by one space.

    Each word is cut between characters, never inside one, and a reader drops
    the space between two encoded words, so the words decode back to ``text``.
    No line break: the value goes into an API parameter, not a folded header.
    """
    words: list[str] = []
    chunk = b""
    for ch in text:
        raw = ch.encode("utf-8")
        if chunk and len(chunk) + len(raw) > _ENCODED_WORD_BYTES:
            words.append(chunk)
            chunk = b""
        chunk += raw
    if chunk:
        words.append(chunk)
    return " ".join(f"=?utf-8?b?{base64.b64encode(w).decode('ascii')}?=" for w in words)


ADDRESS_NOT_ASCII = "address_not_ascii"
ADDRESS_DOMAIN_NOT_ENCODABLE = "address_domain_not_encodable"

# The four characters IDNA 2003 and IDNA 2008 turn into DIFFERENT domains
# (UTS #46's "deviations"): sharp s, final sigma, and the zero-width joiner and
# non-joiner. The standard library's codec is IDNA 2003 and would send mail for
# `faß.example` to `fass.example`, which may be someone else's domain.
_IDNA_DEVIATIONS = frozenset("\u00df\u03c2\u200c\u200d")


class SesAddressRefused(ValueError):
    """An address SES cannot be handed, refused before the call (decisions §969).

    ``reason`` is one of the ``ADDRESS_*`` codes and ``party`` is ``"sender"``
    or ``"recipient"``. The text never holds the address: callers log and store
    ``str(exc)``, and an address is personal data.
    """

    def __init__(self, reason: str, party: str):
        super().__init__(f"{reason} ({party})")
        self.reason = reason
        self.party = party


def _ascii_domain(domain: str, party: str) -> str:
    """``domain`` in its ASCII (Punycode) form, or a refusal.

    The codec is the standard library's ``idna``, which implements IDNA 2003;
    the ``idna`` package (IDNA 2008) is not a dependency of this backend. The
    cases where the two would name a different domain are refused instead of
    converted: the four deviation characters,
    which 2003 maps to another domain, and any code point Unicode 3.2 did not
    assign, which 2003 passes on unmapped (no case folding, no checks). A label
    the codec rejects (empty, or over 63 octets once encoded) is refused too.
    Nothing else of IDNA 2008 is checked: a symbol it disallows is still
    converted, and SES refuses the result.
    An ASCII label is returned as written.
    """
    if any(ch in _IDNA_DEVIATIONS or stringprep.in_table_a1(ch) for ch in domain):
        raise SesAddressRefused(ADDRESS_DOMAIN_NOT_ENCODABLE, party)
    try:
        return domain.encode("idna").decode("ascii")
    except UnicodeError:
        # Raised from nothing: the codec's message quotes the label.
        raise SesAddressRefused(ADDRESS_DOMAIN_NOT_ENCODABLE, party) from None


def ses_address(address: str, party: str = "recipient") -> str:
    """One mailbox address as SES accepts it (decisions §969).

    SES has no SMTPUTF8. An ASCII address is returned as it is, byte for byte.
    A domain outside ASCII goes as Punycode, the only form SES takes and the
    form a sending identity on such a domain is verified under. A local part
    outside ASCII has no form SES takes, so it is refused here with
    ``address_not_ascii`` and no call is made.
    """
    if address.isascii():
        return address
    local, at, domain = address.rpartition("@")
    if not at or not local.isascii():
        raise SesAddressRefused(ADDRESS_NOT_ASCII, party)
    return f"{local}@{_ascii_domain(domain, party)}"


def ses_source(from_value: str) -> str:
    """The From value as SES's ``Source`` parameter accepts it (§964, §969).

    SES has no SMTPUTF8: ``Source`` must be 7-bit ASCII, and a display name
    outside ASCII must be a MIME encoded word. An ASCII value is returned as it
    is, byte for byte. Otherwise a display name outside ASCII is encoded and
    the address goes through ``ses_address``: its domain as Punycode, and a
    local part outside ASCII (or a value no address can be read from) refused
    as the sender.
    """
    if from_value.isascii():
        return from_value
    name, addr = parseaddr(from_value)
    if not addr:
        raise SesAddressRefused(ADDRESS_NOT_ASCII, "sender")
    addr = ses_address(addr, "sender")
    if not name:
        return addr
    if name.isascii():
        return formataddr((name, addr))
    return f"{_encoded_words(name)} <{addr}>"


@register_email_adapter("ses")
class SesAdapter(EmailAdapter):
    provider_name = "ses"

    def __init__(self, config: dict):
        super().__init__(config)
        region = config.get("region") or "us-east-1"
        # boto3 is sync — run each call in a thread to stay off the event loop.
        # endpoint_url=None → real AWS SES; set FEOH_AWS_ENDPOINT_URL for LocalStack.
        self._client = boto3.client(
            "ses", region_name=region, endpoint_url=settings.aws_endpoint_url or None
        )

    async def send(self, message: EmailMessage) -> str | None:
        body: dict = {"Text": {"Data": self._branded_text(message), "Charset": "UTF-8"}}
        body["Html"] = {"Data": self._branded_html(message), "Charset": "UTF-8"}
        try:
            source = ses_source(self._branded_from(message) or self.config["from_address"])
            recipient = ses_address(message.to)
        except SesAddressRefused as exc:
            # Same rule as a failed call below: the reason and which side, never
            # the address. Raised like any refused send, so every caller's
            # failure handling sees it; SES is not called.
            logger.error("SES send refused before the call: %s", exc)
            raise

        # Only a message that asks for its events goes through the configuration
        # set, so nothing else's recipients or subjects are published to it
        # (decisions §880). Unset, the call is what it always was.
        events: dict = {}
        configuration_set = self.config.get("configuration_set")
        if configuration_set and message.event_tags:
            events = {
                "ConfigurationSetName": configuration_set,
                "Tags": [{"Name": k, "Value": v} for k, v in message.event_tags.items()],
            }

        def _send():
            return self._client.send_email(
                Source=source,
                Destination={"ToAddresses": [recipient]},
                Message={
                    "Subject": {"Data": message.subject, "Charset": "UTF-8"},
                    "Body": body,
                },
                **events,
            )

        try:
            sent = await asyncio.to_thread(_send)
        except (BotoCoreError, ClientError) as exc:
            # PII out of logs: the recipient address and the raw exception (AWS
            # SDK errors can embed sender/recipient addresses) must not land in
            # the log sink. Record only the exception class; the full detail
            # belongs in the audited dispatch path, not a logger line.
            logger.error("SES send failed: %s", exc.__class__.__name__)
            raise
        return sent.get("MessageId")

    async def test_connection(self) -> bool:
        def _check():
            return self._client.get_send_quota()

        try:
            await asyncio.to_thread(_check)
            return True
        except (BotoCoreError, ClientError):
            return False
