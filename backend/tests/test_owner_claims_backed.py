"""Backed ownership claims, the IdP signal and ownership disputes
(``docs/decisions.md`` §709, issue #852).

* domain backing: only for an owner on a company domain; the claimant's own
  TXT value is read through the DNS resolver adapter when the backing is
  added (refused until it is published, 503 when DNS cannot answer) and
  again at settlement (gone: the claim lapses); it holds the owner's money
  roles at once, released if the claim ends without moving ownership;
* admin backing: a majority of the independent admins other than the
  owner, and at least two people, the claimant counting as one;
* a backed claim cannot be cancelled, nor ownership transferred around it,
  and nobody else removes or demotes its claimant or co-signers; the owner
  is emailed at once and sees who backed it and how;
* an owner deactivated through SCIM by an IdP the workspace's own people
  configured can no longer cancel; the IdP reactivating them undoes it;
* an admin who could claim asks platform support to decide, with documents;
  support decides on its own screen with its step-up, audited in the
  workspace's trail; anyone else is refused.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import delete, select, update

from app.config import settings
from app.models.membership import Membership
from app.models.organization import Organization
from app.models.owner_claim import OwnerClaim, OwnerClaimCosignature
from app.models.ownership_dispute import OwnershipDispute, OwnershipDisputeDocument
from app.models.user import User
from app.services import owner_claims as svc
from app.services.dns_resolver_adapters import mock_adapter as dns_mock
from tests.set_password_mail import capture_outbox
from tests.test_membership_invitations import (  # noqa: F401 — fixtures
    PASSWORD,
    _scim_client,
    _scim_token,
    cleanup,
    links,
    session_redis,
)
from tests.test_owner_claims import STEP_UP, URL, _claim_row, _start
from tests.test_workspace_owner import (  # noqa: F401 — fixtures
    _code,
    _grant,
    _last_audit,
    _membership,
    _mid,
    _owner_mid,
    _set_owner,
    owners,
)

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def backed(realdb, owners):  # noqa: F811 — the imported fixture
    """No claim, co-signature, dispute, IdP mark or hold on the harness
    workspaces before or after, and an empty mock DNS."""

    async def _clear():
        ids = [realdb.info("a").org_id, realdb.info("b").org_id]
        async with realdb.control_sessionmaker()() as s:
            for model in (OwnerClaimCosignature, OwnerClaim, OwnershipDisputeDocument):
                await s.execute(delete(model).where(model.organization_id.in_(ids)))
            await s.execute(
                delete(OwnershipDispute).where(OwnershipDispute.organization_id.in_(ids))
            )
            await s.execute(
                update(Membership)
                .where(Membership.organization_id.in_(ids))
                .values(
                    idp_deactivated_at=None,
                    roles_held_at=None,
                    roles_held_by_event=None,
                )
            )
            await s.execute(
                update(Organization)
                .where(Organization.id.in_(ids))
                .values(scim_token_minter_independent=None)
            )
            await s.commit()
        dns_mock.RECORDS.clear()
        dns_mock.FAIL[0] = False

    await _clear()
    yield
    await _clear()


def _publish(domain: str, value: str) -> None:
    dns_mock.RECORDS[f"{svc.DOMAIN_RECORD_LABEL}.{domain}"] = [value]


async def _claim_json(realdb, role="admin") -> dict:
    async with realdb.client(key="a", role=role) as c:
        r = await c.get(URL)
        assert r.status_code == 200, r.text
        return r.json()["claim"]


async def _back_domain(realdb, role="admin"):
    async with realdb.client(key="a", role=role) as c:
        return await c.post(f"{URL}/back-domain", json=STEP_UP)


async def _cosign(realdb, role):
    async with realdb.client(key="a", role=role) as c:
        return await c.post(f"{URL}/cosign", json=STEP_UP)


async def _cancel(realdb, role="cfo"):
    async with realdb.client(key="a", role=role) as c:
        return await c.post(f"{URL}/cancel", json=STEP_UP)


# ---------------------------------------------------------------------------
# Domain backing
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("session_redis", "backed")
async def test_a_domain_backed_claim_cannot_be_cancelled_and_holds_the_owners_roles(
    realdb, monkeypatch
):
    sent = capture_outbox(monkeypatch)
    a = realdb.info("a")
    owner = a.users["cfo"]
    owner_mid = await _set_owner(realdb, a.org_id, owner)
    domain = realdb.email("a", "cfo").rsplit("@", 1)[1]
    assert (await _start(realdb)).status_code == 201

    # The claimant alone sees the TXT record to publish.
    claim = await _claim_json(realdb, "admin")
    assert claim["owner_domain"] == domain
    assert claim["domain_record_name"] == f"_feohledger-claim.{domain}"
    value = claim["domain_record_value"]
    assert value.startswith("feohledger-claim=")
    async with _grant(realdb, a.users["ap_manager"], a.org_id):
        other = await _claim_json(realdb, "ap_manager")
        assert other["domain_record_value"] is None and other["owner_domain"] == domain

    # Only the claimant backs it, with their step-up.
    r = await _back_domain(realdb, "cfo")
    assert r.status_code == 403
    async with realdb.client(key="a", role="admin") as c:
        r = await c.post(f"{URL}/back-domain", json={})
        assert r.status_code == 403 and _code(r) == "account_step_up_required"
    # Not published yet; DNS that cannot answer decides nothing.
    r = await _back_domain(realdb)
    assert r.status_code == 409 and _code(r) == "owner_claim_domain_not_found"
    _publish(domain, "feohledger-claim=someone-elses-value")
    r = await _back_domain(realdb)
    assert r.status_code == 409 and _code(r) == "owner_claim_domain_not_found"
    _publish(domain, value)
    dns_mock.FAIL[0] = True
    r = await _back_domain(realdb)
    assert r.status_code == 503 and _code(r) == "owner_claim_dns_unavailable"
    dns_mock.FAIL[0] = False
    assert (await _claim_row(realdb, a.org_id)).backing is None

    sent.clear()
    r = await _back_domain(realdb)
    assert r.status_code == 200, r.text
    body = r.json()["claim"]
    assert body["backing"] == "domain" and body["backing_domain"] == domain
    assert body["cancellable"] is False and body["owner_roles_held"] is True
    row = await _claim_row(realdb, a.org_id)
    assert row.completes_at >= row.backed_at + svc.BACKED_WAIT
    audit = await _last_audit(realdb, "a", "workspace.owner_claim_backed")
    assert audit.details["backing"] == "domain" and audit.details["domain"] == domain
    assert "cfo" in audit.details["owner_roles_held"]
    # The owner's money roles are held at once, and they hear at once.
    m = await _membership(realdb, owner, a.org_id)
    assert m.roles_held_at is not None and m.roles_held_by_event == svc.CLAIM_HOLD_EVENT
    (mail,) = [x for x in sent if x.to == realdb.email("a", "cfo")]
    assert "cannot be cancelled" in mail.body_text and domain in mail.body_text

    # The owner cannot cancel, transfer around it, recover or release the hold.
    async with realdb.client(key="a", role="cfo") as c:
        me = (await c.get("/api/auth/me")).json()
        assert me["owner_claim_backing"] == "domain"
        assert me["owner_claim_backing_domain"] == domain
        assert me["owner_claim_cancellable"] is False
        assert "cfo" not in me["roles"]
        r = await c.post(f"{URL}/cancel", json=STEP_UP)
        assert r.status_code == 409 and _code(r) == "owner_claim_backed"
        r = await c.post(
            "/api/organization/owner/transfer",
            json={"user_id": str(a.users["ap_clerk"]), **STEP_UP},
        )
        assert r.status_code == 409 and _code(r) == "owner_claim_backed"
    async with realdb.client(key="a", role="admin") as c:
        r = await c.post(f"/api/admin/users/{owner}/confirm-independent", json=STEP_UP)
        assert r.status_code == 409 and _code(r) == "owner_claim_roles_held"
    assert await _owner_mid(realdb, a.org_id) == owner_mid

    # The proof is read again at settlement: still there, ownership moves,
    # and the old owner's hold stays for the new owner to confirm or not.
    result = await svc.sweep_once(now=row.completes_at + timedelta(seconds=1))
    assert result.claimed == 1, result
    assert await _owner_mid(realdb, a.org_id) == await _mid(realdb, a.users["admin"], a.org_id)
    assert (await _membership(realdb, owner, a.org_id)).roles_held_at is not None


@pytest.mark.usefixtures("session_redis", "backed")
async def test_a_domain_proof_taken_down_lapses_the_claim_and_releases_the_hold(
    realdb, monkeypatch
):
    capture_outbox(monkeypatch)
    a = realdb.info("a")
    owner = a.users["cfo"]
    owner_mid = await _set_owner(realdb, a.org_id, owner)
    domain = realdb.email("a", "cfo").rsplit("@", 1)[1]
    assert (await _start(realdb)).status_code == 201
    _publish(domain, (await _claim_json(realdb))["domain_record_value"])
    assert (await _back_domain(realdb)).status_code == 200
    row = await _claim_row(realdb, a.org_id)
    due = row.completes_at + timedelta(seconds=1)

    # DNS that cannot answer at settlement: neither completes nor lapses.
    dns_mock.FAIL[0] = True
    result = await svc.sweep_once(now=due)
    assert result.claimed == 0 and result.lapsed == 0 and result.failures == 1
    assert (await _claim_row(realdb, a.org_id)).resolved_at is None
    dns_mock.FAIL[0] = False

    dns_mock.RECORDS.clear()
    result = await svc.sweep_once(now=due)
    assert result.lapsed == 1
    row = await _claim_row(realdb, a.org_id)
    assert row.outcome == "lapsed" and row.resolution_reason == "domain_proof_gone"
    assert await _owner_mid(realdb, a.org_id) == owner_mid
    m = await _membership(realdb, owner, a.org_id)
    assert m.roles_held_at is None and m.roles_released_at is not None
    audit = await _last_audit(realdb, "a", "workspace.owner_claim_lapsed")
    assert audit.details["owner_roles_released"] is True


@pytest.mark.usefixtures("session_redis", "backed")
async def test_withdrawing_a_domain_backed_claim_releases_the_hold(realdb, monkeypatch):
    capture_outbox(monkeypatch)
    a = realdb.info("a")
    owner = a.users["cfo"]
    await _set_owner(realdb, a.org_id, owner)
    domain = realdb.email("a", "cfo").rsplit("@", 1)[1]
    assert (await _start(realdb)).status_code == 201
    _publish(domain, (await _claim_json(realdb))["domain_record_value"])
    assert (await _back_domain(realdb)).status_code == 200
    async with realdb.client(key="a", role="admin") as c:
        assert (await c.post(f"{URL}/withdraw")).status_code == 204
    assert (await _membership(realdb, owner, a.org_id)).roles_held_at is None


@pytest.mark.usefixtures("session_redis", "backed")
async def test_no_domain_backing_for_an_owner_on_a_public_mail_provider(realdb, monkeypatch):
    capture_outbox(monkeypatch)
    a = realdb.info("a")
    owner = a.users["cfo"]
    await _set_owner(realdb, a.org_id, owner)
    original = realdb.email("a", "cfo")
    public = f"owner-{uuid.uuid4().hex[:8]}@gmail.com"
    async with realdb.control_sessionmaker()() as s:
        await s.execute(update(User).where(User.id == owner).values(email=public))
        await s.commit()
    try:
        assert (await _start(realdb)).status_code == 201
        claim = await _claim_json(realdb)
        assert claim["owner_domain"] is None and claim["domain_record_value"] is None
        _publish(
            "gmail.com", f"feohledger-claim={(await _claim_row(realdb, a.org_id)).domain_token}"
        )
        r = await _back_domain(realdb)
        assert r.status_code == 409 and _code(r) == "owner_claim_domain_unavailable"
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(update(User).where(User.id == owner).values(email=original))
            await s.commit()


async def test_public_mail_domains_are_not_company_domains():
    from app.utils.public_mail_domains import email_domain, is_public_mail_domain

    assert is_public_mail_domain("gmail.com") and is_public_mail_domain("mail.yahoo.com")
    assert is_public_mail_domain(email_domain("Someone@Outlook.com"))
    assert not is_public_mail_domain("acme-example.com")
    assert is_public_mail_domain(None) and email_domain("no-at-sign") is None


# ---------------------------------------------------------------------------
# Admin backing
# ---------------------------------------------------------------------------


async def test_an_admin_backing_needs_a_majority_and_at_least_two():
    """``needed`` for ``n`` independent admins other than the owner."""

    def needed(n: int) -> int:
        return max(svc.MIN_ADMIN_BACKERS, n // 2 + 1)

    assert [needed(n) for n in range(1, 8)] == [2, 2, 2, 3, 3, 4, 4]
    # A lone admin can never back a claim: two people are needed.
    assert needed(1) > 1


@pytest.mark.usefixtures("session_redis", "backed")
async def test_independent_admins_cosign_a_claim_and_protect_its_backers(realdb, monkeypatch):
    sent = capture_outbox(monkeypatch)
    a = realdb.info("a")
    owner = a.users["cfo"]
    await _set_owner(realdb, a.org_id, owner)
    async with _grant(realdb, owner, a.org_id), _grant(realdb, a.users["ap_manager"], a.org_id):
        assert (await _start(realdb)).status_code == 201
        claim = await _claim_json(realdb, "ap_manager")
        # The claimant and ap_manager are the independent admins other than
        # the owner: two of two is the majority, and two people.
        assert (claim["cosign_signed"], claim["cosign_eligible"], claim["cosign_needed"]) == (
            1,
            2,
            2,
        )
        assert claim["can_cosign"] is True
        assert (await _claim_json(realdb, "admin"))["can_cosign"] is False
        # Neither the claimant, the owner nor a non-admin co-signs.
        for role in ("admin", "cfo", "ap_clerk"):
            r = await _cosign(realdb, role)
            assert r.status_code == 403 and _code(r) == "owner_claim_cosign_not_allowed", role
        async with realdb.client(key="a", role="ap_manager") as c:
            r = await c.post(f"{URL}/cosign", json={})
            assert r.status_code == 403 and _code(r) == "account_step_up_required"
        sent.clear()
        r = await _cosign(realdb, "ap_manager")
        assert r.status_code == 200, r.text
        body = r.json()["claim"]
        assert body["backing"] == "admins" and body["cancellable"] is False
        assert [b["user_id"] for b in body["cosigners"]] == [str(a.users["ap_manager"])]
        assert (await _cosign(realdb, "ap_manager")).status_code == 403
        cosigned = await _last_audit(realdb, "a", "workspace.owner_claim_cosigned")
        assert cosigned.details["signed"] == 2 and cosigned.details["step_up"] == ["password"]
        backed_row = await _last_audit(realdb, "a", "workspace.owner_claim_backed")
        assert backed_row.details["backing"] == "admins"
        # An admin backing holds nothing.
        assert (await _membership(realdb, owner, a.org_id)).roles_held_at is None
        (mail,) = [x for x in sent if x.to == realdb.email("a", "cfo")]
        assert "majority of the workspace's own admins" in mail.body_text

        # The owner, an admin still, cannot cancel, nor remove or demote a backer.
        r = await _cancel(realdb)
        assert r.status_code == 409 and _code(r) == "owner_claim_backed"
        async with realdb.client(key="a", role="cfo") as c:
            me = (await c.get("/api/auth/me")).json()
            assert me["owner_claim_backing"] == "admins"
            assert me["owner_claim_backers"] == [
                (await _user(realdb, a.users["ap_manager"])).full_name
            ]
            for target in (a.users["admin"], a.users["ap_manager"]):
                r = await c.patch(f"/api/admin/users/{target}", json={"is_active": False})
                assert r.status_code == 409 and _code(r) == "owner_claim_party_protected"
                r = await c.patch(f"/api/admin/users/{target}", json={"role_names": ["ap_clerk"]})
                assert r.status_code == 409 and _code(r) == "owner_claim_party_protected"
                r = await c.delete(f"/api/admin/users/{target}")
                assert r.status_code == 409 and _code(r) == "owner_claim_party_protected"
            r = await c.post(
                "/api/admin/users/bulk-delete",
                json={"user_ids": [str(a.users["ap_clerk"]), str(a.users["ap_manager"])]},
            )
            assert r.status_code == 409 and _code(r) == "owner_claim_party_protected"
            # Nor take over their account: its address and password are theirs.
            r = await c.patch(
                f"/api/admin/users/{a.users['admin']}",
                json={"email": f"moved-{uuid.uuid4().hex[:6]}@example.test"},
            )
            assert r.status_code == 409 and _code(r) == "owner_claim_party_protected"
            r = await c.post(f"/api/admin/users/{a.users['ap_manager']}/reset-password", json={})
            assert r.status_code == 409 and _code(r) == "owner_claim_party_protected"
            # Nor erase them (a data-subject erasure the owner runs).
            r = await c.post(
                "/api/privacy/erasure",
                json={
                    "subject_type": "user",
                    "identifier": realdb.email("a", "ap_manager"),
                    "confirm": True,
                },
            )
            assert r.status_code == 409 and _code(r) == "owner_claim_party_protected"
        assert (await _membership(realdb, a.users["ap_manager"], a.org_id)).is_active
        # A dispute has nothing left to decide.
        monkeypatch.setattr(settings, "platform_support_org_slug", realdb.info("b").slug)
        async with realdb.client(key="a", role="admin") as c:
            r = await c.post(
                "/api/organization/owner/dispute",
                json={"statement": "The business is ours, see attached.", **STEP_UP},
            )
            assert r.status_code == 409 and _code(r) == "ownership_dispute_claim_backed"


async def _user(realdb, user_id) -> User:
    async with realdb.control_sessionmaker()() as s:
        return await s.get(User, user_id)


# ---------------------------------------------------------------------------
# The IdP signal
# ---------------------------------------------------------------------------


@pytest.mark.plan("scale")
@pytest.mark.usefixtures("session_redis", "backed")
async def test_an_owner_the_workspaces_idp_deactivated_can_no_longer_cancel(realdb, monkeypatch):
    capture_outbox(monkeypatch)
    a = realdb.info("a")
    owner = a.users["cfo"]
    await _set_owner(realdb, a.org_id, owner)
    token = await _scim_token(realdb, "a")
    deactivate = {
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
        "Operations": [{"op": "replace", "path": "active", "value": False}],
    }
    # A SCIM token a dependent admin minted is not the workspace's own IdP.
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Organization)
            .where(Organization.id == a.org_id)
            .values(scim_token_minter_independent=False)
        )
        await s.commit()
    async with _scim_client(realdb, token) as c:
        r = await c.patch(f"/api/scim/v2/Users/{owner}", json=deactivate)
        assert r.status_code == 400 and r.json()["detail"]["scimType"] == "mutability"
    assert (await _membership(realdb, owner, a.org_id)).idp_deactivated_at is None

    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Organization)
            .where(Organization.id == a.org_id)
            .values(scim_token_minter_independent=True)
        )
        await s.commit()
    async with _scim_client(realdb, token) as c:
        r = await c.patch(f"/api/scim/v2/Users/{owner}", json=deactivate)
        assert r.status_code == 400 and r.json()["detail"]["scimType"] == "mutability"
    m = await _membership(realdb, owner, a.org_id)
    assert m.is_active and m.idp_deactivated_at is not None
    assert await _last_audit(realdb, "a", "workspace.owner_idp_departed") is not None

    assert (await _start(realdb)).status_code == 201
    async with realdb.client(key="a", role="cfo") as c:
        assert (await c.get("/api/auth/me")).json()["owner_claim_cancellable"] is False
    r = await _cancel(realdb)
    assert r.status_code == 409 and _code(r) == "owner_claim_owner_departed"
    assert (await _claim_json(realdb))["owner_departed"] is True

    # The IdP reactivating them gives the cancel back.
    async with _scim_client(realdb, token) as c:
        r = await c.patch(
            f"/api/scim/v2/Users/{owner}",
            json={
                "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
                "Operations": [{"op": "replace", "path": "active", "value": True}],
            },
        )
        assert r.status_code == 200, r.text
    assert (await _membership(realdb, owner, a.org_id)).idp_deactivated_at is None
    assert (await _cancel(realdb)).status_code == 204


# ---------------------------------------------------------------------------
# Ownership disputes
# ---------------------------------------------------------------------------


@pytest.fixture
def stored(monkeypatch):
    """Object storage in memory: what a dispute's documents are written to."""
    from app.services import storage

    objects: dict[str, tuple[bytes, str]] = {}

    async def put(key, content, content_type):
        objects[key] = (content, content_type)

    async def get(key):
        return objects[key]

    async def drop(key):
        objects.pop(key, None)

    monkeypatch.setattr(storage, "_put_object", put)
    monkeypatch.setattr(storage, "_get_object", get)
    monkeypatch.setattr(storage, "_delete_object", drop)
    return objects


