# ruff: noqa: F811 -- shared fixtures imported from test_membership_sessions
"""DSAR export and erasure for an account that belongs to TWO workspaces
(#614 Phase 5, ``docs/decisions.md`` §730 .. §733).

The fixture is the issue's: ONE account, an ``admin`` in workspace ``a``
("acme") and an ``ap_clerk`` in ``b`` ("globex"), with distinguishable data in
each. Everything that belongs to ``b`` or to the account alone carries the
marker ``GLOBEX``; everything that belongs to ``a`` carries ``ACME``. The
assertions read the rendered bundles for those markers, not counts.

What is pinned:

* a workspace admin's export is that workspace's view of the person: nothing
  of the other workspace and nothing account-level (passkeys, identity-
  provider link, language, second-factor state, acceptances given elsewhere);
* the person's own export holds the account and both memberships, and no
  workspace's business rows; only a session the account itself established
  gets it, after the account's step-up;
* a workspace's erasure of the shared person ends THAT workspace's membership
  and redacts THAT workspace's records by the existing rules, leaves the
  account and the other workspace exactly as they were, and answers and
  audits exactly as the erasure of a sole-workspace person does;
* the account is erased only at the person's own request, refused while they
  still belong to another workspace, and nothing of the account-level record
  is left afterwards.
"""

from __future__ import annotations

import json
import re
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import delete, select

from app.models.data_subject_request import DataSubjectRequest
from app.models.invoice import Invoice, InvoiceStatus
from app.models.legal_acceptance import LegalAcceptance
from app.models.membership import Membership
from app.models.membership_invitation import MembershipInvitation
from app.models.notification import Notification
from app.models.organization import Organization
from app.models.supplier_chat import ChatAuthorRole, SupplierChatMessage, SupplierChatThread
from app.models.user import Role, User
from app.models.webauthn_credential import WebAuthnCredential
from app.models.workflow import AuditLog
from app.utils.passwords import pwd_context
from tests.members import add_member
from tests.test_membership_sessions import (  # noqa: F401
    PASSWORD,
    _client_with,
    _sign_in,
    session_redis,
)
from tests.test_privacy import _seed_vendor_with_records

pytestmark = pytest.mark.asyncio

#: Belongs to workspace b, or to the account alone: never in a's export.
B_MARKERS = (
    "GLOBEX-NOTE-MARKER",
    "GLOBEX-EXTENSION-MARKER",
    "globex.marker.action",
    "GLOBEX-VANITY-KEY",
    "ap.globex-marker.test",
    "GLOBEX-SUB-7781",
    "globex-idp",
    "1999-01-01-GLOBEX",
    "globex_pref_marker",
    "GLOBEX chat line",
)
#: Belongs to workspace a: never in b's export.
A_MARKERS = (
    "ACME-NOTE-MARKER",
    "ACME-EXTENSION-MARKER",
    "acme.marker.action",
    "acme_pref_marker",
    "ACME chat line",
    "2001-01-01-ACME",
)
#: Never in any export.
SECRETS = ("PUBLIC-KEY-MATERIAL", "cred-secret-handle", "apns-secret-a", "fcm-secret-b", "$2b$")


async def _system_role(session, name: str) -> uuid.UUID:
    return (
        await session.execute(
            select(Role.id).where(Role.name == name, Role.organization_id.is_(None))
        )
    ).scalar_one()


async def _seed_account(realdb, *, shared: bool, label: str) -> dict:
    """An account that is an ``admin`` in a and, when ``shared``, an
    ``ap_clerk`` in b, with the same account-level facts either way."""
    a, b = realdb.info("a"), realdb.info("b")
    user_id = uuid.uuid4()
    # A neutral domain: the address is the account's, shown in every
    # workspace's export, and must not itself spell a workspace's slug.
    email = f"{label}-{user_id}@bookkeeping.test"
    hashed = pwd_context.hash(PASSWORD)
    async with realdb.control_sessionmaker()() as s:
        user = User(
            id=user_id,
            email=email,
            full_name="Bea Bookkeeper",
            hashed_password=hashed,
            is_active=True,
            organization_id=a.org_id,
            must_change_password=False,
            locale="fr",
            sso_provider="globex-idp",
            sso_provider_id="GLOBEX-SUB-7781",
            mfa_enrolled_at=datetime(2026, 1, 2, tzinfo=UTC),
        )
        s.add(user)
        await s.flush()
        membership_a = await add_member(
            s,
            user,
            role_ids=[await _system_role(s, "admin")],
            notification_prefs={"acme_pref_marker": {"email": False}},
            device_tokens={"ios": {"token": "apns-secret-a", "updated_at": "2026-03-01T00:00:00"}},
        )
        membership_b = None
        if shared:
            user.membership = None
            membership_b = await add_member(
                s,
                user,
                organization_id=b.org_id,
                role_ids=[await _system_role(s, "ap_clerk")],
                notification_prefs={"globex_pref_marker": {"in_app": False}},
                device_tokens={
                    "android": {"token": "fcm-secret-b", "updated_at": "2026-04-01T00:00:00"}
                },
            )
        s.add(
            WebAuthnCredential(
                id=uuid.uuid4(),
                user_id=user_id,
                credential_id=f"cred-secret-handle-{user_id}",
                public_key="PUBLIC-KEY-MATERIAL",
                rp_id="ap.globex-marker.test",
                name="GLOBEX-VANITY-KEY",
            )
        )
        # Acceptances recorded while acting in each workspace. (The harness
        # also records the versions in force for every new account, in its
        # home workspace.)
        s.add(
            LegalAcceptance(
                user_id=user_id,
                organization_id=a.org_id,
                document="terms",
                version="2001-01-01-ACME",
                source="reprompt",
            )
        )
        if shared:
            s.add(
                LegalAcceptance(
                    user_id=user_id,
                    organization_id=b.org_id,
                    document="terms",
                    version="1999-01-01-GLOBEX",
                    source="reprompt",
                )
            )
        await s.commit()
        ids = {
            "membership_a": membership_a.id,
            "membership_b": membership_b.id if membership_b else None,
        }
    return {"user_id": user_id, "email": email, "hashed": hashed, "a": a, "b": b, **ids}


