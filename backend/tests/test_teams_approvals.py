"""Teams interactivity — a chat click never decides (decisions §668).

A Teams card action's body is the one signed when the card was posted, so it
says nothing about who clicked; a chat click acts only for the person who
clicked, so the endpoint only answers the actions on cards posted before the
change. Exercises the real ASGI app against a live Postgres (``realdb``):
  - a correctly-signed Approve or Reject action, by anyone, with a valid
    teams-channel token for any reviewer → NOTHING recorded and a reply with
    the in-app invoice link only. A Teams reply is posted into the
    conversation, so it never carries a token;
  - a previously posted card's own action (signature on the card header, with
    Teams' bearer on ``Authorization``) gets the same answer;
  - an expired but genuinely signed token → the same honest reply;
  - bad Teams signature, a tampered card body, stale timestamp, feature off, a
    slack- or email-channel token → the opaque 200 ack, NO mutation.

Auth-gating is covered separately by test_rbac.py (the route is public-by-design).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.api.chat_approval_actions import DECIDE_IN_APP_MESSAGE
from app.api.teams_approvals import OPAQUE_ACK_TEXT
from app.config import settings
from app.models.exception import Exception as APException
from app.models.invoice import Invoice, InvoiceStatus
from app.models.workflow import AuditLog
from app.services.email_action_token import (
    ACTION_APPROVE,
    ACTION_REJECT,
    CHANNEL_EMAIL,
    CHANNEL_SLACK,
    CHANNEL_TEAMS,
    build_action_token,
    digest_of_invoice,
    verify_action_token,
)

# asyncio_mode="auto" (pyproject) runs async tests with no mark.

_ACTION_KEY = "integration-teams-action-key"
# The raw security token Teams stores is base64; the HMAC key is its decoded bytes.
_TEAMS_SECRET = base64.b64encode(b"integration-teams-security-token").decode("ascii")

_INTERACTIVITY_URL = "/api/approvals/teams/interactivity"


@pytest.fixture
def teams_keys(monkeypatch):
    """Configure both the action-token key and the Teams security token."""
    monkeypatch.setattr(settings, "email_action_signing_key", _ACTION_KEY)
    monkeypatch.setattr(settings, "email_action_ttl_hours", 168)
    monkeypatch.setattr(settings, "teams_security_token", _TEAMS_SECRET)
    monkeypatch.setattr(settings, "teams_request_max_age_seconds", 300)


# ---------------------------------------------------------------------------
# Helpers — build invoices, tokens, and signed Teams interactive requests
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
            invoice_number=f"TM-{uuid.uuid4().hex[:8]}",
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


def _teams_token(
    realdb,
    invoice_id,
    *,
    action=ACTION_APPROVE,
    role="ap_manager",
    key=_ACTION_KEY,
    channel=CHANNEL_TEAMS,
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


def _payload_body(token: str) -> bytes:
    """Build the exact JSON Activity body a Teams Outgoing Webhook POSTs."""
    payload = {
        "type": "message",
        "text": "approve",
        "value": {"token": token},
    }
    return json.dumps(payload).encode("utf-8")


def _sign(secret_b64: str, body: bytes) -> str:
    key = base64.b64decode(secret_b64)
    digest = base64.b64encode(hmac.new(key, body, hashlib.sha256).digest()).decode("ascii")
    return f"HMAC {digest}"


def _signed_headers(body: bytes, *, secret=_TEAMS_SECRET, timestamp: str | None = None) -> dict:
    headers = {
        "Content-Type": "application/json",
        "Authorization": _sign(secret, body),
    }
    if timestamp is not None:
        headers["X-Teams-Request-Timestamp"] = timestamp
    return headers


async def _status(realdb, invoice_id) -> str:
    mk = realdb.sessionmaker("a")
    async with mk() as s:
        return (
            await s.execute(select(Invoice.status).where(Invoice.id == invoice_id))
        ).scalar_one()


def _reply_link(text: str) -> tuple[str, str]:
    """The ``[label](url)`` Teams markdown link at the end of a reply."""
    m = re.search(r"\[([^\]]+)\]\(([^)]+)\)$", text)
    assert m, text
    return m.group(2), m.group(1)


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
    """The one answer: nothing recorded, the in-app link, and no credential —
    a Teams reply lands in the conversation for everyone in it."""
    assert resp.status_code == 200
    text = resp.json()["text"]
    assert text.startswith(DECIDE_IN_APP_MESSAGE), text
    assert _reply_link(text) == (_open_invoice_url(realdb, inv_id), "Open invoice")
    assert token not in text
    assert "email-action" not in text


# ---------------------------------------------------------------------------
# A click never decides: nothing recorded, the in-app link instead
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("action", [ACTION_APPROVE, ACTION_REJECT])
@pytest.mark.parametrize("role", ["ap_manager", "admin", "cfo", "ap_clerk"])
async def test_an_action_records_nothing_and_links_the_invoice(realdb, teams_keys, action, role):
    info = realdb.info("a")
    uploader = info.users["admin"] if role != "admin" else info.users["ap_manager"]
    inv_id = await _make_invoice(realdb, uploaded_by_id=uploader)
    token = _teams_token(realdb, inv_id, action=action, role=role)
    body = json.dumps(
        {
            "type": "message",
            # Someone other than the named reviewer: irrelevant, no click decides.
            "from": {"id": "29:someone-else", "aadObjectId": str(uuid.uuid4())},
            "value": {"token": token},
        }
    ).encode("utf-8")

    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(_INTERACTIVITY_URL, content=body, headers=_signed_headers(body))
        again = await c.post(_INTERACTIVITY_URL, content=body, headers=_signed_headers(body))

    _assert_in_app_reply(resp, realdb, inv_id, token)
    _assert_in_app_reply(again, realdb, inv_id, token)
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review
    assert await _decision_rows(realdb, inv_id) == (0, 0)


async def test_token_in_text_field_gets_the_same_answer(realdb, teams_keys):
    # Some Teams configs echo the token as the Activity `text` rather than on
    # `value` — the handler reads either, and decides on neither.
    admin = realdb.info("a").users["admin"]
    inv_id = await _make_invoice(realdb, uploaded_by_id=admin)
    token = _teams_token(realdb, inv_id, action=ACTION_APPROVE)
    body = json.dumps({"type": "message", "text": token}).encode("utf-8")

    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(_INTERACTIVITY_URL, content=body, headers=_signed_headers(body))

    _assert_in_app_reply(resp, realdb, inv_id, token)
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review


# ---------------------------------------------------------------------------
# Teams request-signature gate — bad signature, stale timestamp, feature off
# ---------------------------------------------------------------------------


async def test_bad_teams_signature_is_opaque_noop(realdb, teams_keys):
    inv_id = await _make_invoice(realdb)
    token = _teams_token(realdb, inv_id)
    body = _payload_body(token)
    wrong_secret = base64.b64encode(b"the-wrong-secret").decode("ascii")
    headers = _signed_headers(body, secret=wrong_secret)

    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(_INTERACTIVITY_URL, content=body, headers=headers)

    assert resp.status_code == 200  # opaque ack, never a 4xx
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review


async def test_non_ascii_teams_signature_is_opaque_noop_not_a_500(realdb, teams_keys):
    """`hmac.compare_digest` on two `str` raises TypeError on a non-ASCII one,
    and a header can carry one (decisions §561): the digest is compared through
    `constant_time_str_equal`, so this is the ordinary opaque ack."""
    inv_id = await _make_invoice(realdb)
    token = _teams_token(realdb, inv_id)
    body = _payload_body(token)
    headers = _signed_headers(body)
    # Sent as raw UTF-8 bytes: the server decodes them to a non-ASCII `str`.
    headers["Authorization"] = ("HMAC " + "\u00e9" * 44).encode("utf-8")

    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(_INTERACTIVITY_URL, content=body, headers=headers)

    assert resp.status_code == 200  # the opaque ack, not a 500
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review


async def test_missing_authorization_is_opaque_noop(realdb, teams_keys):
    inv_id = await _make_invoice(realdb)
    token = _teams_token(realdb, inv_id)
    body = _payload_body(token)

    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(
            _INTERACTIVITY_URL, content=body, headers={"Content-Type": "application/json"}
        )

    assert resp.status_code == 200
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review


async def test_stale_timestamp_is_rejected(realdb, teams_keys):
    inv_id = await _make_invoice(realdb)
    token = _teams_token(realdb, inv_id)
    body = _payload_body(token)
    # Sign with a timestamp well outside the 5-minute replay window.
    stale = str(int(time.time()) - 3600)
    headers = _signed_headers(body, timestamp=stale)

    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(_INTERACTIVITY_URL, content=body, headers=headers)

    assert resp.status_code == 200
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review


async def test_feature_off_no_secret_rejects(realdb, monkeypatch):
    # Action key set so a token can be built, but no Teams security token → off.
    monkeypatch.setattr(settings, "email_action_signing_key", _ACTION_KEY)
    monkeypatch.setattr(settings, "teams_security_token", "")
    inv_id = await _make_invoice(realdb)
    token = _teams_token(realdb, inv_id)
    body = _payload_body(token)
    # Even a "correctly" signed request can't pass — there is no secret.
    headers = {"Content-Type": "application/json", "Authorization": "HMAC anything"}

    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(_INTERACTIVITY_URL, content=body, headers=headers)

    assert resp.status_code == 200
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review


# ---------------------------------------------------------------------------
# Action-token gate — expired token, channel binding
# ---------------------------------------------------------------------------


async def test_expired_action_token_rejected(realdb, teams_keys):
    inv_id = await _make_invoice(realdb)
    # Build a token that expired an hour ago.
    token = _teams_token(realdb, inv_id, now=time.time() - 7200, ttl_hours=1)
    body = _payload_body(token)

    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(_INTERACTIVITY_URL, content=body, headers=_signed_headers(body))

    _assert_in_app_reply(resp, realdb, inv_id, token)
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review


async def test_slack_channel_token_rejected_at_teams_endpoint(realdb, teams_keys):
    # A token minted for the Slack surface must NOT redeem at the Teams endpoint.
    inv_id = await _make_invoice(realdb)
    token = _teams_token(realdb, inv_id, channel=CHANNEL_SLACK)
    body = _payload_body(token)

    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(_INTERACTIVITY_URL, content=body, headers=_signed_headers(body))

    assert resp.status_code == 200
    assert resp.json()["text"] == OPAQUE_ACK_TEXT
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review


async def test_email_channel_token_rejected_at_teams_endpoint(realdb, teams_keys):
    inv_id = await _make_invoice(realdb)
    token = _teams_token(realdb, inv_id, channel=CHANNEL_EMAIL)
    body = _payload_body(token)

    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(_INTERACTIVITY_URL, content=body, headers=_signed_headers(body))

    assert resp.status_code == 200
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review


# ---------------------------------------------------------------------------
# Token channel binding — pure (no DB / no app)
# ---------------------------------------------------------------------------


def test_teams_token_rejected_with_email_expected_channel():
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
        channel=CHANNEL_TEAMS,
    )
    # Default expected_channel is email → a teams token must be rejected.
    assert verify_action_token(token, _ACTION_KEY) is None
    # And it must NOT verify under the slack expectation either.
    assert verify_action_token(token, _ACTION_KEY, expected_channel=CHANNEL_SLACK) is None
    # With the matching expected_channel it verifies and reports the channel.
    decoded = verify_action_token(token, _ACTION_KEY, expected_channel=CHANNEL_TEAMS)
    assert decoded is not None
    assert decoded.channel == CHANNEL_TEAMS
    assert decoded.action == ACTION_APPROVE


# ---------------------------------------------------------------------------
# A card posted before the change — its own action body and signature header
# ---------------------------------------------------------------------------


def _legacy_card_actions(realdb, invoice_id) -> list[dict]:
    """The Approve / Reject ``HttpPOST`` actions a card carried before the
    change: the body holds a teams-channel token and is signed with the
    security token, on the card's own header."""
    from app.services.teams_signature import CARD_SIGNATURE_HEADER, sign_body

    actions = []
    for action in (ACTION_APPROVE, ACTION_REJECT):
        token = _teams_token(realdb, invoice_id, action=action)
        body = json.dumps({"type": "message", "value": {"token": token}}, separators=(",", ":"))
        sig = sign_body(_TEAMS_SECRET, body.encode("utf-8"))
        actions.append(
            {
                "token": token,
                "body": body,
                "headers": {"Content-Type": "application/json", CARD_SIGNATURE_HEADER: sig},
            }
        )
    return actions