DISPUTE_URL = "/api/organization/owner/dispute"
SUPPORT_URL = "/api/platform-support/ownership-disputes"
STATEMENT = "I run this business; the owner left in March. Our incorporation papers attached."


@pytest.mark.usefixtures("session_redis", "backed")
async def test_support_decides_an_ownership_dispute_in_the_app(realdb, monkeypatch, stored):
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    owner = a.users["cfo"]
    owner_mid = await _set_owner(realdb, a.org_id, owner)

    # With no support workspace configured, nobody can file.
    monkeypatch.setattr(settings, "platform_support_org_slug", "")
    async with realdb.client(key="a", role="admin") as c:
        state = (await c.get(DISPUTE_URL)).json()
        assert state["available"] is False and state["can_file"] is False
        r = await c.post(DISPUTE_URL, json={"statement": STATEMENT, **STEP_UP})
        assert r.status_code == 409 and _code(r) == "ownership_dispute_unavailable"
    monkeypatch.setattr(settings, "platform_support_org_slug", b.slug)

    # Only someone who could claim files; with the account step-up.
    async with realdb.client(key="a", role="ap_clerk") as c:
        r = await c.post(DISPUTE_URL, json={"statement": STATEMENT, **STEP_UP})
        assert r.status_code == 403
    async with realdb.client(key="a", role="cfo") as c:
        r = await c.post(DISPUTE_URL, json={"statement": STATEMENT, **STEP_UP})
        assert r.status_code == 403 and _code(r) == "ownership_dispute_not_allowed"
    async with realdb.client(key="a", role="admin") as c:
        r = await c.post(DISPUTE_URL, json={"statement": STATEMENT})
        assert r.status_code == 403 and _code(r) == "account_step_up_required"
        sent.clear()
        r = await c.post(DISPUTE_URL, json={"statement": STATEMENT, **STEP_UP})
        assert r.status_code == 201, r.text
        state = r.json()
        dispute = state["dispute"]
        assert dispute["status"] == "open" and dispute["statement"] == STATEMENT
        assert state["response_business_days"] == 5 and state["can_file"] is False
        r = await c.post(DISPUTE_URL, json={"statement": STATEMENT, **STEP_UP})
        assert r.status_code == 409 and _code(r) == "ownership_dispute_open"
        # Documents: the requester's, PDF / PNG / JPEG only, five at most.
        r = await c.post(
            f"{DISPUTE_URL}/documents",
            files={"file": ("notes.txt", b"plain", "text/plain")},
        )
        assert r.status_code == 415 and _code(r) == "ownership_dispute_document_type"
        r = await c.post(
            f"{DISPUTE_URL}/documents",
            files={"file": ("../../papers.pdf", b"%PDF-1.4 papers", "application/pdf")},
        )
        assert r.status_code == 201, r.text
        (doc,) = r.json()["dispute"]["documents"]
        assert "/" not in doc["filename"]
    (key,) = stored
    assert key.startswith(f"{a.org_id}/ownership-disputes/{dispute['id']}/")
    filed = await _last_audit(realdb, "a", "workspace.ownership_dispute_filed")
    assert filed.details["step_up"] == ["password"]
    assert await _last_audit(realdb, "a", "workspace.ownership_dispute_document_added")
    (to_owner,) = [x for x in sent if x.to == realdb.email("a", "cfo")]
    assert "FeohLedger support" in to_owner.body_text
    # The owner sees that a dispute runs, not what it says.
    async with realdb.client(key="a", role="cfo") as c:
        seen = (await c.get(DISPUTE_URL)).json()["dispute"]
        assert seen["status"] == "open" and seen["statement"] is None and seen["documents"] == []

    # Support: an admin of the support workspace, signed in there.
    async with realdb.client(key="a", role="admin") as c:
        r = await c.get(SUPPORT_URL)
        assert r.status_code == 403 and _code(r) == "platform_support_only"
        assert (await c.get("/api/auth/me")).json()["is_platform_support"] is False
    async with realdb.client(key="b", role="cfo") as c:
        assert (await c.get(SUPPORT_URL)).status_code == 403
    async with realdb.client(key="b", role="admin") as c:
        assert (await c.get("/api/auth/me")).json()["is_platform_support"] is True
        listing = (await c.get(SUPPORT_URL, params={"status": "open"})).json()["items"]
        (row,) = [x for x in listing if x["id"] == dispute["id"]]
        assert row["statement"] == STATEMENT and row["organization_slug"] == a.slug
        assert row["owner_email"] == realdb.email("a", "cfo")
        r = await c.get(f"{SUPPORT_URL}/{dispute['id']}/documents/{doc['id']}")
        assert r.status_code == 200 and r.content == b"%PDF-1.4 papers"
        viewed = await _last_audit(realdb, "a", "workspace.ownership_dispute_document_viewed")
        assert viewed.actor_id == b.users["admin"]
        assert r.headers["content-disposition"].startswith("attachment")
        r = await c.get(f"{SUPPORT_URL}/{dispute['id']}/documents/{uuid.uuid4()}")
        assert r.status_code == 404
        r = await c.post(
            f"{SUPPORT_URL}/{dispute['id']}/decide",
            json={"decision": "grant", "note": "Incorporation papers name the requester."},
        )
        assert r.status_code == 403 and _code(r) == "account_step_up_required"
        sent.clear()
        r = await c.post(
            f"{SUPPORT_URL}/{dispute['id']}/decide",
            json={
                "decision": "grant",
                "note": "Incorporation papers name the requester.",
                **STEP_UP,
            },
        )
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "granted"
        r = await c.post(
            f"{SUPPORT_URL}/{dispute['id']}/decide",
            json={"decision": "deny", "note": "A second decision.", **STEP_UP},
        )
        assert r.status_code == 409 and _code(r) == "ownership_dispute_decided"

    assert await _owner_mid(realdb, a.org_id) == await _mid(realdb, a.users["admin"], a.org_id)
    assert await _owner_mid(realdb, a.org_id) != owner_mid
    decided = await _last_audit(realdb, "a", "workspace.ownership_dispute_decided")
    assert decided.actor_id == b.users["admin"] and decided.details["decision"] == "grant"
    assert decided.details["step_up"] == ["password"]
    moved = await _last_audit(realdb, "a", "workspace.owner_set_by_support")
    assert moved.details["to_user_id"] == str(a.users["admin"])
    told = {x.to for x in sent}
    assert {realdb.email("a", "admin"), realdb.email("a", "cfo")} <= told
    # The requester's own dispute is in their data-subject export (Art. 15):
    # the statement, the outcome and support's reason, and the documents' names.
    async with realdb.client(key="a", role="admin") as c:
        r = await c.post(
            "/api/privacy/dsar",
            json={"subject_type": "user", "identifier": realdb.email("a", "admin")},
        )
        assert r.status_code == 200, r.text
        (exported,) = r.json()["data"]["ownership_disputes"]
        assert exported["statement"] == STATEMENT and exported["status"] == "granted"
        assert [d["filename"] for d in exported["documents"]] == [doc["filename"]]
        assert r.json()["record_counts"]["ownership_disputes"] == 1


