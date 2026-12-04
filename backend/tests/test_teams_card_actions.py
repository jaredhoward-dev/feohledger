"""Teams approval cards: read-only now, and the posted cards' actions still verify.

Pure / mocked: no DB, no network.

- the shared `teams_signature` primitive signs and verifies the same bytes, and
  fails closed on an unset / undecodable / empty-decoding security token;
- the Teams adapter renders a read-only card — the "View invoice" link and no
  Approve / Reject `HttpPOST` actions — whatever is configured, because a
  card action's body says nothing about who clicked (decisions §668);
- the notification chokepoint posts that read-only message for the
  assigned-for-review event, with no action tokens minted;
- an action on a card posted before the change (its body signed with the
  security token, on either header spelling) still satisfies
  `api/teams_approvals._verify_teams_signature`, so its click gets the honest
  in-app answer rather than the opaque one; the route stays mounted where
  those cards point.
"""

from __future__ import annotations

import base64
import json
import uuid
from decimal import Decimal

from app.api import teams_approvals
from app.config import settings
from app.services.chat_notification_adapters.base import render_chat_message
from app.services.chat_notification_adapters.teams_adapter import TeamsChatNotificationAdapter
from app.services.teams_signature import (
    CARD_SIGNATURE_HEADER,
    TEAMS_INTERACTIVITY_PATH,
    sign_body,
    verify_body,
)

# asyncio_mode="auto" (pyproject) runs async tests with no mark.

_ACTION_KEY = "card-action-signing-key"
# Teams stores the security token base64-encoded; the HMAC key is its decoded bytes.
_TEAMS_SECRET = base64.b64encode(b"card-teams-security-token").decode("ascii")
_API_BASE = "https://api.example.test"


def _configure(monkeypatch, *, teams_secret: str = _TEAMS_SECRET, api_base: str = _API_BASE):
    monkeypatch.setattr(settings, "email_action_signing_key", _ACTION_KEY)
    monkeypatch.setattr(settings, "email_action_ttl_hours", 168)
    monkeypatch.setattr(settings, "teams_security_token", teams_secret)
    monkeypatch.setattr(settings, "teams_request_max_age_seconds", 300)
    monkeypatch.setattr(settings, "api_public_url", api_base)


def _assigned_message():
    return render_chat_message(
        "invoice_assigned",
        invoice_number="INV-77",
        vendor_name="Globex Corp",
        amount=Decimal("1234.50"),
        currency="USD",
        link="http://acme.localhost/invoices/abc",
    )


def _legacy_action(token: str) -> tuple[bytes, str]:
    """The (body, digest) of an action on a card posted before the change: the
    exact compact JSON body, signed with the security token."""
    body = json.dumps({"type": "message", "value": {"token": token}}, separators=(",", ":"))
    digest = sign_body(_TEAMS_SECRET, body.encode("utf-8"))
    assert digest is not None
    return body.encode("utf-8"), digest


# ---------------------------------------------------------------------------
# The shared signature primitive
# ---------------------------------------------------------------------------


def test_sign_and_verify_round_trip():
    digest = sign_body(_TEAMS_SECRET, b"hello")
    assert digest is not None
    assert verify_body(_TEAMS_SECRET, b"hello", digest) is True
    # Different body, same key → rejected (the digest is body-bound).
    assert verify_body(_TEAMS_SECRET, b"hell0", digest) is False
    # Different key, same body → rejected.
    other = base64.b64encode(b"another-token").decode("ascii")
    assert verify_body(other, b"hello", digest) is False


def test_signature_fails_closed_without_a_usable_token():
    assert sign_body("", b"body") is None
    assert verify_body("", b"body", "anything") is False
    # A token that base64-decodes to nothing is not a secret — fail closed
    # rather than key an HMAC on b"".
    assert sign_body("!!!", b"body") is None
    assert verify_body("!!!", b"body", "anything") is False
    # A present key but an absent digest is still a rejection.
    assert verify_body(_TEAMS_SECRET, b"body", None) is False
    assert verify_body(_TEAMS_SECRET, b"body", "") is False
    # A non-ASCII digest is False, never the TypeError `compare_digest` on two
    # `str` raises (decisions §561).
    assert verify_body(_TEAMS_SECRET, b"body", "\u00e9" * 44) is False
    assert verify_body(_TEAMS_SECRET, b"body", "\udcff") is False


def test_interactivity_path_matches_the_mounted_route():
    """Drift guard: cards already posted target this constant, the router
    mounts a path.

    Re-mounting the interactivity route (or changing its prefix) without moving
    the constant would leave those cards' buttons on a 404 instead of the
    honest in-app answer. Flattened via
    `iter_route_contexts` for the same reason `test_rbac.py` uses it — FastAPI
    keeps included routers nested rather than flattened onto `app.routes`.
    """
    from fastapi.routing import iter_route_contexts

    from app.main import app

    mounted = {ctx.path for ctx in iter_route_contexts(app.routes)}
    assert TEAMS_INTERACTIVITY_PATH in mounted


