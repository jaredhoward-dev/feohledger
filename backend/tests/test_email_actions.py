"""Integration tests for email approval — the public confirm/perform endpoints
and the assigned-invoice email link injection.

Exercises the real ASGI app against a live Postgres (``realdb``):
  - GET renders a confirmation page and does NOT mutate (prefetch-safe);
  - POST approve → invoice approved + immutable audit row, single-use replay;
  - POST reject (with reason) → invoice rejected + exception row; a blank
    reason is refused, so no canned reason ever reaches the submitter;
  - every page past the token carries an "Open invoice in the app" link;
  - invalid / tampered / no-key tokens → friendly 400, no mutation;
  - segregation of duties + non-approver role are enforced (no weaker door);
  - wrong-status invoice is a no-op;
  - the invoice_assigned email carries a working Approve/Reject link, and an
    "Open invoice" link whether or not the action signing key is set.

Auth-gating is covered separately by test_rbac.py (both routes are public).
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import func, select, update

from app.config import settings
from app.models.exception import Exception as APException
from app.models.invoice import Invoice, InvoiceStatus
from app.models.workflow import AuditLog, WorkflowDefinition, WorkflowInstance
from app.services.email_action_token import (
    ACTION_APPROVE,
    ACTION_REJECT,
    build_action_token,
    digest_of_invoice,
    verify_action_token,
)

pytestmark = pytest.mark.asyncio

_KEY = "integration-email-action-key"


@pytest_asyncio.fixture
async def fresh_control_factory(realdb, monkeypatch):
    """Point the module-global ``control_session_factory`` (used by
    ``notify_event`` / ``_resolve_org_link_context``) at an engine bound to THIS test's
    loop AND this slot's own control-plane DB — mirrors the same fixture in
    test_notification_dispatch.py. Must go through ``realdb.control_sessionmaker()``
    (not a bare ``create_async_engine(settings.database_url)``): the harness's
    orgs live in this process's per-slot control-plane database, not the real,
    shared one — see ``control_db_name_for_slot`` in conftest.py."""
    monkeypatch.setattr(
        "app.database.control_session_factory",
        realdb.control_sessionmaker(),
    )
    yield


@pytest.fixture
def signing_key(monkeypatch):
    monkeypatch.setattr(settings, "email_action_signing_key", _KEY)
    monkeypatch.setattr(settings, "email_action_ttl_hours", 168)
    return _KEY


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
    number: str | None = None,
) -> uuid.UUID:
    info = realdb.info("a")
    mk = realdb.sessionmaker("a")
    async with mk() as s:
        inv = Invoice(
            invoice_number=number or f"EA-{uuid.uuid4().hex[:8]}",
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


def _token(realdb, invoice_id, *, action=ACTION_APPROVE, role="ap_manager", key=_KEY):
    info = realdb.info("a")
    return build_action_token(
        tenant_slug=info.slug,
        invoice_id=invoice_id,
        facts=_facts(invoice_id),
        actor_id=info.users[role],
        action=action,
        signing_key=key,
        ttl_hours=168,
    )


async def _status(realdb, invoice_id) -> str:
    mk = realdb.sessionmaker("a")
    async with mk() as s:
        return (
            await s.execute(select(Invoice.status).where(Invoice.id == invoice_id))
        ).scalar_one()


# ---------------------------------------------------------------------------
# GET confirmation page — read-only
# ---------------------------------------------------------------------------


async def test_get_confirm_page_renders_and_does_not_mutate(realdb, signing_key):
    admin = realdb.info("a").users["admin"]
    inv_id = await _make_invoice(realdb, uploaded_by_id=admin)
    token = _token(realdb, inv_id)

    async with realdb.client(key="a", role=None) as c:
        resp = await c.get(f"/api/invoices/email-action/{token}")
    assert resp.status_code == 200
    assert "Confirm approve" in resp.text
    # Prefetch safety: a bare GET must not approve.
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review


async def test_get_invalid_token_shows_invalid_page(realdb, signing_key):
    async with realdb.client(key="a", role=None) as c:
        resp = await c.get("/api/invoices/email-action/garbage.deadbeef")
    assert resp.status_code == 400
    assert "invalid or has expired" in resp.text


# ---------------------------------------------------------------------------
# POST approve
# ---------------------------------------------------------------------------


async def test_post_approve_happy_path_and_single_use(realdb, signing_key):
    admin = realdb.info("a").users["admin"]
    inv_id = await _make_invoice(realdb, uploaded_by_id=admin)
    token = _token(realdb, inv_id)

    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(f"/api/invoices/email-action/{token}/confirm")
        assert resp.status_code == 200
        assert "approved" in resp.text.lower()
        assert await _status(realdb, inv_id) == InvoiceStatus.approved

        # Immutable audit row written by the normal review path.
        mk = realdb.sessionmaker("a")
        async with mk() as s:
            n = await s.execute(
                select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.entity_id == inv_id, AuditLog.action == "invoice.approved")
            )
            assert n.scalar_one() == 1

        # Single-use: the same link cannot be replayed.
        replay = await c.post(f"/api/invoices/email-action/{token}/confirm")
        assert replay.status_code == 200
        assert "already been used" in replay.text.lower()


async def test_post_tampered_token_rejected(realdb, signing_key):
    inv_id = await _make_invoice(realdb)
    token = _token(realdb, inv_id)
    body, _, sig = token.rpartition(".")
    bad = f"{body}.{sig[:-1]}" + ("a" if sig[-1] != "a" else "b")
    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(f"/api/invoices/email-action/{bad}/confirm")
    assert resp.status_code == 400
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review


async def test_post_non_ascii_signature_is_the_invalid_link_page_not_a_500(realdb, signing_key):
    """The token rides in the URL path, which decodes to any Unicode, and
    `hmac.compare_digest` on two `str` raises TypeError on a non-ASCII one
    (decisions §561): the signature is compared through
    `constant_time_str_equal`, so this is the ordinary invalid-link answer."""
    inv_id = await _make_invoice(realdb)
    token = _token(realdb, inv_id)
    body, _, sig = token.rpartition(".")
    bad = f"{body}." + "\u00e9" * len(sig)
    async with realdb.client(key="a", role=None) as c:
        page = await c.get(f"/api/invoices/email-action/{bad}")
        resp = await c.post(f"/api/invoices/email-action/{bad}/confirm")
    assert page.status_code == 400
    assert "invalid or has expired" in page.text
    assert resp.status_code == 400
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review


async def test_no_key_configured_rejects_token(realdb, monkeypatch):
    # Build a valid token, then disable the feature — every token must fail closed.
    monkeypatch.setattr(settings, "email_action_signing_key", _KEY)
    inv_id = await _make_invoice(realdb)
    token = _token(realdb, inv_id)
    monkeypatch.setattr(settings, "email_action_signing_key", "")
    async with realdb.client(key="a", role=None) as c:
        resp = await c.get(f"/api/invoices/email-action/{token}")
    assert resp.status_code == 400


# ---------------------------------------------------------------------------
# POST reject
# ---------------------------------------------------------------------------


async def test_post_reject_with_reason(realdb, signing_key):
    admin = realdb.info("a").users["admin"]
    inv_id = await _make_invoice(realdb, uploaded_by_id=admin)
    token = _token(realdb, inv_id, action=ACTION_REJECT)

    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(
            f"/api/invoices/email-action/{token}/confirm",
            data={"reason": "Wrong amount"},
        )
    assert resp.status_code == 200
    assert "rejected" in resp.text.lower()
    assert await _status(realdb, inv_id) == InvoiceStatus.rejected

    mk = realdb.sessionmaker("a")
    async with mk() as s:
        exc = (
            await s.execute(
                select(APException).where(
                    APException.invoice_id == inv_id,
                    APException.exception_type == "review_rejected",
                )
            )
        ).scalar_one()
        assert exc.description == "Wrong amount"


def _open_invoice_url(realdb, invoice_id) -> str:
    return f"http://{realdb.info('a').slug}.localhost:7777/invoices?id={invoice_id}"


async def test_reject_requires_a_reason(realdb, signing_key):
    """A blank reason re-renders the form (422) without deciding or spending
    the link; the in-app reject requires one, and the submitter reads it."""
    admin = realdb.info("a").users["admin"]
    inv_id = await _make_invoice(realdb, uploaded_by_id=admin)
    token = _token(realdb, inv_id, action=ACTION_REJECT)

    async with realdb.client(key="a", role=None) as c:
        page = await c.get(f"/api/invoices/email-action/{token}")
        assert "Reason (required)" in page.text and " required " in page.text

        for blank in ("", "   "):
            resp = await c.post(
                f"/api/invoices/email-action/{token}/confirm", data={"reason": blank}
            )
            assert resp.status_code == 422, resp.text
            assert "Enter a reason" in resp.text
            assert "aria-invalid=true" in resp.text
            assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review

        too_long = await c.post(
            f"/api/invoices/email-action/{token}/confirm", data={"reason": "x" * 2001}
        )
        assert too_long.status_code == 422
        assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review

        # The refused attempts released the claim: the same link still works.
        resp = await c.post(
            f"/api/invoices/email-action/{token}/confirm", data={"reason": " Wrong VAT "}
        )
    assert resp.status_code == 200, resp.text
    assert await _status(realdb, inv_id) == InvoiceStatus.rejected
    mk = realdb.sessionmaker("a")
    async with mk() as s:
        exc = (
            await s.execute(
                select(APException).where(
                    APException.invoice_id == inv_id,
                    APException.exception_type == "review_rejected",
                )
            )
        ).scalar_one()
    assert exc.description == "Wrong VAT"


async def test_pages_link_to_the_invoice_in_the_app(realdb, signing_key):
    """The confirm page, the result page and a refusal all offer the invoice
    at the app's own deep-link form (the SPA has no /invoices/<id> route)."""
    admin = realdb.info("a").users["admin"]
    inv_id = await _make_invoice(realdb, uploaded_by_id=admin)
    token = _token(realdb, inv_id)
    href = f'href="{_open_invoice_url(realdb, inv_id)}"'

    async with realdb.client(key="a", role=None) as c:
        confirm = await c.get(f"/api/invoices/email-action/{token}")
        done = await c.post(f"/api/invoices/email-action/{token}/confirm")
        again = await c.post(f"/api/invoices/email-action/{token}/confirm")
    assert href in confirm.text and "Open invoice in the app" in confirm.text
    assert "approved" in done.text.lower() and href in done.text
    assert "already been used" in again.text and href in again.text

    # No tenant base URL configured: no link, rather than a relative one.
    async with realdb.client(key="a", role=None) as c:
        other = await _make_invoice(realdb, uploaded_by_id=admin)
        orig = settings.tenant_url_template
        settings.tenant_url_template = ""
        try:
            page = await c.get(f"/api/invoices/email-action/{_token(realdb, other)}")
        finally:
            settings.tenant_url_template = orig
    assert page.status_code == 200
    assert "Open invoice in the app" not in page.text