async def _seed_tenant_rows(realdb, key: str, user_id: uuid.UUID, mark: str) -> dict:
    """In workspace ``key``: an invoice the person uploaded, an audit row and
    a chat message they authored, and a notification addressed to them."""
    org_id = realdb.info(key).org_id
    tenant_mk = realdb.sessionmaker(key)
    _, _, invoice_id = await _seed_vendor_with_records(tenant_mk, org_id, with_portal=False)
    msg_id, notif_id, audit_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with tenant_mk() as s:
        invoice = await s.get(Invoice, invoice_id)
        invoice.uploaded_by_id = user_id
        # Paid: a settled invoice keeps the uploader's id and holds no
        # erasure. One still open would defer it (decisions §754,
        # `test_erasure_open_records.py`).
        invoice.status = InvoiceStatus.paid
        thread = SupplierChatThread(invoice_id=invoice_id, organization_id=org_id)
        s.add(thread)
        await s.flush()
        s.add_all(
            [
                SupplierChatMessage(
                    id=msg_id,
                    thread_id=thread.id,
                    author_role=ChatAuthorRole.ap_team,
                    author_user_id=user_id,
                    author_name="Bea Bookkeeper",
                    body=f"{mark} chat line",
                ),
                Notification(
                    id=notif_id,
                    organization_id=org_id,
                    recipient_user_id=user_id,
                    event_type="invoice_assigned",
                    entity_type="invoice",
                    title=f"{mark}-NOTE-MARKER",
                ),
                AuditLog(
                    id=audit_id,
                    correlation_id=uuid.uuid4(),
                    organization_id=org_id,
                    actor_id=user_id,
                    action=f"{mark.lower()}.marker.action",
                    entity_type="invoice",
                    entity_id=invoice_id,
                ),
            ]
        )
        await s.commit()
    return {"invoice": invoice_id, "message": msg_id, "notification": notif_id, "audit": audit_id}


async def _drop_account(realdb, user_id: uuid.UUID) -> None:
    async with realdb.control_sessionmaker()() as s:
        await s.execute(delete(LegalAcceptance).where(LegalAcceptance.user_id == user_id))
        await s.execute(
            delete(MembershipInvitation).where(MembershipInvitation.invited_user_id == user_id)
        )
        await s.execute(delete(User).where(User.id == user_id))
        await s.commit()


@pytest.fixture
async def bookkeeper(realdb):
    """One account: ``admin`` in a (acme), ``ap_clerk`` in b (globex)."""
    f = await _seed_account(realdb, shared=True, label="bea")
    f["rows_a"] = await _seed_tenant_rows(realdb, "a", f["user_id"], "ACME")
    f["rows_b"] = await _seed_tenant_rows(realdb, "b", f["user_id"], "GLOBEX")
    yield f
    await _drop_account(realdb, f["user_id"])


@pytest.fixture
async def sole_twin(realdb):
    """The same person with the same account facts and the same data in a,
    belonging to a ONLY."""
    f = await _seed_account(realdb, shared=False, label="twin")
    f["rows_a"] = await _seed_tenant_rows(realdb, "a", f["user_id"], "ACME")
    yield f
    await _drop_account(realdb, f["user_id"])


async def _idp_session(f, key: str) -> str:
    """A session in workspace ``key`` recorded as established by that
    workspace's identity provider, as the SSO callback records it."""
    from app.api.deps import create_access_token_with_jti
    from app.services.session_management import register_session

    org_id = f[key].org_id
    token, jti = create_access_token_with_jti(
        f["user_id"], org_id, membership_id=f[f"membership_{key}"], method="sso:okta"
    )
    await register_session(f["user_id"], jti, method="sso:okta", organization_id=org_id)
    return token


async def _audit_rows(realdb, key: str, action: str, **where) -> list[AuditLog]:
    async with realdb.sessionmaker(key)() as s:
        stmt = select(AuditLog).where(AuditLog.action == action)
        for column, value in where.items():
            stmt = stmt.where(getattr(AuditLog, column) == value)
        return list((await s.execute(stmt)).scalars().all())


def _other_workspace_facts(realdb, key: str, names: dict) -> tuple[str, ...]:
    """Everything that would name workspace ``key``: its slug, id and name."""
    info = realdb.info(key)
    return (info.slug, str(info.org_id), names[key])


@pytest.fixture
async def org_names(realdb):
    async with realdb.control_sessionmaker()() as s:
        return {
            key: (await s.get(Organization, realdb.info(key).org_id)).name for key in ("a", "b")
        }


# ---------------------------------------------------------------------------
# A workspace's export
# ---------------------------------------------------------------------------


async def _record_extended_request(realdb, key: str, user_id: uuid.UUID, mark: str) -> None:
    """In workspace ``key``: a privacy request about the person, extended with
    a reason only that workspace gave."""
    async with realdb.sessionmaker(key)() as s:
        s.add(
            DataSubjectRequest(
                organization_id=realdb.info(key).org_id,
                request_type="erasure",
                subject_type="user",
                subject_id=user_id,
                status="deferred",
                extended_due=date(2026, 3, 1),
                extended_at=datetime(2026, 1, 5, tzinfo=UTC),
                extension_reason=f"{mark}-EXTENSION-MARKER",
            )
        )
        await s.commit()


async def _workspace_export(realdb, key: str, email: str) -> tuple[dict, str]:
    """The inline export and the complete streamed bundle, as text."""
    async with realdb.client(key=key, role="admin") as c:
        resp = await c.post("/api/privacy/dsar", json={"subject_type": "user", "identifier": email})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        full = await c.get(body["full_bundle_url"])
        assert full.status_code == 200, full.text
    return body, resp.text + full.text


async def test_a_workspace_export_is_that_workspaces_view_and_nothing_of_the_other(
    realdb, bookkeeper, org_names
):
    f = bookkeeper
    await _record_extended_request(realdb, "a", f["user_id"], "ACME")
    await _record_extended_request(realdb, "b", f["user_id"], "GLOBEX")
    body_a, text_a = await _workspace_export(realdb, "a", f["email"])
    data = body_a["data"]

    # a's own data is all there.
    for marker in (
        "ACME-NOTE-MARKER",
        "ACME-EXTENSION-MARKER",
        "acme.marker.action",
        "acme_pref_marker",
        "2001-01-01-ACME",
    ):
        assert marker in text_a, marker
    assert data["roles"] == ["admin"]
    assert [d["platform"] for d in data["push_devices"]] == ["ios"]
    assert data["membership"]["is_active"] is True
    assert data["membership"]["joined_at"] or data["membership"]["added_at"]

    # Nothing of b, and nothing that is the account's alone.
    for marker in B_MARKERS + _other_workspace_facts(realdb, "b", org_names) + SECRETS:
        assert marker not in text_a, marker
    assert "ap_clerk" not in text_a
    assert "android" not in text_a
    assert set(data["profile"]) == {
        "id",
        "email",
        "full_name",
        "is_active",
        "notification_prefs",
        "organization_id",
    }
    for moved in ("passkeys", "sessions", "workspaces"):
        assert moved not in data
    # Every acceptance listed was given in a.
    assert {e["version"] for e in data["legal_acceptances"]} >= {"2001-01-01-ACME"}

    # And the other way round: b's admin sees b's clerk, nothing of a.
    body_b, text_b = await _workspace_export(realdb, "b", f["email"])
    assert body_b["data"]["roles"] == ["ap_clerk"]
    assert "GLOBEX-EXTENSION-MARKER" in text_b
    assert "GLOBEX-NOTE-MARKER" in text_b and "1999-01-01-GLOBEX" in text_b
    for marker in A_MARKERS + _other_workspace_facts(realdb, "a", org_names) + SECRETS:
        assert marker not in text_b, marker
    assert '"admin"' not in text_b
    assert "GLOBEX-VANITY-KEY" not in text_b and "GLOBEX-SUB-7781" not in text_b


