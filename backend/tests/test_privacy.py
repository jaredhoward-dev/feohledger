"""GDPR / CCPA privacy endpoints — /api/privacy DSAR export + erasure.

Covers (against real Postgres via the ``realdb`` fixture):
  * DSAR bundle assembles the subject's PII + related rows (user / vendor_user /
    vendor_contact).
  * Banking fields are MASKED by default (#423); the unmasked variant needs
    `include_banking` + a justification + the `vendor.bank_change.approve`
    permission, and writes its own `privacy.dsar_export.unmasked` audit row.
  * The export returns DATA, not counts, for audit / notification activity, and
    reaches passkey metadata and the stored-document manifest (#424).
  * Erasure deletes the subject's passkey rows and revokes their live sessions
    through the existing `revoke_user_sessions` (#424).

The storage leg's retain/delete split has its own file,
``tests/test_privacy_documents.py``.
  * Erasure redacts every PII field, leaves Invoice/Payment money fields and the
    append-only audit_log untouched, and is idempotent.
  * Tenant isolation — a subject in tenant A is neither exported nor erased when
    acting as tenant B.
  * The request itself is audited + recorded PII-free in data_subject_requests.

RBAC (admin-only) is also enforced by test_rbac.py's coverage gate; here we add a
direct non-admin 403 check on the DSAR route.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.data_subject_request import DataSubjectRequest
from app.models.invoice import Invoice, InvoiceStatus
from app.models.payment import Payment
from app.models.vendor import Vendor
from app.models.vendor_user import VendorUser
from app.models.workflow import AuditLog
from app.utils.passwords import pwd_context
from tests.members import add_member
from tests.test_privacy_record_counts import counted_sections_of

# ---------------------------------------------------------------------------
# Helpers — seed a vendor (+ portal user, invoice, payment) in a tenant.
# ---------------------------------------------------------------------------


async def _seed_vendor_with_records(tenant_mk, org_id, *, with_portal=True):
    """Create a vendor with contact PII, one invoice, one payment, and
    (optionally) a portal user. Returns (vendor_id, vendor_user_id, invoice_id)."""
    vendor_id = uuid.uuid4()
    invoice_id = uuid.uuid4()
    vendor_user_id = uuid.uuid4()
    async with tenant_mk() as s:
        s.add(
            Vendor(
                id=vendor_id,
                organization_id=org_id,
                name="Acme Supplies Ltd",
                code="V-001",
                email="contact@acmesupplies.test",
                phone="+1-555-0100",
                address="123 Market St, Springfield",
                tax_id="12-3456789",
                bank_details={"account": "000111222", "routing": "021000021"},
                beneficial_owner_data={"owner": "Jane Doe"},
                status="active",
            )
        )
        s.add(
            Invoice(
                id=invoice_id,
                correlation_id=uuid.uuid4(),
                organization_id=org_id,
                invoice_number="INV-9001",
                vendor_name="Acme Supplies Ltd",
                vendor_id=vendor_id,
                amount=Decimal("4200.50"),
                currency="USD",
                status=InvoiceStatus.approved,
            )
        )
        await s.flush()  # ensure the invoice exists before its FK-dependent rows
        s.add(
            Payment(
                id=uuid.uuid4(),
                invoice_id=invoice_id,
                amount=Decimal("4200.50"),
                method="ach",
                status="completed",
            )
        )
        if with_portal:
            s.add(
                VendorUser(
                    id=vendor_user_id,
                    vendor_id=vendor_id,
                    email="portal@acmesupplies.test",
                    full_name="Portal Person",
                    hashed_password=pwd_context.hash("Passw0rd!xyz"),
                    is_active=True,
                )
            )
        await s.commit()
    return vendor_id, vendor_user_id, invoice_id


async def _membership_settings(session, user_id, column: str):
    """One per-membership setting of a sole-membership account (the push
    devices, preferences and out-of-office moved off ``users``, migration 0178)."""
    from app.models.membership import Membership

    return (
        await session.execute(
            select(getattr(Membership, column)).where(Membership.user_id == user_id)
        )
    ).scalar_one()


def _assert_record_counts_cover(body: dict) -> None:
    """``record_counts`` names every countable section of the bundle, exactly.

    A section a builder gains without joining ``DSAR_COUNTED_SECTIONS`` would
    be missing from the admin page's summary; this is where that fails.
    """
    from app.services.privacy_export import DSAR_COUNTED_SECTIONS

    data = body["data"]
    sections = counted_sections_of(data)
    assert sections <= set(DSAR_COUNTED_SECTIONS), sections - set(DSAR_COUNTED_SECTIONS)
    assert set(body["record_counts"]) == sections
    for key, count in body["record_counts"].items():
        value = data[key]
        assert count == (len(value) if isinstance(value, list) else value["total"])


# ---------------------------------------------------------------------------
# DSAR export
# ---------------------------------------------------------------------------


async def test_dsar_user_bundle(realdb):
    """DSAR for a control-plane User returns their PII + roles + activity."""
    users = realdb.info("a").users
    # Seed an audit row authored by the admin so activity count > 0.
    tenant_mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    async with tenant_mk() as s:
        s.add(
            AuditLog(
                correlation_id=uuid.uuid4(),
                organization_id=org_id,
                actor_id=users["admin"],
                action="invoice.approved",
                entity_type="invoice",
                entity_id=uuid.uuid4(),
            )
        )
        await s.commit()

    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/privacy/dsar",
            json={"subject_type": "user", "identifier": realdb.email("a")},
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["subject_type"] == "user"
    assert body["data"]["profile"]["email"] == realdb.email("a")
    assert "admin" in body["data"]["roles"]
    assert body["data"]["activity"]["audit_actions_authored"] >= 1
    _assert_record_counts_cover(body)
    assert body["record_counts"]["audit_events"] >= 1
    assert body["record_counts"]["roles"] >= 1


async def test_dsar_user_bundle_includes_device_registrations_and_locale(realdb):
    """Every personal column on ``users`` reaches the export.

    ``device_tokens`` (one push registration per platform) and ``locale`` are
    the subject's own data; the bundle stopped at ``notification_prefs`` and
    silently omitted both.
    """
    from app.models.user import User

    ctrl_mk = realdb.control_sessionmaker()
    org_id = realdb.info("a").org_id
    target_id = uuid.uuid4()
    target_email = f"dsar-device-{target_id}@{realdb.info('a').slug}.test"
    async with ctrl_mk() as s:
        s.add(
            User(
                id=target_id,
                email=target_email,
                full_name="Device Holder",
                hashed_password="x",
                is_active=True,
                organization_id=org_id,
                must_change_password=False,
                locale="fr",
            )
        )
        await s.flush()
        await add_member(
            s,
            await s.get(User, target_id),
            device_tokens={
                "android": {"token": "fcm-secret-handle", "updated_at": "2026-02-03T04:05:06"}
            },
        )
        await s.commit()
    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.post(
                "/api/privacy/dsar", json={"subject_type": "user", "identifier": target_email}
            )
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        # The email language is the ACCOUNT's, one for every workspace the
        # person belongs to: it is in their own export, not a workspace's
        # (decisions §730; `test_privacy_two_workspaces.py`).
        assert "locale" not in data["profile"]
        devices = data["push_devices"]
        assert [d["platform"] for d in devices] == ["android"]
        assert devices[0]["registered_at"] == "2026-02-03T04:05:06"
        # Like a passkey's credential id, the raw token is a handle to the
        # device, not information the subject needs to recognise the entry.
        assert "fcm-secret-handle" not in resp.text
    finally:
        async with ctrl_mk() as s:
            await s.execute(User.__table__.delete().where(User.id == target_id))
            await s.commit()


async def test_dsar_vendor_contact_bundle(realdb):
    """DSAR for a vendor_contact returns vendor PII + related invoices/payments."""
    tenant_mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id, _, invoice_id = await _seed_vendor_with_records(tenant_mk, org_id)

    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/privacy/dsar",
            json={"subject_type": "vendor_contact", "identifier": str(vendor_id)},
        )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["vendor"]["tax_id"] == "12-3456789"
    # Issue #423: banking is MASKED unless the caller deliberately opts in.
    # `account` / `routing` are not in the display allowlist, so the allowlist
    # masks them — which is exactly the fail-closed direction the fix wanted.
    assert data["vendor"]["banking_disclosure"] == "masked"
    assert data["vendor"]["bank_details"]["account"] == "****1222"
    assert data["vendor"]["bank_details"]["_masked"] is True
    assert "000111222" not in resp.text
    # Capped sections since §369: `{total, returned, truncated, items}`.
    assert data["related_invoices"]["total"] == 1
    assert data["related_invoices"]["truncated"] is False
    assert data["related_invoices"]["items"][0]["amount"] == "4200.50"  # Decimal-as-string
    assert data["related_payments"]["total"] == 1
    assert len(data["related_payments"]["items"]) == 1
    # A subject this small is whole inline, and the response says so.
    assert resp.json()["complete"] is True
    assert resp.json()["truncated_sections"] == []
    assert data["counts"]["portal_users"] == 1
    _assert_record_counts_cover(resp.json())
    assert resp.json()["record_counts"]["related_invoices"] == 1
    assert resp.json()["record_counts"]["portal_users"] == 1


async def test_dsar_records_request_and_audits(realdb):
    """The DSAR request is recorded PII-free + writes a privacy.dsar_export audit
    row carrying only the subject UUID + type."""
    tenant_mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id, _, _ = await _seed_vendor_with_records(tenant_mk, org_id)

    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/privacy/dsar",
            json={"subject_type": "vendor_contact", "identifier": str(vendor_id)},
        )
    assert resp.status_code == 200

    async with tenant_mk() as s:
        reqs = (
            (
                await s.execute(
                    select(DataSubjectRequest).where(DataSubjectRequest.organization_id == org_id)
                )
            )
            .scalars()
            .all()
        )
        assert len(reqs) == 1
        assert reqs[0].request_type == "dsar_export"
        assert reqs[0].subject_id == vendor_id
        # PII-free: the email / tax_id never landed in the request row.
        assert "acmesupplies" not in (reqs[0].note or "")

        audit = (
            (await s.execute(select(AuditLog).where(AuditLog.action == "privacy.dsar_export")))
            .scalars()
            .all()
        )
        assert len(audit) == 1
        details = audit[0].details
        assert details["subject_id"] == str(vendor_id)
        # No raw PII in the audit details.
        assert "tax_id" not in str(details)
        assert "acmesupplies" not in str(details)


async def test_dsar_vendor_user_bundle(realdb):
    """DSAR for a vendor_user (supplier-portal login) returns their profile PII,
    resolved by email and scoped to the tenant."""
    tenant_mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    _, vendor_user_id, _ = await _seed_vendor_with_records(tenant_mk, org_id)
    # Their own trail rows — the Privacy Policy acknowledgement (with the IP the
    # portal recorded) and a sign-in — plus two that are NOT theirs: a failed
    # sign-in against their address (no actor) and an admin's row about them.
    async with tenant_mk() as s:
        s.add_all(
            [
                AuditLog(
                    organization_id=org_id,
                    actor_id=vendor_user_id,
                    action="portal.legal.accepted",
                    entity_type="vendor_user",
                    entity_id=vendor_user_id,
                    details={"ip": "203.0.113.7", "source": "set_password"},
                ),
                AuditLog(
                    organization_id=org_id,
                    actor_id=vendor_user_id,
                    action="portal.login.success",
                    entity_type="vendor_user",
                    entity_id=vendor_user_id,
                    details={"ip": "203.0.113.8", "method": "password"},
                ),
                AuditLog(
                    organization_id=org_id,
                    actor_id=None,
                    action="portal.login.failure",
                    entity_type="vendor_user",
                    entity_id=vendor_user_id,
                    details={"ip": "198.51.100.9", "reason": "bad_password"},
                ),
                AuditLog(
                    organization_id=org_id,
                    actor_id=realdb.info("a").users["admin"],
                    action="vendor_user.deactivated",
                    entity_type="vendor_user",
                    entity_id=vendor_user_id,
                    details={"by": "someone else"},
                ),
            ]
        )
        await s.commit()

    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/privacy/dsar",
            json={"subject_type": "vendor_user", "identifier": "portal@acmesupplies.test"},
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["subject_type"] == "vendor_user"
    assert body["subject_id"] == str(vendor_user_id)
    assert body["data"]["profile"]["email"] == "portal@acmesupplies.test"
    assert body["data"]["profile"]["full_name"] == "Portal Person"
    _assert_record_counts_cover(body)

    events = body["data"]["audit_events"]["items"]
    by_action = {e["action"]: e for e in events}
    assert set(by_action) == {"portal.legal.accepted", "portal.login.success"}
    assert by_action["portal.legal.accepted"]["ip"] == "203.0.113.7"
    assert by_action["portal.login.success"]["ip"] == "203.0.113.8"
    # Only the subject's own IP, never the rest of `details`.
    assert "details" not in by_action["portal.legal.accepted"]
    assert "198.51.100.9" not in resp.text
    assert body["record_counts"]["audit_events"] == 2


async def test_dsar_unknown_subject_404(realdb):
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/privacy/dsar",
            json={"subject_type": "user", "identifier": "nobody@nowhere.test"},
        )
    assert resp.status_code == 404


async def test_dsar_non_admin_forbidden(realdb):
    """A non-admin (ap_clerk) is denied — the privacy surface is admin-only."""
    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.post(
            "/api/privacy/dsar",
            json={"subject_type": "user", "identifier": realdb.email("a")},
        )
    assert resp.status_code == 403


# ---------------------------------------------------------------------------
# Erasure
# ---------------------------------------------------------------------------


async def test_erasure_redacts_vendor_contact_preserves_money(realdb):
    """Erasing a vendor_contact redacts every contact PII field but leaves the
    invoice/payment amounts + statuses and the audit_log untouched."""
    tenant_mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id, vendor_user_id, invoice_id = await _seed_vendor_with_records(tenant_mk, org_id)

    # Snapshot the audit_log count + the invoice amount before erasure.
    async with tenant_mk() as s:
        audit_before = (
            (await s.execute(select(AuditLog).where(AuditLog.organization_id == org_id)))
            .scalars()
            .all()
        )
        audit_count_before = len(audit_before)
        inv_amount_before = (
            await s.execute(select(Invoice.amount).where(Invoice.id == invoice_id))
        ).scalar_one()

    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/privacy/erasure",
            json={
                "subject_type": "vendor_contact",
                "identifier": str(vendor_id),
                "confirm": True,
                "note": "GDPR request #42",
            },
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "completed"
    assert body["fields_redacted"] == 6

    async with tenant_mk() as s:
        vendor = await s.get(Vendor, vendor_id)
        # Every contact PII field redacted.
        assert vendor.email is None
        assert vendor.phone is None
        assert vendor.address is None
        assert vendor.tax_id is None
        assert vendor.bank_details is None
        assert vendor.beneficial_owner_data is None
        # Legal payee preserved (load-bearing on the invoice money trail).
        assert vendor.name == "Acme Supplies Ltd"

        # Portal user redacted too.
        vu = await s.get(VendorUser, vendor_user_id)
        assert vu.full_name == "[redacted]"
        assert vu.email.endswith("@redacted.invalid")
        assert vu.is_active is False
        # The mark the readers key on (decisions §839).
        assert vu.erased_at is not None

        # MONEY TRAIL UNTOUCHED.
        inv = await s.get(Invoice, invoice_id)
        assert inv.amount == inv_amount_before
        assert inv.vendor_name == "Acme Supplies Ltd"
        assert str(inv.status) in ("approved", "InvoiceStatus.approved")
        pay_amount = (
            await s.execute(select(Payment.amount).where(Payment.invoice_id == invoice_id))
        ).scalar_one()
        assert pay_amount == Decimal("4200.50")

        # AUDIT LOG: append-only — the prior rows are intact, and a NEW
        # privacy.erasure row was added (count strictly increased).
        audit_after = (
            (await s.execute(select(AuditLog).where(AuditLog.organization_id == org_id)))
            .scalars()
            .all()
        )
        assert len(audit_after) == audit_count_before + 1
        assert any(a.action == "privacy.erasure" for a in audit_after)


async def test_erasure_user_redacts_pii(realdb):
    """Erasing a control-plane user redacts email/full_name/sso + deactivates."""
    ctrl_mk = realdb.control_sessionmaker()
    org_id = realdb.info("a").org_id

    # Add a fresh disposable user to erase (don't nuke the seeded admin).
    from app.models.user import User

    target_id = uuid.uuid4()
    # Slug-derived so two concurrent pytest processes (each on its own realdb
    # slot) can't collide on the control-plane unique email.
    target_email = f"erase-me-{target_id}@{realdb.info('a').slug}.test"
    async with ctrl_mk() as s:
        s.add(
            User(
                id=target_id,
                email=target_email,
                full_name="Erase Me",
                hashed_password="x",
                sso_provider="okta",
                sso_provider_id="okta|123",
                is_active=True,
                organization_id=org_id,
                must_change_password=False,
                locale="de",
            )
        )
        await s.flush()
        # A registered phone: a push token is a persistent identifier
        # of the subject's own device (Art. 4(1) "online identifier").
        await add_member(
            s,
            await s.get(User, target_id),
            device_tokens={
                "ios": {"token": "fcm-token-of-erase-me", "updated_at": "2026-01-01T00:00:00"}
            },
        )
        await s.commit()

    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.post(
                "/api/privacy/erasure",
                json={
                    "subject_type": "user",
                    "identifier": target_email,
                    "confirm": True,
                },
            )
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "completed"

        async with ctrl_mk() as s:
            u = await s.get(User, target_id)
            assert u.full_name == "[redacted]"
            assert u.email.endswith("@redacted.invalid")
            assert u.sso_provider is None
            assert u.sso_provider_id is None
            assert u.is_active is False
            assert u.hashed_password is None
            # The device identifier goes too — nothing in the money trail
            # needs it, and a future push sender must never reach the erased
            # person's phone. Locale is a preference of a person who is gone.
            assert await _membership_settings(s, target_id, "device_tokens") == {}
            assert u.locale is None
            # Identity preserved for the audit/financial link.
            assert u.organization_id == org_id
    finally:
        from app.models.user import User as U

        async with ctrl_mk() as s:
            await s.execute(U.__table__.delete().where(U.id == target_id))
            await s.commit()


async def test_erasure_rerun_reaches_a_device_registration_left_by_an_older_erasure(realdb):
    """A user tombstoned before ``device_tokens`` was covered still holds the
    registration. Asking again must remove it, not answer ``noop``."""
    from app.models.user import User

    ctrl_mk = realdb.control_sessionmaker()
    org_id = realdb.info("a").org_id
    target_id = uuid.uuid4()
    tombstone = f"erased+{target_id}@redacted.invalid"
    async with ctrl_mk() as s:
        s.add(
            User(
                id=target_id,
                email=tombstone,
                full_name="[redacted]",
                is_active=False,
                erased_at=datetime.now(UTC),
                organization_id=org_id,
                must_change_password=False,
            )
        )
        await s.flush()
        await add_member(
            s,
            await s.get(User, target_id),
            device_tokens={"ios": {"token": "left-behind", "updated_at": "2026-01-01"}},
        )
        await s.commit()
    try:
        async with realdb.client(key="a", role="admin") as c:
            first = await c.post(
                "/api/privacy/erasure",
                json={"subject_type": "user", "identifier": tombstone, "confirm": True},
            )
            again = await c.post(
                "/api/privacy/erasure",
                json={"subject_type": "user", "identifier": tombstone, "confirm": True},
            )
        assert first.status_code == 200, first.text
        assert first.json()["status"] == "completed"
        assert again.json()["status"] == "noop"
        async with ctrl_mk() as s:
            assert await _membership_settings(s, target_id, "device_tokens") == {}
    finally:
        async with ctrl_mk() as s:
            await s.execute(User.__table__.delete().where(User.id == target_id))
            await s.commit()


async def test_erasure_is_idempotent(realdb):
    """Re-running erasure on an already-erased subject is a safe noop."""
    tenant_mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id, _, _ = await _seed_vendor_with_records(tenant_mk, org_id, with_portal=False)

    async with realdb.client(key="a", role="admin") as c:
        first = await c.post(
            "/api/privacy/erasure",
            json={"subject_type": "vendor_contact", "identifier": str(vendor_id), "confirm": True},
        )
        second = await c.post(
            "/api/privacy/erasure",
            json={"subject_type": "vendor_contact", "identifier": str(vendor_id), "confirm": True},
        )
    assert first.status_code == 200
    assert first.json()["status"] == "completed"
    assert second.status_code == 200
    assert second.json()["status"] == "noop"
    assert second.json()["already_erased"] is True


async def test_erasure_vendor_user_redacts_pii_and_idempotent(realdb):
    """Erasing a vendor_user redacts email/full_name, nulls the credential +
    MFA secret, deactivates — and a re-run is a safe noop."""
    tenant_mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    _, vendor_user_id, _ = await _seed_vendor_with_records(tenant_mk, org_id)

    async with realdb.client(key="a", role="admin") as c:
        first = await c.post(
            "/api/privacy/erasure",
            json={
                "subject_type": "vendor_user",
                "identifier": "portal@acmesupplies.test",
                "confirm": True,
            },
        )
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "completed"

    async with tenant_mk() as s:
        vu = await s.get(VendorUser, vendor_user_id)
        assert vu.full_name == "[redacted]"
        assert vu.email.endswith("@redacted.invalid")
        assert vu.hashed_password is None
        assert vu.mfa_secret is None
        assert vu.is_active is False
        assert vu.erased_at is not None

    # Re-running by the (now tombstoned) email no longer resolves — the subject
    # has been erased — so a second attempt is a clean 404, not a re-redaction.
    async with realdb.client(key="a", role="admin") as c:
        second = await c.post(
            "/api/privacy/erasure",
            json={
                "subject_type": "vendor_user",
                "identifier": "portal@acmesupplies.test",
                "confirm": True,
            },
        )
    assert second.status_code == 404


async def test_erasure_vendor_user_tenant_isolation(realdb):
    """A vendor_user in tenant A is NOT erasable when acting as tenant B — the
    tenant-A portal login stays intact."""
    tenant_mk_a = realdb.sessionmaker("a")
    org_a = realdb.info("a").org_id
    _, vendor_user_id, _ = await _seed_vendor_with_records(tenant_mk_a, org_a)

    async with realdb.client(key="b", role="admin") as c:
        resp = await c.post(
            "/api/privacy/erasure",
            json={
                "subject_type": "vendor_user",
                "identifier": "portal@acmesupplies.test",
                "confirm": True,
            },
        )
    assert resp.status_code == 404

    async with tenant_mk_a() as s:
        vu = await s.get(VendorUser, vendor_user_id)
        assert vu.email == "portal@acmesupplies.test"
        assert vu.full_name == "Portal Person"
        assert vu.is_active is True


async def test_erasure_requires_confirm(realdb):
    tenant_mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id, _, _ = await _seed_vendor_with_records(tenant_mk, org_id, with_portal=False)
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/privacy/erasure",
            json={"subject_type": "vendor_contact", "identifier": str(vendor_id), "confirm": False},
        )
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# Tenant isolation
# ---------------------------------------------------------------------------


async def test_dsar_tenant_isolation(realdb):
    """A vendor in tenant A is NOT exportable when acting as tenant B."""
    tenant_mk_a = realdb.sessionmaker("a")
    org_a = realdb.info("a").org_id
    vendor_id, _, _ = await _seed_vendor_with_records(tenant_mk_a, org_a, with_portal=False)

    # Acting as tenant B, the tenant-A vendor id must resolve to nothing.
    async with realdb.client(key="b", role="admin") as c:
        resp = await c.post(
            "/api/privacy/dsar",
            json={"subject_type": "vendor_contact", "identifier": str(vendor_id)},
        )
    assert resp.status_code == 404


async def test_erasure_tenant_isolation(realdb):
    """A vendor in tenant A is NOT erasable when acting as tenant B — the
    tenant-A row stays fully intact."""
    tenant_mk_a = realdb.sessionmaker("a")
    org_a = realdb.info("a").org_id
    vendor_id, _, _ = await _seed_vendor_with_records(tenant_mk_a, org_a, with_portal=False)

    async with realdb.client(key="b", role="admin") as c:
        resp = await c.post(
            "/api/privacy/erasure",
            json={"subject_type": "vendor_contact", "identifier": str(vendor_id), "confirm": True},
        )
    assert resp.status_code == 404

    # Tenant A's vendor PII is untouched.
    async with tenant_mk_a() as s:
        vendor = await s.get(Vendor, vendor_id)
        assert vendor.email == "contact@acmesupplies.test"
        assert vendor.tax_id == "12-3456789"


async def test_dsar_user_cross_org_not_resolved(realdb):
    """A user belonging to org A is not exportable when acting as tenant B —
    resolve_subject_id filters by organization_id."""
    # Tenant B admin asks for tenant A's admin email.
    async with realdb.client(key="b", role="admin") as c:
        resp = await c.post(
            "/api/privacy/dsar",
            json={"subject_type": "user", "identifier": realdb.email("a")},
        )
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# #423 — banking disclosure is masked by default and gated when it isn't
# ---------------------------------------------------------------------------


def _dsar_request(**overrides):
    from app.schemas.privacy import DSARRequest

    body = {
        "subject_type": "vendor_contact",
        "identifier": str(uuid.uuid4()),
        "include_banking": True,
        "banking_justification": "GDPR request #42, legal hold LH-7",
    }
    body.update(overrides)
    return DSARRequest(**body)


class _StubUser:
    def __init__(self, perms):
        self.effective_permissions = frozenset(perms)


def test_banking_gate_is_inert_without_the_flag():
    """A routine masked DSAR must stay available to any admin — the gate only
    fires on the opt-in, so nothing about the default path changes."""
    from app.api.privacy import _authorize_banking_disclosure

    _authorize_banking_disclosure(_dsar_request(include_banking=False), _StubUser(set()))


def test_banking_gate_requires_the_bank_change_permission():
    from fastapi import HTTPException

    from app.api.permissions import PERM_VENDOR_BANK_CHANGE_APPROVE, PERM_VENDOR_MANAGE
    from app.api.privacy import _authorize_banking_disclosure

    # An admin-equivalent custom role that can manage vendors but was
    # deliberately NOT given the bank-change duty is refused.
    with pytest.raises(HTTPException) as exc:
        _authorize_banking_disclosure(_dsar_request(), _StubUser({PERM_VENDOR_MANAGE}))
    assert exc.value.status_code == 403
    assert PERM_VENDOR_BANK_CHANGE_APPROVE in exc.value.detail

    # Holding it passes.
    _authorize_banking_disclosure(_dsar_request(), _StubUser({PERM_VENDOR_BANK_CHANGE_APPROVE}))


def test_banking_gate_requires_a_written_justification():
    from fastapi import HTTPException

    from app.api.permissions import PERM_VENDOR_BANK_CHANGE_APPROVE
    from app.api.privacy import _authorize_banking_disclosure

    for blank in (None, "", "   "):
        with pytest.raises(HTTPException) as exc:
            _authorize_banking_disclosure(
                _dsar_request(banking_justification=blank),
                _StubUser({PERM_VENDOR_BANK_CHANGE_APPROVE}),
            )
        assert exc.value.status_code == 422


def test_banking_gate_rejects_a_subject_type_that_has_no_bank_details():
    """Silently ignoring the flag would leave the operator unable to tell a
    masked bundle from an unmasked one."""
    from fastapi import HTTPException

    from app.api.permissions import PERM_VENDOR_BANK_CHANGE_APPROVE
    from app.api.privacy import _authorize_banking_disclosure

    for subject_type in ("user", "vendor_user"):
        with pytest.raises(HTTPException) as exc:
            _authorize_banking_disclosure(
                _dsar_request(subject_type=subject_type, identifier="who@x.test"),
                _StubUser({PERM_VENDOR_BANK_CHANGE_APPROVE}),
            )
        assert exc.value.status_code == 422


async def test_dsar_include_banking_unmasks_and_writes_its_own_audit_row(realdb):
    """The unmasked bundle is a separately-audited, attributable act."""
    tenant_mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id, _, _ = await _seed_vendor_with_records(tenant_mk, org_id, with_portal=False)

    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/privacy/dsar",
            json={
                "subject_type": "vendor_contact",
                "identifier": str(vendor_id),
                "include_banking": True,
                "banking_justification": "Supplier asked for their own record, ticket AP-99",
            },
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["banking_disclosure"] == "unmasked"
    assert body["data"]["vendor"]["bank_details"]["account"] == "000111222"
    assert body["data"]["vendor"]["beneficial_owner_data"] == {"owner": "Jane Doe"}

    async with tenant_mk() as s:
        actions = [
            a.action
            for a in (
                (await s.execute(select(AuditLog).where(AuditLog.organization_id == org_id)))
                .scalars()
                .all()
            )
        ]
        assert "privacy.dsar_export" in actions
        # A separate ACTION, not a field on the routine row — this is the row an
        # incident review greps for.
        assert "privacy.dsar_export.unmasked" in actions

        unmasked = (
            (
                await s.execute(
                    select(AuditLog).where(AuditLog.action == "privacy.dsar_export.unmasked")
                )
            )
            .scalars()
            .all()
        )
        assert len(unmasked) == 1
        details = unmasked[0].details
        assert details["disclosed"] == ["bank_details", "beneficial_owner_data"]
        assert "AP-99" in details["justification"]
        # The MFA master switch is off in this environment (local / CI), so the
        # second-factor gate was skipped — and the row says so rather than
        # passing for a verified proof (`require_sensitive_step_up`).
        assert details["step_up"] == "mfa_off_local"
        # PII-out-of-logs still holds: the audit row carries the justification,
        # never the value it justified.
        assert "000111222" not in str(details)

        req = (
            (
                await s.execute(
                    select(DataSubjectRequest).where(
                        DataSubjectRequest.organization_id == org_id,
                        DataSubjectRequest.request_type == "dsar_export",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(req) == 1
        assert req[0].note.startswith("unmasked banking disclosure:")


async def test_dsar_include_banking_rejected_for_a_user_subject(realdb):
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/privacy/dsar",
            json={
                "subject_type": "user",
                "identifier": realdb.email("a"),
                "include_banking": True,
                "banking_justification": "because",
            },
        )
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# #424 — the export returns data, not a tally, and reaches auth material
# ---------------------------------------------------------------------------


async def test_dsar_user_bundle_returns_activity_content_not_only_counts(realdb):
    """Art 15 is a right to the data, not to a count of it."""
    from app.models.notification import Notification

    users = realdb.info("a").users
    tenant_mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    async with tenant_mk() as s:
        s.add(
            AuditLog(
                correlation_id=uuid.uuid4(),
                organization_id=org_id,
                actor_id=users["admin"],
                action="invoice.approved",
                entity_type="invoice",
                entity_id=uuid.uuid4(),
                details={"other_subject_id": str(uuid.uuid4())},
            )
        )
        s.add(
            Notification(
                id=uuid.uuid4(),
                organization_id=org_id,
                recipient_user_id=users["admin"],
                event_type="invoice_approved",
                entity_type="invoice",
                title="Invoice INV-1 approved",
                body="You approved INV-1",
            )
        )
        await s.commit()

    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/privacy/dsar",
            json={"subject_type": "user", "identifier": realdb.email("a")},
        )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]

    assert data["audit_events"]["total"] >= 1
    assert any(e["action"] == "invoice.approved" for e in data["audit_events"]["items"])
    # `details` is withheld — an audit row an admin authored ABOUT someone else
    # carries that person's identifiers (Art 15(4)).
    assert all("details" not in e for e in data["audit_events"]["items"])

    assert data["notifications"]["total"] >= 1
    assert any(n["title"] == "Invoice INV-1 approved" for n in data["notifications"]["items"])

    # The legacy counts are still there — something reads them.
    assert data["activity"]["audit_actions_authored"] >= 1
    # And the storage manifest is present even when it is empty.
    assert data["documents"]["total"] == 0


async def test_dsar_user_bundle_carries_no_passkey_of_the_account(realdb):
    from app.models.webauthn_credential import WebAuthnCredential

    ctrl_mk = realdb.control_sessionmaker()
    users = realdb.info("a").users
    cred_id = uuid.uuid4()
    async with ctrl_mk() as s:
        s.add(
            WebAuthnCredential(
                id=cred_id,
                user_id=users["admin"],
                credential_id=f"cred-{cred_id}",
                public_key="PUBLIC-KEY-MATERIAL",
                rp_id="acme.localhost",
                name="MacBook Touch ID",
                transports="internal",
            )
        )
        await s.commit()

    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.post(
                "/api/privacy/dsar",
                json={"subject_type": "user", "identifier": realdb.email("a")},
            )
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        # How a person signs in belongs to their account, not to a workspace:
        # the workspace's export carries no passkey, not its name, not its
        # host and not a count (decisions §730). The person's own export
        # lists them (`test_privacy_two_workspaces.py`).
        assert "passkeys" not in data
        assert "passkeys" not in resp.json()["record_counts"]
        assert "MacBook Touch ID" not in resp.text
        assert "acme.localhost" not in resp.text
        assert "PUBLIC-KEY-MATERIAL" not in resp.text
        # Said in every export, so its presence says nothing about the account.
        assert "Download my data" in data["account_level_data"]
    finally:
        async with ctrl_mk() as s:
            await s.execute(
                WebAuthnCredential.__table__.delete().where(WebAuthnCredential.id == cred_id)
            )
            await s.commit()


async def test_dsar_vendor_contact_bundle_reaches_contracts_cards_and_documents(realdb):
    from datetime import date

    from app.models.contract import Contract
    from app.models.virtual_card import VirtualCard

    tenant_mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id, _, invoice_id = await _seed_vendor_with_records(tenant_mk, org_id)
    async with tenant_mk() as s:
        vendor = await s.get(Vendor, vendor_id)
        vendor.w9_file_key = f"{org_id}/tax-forms/{vendor_id}/w9/w9.pdf"
        s.add(
            Contract(
                id=uuid.uuid4(),
                organization_id=org_id,
                contract_number="C-100",
                title="Master services agreement",
                vendor_id=vendor_id,
                currency="USD",
                total_value=Decimal("50000.00"),
                start_date=date(2026, 1, 1),
            )
        )
        s.add(
            VirtualCard(
                id=uuid.uuid4(),
                organization_id=org_id,
                invoice_id=invoice_id,
                vendor_id=vendor_id,
                card_provider="mock",
                provider_card_id="mock_card_1",
                last_four="4242",
                amount_limit=Decimal("4200.50"),
                currency="USD",
                status="created",
            )
        )
        await s.commit()

    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/privacy/dsar",
            json={"subject_type": "vendor_contact", "identifier": str(vendor_id)},
        )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert [x["contract_number"] for x in data["contracts"]["items"]] == ["C-100"]
    assert [x["last_four"] for x in data["virtual_cards"]["items"]] == ["4242"]
    assert data["contracts"]["truncated"] is False
    assert data["virtual_cards"]["total"] == 1
    # The W-9 is ENUMERATED with the disposition an erasure would apply.
    docs = data["documents"]["documents"]
    assert len(docs) == 1
    assert docs[0]["kind"] == "tax_form"
    assert docs[0]["erasure_disposition"] == "delete"


# ---------------------------------------------------------------------------
# #424 — erasure reaches passkeys and live sessions
# ---------------------------------------------------------------------------


async def test_dsar_every_limited_collection_reports_its_truncation(realdb, monkeypatch):
    """A `.limit()` with no `_capped` wrapper hands the subject a short list
    that claims to be complete. Contracts, virtual cards and expenses were cut at
    the row cap silently — and `counts` reported the truncated length — while
    the published privacy policy promises the true total beside every cut."""
    from datetime import date

    from app.models.contract import Contract
    from app.models.virtual_card import VirtualCard
    from app.services import privacy_export

    monkeypatch.setattr(privacy_export, "MAX_EXPORT_ROWS", 1)
    tenant_mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id, _, invoice_id = await _seed_vendor_with_records(tenant_mk, org_id)
    async with tenant_mk() as s:
        for n in (1, 2):
            s.add(
                Contract(
                    id=uuid.uuid4(),
                    organization_id=org_id,
                    contract_number=f"C-CAP-{n}",
                    title="Agreement",
                    vendor_id=vendor_id,
                    currency="USD",
                    total_value=Decimal("100.00"),
                    start_date=date(2026, 1, n),
                )
            )
            s.add(
                VirtualCard(
                    id=uuid.uuid4(),
                    organization_id=org_id,
                    invoice_id=invoice_id,
                    vendor_id=vendor_id,
                    card_provider="mock",
                    provider_card_id=f"mock_cap_{n}",
                    last_four=f"000{n}",
                    amount_limit=Decimal("10.00"),
                    currency="USD",
                    # One live card per invoice — the second is a cancelled one.
                    status="created" if n == 1 else "cancelled",
                )
            )
        await s.commit()

    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/privacy/dsar",
            json={"subject_type": "vendor_contact", "identifier": str(vendor_id)},
        )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    for key in ("contracts", "virtual_cards"):
        assert data[key]["total"] == 2, key
        assert data[key]["returned"] == 1, key
        assert data[key]["truncated"] is True, key
        assert data["counts"][key] == 2, key


async def test_dsar_user_expenses_report_their_truncation(realdb, monkeypatch):
    from datetime import date

    from app.models.expense import Expense, ExpenseReport
    from app.services import privacy_export

    monkeypatch.setattr(privacy_export, "MAX_EXPORT_ROWS", 1)
    tenant_mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    user_id = realdb.info("a").users["admin"]
    report_id = uuid.uuid4()
    async with tenant_mk() as s:
        s.add(
            ExpenseReport(
                id=report_id,
                organization_id=org_id,
                report_number=f"ER-CAP-{uuid.uuid4().hex[:8]}",
                employee_user_id=user_id,
                title="Cap trip",
            )
        )
        await s.flush()
        for n in (1, 2):
            s.add(
                Expense(
                    id=uuid.uuid4(),
                    organization_id=org_id,
                    report_id=report_id,
                    expense_date=date(2026, 3, n),
                    merchant=f"Cafe {n}",
                    amount=Decimal("5.00"),
                    currency="USD",
                )
            )
        await s.commit()

    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/privacy/dsar",
            json={"subject_type": "user", "identifier": realdb.email("a")},
        )
    assert resp.status_code == 200, resp.text
    expenses = resp.json()["data"]["expenses"]
    assert expenses["total"] >= 2
    assert expenses["returned"] == 1
    assert expenses["truncated"] is True


async def test_erasure_user_deletes_passkeys_and_revokes_sessions(realdb, monkeypatch):
    from app.models.user import User
    from app.models.webauthn_credential import WebAuthnCredential
    from app.services import privacy_erasure as erasure_mod

    ctrl_mk = realdb.control_sessionmaker()
    org_id = realdb.info("a").org_id
    target_id = uuid.uuid4()
    target_email = f"erase-auth-{target_id}@{realdb.info('a').slug}.test"
    cred_id = uuid.uuid4()
    async with ctrl_mk() as s:
        s.add(
            User(
                id=target_id,
                email=target_email,
                full_name="Passkey Person",
                hashed_password="x",
                is_active=True,
                organization_id=org_id,
                must_change_password=False,
            )
        )
        s.add(
            WebAuthnCredential(
                id=cred_id,
                user_id=target_id,
                credential_id=f"cred-{cred_id}",
                public_key="PUBLIC-KEY-MATERIAL",
                rp_id="acme.localhost",
                name="Yubikey",
            )
        )
        await s.flush()
        await add_member(s, await s.get(User, target_id))
        await s.commit()

    revoked_for: list = []

    async def _fake_revoke(user_id):
        revoked_for.append(user_id)
        return ["jti-1", "jti-2"]

    # Patched on the erasure module — the point is that it calls the EXISTING
    # revocation path rather than growing a second one.
    monkeypatch.setattr(erasure_mod, "revoke_user_sessions", _fake_revoke)

    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.post(
                "/api/privacy/erasure",
                json={"subject_type": "user", "identifier": target_email, "confirm": True},
            )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        # The passkey is deleted (below), and the workspace is not told how
        # many the person had: that is a fact about their account
        # (decisions §732).
        assert body["passkeys_deleted"] == 0
        assert "passkeys_deleted" not in body["record_counts"]
        assert body["sessions_revoked"] == 2
        assert revoked_for == [target_id]

        async with ctrl_mk() as s:
            creds = (
                (
                    await s.execute(
                        select(WebAuthnCredential).where(WebAuthnCredential.user_id == target_id)
                    )
                )
                .scalars()
                .all()
            )
            # DELETED, not redacted — a credential row is authenticator material,
            # not a financial record.
            assert creds == []
    finally:
        async with ctrl_mk() as s:
            await s.execute(
                WebAuthnCredential.__table__.delete().where(WebAuthnCredential.user_id == target_id)
            )
            await s.execute(User.__table__.delete().where(User.id == target_id))
            await s.commit()


async def test_dsar_user_bundle_carries_their_assistant_token_usage(realdb):
    """The per-user assistant meter links token counts to the person
    (decisions §629), so the employee's export carries it, one entry a month,
    and counts it."""
    from sqlalchemy import delete

    from app.models.assistant import AssistantUsage, AssistantUserUsage
    from app.services.assistant import usage as usage_service

    ctrl_mk = realdb.control_sessionmaker()
    info = realdb.info("a")
    admin_id = info.users["admin"]
    async with ctrl_mk() as s:
        await s.execute(delete(AssistantUserUsage).where(AssistantUserUsage.user_id == admin_id))
        await usage_service.record(s, info.org_id, admin_id, 120, 30)
        await usage_service.record(s, info.org_id, admin_id, 5, 5)
        # A colleague's usage is theirs, not the subject's.
        await usage_service.record(s, info.org_id, info.users["cfo"], 999, 999)
        await s.commit()
    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.post(
                "/api/privacy/dsar",
                json={"subject_type": "user", "identifier": realdb.email("a")},
            )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        usage_rows = body["data"]["assistant_usage"]
        assert len(usage_rows) == 1
        assert usage_rows[0]["input_tokens"] == 125
        assert usage_rows[0]["output_tokens"] == 35
        assert usage_rows[0]["turns"] == 2
        assert usage_rows[0]["period"] == usage_service._current_period()
        assert body["record_counts"]["assistant_usage"] == 1
    finally:
        async with ctrl_mk() as s:
            await s.execute(
                delete(AssistantUserUsage).where(AssistantUserUsage.organization_id == info.org_id)
            )
            await s.execute(
                delete(AssistantUsage).where(AssistantUsage.organization_id == info.org_id)
            )
            await s.commit()


async def test_erasure_user_deletes_their_assistant_meter_but_not_the_orgs(realdb):
    """Erasure deletes the subject's per-user assistant meter rows; the org
    meter keeps the same tokens without the person, so the org's budget and
    billing are untouched."""
    from sqlalchemy import delete

    from app.models.assistant import AssistantUsage, AssistantUserUsage
    from app.models.user import User
    from app.services.assistant import usage as usage_service

    ctrl_mk = realdb.control_sessionmaker()
    info = realdb.info("a")
    target_id = uuid.uuid4()
    target_email = f"erase-meter-{target_id}@{info.slug}.test"
    async with ctrl_mk() as s:
        await s.execute(delete(AssistantUsage).where(AssistantUsage.organization_id == info.org_id))
        s.add(
            User(
                id=target_id,
                email=target_email,
                full_name="Meter Person",
                hashed_password="x",
                is_active=True,
                organization_id=info.org_id,
                must_change_password=False,
            )
        )
        await s.flush()
        await usage_service.record(s, info.org_id, target_id, 70, 30)
        await usage_service.record(s, info.org_id, info.users["cfo"], 10, 10)
        await s.flush()
        await add_member(s, await s.get(User, target_id))
        await s.commit()
    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.post(
                "/api/privacy/erasure",
                json={"subject_type": "user", "identifier": target_email, "confirm": True},
            )
        assert resp.status_code == 200, resp.text
        assert resp.json()["record_counts"]["assistant_usage_rows_deleted"] == 1

        async with ctrl_mk() as s:
            mine = (
                (
                    await s.execute(
                        select(AssistantUserUsage).where(AssistantUserUsage.user_id == target_id)
                    )
                )
                .scalars()
                .all()
            )
            colleague = (
                await s.execute(
                    select(AssistantUserUsage).where(
                        AssistantUserUsage.user_id == info.users["cfo"]
                    )
                )
            ).scalar_one()
            org_meter = (
                await s.execute(
                    select(AssistantUsage).where(AssistantUsage.organization_id == info.org_id)
                )
            ).scalar_one()
        assert mine == []
        assert colleague.input_tokens == 10
        # The org meter still holds both users' tokens.
        assert org_meter.input_tokens == 80
        assert org_meter.output_tokens == 40
        assert org_meter.request_count == 2
    finally:
        async with ctrl_mk() as s:
            for model in (AssistantUsage, AssistantUserUsage):
                await s.execute(delete(model).where(model.organization_id == info.org_id))
            await s.execute(User.__table__.delete().where(User.id == target_id))
            await s.commit()


# ---------------------------------------------------------------------------
# Round 55: chat, change requests, screening and settings reach export + erasure
# ---------------------------------------------------------------------------


async def _seed_chat_and_change_requests(tenant_mk, org_id, vendor_id, vendor_user_id, invoice_id):
    """A thread on the vendor's invoice with one supplier and one AP message,
    and two change requests staged by the portal user: an approved bank change
    with a review note and a pending tax-ID change. Returns their ids."""
    from app.models.supplier_chat import ChatAuthorRole, SupplierChatMessage, SupplierChatThread
    from app.models.vendor_change_request import VendorChangeRequest

    thread_id, supplier_msg_id, ap_msg_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    approved_id, pending_id = uuid.uuid4(), uuid.uuid4()
    async with tenant_mk() as s:
        s.add(SupplierChatThread(id=thread_id, invoice_id=invoice_id, organization_id=org_id))
        await s.flush()
        s.add_all(
            [
                SupplierChatMessage(
                    id=supplier_msg_id,
                    thread_id=thread_id,
                    author_role=ChatAuthorRole.supplier,
                    author_user_id=vendor_user_id,
                    author_name="Portal Person",
                    body="Call me on +1-555-0199 about INV-9001",
                    mentions=["stray"],
                ),
                SupplierChatMessage(
                    id=ap_msg_id,
                    thread_id=thread_id,
                    author_role=ChatAuthorRole.ap_team,
                    author_user_id=uuid.uuid4(),
                    author_name="AP Person",
                    body="Thanks, scheduled.",
                ),
                VendorChangeRequest(
                    id=approved_id,
                    vendor_id=vendor_id,
                    organization_id=org_id,
                    requested_by_vendor_user_id=vendor_user_id,
                    change_type="bank_details",
                    status="approved",
                    proposed_value={
                        "bank_details": {
                            "bank_name": "First Test Bank",
                            "account_number": "987654321012",
                            "routing_number": "021000021",
                        }
                    },
                    review_note="Confirmed by phone with Portal Person",
                    supplier_message="Approved, thanks Portal Person.",
                ),
                VendorChangeRequest(
                    id=pending_id,
                    vendor_id=vendor_id,
                    organization_id=org_id,
                    requested_by_vendor_user_id=vendor_user_id,
                    change_type="tax_id",
                    status="pending",
                    proposed_value={"tax_id": "98-7654321"},
                ),
            ]
        )
        await s.commit()
    return supplier_msg_id, ap_msg_id, approved_id, pending_id


async def test_dsar_vendor_user_bundle_carries_locale_and_masked_change_requests(realdb):
    tenant_mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id, vendor_user_id, invoice_id = await _seed_vendor_with_records(tenant_mk, org_id)
    _, _, approved_id, pending_id = await _seed_chat_and_change_requests(
        tenant_mk, org_id, vendor_id, vendor_user_id, invoice_id
    )
    async with tenant_mk() as s:
        (await s.get(VendorUser, vendor_user_id)).locale = "fr"
        await s.commit()

    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/privacy/dsar",
            json={"subject_type": "vendor_user", "identifier": "portal@acmesupplies.test"},
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    data = body["data"]
    assert data["profile"]["locale"] == "fr"
    _assert_record_counts_cover(body)
    assert body["record_counts"]["vendor_change_requests"] == 2

    by_id = {r["id"]: r for r in data["vendor_change_requests"]}
    bank = by_id[str(approved_id)]
    assert bank["change_type"] == "bank_details"
    # The reviewer's internal note is a fraud-control record: its existence is
    # disclosed, its text is not (decisions §794). The message written TO the
    # supplier is theirs in full.
    from app.services.privacy_export import FRAUD_CONTROL_NOTE_WITHHELD

    assert bank["review_note"] == FRAUD_CONTROL_NOTE_WITHHELD
    assert "Confirmed by phone" not in resp.text
    assert by_id[str(pending_id)]["review_note"] is None
    assert bank["supplier_message"] == "Approved, thanks Portal Person."
    assert bank["proposed_value"]["bank_details"]["bank_name"] == "First Test Bank"
    assert bank["proposed_value"]["bank_details"]["_masked"] is True
    # The full account number never leaves in a vendor_user export.
    assert "987654321012" not in resp.text
    assert by_id[str(pending_id)]["proposed_value"] == {"tax_id": "98-7654321"}
    # The reviewer is an employee: not in the subject's bundle.
    assert "reviewed_by_user_id" not in bank

    msgs = data["chat_messages"]["items"]
    assert [m["body"] for m in msgs] == ["Call me on +1-555-0199 about INV-9001"]


async def test_erasure_vendor_user_reaches_chat_change_requests_settings_and_sessions(
    realdb, monkeypatch
):
    """A portal user's erasure redacts what they wrote in chat and the bank /
    tax-ID values they proposed, clears their settings and last sign-in, and
    revokes their portal sessions — and keeps the dual-control record and the
    employee who provisioned the credential."""
    from app.models.supplier_chat import SupplierChatMessage
    from app.models.vendor_change_request import VendorChangeRequest
    from app.services import privacy_erasure as erasure_mod

    tenant_mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    provisioner = realdb.info("a").users["admin"]
    vendor_id, vendor_user_id, invoice_id = await _seed_vendor_with_records(tenant_mk, org_id)
    supplier_msg_id, ap_msg_id, approved_id, pending_id = await _seed_chat_and_change_requests(
        tenant_mk, org_id, vendor_id, vendor_user_id, invoice_id
    )
    async with tenant_mk() as s:
        vu = await s.get(VendorUser, vendor_user_id)
        vu.locale = "de"
        vu.notification_prefs = {"invoice_paid": {"email": False}}
        vu.provisioned_by_user_id = provisioner
        from datetime import UTC, datetime

        vu.last_login_at = datetime.now(UTC)
        await s.commit()

    revoked_for: list = []

    async def _fake_revoke(user_id):
        revoked_for.append(user_id)
        return ["portal-jti"]

    monkeypatch.setattr(erasure_mod, "revoke_user_sessions", _fake_revoke)

    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/privacy/erasure",
            json={
                "subject_type": "vendor_user",
                "identifier": "portal@acmesupplies.test",
                "confirm": True,
            },
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "completed"
    assert revoked_for == [vendor_user_id]
    assert body["record_counts"]["chat_messages_redacted"] == 1
    assert body["record_counts"]["change_requests_redacted"] == 2
    assert body["record_counts"]["change_requests_closed"] == 1
    assert body["record_counts"]["sessions_revoked"] == 1

    async with tenant_mk() as s:
        vu = await s.get(VendorUser, vendor_user_id)
        assert vu.locale is None
        assert vu.notification_prefs == {}
        assert vu.last_login_at is None
        # Names the employee, and dual control reads it: kept.
        assert vu.provisioned_by_user_id == provisioner

        mine = await s.get(SupplierChatMessage, supplier_msg_id)
        assert mine.body == "[redacted]"
        assert mine.author_name is None
        assert mine.mentions is None
        assert mine.author_user_id == vendor_user_id
        theirs = await s.get(SupplierChatMessage, ap_msg_id)
        assert theirs.body == "Thanks, scheduled."
        assert theirs.author_name == "AP Person"

        approved = await s.get(VendorChangeRequest, approved_id)
        assert approved.proposed_value == {}
        assert approved.review_note == "[redacted]"
        assert approved.supplier_message == "[redacted]"
        # The dual-control record stays.
        assert approved.status == "approved"
        assert approved.change_type == "bank_details"
        assert approved.requested_by_vendor_user_id == vendor_user_id
        pending = await s.get(VendorChangeRequest, pending_id)
        # Nothing is left to approve: closed, attributed to no reviewer.
        assert pending.proposed_value == {}
        assert pending.status == "rejected"
        assert pending.reviewed_by_user_id is None
        assert pending.reviewed_at is not None

        # The closure is on the request's own trail, as the action an AP
        # rejection writes, naming the erasure as the reason; the approved
        # request gets no such row.
        rejected_rows = (
            (
                await s.execute(
                    select(AuditLog).where(AuditLog.action.like("vendor.%_change_rejected"))
                )
            )
            .scalars()
            .all()
        )
        assert len(rejected_rows) == 1
        row = rejected_rows[0]
        assert row.action == "vendor.tax_id_change_rejected"
        assert row.entity_type == "vendor"
        assert row.entity_id == vendor_id
        assert row.actor_id == realdb.info("a").users["admin"]
        assert row.details["request_id"] == str(pending_id)
        assert row.details["reason"] == "privacy_erasure"
        assert row.details["data_subject_request_id"] == body["request_id"]


async def test_erasure_waits_for_a_concurrent_bank_change_approval(realdb):
    """Erasure locks the change requests it closes, the lock approval takes,
    and re-reads them under it: a bank change approved while the erasure runs
    stays ``approved`` with its approver, rather than being overwritten as
    ``rejected`` after the vendor's bank details already changed."""
    import asyncio
    from datetime import UTC, datetime

    from sqlalchemy import text

    from app.models.vendor_change_request import VendorChangeRequest
    from app.services.privacy_erasure import ErasureResult, _redact_change_requests

    tenant_mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    approver = realdb.info("a").users["admin"]
    vendor_id, _, _ = await _seed_vendor_with_records(tenant_mk, org_id, with_portal=False)
    request_id = uuid.uuid4()
    async with tenant_mk() as s:
        s.add(
            VendorChangeRequest(
                id=request_id,
                vendor_id=vendor_id,
                organization_id=org_id,
                requested_by_user_id=uuid.uuid4(),
                change_type="bank_details",
                status="pending",
                proposed_value={"bank_details": {"account_number": "123456789"}},
            )
        )
        await s.commit()

    async with tenant_mk() as approving, tenant_mk() as erasing:
        # The erasing session already holds the row as `pending` in its
        # identity map — the stale read a plain SELECT would act on.
        assert (await erasing.get(VendorChangeRequest, request_id)).status == "pending"

        # The approval holds the row lock and has applied, not yet committed.
        locked = (
            await approving.execute(
                select(VendorChangeRequest)
                .where(VendorChangeRequest.id == request_id)
                .with_for_update()
            )
        ).scalar_one()
        locked.status = "approved"
        locked.reviewed_by_user_id = approver
        locked.reviewed_at = datetime.now(UTC)
        await approving.flush()

        result = ErasureResult()
        erasure = asyncio.create_task(
            _redact_change_requests(
                erasing,
                VendorChangeRequest.vendor_id == vendor_id,
                VendorChangeRequest.organization_id == org_id,
                now=datetime.now(UTC),
                result=result,
            )
        )
        # Wait on the real signal: the erasure's backend queued on a lock in
        # this database (or the erasure finishing, which would be the bug).
        async with tenant_mk() as probe:
            for _ in range(200):
                if erasure.done():
                    break
                waiting = (
                    await probe.execute(
                        text(
                            "SELECT count(*) FROM pg_locks l JOIN pg_database d "
                            "ON d.oid = l.database WHERE NOT l.granted "
                            "AND d.datname = current_database()"
                        )
                    )
                ).scalar_one()
                if waiting:
                    break
                await asyncio.sleep(0.05)
        assert not erasure.done(), "erasure read the request without waiting for the approval"

        await approving.commit()
        redacted, closed = await erasure
        await erasing.commit()

    assert (redacted, closed) == (1, 0)
    assert result.closed_change_requests == []
    async with tenant_mk() as s:
        row = await s.get(VendorChangeRequest, request_id)
        assert row.status == "approved"
        assert row.reviewed_by_user_id == approver
        assert row.proposed_value == {}