# ---------------------------------------------------------------------------
# One decision per email — the Approve and Reject links are a PAIR
#
# The Redis consume used to key on each token's own `jti`, so redeeming Reject
# burned only the Reject link. After the supplier resubmitted, the invoice was
# back in `ready_for_review` and the UNUSED Approve link from the same,
# superseded email still approved it — the reject→resubmit replay the consume
# was documented to close.
# ---------------------------------------------------------------------------


def _email_link_pair(realdb, invoice_id, *, role="ap_manager") -> tuple[str, str]:
    from urllib.parse import unquote

    from app.services.email_action_token import build_email_action_links

    info = realdb.info("a")
    text, _html = build_email_action_links(
        api_base_url="http://api.test",
        tenant_slug=info.slug,
        invoice_id=invoice_id,
        facts=_facts(invoice_id),
        actor_id=info.users[role],
        signing_key=_KEY,
        ttl_hours=168,
    )
    approve_line, reject_line = text.splitlines()
    return (
        unquote(approve_line.split("email-action/")[1]),
        unquote(reject_line.split("email-action/")[1]),
    )


async def test_rejecting_burns_the_sibling_approve_link(realdb, signing_key):
    admin = realdb.info("a").users["admin"]
    inv_id = await _make_invoice(realdb, uploaded_by_id=admin)
    approve, reject = _email_link_pair(realdb, inv_id)

    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(
            f"/api/invoices/email-action/{reject}/confirm", data={"reason": "Wrong PO"}
        )
        assert "rejected" in resp.text.lower()
        assert await _status(realdb, inv_id) == InvoiceStatus.rejected

        # The supplier corrects it and resubmits — back in review.
        mk = realdb.sessionmaker("a")
        async with mk() as s:
            inv = await s.get(Invoice, inv_id)
            inv.status = InvoiceStatus.ready_for_review
            await s.commit()

        replay = await c.post(f"/api/invoices/email-action/{approve}/confirm")
    assert "already been used" in replay.text.lower(), replay.text
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review