# ---------------------------------------------------------------------------
# Card rendering — read-only
# ---------------------------------------------------------------------------


def test_assignment_card_is_read_only_even_fully_configured(monkeypatch):
    _configure(monkeypatch)
    body = TeamsChatNotificationAdapter({}).build_body(_assigned_message())
    assert body["potentialAction"] == [
        {
            "@type": "OpenUri",
            "name": "View invoice",
            "targets": [{"os": "default", "uri": "http://acme.localhost/invoices/abc"}],
        }
    ]
    assert "HttpPOST" not in json.dumps(body)


async def test_dispatch_posts_the_assignment_without_action_tokens(monkeypatch):
    """The chokepoint renders the assigned-for-review message with nothing a
    click could redeem, for Slack and Teams alike."""
    from app.services import notification_dispatch as nd
    from app.services.chat_notification_adapters import dispatcher

    _configure(monkeypatch)
    sent: list = []

    class _Capture:
        async def send(self, message):
            sent.append(message)

    for provider in ("teams", "slack"):

        async def _config(_org_id, provider=provider):
            return {"enabled": True, "provider": provider}, "acme", {}

        monkeypatch.setattr(nd, "_resolve_org_chat_config", _config)
        monkeypatch.setattr(dispatcher, "get_chat_notification_adapter", lambda _cfg: _Capture())
        monkeypatch.setattr(
            "app.services.chat_notification_adapters.get_chat_notification_adapter",
            lambda _cfg: _Capture(),
        )
        ctx = type("Ctx", (), {"invoice_number": "INV-9", "vendor_name": "V", "amount": None})()
        await nd._send_chat_best_effort(
            organization_id=uuid.uuid4(),
            event_type="invoice_assigned",
            invoice_ctx=ctx,
            invoice_id=uuid.uuid4(),
        )

    assert len(sent) == 2
    for message in sent:
        assert not hasattr(message, "approve_token")
        assert not hasattr(message, "reject_token")
        assert message.link and "/invoices?id=" in message.link


# ---------------------------------------------------------------------------
# A card posted before the change still reaches the endpoint
# ---------------------------------------------------------------------------


def test_posted_card_action_satisfies_the_inbound_verifier(monkeypatch):
    _configure(monkeypatch)
    raw, digest = _legacy_action("approve-tok")

    # As posted with our Authorization header (a relay forwarding it verbatim).
    assert teams_approvals._verify_teams_signature({"Authorization": f"HMAC {digest}"}, raw)
    # And when Teams substitutes its own bearer token on Authorization, the
    # dedicated card header still carries the proof.
    assert teams_approvals._verify_teams_signature(
        {"Authorization": "Bearer eyJhbGciOi.some.jwt", CARD_SIGNATURE_HEADER: digest}, raw
    )
    # A tampered body no longer verifies under either header.
    tampered = raw.replace(b"approve-tok", b"reject-tokx")
    assert not teams_approvals._verify_teams_signature(
        {"Authorization": f"HMAC {digest}"}, tampered
    )
    assert not teams_approvals._verify_teams_signature({CARD_SIGNATURE_HEADER: digest}, tampered)
    # And no header at all is still a rejection.
    assert not teams_approvals._verify_teams_signature({}, raw)


def test_a_mangled_authorization_header_cannot_mask_the_card_signature(monkeypatch):
    """A proxy folding duplicate `Authorization` values must not blind the gate:
    stopping at the first candidate would never look at the card header."""
    _configure(monkeypatch)
    raw, digest = _legacy_action("approve-tok")

    # Folded duplicate: our HMAC value plus Teams' bearer, comma-joined.
    assert teams_approvals._verify_teams_signature(
        {"Authorization": f"HMAC {digest}, Bearer eyJhbGciOi.teams.bearer"}, raw
    )
    # Junk on Authorization, the real digest on the card header.
    assert teams_approvals._verify_teams_signature(
        {"Authorization": "HMAC not-a-digest", CARD_SIGNATURE_HEADER: digest}, raw
    )
    # Junk on both is still a rejection — offering candidates is not a bypass.
    assert not teams_approvals._verify_teams_signature(
        {"Authorization": "HMAC not-a-digest", CARD_SIGNATURE_HEADER: "also-junk"}, raw
    )


def test_inbound_extracts_token_from_a_posted_card_action_body():
    """The endpoint's own parser finds the token in the body those cards carry."""
    raw, _ = _legacy_action("reject-tok")
    assert teams_approvals._extract_token(json.loads(raw)) == "reject-tok"