async def test_a_workspace_export_has_one_shape_whether_or_not_the_account_is_shared(
    realdb, bookkeeper, sole_twin
):
    """The same sections and the same profile keys for a shared account and a
    sole one, so the export's shape never says the person works elsewhere."""
    shared, _ = await _workspace_export(realdb, "a", bookkeeper["email"])
    sole, _ = await _workspace_export(realdb, "a", sole_twin["email"])

    assert set(shared["data"]) == set(sole["data"])
    assert set(shared["data"]["profile"]) == set(sole["data"]["profile"])
    assert set(shared["data"]["membership"]) == set(sole["data"]["membership"])
    assert shared["data"]["account_level_data"] == sole["data"]["account_level_data"]
    assert set(shared["record_counts"]) == set(sole["record_counts"])
    # The sole twin's passkey, IdP link and language are not in its
    # workspace's export either: they moved for everyone.
    assert "GLOBEX-VANITY-KEY" not in json.dumps(sole)
    assert "GLOBEX-SUB-7781" not in json.dumps(sole)


# ---------------------------------------------------------------------------
# The person's own export
# ---------------------------------------------------------------------------


async def _own_export(realdb, key: str, token: str, password: str | None = PASSWORD):
    async with _client_with(realdb, key, token) as c:
        return await c.post(
            "/api/auth/account/export",
            json={"step_up": {"password": password}} if password else {},
        )


async def test_the_persons_own_export_holds_the_account_and_both_memberships(
    realdb, bookkeeper, session_redis, org_names
):
    f = bookkeeper
    await _record_extended_request(realdb, "a", f["user_id"], "ACME")
    await _record_extended_request(realdb, "b", f["user_id"], "GLOBEX")
    token_b = await _sign_in(realdb, "b", f)
    resp = await _own_export(realdb, "b", token_b)
    assert resp.status_code == 200, resp.text
    assert resp.headers["cache-control"] == "no-store"
    assert "attachment" in resp.headers["content-disposition"]
    doc = resp.json()
    data = doc["data"]

    assert doc["export"] == "account" and doc["account_id"] == str(f["user_id"])
    account = data["account"]
    assert account["email"] == f["email"]
    assert account["locale"] == "fr"
    assert account["has_password"] is True
    assert (account["sso_provider"], account["sso_provider_id"]) == (
        "globex-idp",
        "GLOBEX-SUB-7781",
    )
    assert [(p["name"], p["rp_id"]) for p in data["passkeys"]] == [
        ("GLOBEX-VANITY-KEY", "ap.globex-marker.test")
    ]
    assert {a["version"] for a in data["legal_acceptances"]} >= {
        "2001-01-01-ACME",
        "1999-01-01-GLOBEX",
    }
    by_slug = {w["slug"]: w for w in data["workspaces"]}
    assert set(by_slug) == {f["a"].slug, f["b"].slug}
    assert by_slug[f["a"].slug]["roles"] == ["admin"]
    assert by_slug[f["b"].slug]["roles"] == ["ap_clerk"]
    assert by_slug[f["a"].slug]["name"] == org_names["a"]
    assert "acme_pref_marker" in by_slug[f["a"].slug]["notification_prefs"]
    assert "globex_pref_marker" in by_slug[f["b"].slug]["notification_prefs"]
    assert [d["platform"] for d in by_slug[f["b"].slug]["push_devices"]] == ["android"]
    assert [s["current"] for s in data["sessions"]] == [True]
    assert doc["record_counts"]["workspaces"] == 2

    # No workspace's business rows, from either tenant, and it says where
    # those are asked for.
    for marker in (
        "NOTE-MARKER",
        "EXTENSION-MARKER",
        "marker.action",
        "chat line",
        "INV-9001",
        "4200.50",
    ):
        assert marker not in resp.text, marker
    assert "administrator" in doc["notice"]
    assert "privacy requests" in doc["notice"]
    # Facts, never the material.
    for secret in SECRETS + (f["hashed"],):
        assert secret not in resp.text, secret

    # b's trail records that it happened and what authorized it; nothing in
    # it, and no row anywhere else, speaks of a.
    rows = await _audit_rows(realdb, "b", "auth.account.exported", actor_id=f["user_id"])
    assert [r.details for r in rows] == [{"step_up": ["password"]}]
    assert await _audit_rows(realdb, "a", "auth.account.exported", actor_id=f["user_id"]) == []


async def test_the_own_export_asks_for_the_accounts_step_up(realdb, bookkeeper, session_redis):
    f = bookkeeper
    token = await _sign_in(realdb, "a", f)

    missing = await _own_export(realdb, "a", token, password=None)
    assert missing.status_code == 403, missing.text
    assert missing.json()["detail"]["code"] == "account_step_up_required"
    assert missing.json()["detail"]["needs"] == ["password"]

    wrong = await _own_export(realdb, "a", token, password="not-the-password")
    assert wrong.status_code == 400, wrong.text
    assert "GLOBEX" not in missing.text + wrong.text
    assert await _audit_rows(realdb, "a", "auth.account.exported", actor_id=f["user_id"]) == []


async def test_a_session_an_identity_provider_established_gets_neither_self_service_route(
    realdb, bookkeeper, sole_twin, session_redis, org_names
):
    """a's admin controls a's IdP and can have it assert this address. The
    session it yields is refused both account-level routes, with the answer a
    sole-workspace account's IdP session gets: it says nothing of b."""
    answers = []
    for f in (bookkeeper, sole_twin):
        token = await _idp_session(f, "a")
        async with _client_with(realdb, "a", token) as c:
            export = await c.post(
                "/api/auth/account/export", json={"step_up": {"password": PASSWORD}}
            )
            erase = await c.post(
                "/api/auth/account/erasure",
                json={"confirm": True, "step_up": {"password": PASSWORD}},
            )
        for r in (export, erase):
            assert r.status_code == 403, r.text
            assert r.json()["detail"]["code"] == "account_proof_required"
        answers.append((export.json(), erase.json()))
    assert answers[0] == answers[1]
    for fact in _other_workspace_facts(realdb, "b", org_names):
        assert fact not in json.dumps(answers[0])
    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(User, bookkeeper["user_id"])).email == bookkeeper["email"]


# ---------------------------------------------------------------------------
# A workspace's erasure of a shared person: the membership
# ---------------------------------------------------------------------------


@asynccontextmanager
async def _no_owner(realdb, key: str, owner: uuid.UUID | None = None):
    """Workspace ``key`` with ``owner`` (default: nobody) as its owner for the
    block, then as it was."""
    org_id = realdb.info(key).org_id
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, org_id)
        before = org.owner_membership_id
        org.owner_membership_id = owner
        await s.commit()
    try:
        yield
    finally:
        async with realdb.control_sessionmaker()() as s:
            (await s.get(Organization, org_id)).owner_membership_id = before
            await s.commit()


