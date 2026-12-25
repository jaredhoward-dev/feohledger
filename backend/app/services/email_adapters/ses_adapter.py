"""Amazon SES email adapter (boto3).

Production default. Requires the sending domain to be verified in SES and
the deployed environment to have IAM permission for ses:SendEmail. Costs
$0.10 per 1k emails.
"""

from __future__ import annotations

import asyncio
import base64
import logging
from email.utils import parseaddr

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


def ses_source(from_value: str) -> str:
    """The From value as SES's ``Source`` parameter accepts it (decisions §964).

    SES has no SMTPUTF8: ``Source`` must be 7-bit ASCII, and a display name
    outside ASCII must be a MIME encoded word. An ASCII value is returned as it
    is, byte for byte. Otherwise the display name alone is encoded and the
    address is left as written. An address outside ASCII has no encoding SES
    takes in the local part, so that value is passed on unchanged for SES to
    refuse: a wrong sender is not guessed here.
    """
    if from_value.isascii():
        return from_value
    name, addr = parseaddr(from_value)
    if not name or not addr or not addr.isascii():
        return from_value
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
        source = ses_source(self._branded_from(message) or self.config["from_address"])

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
                Destination={"ToAddresses": [message.to]},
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