async def test_erasure_vendor_contact_strips_screening_payload_keeps_the_verdict(realdb):
    """The vendor's sanctions screens keep their verdict, score, list, date and
    the PII-free keys later readers fold into the adjudication fingerprint; the
    provider's match payload goes. The vendor's change requests are redacted,
    and a re-run is a noop."""
    from app.models.sanctions_check import SanctionsCheck
    from app.models.vendor_change_request import VendorChangeRequest
    from app.services.privacy_erasure import SCREEN_ERASED_KEY
    from app.services.sanctions_adjudication import SCREENED_INPUTS_KEY
    from app.services.sanctions_categories import RAW_RESPONSE_CATEGORIES_KEY
    from app.services.screened_vendor import SUPERSEDED_IGNORED, SUPERSEDED_KEY

    tenant_mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id, _, _ = await _seed_vendor_with_records(tenant_mk, org_id, with_portal=False)
    check_id, request_id = uuid.uuid4(), uuid.uuid4()
    async with tenant_mk() as s:
        s.add(
            SanctionsCheck(
                id=check_id,
                vendor_id=vendor_id,
                organization_id=org_id,
                provider="mock",
                check_type="initial",
                result="review_required",
                risk_score=Decimal("71.50"),
                matched_list="OFAC SDN",
                raw_response={
                    "hits": [{"name": "Jane Doe", "dob": "1970-01-01", "aliases": ["J. Doe"]}],
                    "match_fingerprint": "entry-123@v9",
                    RAW_RESPONSE_CATEGORIES_KEY: ["pep"],
                    SCREENED_INPUTS_KEY: "a" * 64,
                    SUPERSEDED_KEY: SUPERSEDED_IGNORED,
                },
            )
        )
        s.add(
            VendorChangeRequest(
                id=request_id,
                vendor_id=vendor_id,
                organization_id=org_id,
                requested_by_user_id=realdb.info("a").users["admin"],
                change_type="bank_details",
                status="approved",
                proposed_value={"bank_details": {"account_number": "123456789"}},
            )
        )
        await s.commit()

    async with realdb.client(key="a", role="admin") as c:
        first = await c.post(
            "/api/privacy/erasure",
            json={"subject_type": "vendor_contact", "identifier": str(vendor_id), "confirm": True},
        )
        second = await c.post(
            "/api/privacy/erasure",
            json={"subject_type": "vendor_contact", "identifier": str(vendor_id), "confirm": True},
        )
    assert first.status_code == 200, first.text
    assert first.json()["record_counts"]["sanctions_payloads_redacted"] == 1
    assert first.json()["record_counts"]["change_requests_redacted"] == 1
    assert second.json()["status"] == "noop"

    async with tenant_mk() as s:
        check = await s.get(SanctionsCheck, check_id)
        assert check.result == "review_required"
        assert check.risk_score == Decimal("71.50")
        assert check.matched_list == "OFAC SDN"
        raw = check.raw_response
        assert "hits" not in raw
        assert "Jane Doe" not in str(raw)
        assert raw[RAW_RESPONSE_CATEGORIES_KEY] == ["pep"]
        assert raw[SCREENED_INPUTS_KEY] == "a" * 64
        # Without it the row would become the vendor's newest screen again.
        assert raw[SUPERSEDED_KEY] == SUPERSEDED_IGNORED
        assert raw["match_fingerprint"] == "entry-123@v9"
        assert SCREEN_ERASED_KEY in raw
        request = await s.get(VendorChangeRequest, request_id)
        assert request.proposed_value == {}
        assert request.status == "approved"