async def test_a_refused_attempt_does_not_burn_the_pair(realdb, signing_key):
    """The release path frees the PAIR, so a reviewer refused from email (here
    by segregation) can still use the other link — the claim is only kept on a
    genuine decision."""
    reviewer = realdb.info("a").users["ap_manager"]
    inv_id = await _make_invoice(realdb, uploaded_by_id=reviewer)
    approve, reject = _email_link_pair(realdb, inv_id)

    async with realdb.client(key="a", role=None) as c:
        refused = await c.post(f"/api/invoices/email-action/{approve}/confirm")
        assert "so someone else must approve it" in refused.text, refused.text
        resp = await c.post(
            f"/api/invoices/email-action/{reject}/confirm", data={"reason": "Self-uploaded"}
        )
    assert "rejected" in resp.text.lower(), resp.text
    assert await _status(realdb, inv_id) == InvoiceStatus.rejected


# ---------------------------------------------------------------------------
# Authorization parity — segregation + role gate
# ---------------------------------------------------------------------------


async def test_segregation_blocks_self_approval(realdb, signing_key):
    # Reviewer is the uploader → SoD must block, same as the in-app path.
    reviewer = realdb.info("a").users["ap_manager"]
    inv_id = await _make_invoice(realdb, uploaded_by_id=reviewer)
    token = _token(realdb, inv_id, role="ap_manager")

    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(f"/api/invoices/email-action/{token}/confirm")
    assert resp.status_code == 200
    assert "Action not allowed" in resp.text
    assert "You created or changed this invoice, so someone else must approve it." in resp.text
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review