async def _erase_in(realdb, key: str, email: str):
    async with realdb.client(key=key, role="admin") as c:
        return await c.post(
            "/api/privacy/erasure",
            json={"subject_type": "user", "identifier": email, "confirm": True},
        )


def _comparable(body: dict) -> dict:
    return {k: v for k, v in body.items() if k not in {"request_id", "subject_id", "completed_at"}}


async def test_erasing_a_shared_person_in_one_workspace_leaves_the_other_and_the_account(
    realdb, bookkeeper, session_redis
):
    f = bookkeeper
    uid = f["user_id"]
    token_a = await _sign_in(realdb, "a", f)
    token_b = await _sign_in(realdb, "b", f)
    # A second workspace's invitation still waiting for the account is not
    # a's to delete.
    async with realdb.control_sessionmaker()() as s:
        s.add(
            MembershipInvitation(
                organization_id=f["a"].org_id,
                email=f["email"],
                invited_user_id=uid,
                full_name="Bea (invited by acme)",
                token_hash=uuid.uuid4().hex,
                via="admin",
                expires_at=datetime.now(UTC) - timedelta(days=40),
                revoked_at=datetime.now(UTC) - timedelta(days=41),
            )
        )
        await s.commit()

    resp = await _erase_in(realdb, "a", f["email"])
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "completed"

    async with realdb.control_sessionmaker()() as s:
        # The account is exactly as it was.
        user = await s.get(User, uid)
        assert (user.email, user.full_name, user.locale) == (f["email"], "Bea Bookkeeper", "fr")
        assert user.hashed_password == f["hashed"] and user.is_active is True
        assert user.sso_provider_id == "GLOBEX-SUB-7781"
        assert (
            await s.execute(
                select(WebAuthnCredential.name).where(WebAuthnCredential.user_id == uid)
            )
        ).scalars().all() == ["GLOBEX-VANITY-KEY"]
        # a's membership is gone, with its settings; b's is untouched, and the
        # account now lives in b.
        memberships = (
            (await s.execute(select(Membership).where(Membership.user_id == uid))).scalars().all()
        )
        assert [m.organization_id for m in memberships] == [f["b"].org_id]
        assert memberships[0].is_active is True
        assert "globex_pref_marker" in memberships[0].notification_prefs
        assert "android" in memberships[0].device_tokens
        assert user.organization_id == f["b"].org_id
        # a's own invitations of the person are deleted.
        assert (
            await s.execute(
                select(MembershipInvitation).where(
                    MembershipInvitation.organization_id == f["a"].org_id,
                    MembershipInvitation.invited_user_id == uid,
                )
            )
        ).scalars().all() == []
        # The acceptances are kept, as contract evidence (decisions §495).
        versions = (
            (await s.execute(select(LegalAcceptance.version).where(LegalAcceptance.user_id == uid)))
            .scalars()
            .all()
        )
        assert {"2001-01-01-ACME", "1999-01-01-GLOBEX"} <= set(versions)

    # a's sessions are over; b's carries on.
    async with _client_with(realdb, "a", token_a) as c:
        assert (await c.get("/api/auth/me")).status_code == 401
    async with _client_with(realdb, "b", token_b) as c:
        me = await c.get("/api/auth/me")
        assert me.status_code == 200, me.text
        assert me.json()["roles"] == ["ap_clerk"]

    # a's records of the person follow the existing rules: the notification
    # is deleted, the chat keeps its body and loses the name, and the money
    # trail and the audit trail are untouched.
    async with realdb.sessionmaker("a")() as s:
        assert await s.get(Notification, f["rows_a"]["notification"]) is None
        msg = await s.get(SupplierChatMessage, f["rows_a"]["message"])
        assert (msg.author_name, msg.body, msg.author_user_id) == (None, "ACME chat line", uid)
        invoice = await s.get(Invoice, f["rows_a"]["invoice"])
        assert (invoice.amount, invoice.currency) == (Decimal("4200.50"), "USD")
        assert invoice.uploaded_by_id == uid
        audit = await s.get(AuditLog, f["rows_a"]["audit"])
        assert (audit.actor_id, audit.action) == (uid, "acme.marker.action")
    # b's are exactly as they were.
    async with realdb.sessionmaker("b")() as s:
        note = await s.get(Notification, f["rows_b"]["notification"])
        assert note is not None and note.title == "GLOBEX-NOTE-MARKER"
        msg = await s.get(SupplierChatMessage, f["rows_b"]["message"])
        assert (msg.author_name, msg.body) == ("Bea Bookkeeper", "GLOBEX chat line")
        invoice = await s.get(Invoice, f["rows_b"]["invoice"])
        assert (invoice.amount, invoice.uploaded_by_id) == (Decimal("4200.50"), uid)
        assert (await s.get(AuditLog, f["rows_b"]["audit"])).actor_id == uid
        assert (await s.execute(select(DataSubjectRequest))).scalars().all() == []
    assert await _audit_rows(realdb, "b", "privacy.erasure") == []

    # b's admin still exports them; a's admin no longer finds them.
    body_b, _ = await _workspace_export(realdb, "b", f["email"])
    assert body_b["data"]["roles"] == ["ap_clerk"]
    again = await _erase_in(realdb, "a", f["email"])
    assert again.status_code == 404