async def test_a_staged_contact_email_change_is_exported_and_erased(realdb):
    """A supplier's contact-email change stages a request carrying the proposed
    address (`PATCH /portal/company`). The requester's DSAR bundle returns it
    and their erasure clears it, closing a pending one, exactly as a proposed
    bank or tax value is handled."""
    from app.models.vendor_change_request import VendorChangeRequest

    tenant_mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id, vendor_user_id, _invoice_id = await _seed_vendor_with_records(tenant_mk, org_id)
    req_id = uuid.uuid4()
    async with tenant_mk() as s:
        s.add(
            VendorChangeRequest(
                id=req_id,
                vendor_id=vendor_id,
                organization_id=org_id,
                requested_by_vendor_user_id=vendor_user_id,
                change_type="email",
                status="pending",
                proposed_value={
                    "email": "new.contact@freemail.test",
                    "from_email": "old.contact@acmesupplies.test",
                },
            )
        )
        await s.commit()

    async with realdb.client(key="a", role="admin") as c:
        export = await c.post(
            "/api/privacy/dsar",
            json={"subject_type": "vendor_user", "identifier": "portal@acmesupplies.test"},
        )
        assert export.status_code == 200, export.text
        rows = {r["id"]: r for r in export.json()["data"]["vendor_change_requests"]}
        assert rows[str(req_id)]["proposed_value"] == {
            "email": "new.contact@freemail.test",
            "from_email": "old.contact@acmesupplies.test",
        }

        erased = await c.post(
            "/api/privacy/erasure",
            json={
                "subject_type": "vendor_user",
                "identifier": "portal@acmesupplies.test",
                "confirm": True,
            },
        )
    assert erased.status_code == 200, erased.text
    async with tenant_mk() as s:
        req = await s.get(VendorChangeRequest, req_id)
        assert req.proposed_value == {}
        assert req.status == "rejected"
        assert req.change_type == "email"