async def test_a_posted_cards_action_records_nothing(realdb, teams_keys):
    """Teams attaches its own bearer to an actionable-message POST; the card's
    dedicated signature header still verifies, and the answer is the in-app
    link, for Approve and Reject alike."""
    admin = realdb.info("a").users["admin"]
    inv_id = await _make_invoice(realdb, uploaded_by_id=admin)

    async with realdb.client(key="a", role=None) as c:
        for card_action in _legacy_card_actions(realdb, inv_id):
            headers = dict(card_action["headers"])
            headers["Authorization"] = "Bearer eyJhbGciOi.teams.bearer"
            resp = await c.post(
                _INTERACTIVITY_URL, content=card_action["body"].encode("utf-8"), headers=headers
            )
            _assert_in_app_reply(resp, realdb, inv_id, card_action["token"])

    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review
    assert await _decision_rows(realdb, inv_id) == (0, 0)


async def test_card_action_body_tamper_is_rejected(realdb, teams_keys):
    """The digest is body-bound: Approve's signature over Reject's body fails."""
    admin = realdb.info("a").users["admin"]
    inv_id = await _make_invoice(realdb, uploaded_by_id=admin)
    approve, reject = _legacy_card_actions(realdb, inv_id)

    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(
            _INTERACTIVITY_URL,
            content=reject["body"].encode("utf-8"),
            headers=approve["headers"],
        )

    assert resp.status_code == 200  # opaque ack, never a 4xx
    assert resp.json()["text"] == OPAQUE_ACK_TEXT
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review