async def test_the_erasure_answer_and_audit_do_not_say_the_account_lives_on(
    realdb, bookkeeper, sole_twin, session_redis, org_names
):
    """a's admin erases two people who look the same from a: one whose
    account b also uses, one whose account is a's alone. The response, the
    request row and the audit row are the same for both."""
    for f in (bookkeeper, sole_twin):
        await _sign_in(realdb, "a", f)
    await _sign_in(realdb, "b", bookkeeper)
    # b has invited the sole twin and they have not answered: deleted with
    # their account, and not part of any number a is told.
    async with realdb.control_sessionmaker()() as s:
        s.add(
            MembershipInvitation(
                organization_id=realdb.info("b").org_id,
                email=sole_twin["email"],
                invited_user_id=sole_twin["user_id"],
                full_name="Twin (invited by globex)",
                token_hash=uuid.uuid4().hex,
                via="admin",
                expires_at=datetime.now(UTC) + timedelta(days=5),
            )
        )
        await s.commit()

    shared = await _erase_in(realdb, "a", bookkeeper["email"])
    sole = await _erase_in(realdb, "a", sole_twin["email"])
    assert shared.status_code == sole.status_code == 200, shared.text + sole.text
    assert _comparable(shared.json()) == _comparable(sole.json())
    assert shared.json()["sessions_revoked"] == 1

    def _details(row: AuditLog) -> dict:
        return {k: v for k, v in row.details.items() if k != "subject_id"}

    rows = {
        r.details["subject_id"]: r
        for r in await _audit_rows(realdb, "a", "privacy.erasure")
        if r.details["subject_id"] in {str(bookkeeper["user_id"]), str(sole_twin["user_id"])}
    }
    assert len(rows) == 2
    assert _details(rows[str(bookkeeper["user_id"])]) == _details(rows[str(sole_twin["user_id"])])

    async with realdb.sessionmaker("a")() as s:
        requests = {
            r.subject_id: r for r in (await s.execute(select(DataSubjectRequest))).scalars().all()
        }
    one, other = requests[bookkeeper["user_id"]], requests[sole_twin["user_id"]]
    assert (one.status, one.fields_redacted, one.record_counts) == (
        other.status,
        other.fields_redacted,
        other.record_counts,
    )

    everything = (
        shared.text
        + json.dumps(rows[str(bookkeeper["user_id"])].details)
        + json.dumps(one.record_counts)
    )
    for fact in _other_workspace_facts(realdb, "b", org_names) + ("GLOBEX", "membership"):
        assert fact not in everything, fact

    # What actually happened differs, as it must: the sole account is gone,
    # the shared one is not.
    async with realdb.control_sessionmaker()() as s:
        assert (
            await s.execute(
                select(MembershipInvitation).where(
                    MembershipInvitation.invited_user_id == sole_twin["user_id"]
                )
            )
        ).scalars().all() == []
        assert (await s.get(User, sole_twin["user_id"])).email.endswith("@redacted.invalid")
        assert (await s.get(User, bookkeeper["user_id"])).email == bookkeeper["email"]


async def test_a_workspaces_last_admin_is_not_erased_out_of_it(realdb, session_redis):
    """The seeded admin of a is its only one. Erasing them is refused, about
    a alone, and nothing changes."""
    admin_id = realdb.info("a").users["admin"]
    async with _no_owner(realdb, "a"):
        resp = await _erase_in(realdb, "a", realdb.email("a"))
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "erasure_last_admin"
    async with realdb.control_sessionmaker()() as s:
        user = await s.get(User, admin_id)
        assert user.is_active is True and user.email == realdb.email("a")


# ---------------------------------------------------------------------------
# The person's own request: the account
# ---------------------------------------------------------------------------


async def _erase_my_account(realdb, key: str, token: str, password: str | None = PASSWORD):
    body: dict = {"confirm": True}
    if password:
        body["step_up"] = {"password": password}
    async with _client_with(realdb, key, token) as c:
        return await c.post("/api/auth/account/erasure", json=body)


async def test_the_account_is_erased_only_once_the_person_has_left_every_other_workspace(
    realdb, bookkeeper, session_redis, org_names
):
    f = bookkeeper
    uid = f["user_id"]
    token_a = await _sign_in(realdb, "a", f)
    token_b = await _sign_in(realdb, "b", f)

    # Still a member of a: refused, and told (they are the person) what holds
    # the account. Asked before any password is.
    blocked = await _erase_my_account(realdb, "b", token_b, password=None)
    assert blocked.status_code == 409, blocked.text
    detail = blocked.json()["detail"]
    assert detail["code"] == "account_erasure_blocked"
    # The whole of `params` here, of the step-up refusal and of the success
    # below: `frontend/tests-e2e/auth/account-privacy.spec.ts` stubs these
    # answers, so a changed field changes that stub too.
    (blocker,) = detail["params"]["blockers"]
    assert f["a"].slug in blocker.pop("sign_in_url")
    assert blocker == {
        "kind": "workspace_member",
        "name": org_names["a"],
        "slug": f["a"].slug,
        "is_owner": False,
    }
    assert detail["params"]["deferrals"] == []
    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(User, uid)).email == f["email"]

    # They leave a, by the existing route.
    async with _client_with(realdb, "a", token_a) as c:
        left = await c.post("/api/auth/memberships/leave", json={"step_up": {"password": PASSWORD}})
    assert left.status_code == 204, left.text

    # Now the step-up is what stands in the way, and then nothing does.
    unproven = await _erase_my_account(realdb, "b", token_b, password=None)
    assert unproven.status_code == 403, unproven.text
    unproven_detail = unproven.json()["detail"]
    assert unproven_detail.pop("message")
    assert unproven_detail == {
        "code": "account_step_up_required",
        "params": {},
        "needs": ["password"],
    }
    done = await _erase_my_account(realdb, "b", token_b)
    assert done.status_code == 200, done.text
    assert set(done.json()) == {
        "status",
        "completed_at",
        "passkeys_deleted",
        "sessions_revoked",
        "documents_failed",
        "orphaned_objects_failed",
    }
    assert done.json()["status"] == "completed"
    assert done.json()["passkeys_deleted"] == 1

    # Nothing of the account-level record remains.
    async with realdb.control_sessionmaker()() as s:
        user = await s.get(User, uid)
        assert user.email == f"erased+{uid}@redacted.invalid"
        assert user.full_name == "[redacted]"
        assert user.is_active is False
        for gone in (
            user.hashed_password,
            user.mfa_secret,
            user.mfa_enrolled_at,
            user.sso_provider,
            user.sso_provider_id,
            user.locale,
        ):
            assert gone is None
        assert user.mfa_enabled is False
        assert (
            await s.execute(select(WebAuthnCredential).where(WebAuthnCredential.user_id == uid))
        ).scalars().all() == []
        remaining = (
            (await s.execute(select(Membership).where(Membership.user_id == uid))).scalars().all()
        )
        assert [m.organization_id for m in remaining] == [f["b"].org_id]
        assert remaining[0].device_tokens == {} and remaining[0].notification_prefs == {}
    # The session that asked is over, and the password opens nothing.
    async with _client_with(realdb, "b", token_b) as c:
        assert (await c.get("/api/auth/me")).status_code == 401
    async with realdb.client(key="b", role=None) as c:
        login = await c.post("/api/auth/login", json={"email": f["email"], "password": PASSWORD})
        assert login.status_code in (400, 401), login.text

    # b's records follow the per-workspace rules, and b's trail and request
    # history record the erasure as the person's own request.
    async with realdb.sessionmaker("b")() as s:
        assert await s.get(Notification, f["rows_b"]["notification"]) is None
        msg = await s.get(SupplierChatMessage, f["rows_b"]["message"])
        assert (msg.author_name, msg.body) == (None, "GLOBEX chat line")
        invoice = await s.get(Invoice, f["rows_b"]["invoice"])
        assert (invoice.amount, invoice.uploaded_by_id) == (Decimal("4200.50"), uid)
        request = (await s.execute(select(DataSubjectRequest))).scalars().one()
        assert (request.subject_id, request.requested_by) == (uid, uid)
        assert request.note
    # b's admin asking again, by the tombstone address its roster now shows,
    # is the idempotent no-op.
    rerun = await _erase_in(realdb, "b", f"erased+{uid}@redacted.invalid")
    assert rerun.status_code == 200 and rerun.json()["status"] == "noop", rerun.text
    row = next(r for r in await _audit_rows(realdb, "b", "privacy.erasure") if r.actor_id == uid)
    assert row.actor_id == uid and row.details["requested_by_subject"] is True
    assert row.details["step_up"] == ["password"]
    for fact in _other_workspace_facts(realdb, "a", org_names):
        assert fact not in json.dumps(row.details)