async def test_non_approver_role_rejected(realdb, signing_key):
    admin = realdb.info("a").users["admin"]
    inv_id = await _make_invoice(realdb, uploaded_by_id=admin)
    token = _token(realdb, inv_id, role="ap_clerk")  # clerk can't approve

    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(f"/api/invoices/email-action/{token}/confirm")
    assert resp.status_code == 200
    assert "not permitted" in resp.text.lower()
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review


async def test_wrong_status_is_noop(realdb, signing_key):
    inv_id = await _make_invoice(realdb, status=InvoiceStatus.approved)
    token = _token(realdb, inv_id)
    async with realdb.client(key="a", role=None) as c:
        get = await c.get(f"/api/invoices/email-action/{token}")
        assert "no longer awaiting review" in get.text.lower()
        post = await c.post(f"/api/invoices/email-action/{token}/confirm")
        assert "no longer awaiting review" in post.text.lower()
    assert await _status(realdb, inv_id) == InvoiceStatus.approved


# ---------------------------------------------------------------------------
# Email link injection
# ---------------------------------------------------------------------------


async def test_assigned_email_includes_action_links(
    realdb, signing_key, fresh_control_factory, monkeypatch
):
    from app.models.notification import EVENT_INVOICE_ASSIGNED
    from app.services import notification_dispatch
    from app.services.notification_templates import InvoiceContext

    captured = []

    class _CapturingAdapter:
        async def send(self, message):
            captured.append(message)

    monkeypatch.setattr(
        "app.services.email_adapters.get_email_adapter", lambda: _CapturingAdapter()
    )

    info = realdb.info("a")
    reviewer = info.users["ap_manager"]
    inv_id = await _make_invoice(realdb, uploaded_by_id=info.users["admin"])

    mk = realdb.sessionmaker("a")
    async with mk() as s:
        invoice = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
        await notification_dispatch.notify_event(
            s,
            correlation_id=uuid.uuid4(),
            organization_id=info.org_id,
            event_type=EVENT_INVOICE_ASSIGNED,
            entity_id=inv_id,
            recipient_user_ids=[reviewer],
            invoice_ctx=InvoiceContext(
                invoice_number="EA-NOTIFY",
                vendor_name="Test Vendor",
                amount=Decimal("100.00"),
                currency="USD",
            ),
            action_facts=digest_of_invoice(invoice, review_round=0),
        )
        # The email leg runs AFTER the caller's commit (services/post_commit),
        # so the caller has to actually commit — a dispatch whose transaction
        # never lands deliberately sends nothing.
        await s.commit()

    from app.services.post_commit import drain_post_commit

    await drain_post_commit()

    assert len(captured) == 1
    msg = captured[0]
    assert "/api/invoices/email-action/" in msg.body_text
    assert msg.body_html and "Approve" in msg.body_html
    # The reviewer can look before deciding.
    assert f"Open the invoice: {_open_invoice_url(realdb, inv_id)}" in msg.body_text
    assert f'href="{_open_invoice_url(realdb, inv_id)}"' in msg.body_html
    # The embedded approve token must verify and bind to this reviewer + invoice.
    line = next(ln for ln in msg.body_text.splitlines() if "Approve:" in ln)
    token = line.split("email-action/")[1]
    decoded = verify_action_token(token, _KEY)
    assert decoded is not None
    assert decoded.invoice_id == inv_id
    assert decoded.actor_id == reviewer
    assert decoded.action == ACTION_APPROVE

    # End to end, with no hand-built digest anywhere: the link the
    # notification minted approves the invoice it announced, unchanged
    # (decisions §263). A drift between how the two sides digest the row
    # would refuse every real link, and this is what would catch it.
    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(f"/api/invoices/email-action/{token}/confirm")
    assert resp.status_code == 200, resp.text
    assert "changed after this message was sent" not in resp.text
    assert await _status(realdb, inv_id) == InvoiceStatus.approved