@pytest.mark.usefixtures("session_redis", "backed")
async def test_support_denies_and_the_requester_withdraws(realdb, monkeypatch, stored):
    capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    owner_mid = await _set_owner(realdb, a.org_id, a.users["cfo"])
    monkeypatch.setattr(settings, "platform_support_org_slug", b.slug)
    async with realdb.client(key="a", role="admin") as c:
        dispute = (await c.post(DISPUTE_URL, json={"statement": STATEMENT, **STEP_UP})).json()[
            "dispute"
        ]
    async with realdb.client(key="b", role="admin") as c:
        r = await c.post(
            f"{SUPPORT_URL}/{dispute['id']}/decide",
            json={"decision": "deny", "note": "The owner answered and showed control.", **STEP_UP},
        )
        assert r.status_code == 200 and r.json()["status"] == "denied"
    assert await _owner_mid(realdb, a.org_id) == owner_mid
    async with realdb.client(key="a", role="admin") as c:
        state = (await c.get(DISPUTE_URL)).json()
        assert state["dispute"]["status"] == "denied"
        assert state["dispute"]["decision_note"] == "The owner answered and showed control."
        # A new one can be filed, and withdrawn by its requester alone.
        assert state["can_file"] is True
        assert (
            await c.post(DISPUTE_URL, json={"statement": STATEMENT, **STEP_UP})
        ).status_code == 201
    async with _grant(realdb, a.users["ap_manager"], a.org_id):
        async with realdb.client(key="a", role="ap_manager") as c:
            r = await c.post(f"{DISPUTE_URL}/withdraw")
            assert r.status_code == 403
    async with realdb.client(key="a", role="admin") as c:
        r = await c.post(f"{DISPUTE_URL}/withdraw")
        assert r.status_code == 200 and r.json()["dispute"]["status"] == "withdrawn"
    assert await _last_audit(realdb, "a", "workspace.ownership_dispute_withdrawn")