async def test_dsar_vendor_contact_bundle_carries_screening_and_change_requests(realdb):
    from app.models.sanctions_adjudication import SanctionsAdjudication
    from app.models.sanctions_check import SanctionsCheck
    from app.services.sanctions_categories import RAW_RESPONSE_CATEGORIES_KEY

    tenant_mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id, vendor_user_id, invoice_id = await _seed_vendor_with_records(tenant_mk, org_id)
    await _seed_chat_and_change_requests(tenant_mk, org_id, vendor_id, vendor_user_id, invoice_id)
    check_id = uuid.uuid4()
    async with tenant_mk() as s:
        vendor = await s.get(Vendor, vendor_id)
        vendor.kyc_status = "verified"
        vendor.risk_level = "medium"
        vendor.risk_factors = {"sanctions": 30}
        vendor.payments_blocked = True
        vendor.payments_blocked_reason = "Caller could not confirm the old account; suspected BEC"
        s.add(
            SanctionsCheck(
                id=check_id,
                vendor_id=vendor_id,
                organization_id=org_id,
                provider="mock",
                check_type="initial",
                result="review_required",
                matched_list="OFAC SDN",
                raw_response={
                    "hits": [{"name": "Listed Party"}],
                    RAW_RESPONSE_CATEGORIES_KEY: ["pep"],
                },
            )
        )
        await s.flush()
        s.add(
            SanctionsAdjudication(
                organization_id=org_id,
                vendor_id=vendor_id,
                sanctions_check_id=check_id,
                provider="mock",
                result="review_required",
                matched_list="OFAC SDN",
                fingerprint="f" * 64,
                reason="Different date of birth from the listed party",
                adjudicated_by_user_id=realdb.info("a").users["admin"],
            )
        )
        await s.commit()

    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/privacy/dsar",
            json={"subject_type": "vendor_contact", "identifier": str(vendor_id)},
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    data = body["data"]
    _assert_record_counts_cover(body)
    assert data["vendor"]["kyc_status"] == "verified"
    assert data["vendor"]["risk_level"] == "medium"
    assert data["vendor"]["risk_factors"] == {"sanctions": 30}
    assert body["record_counts"]["vendor_change_requests"] == 2
    assert "987654321012" not in resp.text  # masked by default

    # Internal fraud-control notes: the block and the review are disclosed,
    # what AP wrote about why is not (decisions §794).
    from app.services.privacy_export import FRAUD_CONTROL_NOTE_WITHHELD

    assert data["vendor"]["payments_blocked"] is True
    assert data["vendor"]["payments_blocked_reason"] == FRAUD_CONTROL_NOTE_WITHHELD
    assert "suspected BEC" not in resp.text
    by_type = {r["change_type"]: r for r in data["vendor_change_requests"]}
    assert by_type["bank_details"]["review_note"] == FRAUD_CONTROL_NOTE_WITHHELD
    assert by_type["bank_details"]["supplier_message"] == "Approved, thanks Portal Person."
    assert "Confirmed by phone" not in resp.text

    [screen] = data["sanctions_checks"]["items"]
    assert screen["result"] == "review_required"
    assert screen["categories"] == ["pep"]
    # The provider payload describes the LISTED party: withheld.
    assert "Listed Party" not in resp.text
    [adj] = data["sanctions_adjudications"]
    assert adj["reason"] == "Different date of birth from the listed party"
    assert "adjudicated_by_user_id" not in adj