async def test_invoice_email_links_the_invoice_without_the_signing_key(
    realdb, fresh_control_factory, monkeypatch
):
    """With no action signing key the email has no Approve / Reject, and the
    "Open invoice" link is the reviewer's only way in; it is there, localized."""
    from app.models.notification import EVENT_INVOICE_ASSIGNED
    from app.models.user import User
    from app.services import notification_dispatch
    from app.services.notification_templates import InvoiceContext
    from app.services.post_commit import drain_post_commit

    monkeypatch.setattr(settings, "email_action_signing_key", "")
    captured = []

    class _CapturingAdapter:
        async def send(self, message):
            captured.append(message)

    monkeypatch.setattr(
        "app.services.email_adapters.get_email_adapter", lambda: _CapturingAdapter()
    )
    info = realdb.info("a")
    reviewer = info.users["ap_manager"]
    inv_id = await _make_invoice(realdb, uploaded_by_id=info.users["admin"])

    ctrl = realdb.control_sessionmaker()
    async with ctrl() as s:
        user = await s.get(User, reviewer)
        prior_locale, user.locale = user.locale, "de"
        await s.commit()
    try:
        mk = realdb.sessionmaker("a")
        async with mk() as s:
            await notification_dispatch.notify_event(
                s,
                correlation_id=uuid.uuid4(),
                organization_id=info.org_id,
                event_type=EVENT_INVOICE_ASSIGNED,
                entity_id=inv_id,
                recipient_user_ids=[reviewer],
                invoice_ctx=InvoiceContext(invoice_number="EA-OPEN", vendor_name="Test Vendor"),
            )
            await s.commit()
        await drain_post_commit()
    finally:
        async with ctrl() as s:
            user = await s.get(User, reviewer)
            user.locale = prior_locale
            await s.commit()

    assert len(captured) == 1
    msg = captured[0]
    assert "/api/invoices/email-action/" not in msg.body_text
    assert f"Rechnung öffnen: {_open_invoice_url(realdb, inv_id)}" in msg.body_text
    assert "Rechnung öffnen</a>" in msg.body_html