@pytest.mark.usefixtures("session_redis", "backed")
async def test_a_transfer_closes_an_open_dispute(realdb, monkeypatch, stored):
    capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    await _set_owner(realdb, a.org_id, a.users["cfo"])
    monkeypatch.setattr(settings, "platform_support_org_slug", b.slug)
    async with realdb.client(key="a", role="admin") as c:
        assert (
            await c.post(DISPUTE_URL, json={"statement": STATEMENT, **STEP_UP})
        ).status_code == 201
    async with realdb.client(key="a", role="cfo") as c:
        r = await c.post(
            "/api/organization/owner/transfer",
            json={"user_id": str(a.users["ap_manager"]), **STEP_UP},
        )
        assert r.status_code == 200, r.text
    async with realdb.control_sessionmaker()() as s:
        row = (
            await s.execute(
                select(OwnershipDispute).where(OwnershipDispute.organization_id == a.org_id)
            )
        ).scalar_one()
    assert row.status == "closed" and row.decision_note == "transferred"


async def test_the_stated_response_time_counts_business_days():
    from datetime import UTC, datetime

    from app.services.ownership_disputes import respond_by

    friday = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)
    assert respond_by(friday) == datetime(2026, 12, 18, 9, 0, tzinfo=UTC)
    monday = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
    assert respond_by(monday) == datetime(2026, 12, 14, 9, 0, tzinfo=UTC)