async def test_both_self_service_routes_ask_for_the_second_factor_when_one_is_enrolled(
    realdb, bookkeeper, session_redis, monkeypatch
):
    """The suite runs with MFA off, where the account's step-up is its
    password alone. With MFA on and a TOTP factor enrolled, the person's own
    export and their own account erasure each ask for the password AND the
    second factor, refuse the password alone, and record both proofs."""
    import pyotp

    from app.api import auth as auth_api
    from tests.sealed_fakes import sealed_user_seed

    f = bookkeeper
    uid = f["user_id"]
    token_a = await _sign_in(realdb, "a", f)
    # Leave a (MFA still off) so the erasure has nothing else holding it.
    async with _client_with(realdb, "a", token_a) as c:
        left = await c.post("/api/auth/memberships/leave", json={"step_up": {"password": PASSWORD}})
    assert left.status_code == 204, left.text

    monkeypatch.setattr(auth_api.settings, "mfa_enabled", True)
    monkeypatch.setattr(auth_api.settings, "environment", "development")
    secret = pyotp.random_base32()
    async with realdb.control_sessionmaker()() as s:
        user = await s.get(User, uid)
        user.mfa_enabled, user.mfa_secret = True, sealed_user_seed(uid, secret)
        await s.commit()
    totp = pyotp.TOTP(secret)
    # With a second factor enrolled, only a session that signed in with it is
    # the account's own proof (decisions §768): recorded as the sign-in does.
    from app.api.deps import create_access_token_with_jti
    from app.services.session_management import register_session

    method = "password+mfa:totp"
    token_b, jti = create_access_token_with_jti(
        uid, f["b"].org_id, membership_id=f["membership_b"], method=method
    )
    await register_session(uid, jti, method=method, organization_id=f["b"].org_id)

    async def post(route: str, step_up: dict):
        body = {"step_up": step_up} | ({"confirm": True} if route.endswith("erasure") else {})
        async with _client_with(realdb, "b", token_b) as c:
            return await c.post(route, json=body)

    # A code is single use: each route gets its own, the current step's and
    # the next one's (both inside the verifier's one-step window).
    for step, (route, action) in enumerate(
        (
            ("/api/auth/account/export", "auth.account.exported"),
            ("/api/auth/account/erasure", "privacy.erasure"),
        )
    ):
        password_only = await post(route, {"password": PASSWORD})
        assert password_only.status_code == 403, (route, password_only.text)
        detail = password_only.json()["detail"]
        assert detail["code"] == "account_step_up_required", route
        assert detail["needs"] == ["password", "second_factor"], route
        assert await _audit_rows(realdb, "b", action, actor_id=uid) == [], route

        code = totp.at(datetime.now(UTC), counter_offset=step)
        both = await post(route, {"password": PASSWORD, "code": code})
        assert both.status_code == 200, (route, both.text)
        (row,) = await _audit_rows(realdb, "b", action, actor_id=uid)
        assert row.details["step_up"] == ["password", "totp"], route

    async with realdb.control_sessionmaker()() as s:
        user = await s.get(User, uid)
        assert user.email == f"erased+{uid}@redacted.invalid"
        assert (user.mfa_enabled, user.mfa_secret) == (False, None)


async def test_account_erasure_needs_confirm_and_never_orphans_a_workspace(
    realdb, session_redis, org_names
):
    """The seeded admin of a is its last admin (and may be its owner): their
    own request is refused with what holds the account, and nothing changes."""
    admin_id = realdb.info("a").users["admin"]
    f = {"email": realdb.email("a")}
    token = await _sign_in(realdb, "a", f)

    async with _client_with(realdb, "a", token) as c:
        unconfirmed = await c.post("/api/auth/account/erasure", json={"confirm": False})
    assert unconfirmed.status_code == 422

    async with _no_owner(realdb, "a"):
        resp = await _erase_my_account(realdb, "a", token)
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["params"] == {
        "blockers": [
            {"kind": "last_admin", "name": org_names["a"], "slug": realdb.info("a").slug},
        ],
        "deferrals": [],
    }

    # As the workspace's owner, that is what holds the account instead.
    async with realdb.control_sessionmaker()() as s:
        own = (
            await s.execute(
                select(Membership.id).where(
                    Membership.user_id == admin_id,
                    Membership.organization_id == realdb.info("a").org_id,
                )
            )
        ).scalar_one()
    async with _no_owner(realdb, "a", owner=own):
        resp = await _erase_my_account(realdb, "a", token)
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["params"] == {
        "blockers": [
            {"kind": "workspace_owner", "name": org_names["a"], "slug": realdb.info("a").slug},
        ],
        "deferrals": [],
    }
    async with realdb.control_sessionmaker()() as s:
        user = await s.get(User, admin_id)
        assert user.is_active is True and user.email == realdb.email("a")


async def test_a_workspace_rejoined_between_the_check_and_the_lock_refuses_with_no_blockers(
    realdb, bookkeeper, session_redis, monkeypatch
):
    """The blockers are read before the step-up and the account lock; a
    membership that becomes active again in between (an invitation accepted
    at the same moment) is caught under the lock by ``erase_user``. The
    answer is the same 409 with an EMPTY ``blockers`` list (asking again
    states what now holds it), and nothing is erased."""
    from app.api import account_privacy

    f = bookkeeper
    uid = f["user_id"]
    token_a = await _sign_in(realdb, "a", f)
    token_b = await _sign_in(realdb, "b", f)
    async with _client_with(realdb, "a", token_a) as c:
        left = await c.post("/api/auth/memberships/leave", json={"step_up": {"password": PASSWORD}})
    assert left.status_code == 204, left.text

    real_step_up = account_privacy.require_account_step_up

    async def step_up_then_rejoin(*args, **kwargs):
        proofs = await real_step_up(*args, **kwargs)
        # Past the blocker check, before the account lock: a is joined again
        # (leaving deleted the old membership row).
        async with realdb.control_sessionmaker()() as s:
            await add_member(
                s,
                await s.get(User, uid),
                organization_id=f["a"].org_id,
                role_ids=[await _system_role(s, "ap_clerk")],
            )
            await s.commit()
        return proofs

    monkeypatch.setattr(account_privacy, "require_account_step_up", step_up_then_rejoin)
    raced = await _erase_my_account(realdb, "b", token_b)
    assert raced.status_code == 409, raced.text
    detail = raced.json()["detail"]
    assert detail["code"] == "account_erasure_blocked"
    assert detail["params"] == {"blockers": [], "deferrals": []}

    # Nothing was erased, and the session that asked still works.
    async with realdb.control_sessionmaker()() as s:
        user = await s.get(User, uid)
        assert (user.email, user.is_active) == (f["email"], True)
        assert user.hashed_password == f["hashed"]
        assert (
            await s.execute(select(WebAuthnCredential).where(WebAuthnCredential.user_id == uid))
        ).scalars().all() != []
    async with realdb.sessionmaker("b")() as s:
        assert await s.get(Notification, f["rows_b"]["notification"]) is not None
        assert (await s.execute(select(DataSubjectRequest))).scalars().all() == []
    async with _client_with(realdb, "b", token_b) as c:
        assert (await c.get("/api/auth/me")).status_code == 200

    # Asking again states what now holds the account, before any password.
    monkeypatch.setattr(account_privacy, "require_account_step_up", real_step_up)
    again = await _erase_my_account(realdb, "b", token_b, password=None)
    assert again.status_code == 409, again.text
    assert [(b["kind"], b["slug"]) for b in again.json()["detail"]["params"]["blockers"]] == [
        ("workspace_member", f["a"].slug)
    ]