# ---------------------------------------------------------------------------
# The gate is the granular permission, not a hardcoded role-name set
#
# The in-app decision route is `require_permission(PERM_INVOICE_APPROVE)`, so an
# org can mint a custom role that carries `invoice.approve`. This surface used to
# check `{"admin", "ap_manager", "cfo"}` by NAME instead — equivalent for the
# four system roles, but it dead-ended every approval email, Slack button and
# Teams card sent to such a reviewer on "not permitted" while they could approve
# perfectly well in the app. Both directions are pinned here.
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def custom_role_reviewer(realdb):
    """Factory: a fresh user whose ONLY role is a custom one with `permissions`.

    Control-plane rows (users / roles / user_roles) persist across tests, so
    everything created here is torn down on exit.
    """
    from app.models.membership import Membership
    from app.models.user import Role, User
    from tests.members import add_member

    mk = realdb.control_sessionmaker()
    created: list[tuple[uuid.UUID, uuid.UUID]] = []

    async def _make(permissions: list[str]) -> uuid.UUID:
        org_id = realdb.info("a").org_id
        role_id, user_id = uuid.uuid4(), uuid.uuid4()
        async with mk() as s:
            s.add(
                Role(
                    id=role_id,
                    name=f"Email Approver {role_id.hex[:8]}",
                    organization_id=org_id,
                    permissions=permissions,
                )
            )
            s.add(
                User(
                    id=user_id,
                    email=f"custom-role-{user_id}@example.test",
                    full_name="Custom Role Reviewer",
                    hashed_password=None,
                    organization_id=org_id,
                    is_active=True,
                    must_change_password=False,
                )
            )
            await s.flush()
            await add_member(s, await s.get(User, user_id), role_ids=[role_id])
            await s.commit()
        created.append((user_id, role_id))
        return user_id

    yield _make

    from sqlalchemy import delete

    async with mk() as s:
        for user_id, role_id in created:
            # A membership's role grants cascade with it.
            await s.execute(delete(Membership).where(Membership.user_id == user_id))
            await s.execute(delete(User).where(User.id == user_id))
            await s.execute(delete(Role).where(Role.id == role_id))
        await s.commit()


def _token_for(realdb, invoice_id, actor_id, *, action=ACTION_APPROVE):
    return build_action_token(
        tenant_slug=realdb.info("a").slug,
        invoice_id=invoice_id,
        facts=_facts(invoice_id),
        actor_id=actor_id,
        action=action,
        signing_key=_KEY,
        ttl_hours=168,
    )


async def test_custom_role_with_invoice_approve_may_decide_from_email(
    realdb, signing_key, custom_role_reviewer
):
    """A custom role granting `invoice.approve` works out-of-app, as in-app."""
    reviewer_id = await custom_role_reviewer(["invoice.approve"])
    inv_id = await _make_invoice(realdb, uploaded_by_id=realdb.info("a").users["admin"])
    token = _token_for(realdb, inv_id, reviewer_id)

    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(f"/api/invoices/email-action/{token}/confirm")
    assert resp.status_code == 200, resp.text
    assert "approved" in resp.text.lower(), resp.text
    assert await _status(realdb, inv_id) == InvoiceStatus.approved


async def test_custom_role_without_invoice_approve_is_still_refused(
    realdb, signing_key, custom_role_reviewer
):
    """The gate is not simply removed — a custom role granting nothing is out."""
    reviewer_id = await custom_role_reviewer([])
    inv_id = await _make_invoice(realdb, uploaded_by_id=realdb.info("a").users["admin"])
    token = _token_for(realdb, inv_id, reviewer_id)

    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(f"/api/invoices/email-action/{token}/confirm")
    assert resp.status_code == 200
    assert "not permitted" in resp.text.lower()
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review


# ---------------------------------------------------------------------------
# An Approve link approves only the figures its message showed (decisions §263)
# ---------------------------------------------------------------------------


async def _change_amount(realdb, invoice_id, amount: str) -> None:
    mk = realdb.sessionmaker("a")
    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == invoice_id))).scalar_one()
        inv.amount = Decimal(amount)
        await s.commit()


async def test_confirm_page_refuses_an_approve_link_whose_invoice_changed(realdb, signing_key):
    admin = realdb.info("a").users["admin"]
    inv_id = await _make_invoice(realdb, uploaded_by_id=admin)
    token = _token(realdb, inv_id)
    await _change_amount(realdb, inv_id, "9500.00")

    async with realdb.client(key="a", role=None) as c:
        resp = await c.get(f"/api/invoices/email-action/{token}")
    assert "changed after this message was sent" in resp.text
    # Never asks the reviewer to confirm figures the email did not show.
    assert "Confirm approve" not in resp.text


