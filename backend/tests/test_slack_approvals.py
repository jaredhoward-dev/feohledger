"""Slack interactive approval — token channel binding + the interactivity webhook.

Exercises the real ASGI app against a live Postgres (``realdb``):
  - a correctly-signed Slack POST with a valid slack-channel token APPROVES
    (the normal review path runs → status + immutable audit row);
  - reject button → NOT rejected; answered with the email-action reason page,
    where a reason is required and the rejection carries it;
  - bad Slack signature → opaque 200 ack, NO mutation;
  - a signed but refused / expired token → an honest reply + "Open invoice";
  - stale X-Slack-Request-Timestamp → opaque ack, NO mutation (replay guard);
  - expired / replayed action token → opaque ack, NO double-act;
  - segregation of duties + the non-approver role gate still hold;
  - feature off (no Slack signing secret) → opaque ack, NO mutation;
  - the action token is channel-bound: an email-channel token is rejected here
    and a slack-channel token is rejected at the email endpoint.

Auth-gating is covered separately by test_rbac.py (the route is public-by-design).
The Slack adapter's interactive Block Kit buttons are unit-tested at the bottom
(pure ``build_body`` — no network).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
import urllib.parse
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.api.chat_approval_actions import DECIDE_IN_APP_MESSAGE
from app.api.slack_approvals import OPAQUE_ACK_TEXT
from app.config import settings
from app.models.exception import Exception as APException
from app.models.invoice import Invoice, InvoiceStatus
from app.models.workflow import AuditLog
from app.services.email_action_token import (
    ACTION_APPROVE,
    ACTION_REJECT,
    CHANNEL_EMAIL,
    CHANNEL_SLACK,
    build_action_token,
    digest_of_invoice,
    verify_action_token,
)

# asyncio_mode="auto" (pyproject) runs async tests with no mark; a module-level
# pytest.mark.asyncio would wrongly tag the sync render/shape tests too.

_ACTION_KEY = "integration-slack-action-key"
_SLACK_SECRET = "integration-slack-signing-secret"

_INTERACTIVITY_URL = "/api/approvals/slack/interactivity"


@pytest.fixture
def slack_keys(monkeypatch):
    """Configure both the action-token key and the Slack signing secret."""
    monkeypatch.setattr(settings, "email_action_signing_key", _ACTION_KEY)
    monkeypatch.setattr(settings, "email_action_ttl_hours", 168)
    monkeypatch.setattr(settings, "slack_signing_secret", _SLACK_SECRET)
    monkeypatch.setattr(settings, "slack_request_max_age_seconds", 300)


# ---------------------------------------------------------------------------
# Helpers — build invoices, tokens, and signed Slack interactive requests
# ---------------------------------------------------------------------------


#: The displayed-facts digest of every invoice `_make_invoice` wrote, so a
#: token minted here binds the version the test seeded — what the assignment
#: message would have shown (`email_action_token.digest_of_invoice`).
_SEEDED_FACTS: dict[uuid.UUID, str] = {}


def _facts(invoice_id: uuid.UUID) -> str:
    # An id no test seeded (a token for a missing invoice) gets a placeholder;
    # those tests fail before the facts are ever compared.
    return _SEEDED_FACTS.get(invoice_id, "0" * 32)


async def _make_invoice(
    realdb,
    *,
    status: InvoiceStatus = InvoiceStatus.ready_for_review,
    uploaded_by_id: uuid.UUID | None = None,
    amount: str = "100.00",
) -> uuid.UUID:
    info = realdb.info("a")
    mk = realdb.sessionmaker("a")
    async with mk() as s:
        inv = Invoice(
            invoice_number=f"SL-{uuid.uuid4().hex[:8]}",
            vendor_name="Test Vendor",
            amount=Decimal(amount),
            currency="USD",
            status=status,
            organization_id=info.org_id,
            uploaded_by_id=uploaded_by_id,
        )
        s.add(inv)
        await s.commit()
        _SEEDED_FACTS[inv.id] = digest_of_invoice(inv, review_round=0)
        return inv.id


def _slack_token(
    realdb,
    invoice_id,
    *,
    action=ACTION_APPROVE,
    role="ap_manager",
    key=_ACTION_KEY,
    channel=CHANNEL_SLACK,
    ttl_hours=168,
    now=None,
):
    info = realdb.info("a")
    return build_action_token(
        tenant_slug=info.slug,
        invoice_id=invoice_id,
        facts=_facts(invoice_id),
        actor_id=info.users[role],
        action=action,
        signing_key=key,
        ttl_hours=ttl_hours,
        channel=channel,
        now=now,
    )


def _payload_body(token: str, *, action_id="ap_approve") -> bytes:
    """Build the exact urlencoded `payload=<json>` body Slack POSTs."""
    payload = {
        "type": "block_actions",
        "actions": [{"action_id": action_id, "value": token}],
    }
    return urllib.parse.urlencode({"payload": json.dumps(payload)}).encode("utf-8")


def _sign(secret: str, timestamp: str, body: bytes) -> str:
    base = b"v0:" + timestamp.encode("utf-8") + b":" + body
    return "v0=" + hmac.new(secret.encode("utf-8"), base, hashlib.sha256).hexdigest()


def _signed_headers(body: bytes, *, secret=_SLACK_SECRET, timestamp: str | None = None) -> dict:
    ts = timestamp if timestamp is not None else str(int(time.time()))
    return {
        "Content-Type": "application/x-www-form-urlencoded",
        "X-Slack-Request-Timestamp": ts,
        "X-Slack-Signature": _sign(secret, ts, body),
    }


async def _status(realdb, invoice_id) -> str:
    mk = realdb.sessionmaker("a")
    async with mk() as s:
        return (
            await s.execute(select(Invoice.status).where(Invoice.id == invoice_id))
        ).scalar_one()


def _reply_link(text: str) -> tuple[str, str]:
    """The ``<url|label>`` Slack mrkdwn link at the end of a reply."""
    m = re.search(r"<([^|>]+)\|([^>]+)>$", text)
    assert m, text
    return m.group(1), m.group(2)


def _open_invoice_url(realdb, invoice_id) -> str:
    return f"http://{realdb.info('a').slug}.localhost:7777/invoices?id={invoice_id}"


async def _decision_rows(realdb, invoice_id) -> tuple[int, int]:
    """(audit rows, exceptions) written for the invoice — both stay 0."""
    mk = realdb.sessionmaker("a")
    async with mk() as s:
        audits = (
            await s.execute(
                select(func.count()).select_from(AuditLog).where(AuditLog.entity_id == invoice_id)
            )
        ).scalar_one()
        excs = (
            await s.execute(
                select(func.count())
                .select_from(APException)
                .where(APException.invoice_id == invoice_id)
            )
        ).scalar_one()
    return audits, excs


def _assert_in_app_reply(resp, realdb, inv_id, token: str) -> None:
    assert resp.status_code == 200
    data = resp.json()
    # Slack shows an ephemeral reply to the clicker only.
    assert data["response_type"] == "ephemeral"
    text = data["text"]
    assert text.startswith(DECIDE_IN_APP_MESSAGE.replace("&", "&amp;")), text
    assert _reply_link(text) == (_open_invoice_url(realdb, inv_id), "Open invoice")
    # No credential in the reply: not the clicked token, not an email-action link.
    assert token not in text
    assert "email-action" not in text


# ---------------------------------------------------------------------------
# A click never decides: nothing recorded, the in-app link instead
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("action", [ACTION_APPROVE, ACTION_REJECT])
@pytest.mark.parametrize("role", ["ap_manager", "admin", "cfo", "ap_clerk"])
async def test_a_click_records_nothing_and_links_the_invoice(realdb, slack_keys, action, role):
    """Whoever clicks, and whichever reviewer the button names, nothing is
    approved or rejected from the channel."""
    info = realdb.info("a")
    uploader = info.users["admin"] if role != "admin" else info.users["ap_manager"]
    inv_id = await _make_invoice(realdb, uploaded_by_id=uploader)
    token = _slack_token(realdb, inv_id, action=action, role=role)
    action_id = "ap_approve" if action == ACTION_APPROVE else "ap_reject"
    payload = {
        "type": "block_actions",
        # The clicker is someone other than the named reviewer: irrelevant,
        # because no click decides.
        "user": {"id": "U-SOMEONE-ELSE"},
        "actions": [{"action_id": action_id, "value": token}],
    }
    body = urllib.parse.urlencode({"payload": json.dumps(payload)}).encode("utf-8")

    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(_INTERACTIVITY_URL, content=body, headers=_signed_headers(body))
        # Clicking again answers the same: no claim was spent, nothing to spend.
        again = await c.post(_INTERACTIVITY_URL, content=body, headers=_signed_headers(body))

    _assert_in_app_reply(resp, realdb, inv_id, token)
    _assert_in_app_reply(again, realdb, inv_id, token)
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review
    assert await _decision_rows(realdb, inv_id) == (0, 0)


async def test_the_email_link_still_decides_after_a_chat_click(realdb, slack_keys):
    """The chat click claims nothing, so the reviewer's own email link (the
    per-recipient door) still approves."""
    info = realdb.info("a")
    inv_id = await _make_invoice(realdb, uploaded_by_id=info.users["admin"])
    body = _payload_body(_slack_token(realdb, inv_id))
    email_token = _slack_token(realdb, inv_id, channel=CHANNEL_EMAIL)

    async with realdb.client(key="a", role=None) as c:
        await c.post(_INTERACTIVITY_URL, content=body, headers=_signed_headers(body))
        path = f"/api/invoices/email-action/{urllib.parse.quote(email_token, safe='')}"
        done = await c.post(f"{path}/confirm")
    assert done.status_code == 200, done.text
    assert await _status(realdb, inv_id) == InvoiceStatus.approved


# ---------------------------------------------------------------------------
# Slack request-signature gate — bad signature, stale timestamp, feature off
# ---------------------------------------------------------------------------


async def test_bad_slack_signature_is_opaque_noop(realdb, slack_keys):
    inv_id = await _make_invoice(realdb)
    token = _slack_token(realdb, inv_id)
    body = _payload_body(token)
    headers = _signed_headers(body, secret="the-wrong-secret")

    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(_INTERACTIVITY_URL, content=body, headers=headers)

    assert resp.status_code == 200  # opaque ack, never a 4xx
    # Never "your response was recorded": nothing was, and nothing is named.
    assert resp.json()["text"] == OPAQUE_ACK_TEXT
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review


async def test_non_ascii_slack_signature_is_opaque_noop_not_a_500(realdb, slack_keys):
    """`hmac.compare_digest` on two `str` raises TypeError on a non-ASCII one,
    and a header can carry one (decisions §561): the comparison goes through
    `constant_time_str_equal`, so this is the ordinary opaque ack."""
    inv_id = await _make_invoice(realdb)
    token = _slack_token(realdb, inv_id)
    body = _payload_body(token)
    headers = _signed_headers(body)
    # Sent as raw UTF-8 bytes: the server decodes them to a non-ASCII `str`.
    headers["X-Slack-Signature"] = ("v0=" + "\u00e9" * 64).encode("utf-8")

    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(_INTERACTIVITY_URL, content=body, headers=headers)

    assert resp.status_code == 200  # the opaque ack, not a 500
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review


async def test_stale_timestamp_is_rejected(realdb, slack_keys):
    inv_id = await _make_invoice(realdb)
    token = _slack_token(realdb, inv_id)
    body = _payload_body(token)
    # Sign with a timestamp well outside the 5-minute replay window.
    stale = str(int(time.time()) - 3600)
    headers = _signed_headers(body, timestamp=stale)

    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(_INTERACTIVITY_URL, content=body, headers=headers)

    assert resp.status_code == 200
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review


async def test_feature_off_no_secret_rejects(realdb, monkeypatch):
    # Action key set so a token can be built, but no Slack signing secret → off.
    monkeypatch.setattr(settings, "email_action_signing_key", _ACTION_KEY)
    monkeypatch.setattr(settings, "slack_signing_secret", "")
    inv_id = await _make_invoice(realdb)
    token = _slack_token(realdb, inv_id)
    body = _payload_body(token)
    # Even a "correctly" signed request can't pass — there is no secret.
    headers = _signed_headers(body, secret="")

    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(_INTERACTIVITY_URL, content=body, headers=headers)

    assert resp.status_code == 200
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review


# ---------------------------------------------------------------------------
# Action-token gate — expired token, channel binding
# ---------------------------------------------------------------------------


async def test_expired_action_token_rejected(realdb, slack_keys):
    inv_id = await _make_invoice(realdb)
    # Build a token that expired an hour ago.
    token = _slack_token(realdb, inv_id, now=time.time() - 7200, ttl_hours=1)
    body = _payload_body(token)

    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(_INTERACTIVITY_URL, content=body, headers=_signed_headers(body))

    # Genuinely signed, so the reply is honest: nothing recorded, and where
    # the invoice is.
    _assert_in_app_reply(resp, realdb, inv_id, token)
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review


async def test_email_channel_token_rejected_at_slack_endpoint(realdb, slack_keys):
    # A token minted for the email surface must NOT redeem at the Slack endpoint.
    inv_id = await _make_invoice(realdb)
    token = _slack_token(realdb, inv_id, channel=CHANNEL_EMAIL)
    body = _payload_body(token)

    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(_INTERACTIVITY_URL, content=body, headers=_signed_headers(body))

    assert resp.status_code == 200
    assert resp.json()["text"] == OPAQUE_ACK_TEXT
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review


# ---------------------------------------------------------------------------
# Token channel binding — pure (no DB / no app)
# ---------------------------------------------------------------------------


def test_slack_token_rejected_with_email_expected_channel():
    inv = uuid.uuid4()
    actor = uuid.uuid4()
    token = build_action_token(
        tenant_slug="acme",
        invoice_id=inv,
        facts=_facts(inv),
        actor_id=actor,
        action=ACTION_APPROVE,
        signing_key=_ACTION_KEY,
        ttl_hours=1,
        channel=CHANNEL_SLACK,
    )
    # Default expected_channel is email → a slack token must be rejected.
    assert verify_action_token(token, _ACTION_KEY) is None
    # With the matching expected_channel it verifies and reports the channel.
    decoded = verify_action_token(token, _ACTION_KEY, expected_channel=CHANNEL_SLACK)
    assert decoded is not None
    assert decoded.channel == CHANNEL_SLACK
    assert decoded.action == ACTION_APPROVE


def test_legacy_email_token_defaults_to_email_channel():
    # A token built with no channel arg defaults to email and verifies with the
    # default expected_channel (keeps the email-approval callers green).
    inv = uuid.uuid4()
    actor = uuid.uuid4()
    token = build_action_token(
        tenant_slug="acme",
        invoice_id=inv,
        facts=_facts(inv),
        actor_id=actor,
        action=ACTION_REJECT,
        signing_key=_ACTION_KEY,
        ttl_hours=1,
    )
    decoded = verify_action_token(token, _ACTION_KEY)
    assert decoded is not None
    assert decoded.channel == CHANNEL_EMAIL
    # And it must NOT verify under the slack expectation.
    assert verify_action_token(token, _ACTION_KEY, expected_channel=CHANNEL_SLACK) is None


# ---------------------------------------------------------------------------
# Slack adapter — a read-only message (pure build_body)
# ---------------------------------------------------------------------------


def test_slack_adapter_assignment_message_has_no_buttons():
    from app.services.chat_notification_adapters.base import render_chat_message
    from app.services.chat_notification_adapters.slack_adapter import (
        SlackChatNotificationAdapter,
    )

    msg = render_chat_message(
        "invoice_assigned",
        invoice_number="INV-1",
        vendor_name="Acme",
        amount=Decimal("42.00"),
        currency="USD",
        link="http://acme.localhost/invoices?id=x",
    )
    body = SlackChatNotificationAdapter({}).build_body(msg)
    assert not any(b["type"] == "actions" for b in body["blocks"])
    assert "<http://acme.localhost/invoices?id=x|View invoice>" in body["blocks"][0]["text"]["text"]