# ---------------------------------------------------------------------------
# Review hardening: stale claims are not backed, a backing must still stand
# when it completes, and support never decides its own case.
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("session_redis", "backed")
async def test_a_claim_over_a_former_owner_cannot_be_backed(realdb, monkeypatch):
    capture_outbox(monkeypatch)
    a = realdb.info("a")
    await _set_owner(realdb, a.org_id, a.users["cfo"])
    domain = realdb.email("a", "cfo").rsplit("@", 1)[1]
    assert (await _start(realdb)).status_code == 201
    _publish(domain, (await _claim_json(realdb))["domain_record_value"])
    # The owner changes (here behind the API's back, as a handover or the
    # operator would): the claim is dead and must not hold the new owner.
    new_owner = a.users["ap_clerk"]
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(User)
            .where(User.id == new_owner)
            .values(email=f"clerk-{uuid.uuid4().hex[:6]}@{domain}")
        )
        await s.commit()
    await _set_owner(realdb, a.org_id, new_owner)
    try:
        r = await _back_domain(realdb)
        assert r.status_code == 404 and _code(r) == "owner_claim_none"
        assert (await _membership(realdb, new_owner, a.org_id)).roles_held_at is None
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(User).where(User.id == new_owner).values(email=realdb.email("a", "ap_clerk"))
            )
            await s.commit()