async def test_approve_post_refuses_when_the_invoice_changed_after_the_email(realdb, signing_key):
    admin = realdb.info("a").users["admin"]
    inv_id = await _make_invoice(realdb, uploaded_by_id=admin)
    token = _token(realdb, inv_id)
    await _change_amount(realdb, inv_id, "9500.00")

    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(f"/api/invoices/email-action/{token}/confirm")
    assert "changed after this message was sent" in resp.text
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review


async def test_reject_link_still_works_after_the_invoice_changed(realdb, signing_key):
    """Sending an invoice back is safe whatever it now says."""
    admin = realdb.info("a").users["admin"]
    inv_id = await _make_invoice(realdb, uploaded_by_id=admin)
    token = _token(realdb, inv_id, action=ACTION_REJECT)
    await _change_amount(realdb, inv_id, "9500.00")

    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(f"/api/invoices/email-action/{token}/confirm", data={"reason": "x"})
    assert resp.status_code == 200, resp.text
    assert await _status(realdb, inv_id) == InvoiceStatus.rejected


# ---------------------------------------------------------------------------
# The review round: a link belongs to the round it was sent in (decisions §379)
# ---------------------------------------------------------------------------


async def _with_workflow(realdb, invoice_id: uuid.UUID) -> None:
    """A workflow instance (segregation on) so a recall or a rejection has a
    round to count."""
    info = realdb.info("a")
    snapshot = {
        "steps": [
            {
                "number": 2,
                "type": "approval",
                "enabled": True,
                "config": {"require_segregation": True},
            }
        ]
    }
    async with realdb.sessionmaker("a")() as s:
        definition = WorkflowDefinition(
            name=f"ea-round-{uuid.uuid4().hex[:6]}",
            steps_config=snapshot,
            is_active=False,
            organization_id=info.org_id,
        )
        s.add(definition)
        await s.flush()
        s.add(
            WorkflowInstance(
                definition_id=definition.id,
                invoice_id=invoice_id,
                steps_config_snapshot=snapshot,
                state_data={},
            )
        )
        await s.commit()


async def _token_in_current_round(realdb, invoice_id: uuid.UUID, *, role="ap_manager") -> str:
    """What a message sent NOW would carry: the facts in the current round,
    read the way every notification reads them."""
    from app.services.review import approval_message_facts

    info = realdb.info("a")
    async with realdb.sessionmaker("a")() as s:
        facts = await approval_message_facts(s, await s.get(Invoice, invoice_id))
    return build_action_token(
        tenant_slug=info.slug,
        invoice_id=invoice_id,
        facts=facts,
        actor_id=info.users[role],
        action=ACTION_APPROVE,
        signing_key=_KEY,
        ttl_hours=168,
    )


async def test_a_recall_retires_the_first_rounds_approve_link(realdb, signing_key):
    """Approved in the app, then recalled with nothing on the message changed:
    the first round's Approve link no longer approves (page or POST), and a
    link sent in the new round does."""
    info = realdb.info("a")
    inv_id = await _make_invoice(realdb, uploaded_by_id=info.users["admin"])
    await _with_workflow(realdb, inv_id)
    stale = _token(realdb, inv_id)

    async with realdb.client(key="a", role="cfo") as c:
        resp = await c.post(f"/api/invoices/{inv_id}/approve", json={})
        assert resp.status_code == 200, resp.text
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            f"/api/invoices/{inv_id}/recall-approval", json={"reason": "Tax keyed wrong"}
        )
        assert resp.status_code == 200, resp.text
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review

    async with realdb.client(key="a", role=None) as c:
        page = await c.get(f"/api/invoices/email-action/{stale}")
        assert "changed after this message was sent" in page.text
        assert "Confirm approve" not in page.text
        resp = await c.post(f"/api/invoices/email-action/{stale}/confirm")
        assert "changed after this message was sent" in resp.text
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review

    fresh = await _token_in_current_round(realdb, inv_id)
    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(f"/api/invoices/email-action/{fresh}/confirm")
    assert resp.status_code == 200, resp.text
    assert await _status(realdb, inv_id) == InvoiceStatus.approved