# ---------------------------------------------------------------------------
# A former member: what a workspace still holds after someone left
# ---------------------------------------------------------------------------


async def test_a_workspace_exports_and_erases_what_it_still_holds_of_someone_who_left(
    realdb, bookkeeper, session_redis, org_names
):
    """Leaving ends the membership and its settings; it does not erase the
    workspace's records of the person. The workspace addresses them by the
    account id its own audit trail names, and only on its own evidence."""
    f = bookkeeper
    uid = str(f["user_id"])
    token_a = await _sign_in(realdb, "a", f)
    async with _client_with(realdb, "a", token_a) as c:
        left = await c.post("/api/auth/memberships/leave", json={"step_up": {"password": PASSWORD}})
    assert left.status_code == 204, left.text
    async with realdb.sessionmaker("a")() as s:
        assert await s.get(Notification, f["rows_a"]["notification"]) is not None
        assert (await s.get(SupplierChatMessage, f["rows_a"]["message"])).author_name

    async with realdb.client(key="a", role="admin") as c:
        # No longer addressable by an address a has no membership for.
        by_email = await c.post(
            "/api/privacy/dsar", json={"subject_type": "user", "identifier": f["email"]}
        )
        assert by_email.status_code == 404
        # An id a holds nothing of is the same answer as one that names
        # nobody: b's own admin, and a random id.
        for stranger in (str(realdb.info("b").users["admin"]), str(uuid.uuid4())):
            for path, extra in (("dsar", {}), ("erasure", {"confirm": True})):
                r = await c.post(
                    f"/api/privacy/{path}",
                    json={"subject_type": "user", "identifier": stranger, **extra},
                )
                assert r.status_code == 404, r.text

        export = await c.post("/api/privacy/dsar", json={"subject_type": "user", "identifier": uid})
        assert export.status_code == 200, export.text
        data = export.json()["data"]
        assert data["profile"] == {
            "id": uid,
            "is_active": False,
            "former_member": True,
            "organization_id": str(f["a"].org_id),
        }
        assert data["roles"] == [] and data["push_devices"] == []
        assert "ACME-NOTE-MARKER" in export.text and "acme.marker.action" in export.text
        # The account row is not read: no name, no address, nothing of b.
        for marker in (
            (f["email"], "Bea Bookkeeper")
            + B_MARKERS
            + _other_workspace_facts(realdb, "b", org_names)
            + SECRETS
        ):
            assert marker not in export.text, marker

        erased = await c.post(
            "/api/privacy/erasure",
            json={"subject_type": "user", "identifier": uid, "confirm": True},
        )
        assert erased.status_code == 200, erased.text
        assert erased.json()["status"] == "completed"
        assert erased.json()["record_counts"]["notifications_deleted"] == 1
        again = await c.post(
            "/api/privacy/erasure",
            json={"subject_type": "user", "identifier": uid, "confirm": True},
        )
        assert again.status_code == 200 and again.json()["status"] == "noop"

    async with realdb.sessionmaker("a")() as s:
        assert await s.get(Notification, f["rows_a"]["notification"]) is None
        msg = await s.get(SupplierChatMessage, f["rows_a"]["message"])
        assert (msg.author_name, msg.body) == (None, "ACME chat line")
        assert (await s.get(AuditLog, f["rows_a"]["audit"])).actor_id == f["user_id"]
        assert (await s.get(Invoice, f["rows_a"]["invoice"])).amount == Decimal("4200.50")
    # The account, and b, are as they were.
    async with realdb.control_sessionmaker()() as s:
        user = await s.get(User, f["user_id"])
        assert (user.email, user.full_name) == (f["email"], "Bea Bookkeeper")
    async with realdb.sessionmaker("b")() as s:
        assert await s.get(Notification, f["rows_b"]["notification"]) is not None


async def test_a_workspace_that_ended_the_membership_erases_after_the_account_was_deleted(
    realdb, bookkeeper, session_redis
):
    """a ENDED the person's membership (the row stays); the person then
    deleted their account from b, which an ended membership does not block.
    a's erasure afterwards, by the account id its trail names, still reaches
    a's records of them: it completes, and once only."""
    f = bookkeeper
    uid = f["user_id"]
    async with realdb.client(key="a", role="admin") as c:
        ended = await c.patch(f"/api/admin/users/{uid}", json={"is_active": False})
    assert ended.status_code == 200, ended.text

    token_b = await _sign_in(realdb, "b", f)
    deleted = await _erase_my_account(realdb, "b", token_b)
    assert deleted.status_code == 200, deleted.text
    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(User, uid)).email == f"erased+{uid}@redacted.invalid"
        kept = await s.get(Membership, f["membership_a"])
        assert kept is not None and kept.is_active is False
    # a's records of the person are a's own to erase: still there.
    async with realdb.sessionmaker("a")() as s:
        assert await s.get(Notification, f["rows_a"]["notification"]) is not None

    async with realdb.client(key="a", role="admin") as c:
        erased = await c.post(
            "/api/privacy/erasure",
            json={"subject_type": "user", "identifier": str(uid), "confirm": True},
        )
        assert erased.status_code == 200, erased.text
        assert erased.json()["status"] == "completed"
        assert erased.json()["record_counts"]["notifications_deleted"] == 1
        again = await c.post(
            "/api/privacy/erasure",
            json={"subject_type": "user", "identifier": str(uid), "confirm": True},
        )
        assert again.status_code == 200 and again.json()["status"] == "noop", again.text

    async with realdb.sessionmaker("a")() as s:
        assert await s.get(Notification, f["rows_a"]["notification"]) is None
        msg = await s.get(SupplierChatMessage, f["rows_a"]["message"])
        assert (msg.author_name, msg.body) == (None, "ACME chat line")
        assert (await s.get(AuditLog, f["rows_a"]["audit"])).actor_id == uid
        assert (await s.get(Invoice, f["rows_a"]["invoice"])).amount == Decimal("4200.50")
        requests = (await s.execute(select(DataSubjectRequest))).scalars().all()
        assert sorted(r.status for r in requests) == ["completed", "noop"]