async def test_dsar_user_audit_events_carry_the_subjects_own_ip(realdb):
    users = realdb.info("a").users
    tenant_mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    async with tenant_mk() as s:
        s.add(
            AuditLog(
                correlation_id=uuid.uuid4(),
                organization_id=org_id,
                actor_id=users["admin"],
                action="auth.login.success",
                entity_type="user",
                entity_id=users["admin"],
                details={"ip": "203.0.113.44", "other": "not exported"},
            )
        )
        await s.commit()

    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/privacy/dsar",
            json={"subject_type": "user", "identifier": realdb.email("a")},
        )
    assert resp.status_code == 200, resp.text
    events = resp.json()["data"]["audit_events"]["items"]
    login = next(e for e in events if e["action"] == "auth.login.success")
    assert login["ip"] == "203.0.113.44"
    assert "details" not in login
    assert "not exported" not in resp.text


async def test_erasure_user_clears_notifications_chat_name_prefs_and_out_of_office(
    realdb, monkeypatch
):
    """Employee erasure deletes their in-app notifications, clears the display
    name on chat messages they wrote (the body stays), empties their
    notification preferences and ends their own out-of-office (decisions
    §754)."""
    from datetime import UTC, datetime, timedelta

    from app.models.notification import Notification
    from app.models.supplier_chat import ChatAuthorRole, SupplierChatMessage, SupplierChatThread
    from app.models.user import User
    from app.services import privacy_erasure as erasure_mod

    async def _no_sessions(user_id):
        return []

    monkeypatch.setattr(erasure_mod, "revoke_user_sessions", _no_sessions)

    ctrl_mk = realdb.control_sessionmaker()
    tenant_mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    delegate_id = realdb.info("a").users["admin"]
    target_id = uuid.uuid4()
    target_email = f"erase-notif-{target_id}@{realdb.info('a').slug}.test"
    until = datetime.now(UTC) + timedelta(days=5)
    async with ctrl_mk() as s:
        s.add(
            User(
                id=target_id,
                email=target_email,
                full_name="Notified Person",
                hashed_password="x",
                is_active=True,
                organization_id=org_id,
                must_change_password=False,
            )
        )
        await s.flush()
        await add_member(
            s,
            await s.get(User, target_id),
            notification_prefs={"invoice_assigned": {"email": False}},
            delegate_to_id=delegate_id,
            delegate_until=until,
        )
        await s.commit()
    _, _, invoice_id = await _seed_vendor_with_records(tenant_mk, org_id, with_portal=False)
    msg_id, notif_id, other_notif_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with tenant_mk() as s:
        thread = SupplierChatThread(invoice_id=invoice_id, organization_id=org_id)
        s.add(thread)
        await s.flush()
        s.add_all(
            [
                SupplierChatMessage(
                    id=msg_id,
                    thread_id=thread.id,
                    author_role=ChatAuthorRole.ap_team,
                    author_user_id=target_id,
                    author_name="Notified Person",
                    body="Paying this Friday.",
                ),
                Notification(
                    id=notif_id,
                    organization_id=org_id,
                    recipient_user_id=target_id,
                    event_type="invoice_assigned",
                    entity_type="invoice",
                    title="Assigned to Notified Person",
                ),
                Notification(
                    id=other_notif_id,
                    organization_id=org_id,
                    recipient_user_id=delegate_id,
                    event_type="invoice_assigned",
                    entity_type="invoice",
                    title="Someone else's",
                ),
            ]
        )
        await s.commit()

    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.post(
                "/api/privacy/erasure",
                json={"subject_type": "user", "identifier": target_email, "confirm": True},
            )
        assert resp.status_code == 200, resp.text
        counts = resp.json()["record_counts"]
        assert counts["notifications_deleted"] == 1
        assert counts["chat_author_names_cleared"] == 1

        async with tenant_mk() as s:
            assert await s.get(Notification, notif_id) is None
            assert await s.get(Notification, other_notif_id) is not None
            msg = await s.get(SupplierChatMessage, msg_id)
            assert msg.author_name is None
            assert msg.body == "Paying this Friday."
            assert msg.author_user_id == target_id
        async with ctrl_mk() as s:
            assert await _membership_settings(s, target_id, "notification_prefs") == {}
            # Their own out-of-office ends with them (decisions §754): nothing
            # in flight is left for it to route: an approval still waiting on
            # them holds the erasure or goes to the owner first (§868).
            assert await _membership_settings(s, target_id, "delegate_to_id") is None
            assert await _membership_settings(s, target_id, "delegate_until") is None
    finally:
        async with tenant_mk() as s:
            await s.execute(
                Notification.__table__.delete().where(Notification.id == other_notif_id)
            )
            await s.commit()
        async with ctrl_mk() as s:
            await s.execute(User.__table__.delete().where(User.id == target_id))
            await s.commit()