async def test_an_in_app_reject_and_resubmit_retires_the_link(realdb, signing_key):
    """The pair consume retires a message only when one of its own links was
    clicked. Rejected and resubmitted in the app instead, the old message's
    Approve link is retired by the round."""
    info = realdb.info("a")
    inv_id = await _make_invoice(realdb, uploaded_by_id=info.users["admin"])
    await _with_workflow(realdb, inv_id)
    stale = _token(realdb, inv_id)

    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(f"/api/invoices/{inv_id}/reject", json={"reason": "Wrong PO"})
        assert resp.status_code == 200, resp.text
        resp = await c.post(f"/api/invoices/{inv_id}/resubmit")
        assert resp.status_code == 200, resp.text
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review

    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(f"/api/invoices/email-action/{stale}/confirm")
    assert "changed after this message was sent" in resp.text
    assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review


# ---------------------------------------------------------------------------
# A reviewer who owes a Terms / Privacy acceptance (decisions §505)
# ---------------------------------------------------------------------------


async def test_reviewer_owing_legal_acceptance_is_refused_without_spending_the_link(
    realdb, signing_key
):
    """The link acts for a person on a token, not a JWT, so it never meets
    `get_current_user`'s gate; the door refuses the same reviewer itself, before
    the single-use claim, and the link works once they have accepted."""
    from app.api.email_actions import LEGAL_ACCEPTANCE_MESSAGE
    from tests.legal_gate_probe import acceptance_withdrawn

    info = realdb.info("a")
    inv_id = await _make_invoice(realdb, uploaded_by_id=info.users["admin"])
    token = _token(realdb, inv_id)

    async with acceptance_withdrawn(realdb, info.users["ap_manager"]) as accept:
        async with realdb.client(key="a", role=None) as c:
            refused = await c.post(f"/api/invoices/email-action/{token}/confirm")
            assert refused.status_code == 200
            assert LEGAL_ACCEPTANCE_MESSAGE in refused.text
            assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review

            await accept()
            resp = await c.post(f"/api/invoices/email-action/{token}/confirm")
    assert "approved" in resp.text.lower(), resp.text
    assert await _status(realdb, inv_id) == InvoiceStatus.approved


# ---------------------------------------------------------------------------
# A link mailed before an administrator moved the reviewer's address
# (decisions §973, follows §952)
# ---------------------------------------------------------------------------


async def test_link_mailed_before_an_admin_changed_the_reviewers_address_is_refused(
    realdb, signing_key
):
    """An administrator's rename stamps `users.email_changed_at` as the
    person's own change does, so the approve link already sitting in the old
    mailbox stops working, and nothing about the refusal spends it: with the
    stamp put back before the link's mint time the same link approves."""
    from datetime import timedelta

    from app.models.user import User

    info = realdb.info("a")
    reviewer = info.users["ap_manager"]
    inv_id = await _make_invoice(realdb, uploaded_by_id=info.users["admin"])
    token = _token(realdb, inv_id)
    ctrl = realdb.control_sessionmaker()
    async with ctrl() as s:
        before = (await s.execute(select(User.email).where(User.id == reviewer))).scalar_one()
    moved = f"moved-{uuid.uuid4().hex[:8]}@example.test"
    try:
        async with realdb.client(key="a", role="admin") as c:
            renamed = await c.patch(f"/api/admin/users/{reviewer}", json={"email": moved})
            assert renamed.status_code == 200, renamed.text
        async with ctrl() as s:
            stamped = (
                await s.execute(select(User.email_changed_at).where(User.id == reviewer))
            ).scalar_one()
        assert stamped is not None

        async with realdb.client(key="a", role=None) as c:
            refused = await c.post(f"/api/invoices/email-action/{token}/confirm")
            assert "Account unavailable" in refused.text, refused.text
            assert "approved" not in refused.text.lower()
            assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review

            # The stamp is what refused it: dated before the link was minted,
            # the same link acts.
            async with ctrl() as s:
                await s.execute(
                    update(User)
                    .where(User.id == reviewer)
                    .values(email_changed_at=stamped - timedelta(hours=1))
                )
                await s.commit()
            resp = await c.post(f"/api/invoices/email-action/{token}/confirm")
        assert "approved" in resp.text.lower(), resp.text
        assert await _status(realdb, inv_id) == InvoiceStatus.approved
    finally:
        async with ctrl() as s:
            await s.execute(
                update(User).where(User.id == reviewer).values(email=before, email_changed_at=None)
            )
            await s.commit()