# ---------------------------------------------------------------------------
# After the erasure: a later export by account id
# ---------------------------------------------------------------------------

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})?")


def _without_ids_and_times(value):
    """``value`` with every id and timestamp replaced by a fixed word, so two
    people's exports can be compared field by field."""
    if isinstance(value, dict):
        return {k: _without_ids_and_times(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_without_ids_and_times(v) for v in value]
    if isinstance(value, str):
        return _TIMESTAMP.sub("<time>", _UUID.sub("<id>", value))
    return value


async def _erased_pair_exports(realdb, shared: dict, sole: dict) -> None:
    """Erase both people in a, then compare what a's admin is answered for
    each afterwards: the export by account id, the same export asked for by
    the address an erasure leaves on an account, the full bundle, and a
    repeated erasure."""
    for f in (shared, sole):
        erased = await _erase_in(realdb, "a", f["email"])
        assert erased.status_code == 200, erased.text
    async with realdb.control_sessionmaker()() as s:
        # The two shapes this is about.
        twin = await s.get(User, sole["user_id"])
        assert twin.email == f"erased+{twin.id}@redacted.invalid" and twin.is_active is False
        assert await s.get(Membership, sole["membership_a"]) is not None
        assert await s.get(Membership, shared["membership_a"]) is None
        assert (await s.get(User, shared["user_id"])).is_active is True

    exports = {}
    async with realdb.client(key="a", role="admin") as c:
        for name, f in (("shared", shared), ("sole", sole)):
            uid = str(f["user_id"])
            resp = await c.post(
                "/api/privacy/dsar", json={"subject_type": "user", "identifier": uid}
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["data"]["profile"] == {
                "id": uid,
                "is_active": False,
                "former_member": True,
                "organization_id": str(f["a"].org_id),
            }
            assert body["data"]["membership"] == {"is_active": False, "invitations": []}
            assert body["data"]["roles"] == [] and body["data"]["push_devices"] == []
            full = await c.get(body["full_bundle_url"])
            assert full.status_code == 200, full.text
            # Nothing of the tombstoned row either: its address is not data.
            assert "redacted.invalid" not in resp.text + full.text
            # The address they had finds nobody. The address an erasure
            # leaves on an account is the id written another way, and
            # answers as the id does, whether or not such a row exists.
            gone = await c.post(
                "/api/privacy/dsar", json={"subject_type": "user", "identifier": f["email"]}
            )
            assert gone.status_code == 404, gone.text
            by_tombstone = await c.post(
                "/api/privacy/dsar",
                json={"subject_type": "user", "identifier": f"erased+{uid}@redacted.invalid"},
            )
            assert by_tombstone.status_code == 200, by_tombstone.text
            # The same id, typed loosely.
            for spelling in (f"  {uid.upper()} ", f" ERASED+{uid.upper()}@REDACTED.INVALID"):
                loose = await c.post(
                    "/api/privacy/dsar", json={"subject_type": "user", "identifier": spelling}
                )
                assert loose.status_code == 200, loose.text
                assert loose.json()["data"]["profile"]["id"] == uid
            # No id of the other workspace, or of a membership in it.
            for other_id in (f["b"].org_id, f["membership_b"]):
                assert other_id is None or str(other_id) not in resp.text + full.text
            exports[name] = (body, json.loads(full.text), by_tombstone.json())

    for one, other in zip(exports["shared"], exports["sole"], strict=True):
        assert one.keys() == other.keys()
        for field in one:
            assert _without_ids_and_times(one[field]) == _without_ids_and_times(other[field]), field

    # Asking for the erasure again by id is the same no-op for both.
    reruns = [await _erase_in(realdb, "a", str(f["user_id"])) for f in (shared, sole)]
    assert [r.status_code for r in reruns] == [200, 200], [r.text for r in reruns]
    assert _comparable(reruns[0].json()) == _comparable(reruns[1].json())
    assert reruns[0].json()["status"] == "noop"


async def test_an_export_by_account_id_is_the_same_for_an_erased_sole_and_shared_member(
    realdb, bookkeeper, sole_twin, session_redis
):
    """a's admin erases two people who look the same from a, then asks for
    each one's export by account id. One account was a's alone and keeps a
    tombstoned row and its membership; the other is still used by b and has
    no membership in a any more. Both are former members to a (decisions
    §756), and the two answers match field for field."""
    await _erased_pair_exports(realdb, bookkeeper, sole_twin)


async def test_two_erased_people_who_did_nothing_in_the_workspace_also_answer_the_same(
    realdb, session_redis
):
    """Neither person authored, received or wrote anything in a. The
    workspace still holds its own record of having erased each, so both are
    found by id, with the same (empty) export."""
    shared = await _seed_account(realdb, shared=True, label="quiet-bea")
    sole = await _seed_account(realdb, shared=False, label="quiet-twin")
    try:
        await _erased_pair_exports(realdb, shared, sole)
        # An id a never held or erased is still nobody.
        async with realdb.client(key="a", role="admin") as c:
            for stranger in (uuid.uuid4(), realdb.info("b").users["admin"]):
                for identifier in (str(stranger), f"erased+{stranger}@redacted.invalid"):
                    r = await c.post(
                        "/api/privacy/dsar", json={"subject_type": "user", "identifier": identifier}
                    )
                    assert r.status_code == 404, r.text
    finally:
        for f in (shared, sole):
            await _drop_account(realdb, f["user_id"])


async def test_an_address_shaped_like_a_tombstone_names_nobody_it_should_not(realdb, sole_twin):
    """A tombstone-shaped address that holds no id finds nobody. A LIVE
    member given such an address (an admin or an IdP can set one) is still
    found by it, as themselves and as a member: erased means the address
    AND the account switched off."""
    f = sole_twin
    uid = str(f["user_id"])
    spelled = f"erased+{uuid.uuid4()}@redacted.invalid"
    async with realdb.control_sessionmaker()() as s:
        (await s.get(User, f["user_id"])).email = spelled
        await s.commit()
    async with realdb.client(key="a", role="admin") as c:
        for malformed in ("erased+@redacted.invalid", "erased+x+y@redacted.invalid"):
            r = await c.post(
                "/api/privacy/dsar", json={"subject_type": "user", "identifier": malformed}
            )
            assert r.status_code == 404, r.text
        for identifier in (spelled, uid):
            r = await c.post(
                "/api/privacy/dsar", json={"subject_type": "user", "identifier": identifier}
            )
            assert r.status_code == 200, r.text
            profile = r.json()["data"]["profile"]
            assert (profile["id"], profile["email"]) == (uid, spelled)
            assert "former_member" not in profile and r.json()["data"]["roles"] == ["admin"]