@pytest.mark.usefixtures("session_redis", "backed")
async def test_an_admin_backing_that_no_longer_stands_lapses_at_completion(realdb, monkeypatch):
    capture_outbox(monkeypatch)
    a = realdb.info("a")
    owner_mid = await _set_owner(realdb, a.org_id, a.users["cfo"])
    async with _grant(realdb, a.users["ap_manager"], a.org_id):
        assert (await _start(realdb)).status_code == 201
        assert (await _cosign(realdb, "ap_manager")).status_code == 200
    # The co-signer is no longer an admin: one person and a stale signature
    # are not a backing.
    row = await _claim_row(realdb, a.org_id)
    result = await svc.sweep_once(now=row.completes_at + timedelta(seconds=1))
    assert result.lapsed == 1 and result.claimed == 0
    row = await _claim_row(realdb, a.org_id)
    assert row.resolution_reason == "backing_lost"
    assert await _owner_mid(realdb, a.org_id) == owner_mid


@pytest.mark.usefixtures("session_redis", "backed")
async def test_support_never_decides_its_own_case_nor_for_a_former_admin(
    realdb, monkeypatch, stored
):
    capture_outbox(monkeypatch)
    a = realdb.info("a")
    await _set_owner(realdb, a.org_id, a.users["cfo"])
    # The support workspace is `a` itself: its admin is support and requester.
    monkeypatch.setattr(settings, "platform_support_org_slug", a.slug)
    async with realdb.client(key="a", role="admin") as c:
        dispute = (await c.post(DISPUTE_URL, json={"statement": STATEMENT, **STEP_UP})).json()[
            "dispute"
        ]
        r = await c.post(
            f"{SUPPORT_URL}/{dispute['id']}/decide",
            json={"decision": "grant", "note": "Granting my own request.", **STEP_UP},
        )
        assert r.status_code == 403 and _code(r) == "ownership_dispute_conflict"
        assert (await c.post(f"{DISPUTE_URL}/withdraw")).status_code == 200

    # A requester who is no longer one of the workspace's own admins is not
    # made owner.
    b = realdb.info("b")
    monkeypatch.setattr(settings, "platform_support_org_slug", b.slug)
    async with _grant(realdb, a.users["ap_manager"], a.org_id):
        async with realdb.client(key="a", role="ap_manager") as c:
            r = await c.post(DISPUTE_URL, json={"statement": STATEMENT, **STEP_UP})
            assert r.status_code == 201, r.text
            dispute = r.json()["dispute"]
    async with realdb.client(key="b", role="admin") as c:
        r = await c.post(
            f"{SUPPORT_URL}/{dispute['id']}/decide",
            json={"decision": "grant", "note": "Papers name the requester.", **STEP_UP},
        )
        assert r.status_code == 409 and _code(r) == "ownership_dispute_stale"
    assert await _owner_mid(realdb, a.org_id) == await _mid(realdb, a.users["cfo"], a.org_id)