@pytest.mark.asyncio
async def test_erasing_a_member_deletes_their_invitations_in_this_workspace_only(realdb):
    """#614 Phase 3 (decisions §703): a workspace's invitations of the erased
    person (their address and the name typed for them) go with the erasure;
    another workspace's invitation of the same address is that workspace's
    record and stays."""
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import delete

    from app.models.membership_invitation import MembershipInvitation
    from app.models.user import User
    from app.services.privacy_erasure import erase_user

    a, b = realdb.info("a"), realdb.info("b")
    user_id = uuid.uuid4()
    email = f"erase-inv-{user_id.hex[:8]}@example.test"
    async with realdb.control_sessionmaker()() as s:
        user = User(
            id=user_id,
            email=email,
            full_name="Erase Me",
            hashed_password=None,
            organization_id=a.org_id,
            is_active=True,
            must_change_password=False,
        )
        s.add(user)
        await s.flush()
        await add_member(s, user)
        exp = datetime.now(UTC) + timedelta(hours=1)
        here_accepted, here_pending, elsewhere = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        for inv_id, org_id, accepted in (
            (here_accepted, a.org_id, True),
            (here_pending, a.org_id, False),
            (elsewhere, b.org_id, False),
        ):
            s.add(
                MembershipInvitation(
                    id=inv_id,
                    organization_id=org_id,
                    email=email if not accepted else "old-address@example.test",
                    full_name="Typed",
                    token_hash=uuid.uuid4().hex,
                    via="admin",
                    expires_at=exp,
                    accepted_at=datetime.now(UTC) if accepted else None,
                    accepted_user_id=user_id if accepted else None,
                )
            )
        await s.commit()
    try:
        async with realdb.control_sessionmaker()() as s:
            await erase_user(subject_id=user_id, organization_id=a.org_id, control_db=s)
            await s.commit()
        async with realdb.control_sessionmaker()() as s:
            assert await s.get(MembershipInvitation, here_accepted) is None
            assert await s.get(MembershipInvitation, here_pending) is None
            assert await s.get(MembershipInvitation, elsewhere) is not None
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                delete(MembershipInvitation).where(MembershipInvitation.id == elsewhere)
            )
            await s.execute(delete(User).where(User.id == user_id))
            await s.commit()


async def test_dsar_bundle_never_carries_a_named_owners_address_from_audit_details(realdb):
    """§703 round 5: a partner staffer's audit rows naming a client's owner
    carry the owner's address in `details`. The staffer's own bundle lists
    the act (action, target, time) but never the address (Art. 15(4))."""
    users = realdb.info("a").users
    org_id = realdb.info("a").org_id
    named = f"named-owner-{uuid.uuid4().hex[:8]}@example.test"
    async with realdb.sessionmaker("a")() as s:
        s.add(
            AuditLog(
                correlation_id=uuid.uuid4(),
                organization_id=org_id,
                actor_id=users["admin"],
                action="partner.child_owner_named",
                entity_type="organization",
                entity_id=uuid.uuid4(),
                details={"owner_email": named, "partner_admins_notified": 0},
            )
        )
        await s.commit()

    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/privacy/dsar",
            json={"subject_type": "user", "identifier": realdb.email("a")},
        )
    assert resp.status_code == 200, resp.text
    items = resp.json()["data"]["audit_events"]["items"]
    assert any(e["action"] == "partner.child_owner_named" for e in items)
    assert named not in resp.text
