"""Real-DB coverage for the contracts router.

Covers ``backend/app/api/contracts.py`` end-to-end against the live test
tenants: repository CRUD, document upload, the lifecycle transitions
(activate / terminate / cancel / renew) with their 409 guards, the
spend-to-contract rollup (``services.contract_spend``), RBAC, tenant
isolation, audit rows, and exact ``Numeric`` money round-trips.
"""

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.models.contract import Contract, ContractLineItem
from app.models.invoice import Invoice, InvoiceStatus
from app.models.vendor import Vendor
from app.models.workflow import AuditLog
from tests.entity_scope_probe import two_entities


async def _add_vendor(mk, org_id, name="Globex Industrial") -> str:
    async with mk() as s:
        v = Vendor(organization_id=org_id, name=name)
        s.add(v)
        await s.commit()
        await s.refresh(v)
        return str(v.id)


async def _create_contract(c, vendor_id, **overrides) -> dict:
    body = {
        "contract_number": "MSA-2026-001",
        "title": "Master Services Agreement",
        "contract_type": "msa",
        "vendor_id": vendor_id,
        "currency": "USD",
        "total_value": "120000.00",
        "spend_limit": "100000.00",
        "end_date": "2027-01-01",
        "renewal_notice_days": 45,
    }
    body.update(overrides)
    resp = await c.post("/api/contracts", json=body)
    return resp


# ---------------------------------------------------------------------------
# create
# ---------------------------------------------------------------------------


async def test_create_contract_with_line_items(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)

    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await _create_contract(
            c,
            vendor_id,
            line_items=[
                {
                    "description": "Tier 1 support",
                    "quantity": "12",
                    "unit_price": "1000.00",
                    "total": "12000.00",
                    "gl_account": "6000",
                },
            ],
        )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["contract_number"] == "MSA-2026-001"
    assert body["status"] == "draft"
    assert body["contract_type"] == "msa"
    assert body["vendor_name"] == "Globex Industrial"
    assert len(body["line_items"]) == 1
    assert body["line_items"][0]["line_number"] == 1

    # Exact Decimal round-trip through Numeric(15, 2).
    async with mk() as s:
        contract = (await s.execute(select(Contract))).scalar_one()
        assert contract.total_value == Decimal("120000.00")
        assert contract.spend_limit == Decimal("100000.00")
        assert contract.organization_id == org_id
        # Audit row written on create.
        actions = (
            (await s.execute(select(AuditLog.action).where(AuditLog.entity_type == "contract")))
            .scalars()
            .all()
        )
        assert "contract.created" in actions


async def test_create_contract_unknown_vendor_404(realdb):
    import uuid

    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await _create_contract(c, str(uuid.uuid4()))
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# list + filters
# ---------------------------------------------------------------------------


async def test_list_and_filter(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)

    async with realdb.client(key="a", role="ap_manager") as c:
        await _create_contract(c, vendor_id, contract_number="C-AAA", contract_type="msa")
        await _create_contract(c, vendor_id, contract_number="C-BBB", contract_type="lease")

    # A clerk can read the repository even though it can't create.
    async with realdb.client(key="a", role="ap_clerk") as c:
        all_resp = await c.get("/api/contracts")
        assert all_resp.status_code == 200
        assert all_resp.json()["total"] >= 2

        typed = await c.get("/api/contracts?contract_type=lease")
        assert all(i["contract_type"] == "lease" for i in typed.json()["items"])

        searched = await c.get("/api/contracts?search=C-AAA")
        nums = [i["contract_number"] for i in searched.json()["items"]]
        assert "C-AAA" in nums and "C-BBB" not in nums


# ---------------------------------------------------------------------------
# spend rollup
# ---------------------------------------------------------------------------


async def test_spend_summary_over_limit(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)

    async with realdb.client(key="a", role="ap_manager") as c:
        created = (await _create_contract(c, vendor_id, spend_limit="1000.00")).json()
        contract_id = created["id"]

    # Link two invoices directly (the link endpoint lands in a later slice).
    import uuid

    async with mk() as s:
        for amt in (Decimal("600.00"), Decimal("700.00")):
            s.add(
                Invoice(
                    organization_id=org_id,
                    invoice_number=f"INV-{uuid.uuid4().hex[:6]}",
                    vendor_name="Globex Industrial",
                    amount=amt,
                    currency="USD",
                    status=InvoiceStatus.approved,
                    vendor_id=uuid.UUID(vendor_id),
                    contract_id=uuid.UUID(contract_id),
                )
            )
        # A rejected invoice must NOT count toward spend.
        s.add(
            Invoice(
                organization_id=org_id,
                invoice_number=f"INV-{uuid.uuid4().hex[:6]}",
                vendor_name="Globex Industrial",
                amount=Decimal("9999.00"),
                currency="USD",
                status=InvoiceStatus.rejected,
                vendor_id=uuid.UUID(vendor_id),
                contract_id=uuid.UUID(contract_id),
            )
        )
        await s.commit()

    async with realdb.client(key="a", role="ap_manager") as c:
        detail = (await c.get(f"/api/contracts/{contract_id}")).json()
    assert detail["spend"]["invoiced_total"] == 1300.0
    assert detail["spend"]["invoice_count"] == 2
    assert detail["spend"]["remaining"] == -300.0
    assert detail["spend"]["over_limit"] is True


async def test_spend_summary_excludes_foreign_currency_invoices(realdb):
    """A USD contract never sums a linked invoice denominated in another
    currency into its spend rollup — the legs don't convert."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)

    async with realdb.client(key="a", role="ap_manager") as c:
        created = (await _create_contract(c, vendor_id, spend_limit="1000.00")).json()
        contract_id = created["id"]

    async with mk() as s:
        s.add(
            Invoice(
                organization_id=org_id,
                invoice_number=f"INV-{uuid.uuid4().hex[:6]}",
                vendor_name="Globex Industrial",
                amount=Decimal("300.00"),
                currency="USD",
                status=InvoiceStatus.approved,
                vendor_id=uuid.UUID(vendor_id),
                contract_id=uuid.UUID(contract_id),
            )
        )
        s.add(
            Invoice(
                organization_id=org_id,
                invoice_number=f"INV-{uuid.uuid4().hex[:6]}",
                vendor_name="Globex Industrial",
                amount=Decimal("900.00"),
                currency="EUR",
                status=InvoiceStatus.approved,
                vendor_id=uuid.UUID(vendor_id),
                contract_id=uuid.UUID(contract_id),
            )
        )
        await s.commit()

    async with realdb.client(key="a", role="ap_manager") as c:
        detail = (await c.get(f"/api/contracts/{contract_id}")).json()
    assert detail["spend"]["invoiced_total"] == 300.0  # EUR row excluded, not added as 900
    assert detail["spend"]["invoice_count"] == 1
    assert detail["spend"]["over_limit"] is False


async def test_compliance_over_limit_excludes_foreign_currency(realdb):
    """The not-to-exceed compliance check never raises a false ``error``
    finding from a foreign-currency invoice inflating the cumulative sum."""
    from app.services.contract_compliance import evaluate_contract_compliance

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)

    async with realdb.client(key="a", role="ap_manager") as c:
        created = (
            await _create_contract(c, vendor_id, spend_limit="1000.00", not_to_exceed=True)
        ).json()
        contract_id = uuid.UUID(created["id"])

    async with mk() as s:
        # A prior EUR invoice that must not count toward the USD limit.
        s.add(
            Invoice(
                organization_id=org_id,
                invoice_number=f"INV-{uuid.uuid4().hex[:6]}",
                vendor_name="Globex Industrial",
                amount=Decimal("900.00"),
                currency="EUR",
                status=InvoiceStatus.approved,
                vendor_id=uuid.UUID(vendor_id),
                contract_id=contract_id,
            )
        )
        # The invoice under evaluation: $300 USD, well under the $1000 limit.
        new_invoice = Invoice(
            organization_id=org_id,
            invoice_number=f"INV-{uuid.uuid4().hex[:6]}",
            vendor_name="Globex Industrial",
            amount=Decimal("300.00"),
            currency="USD",
            status=InvoiceStatus.new,
            vendor_id=uuid.UUID(vendor_id),
            contract_id=contract_id,
        )
        s.add(new_invoice)
        await s.commit()
        await s.refresh(new_invoice)

    async with mk() as s:
        invoice = (
            await s.execute(select(Invoice).where(Invoice.id == new_invoice.id))
        ).scalar_one()
        findings = await evaluate_contract_compliance(s, invoice)
    assert not any("exceeds contract" in f["message"] for f in findings)


# ---------------------------------------------------------------------------
# update
# ---------------------------------------------------------------------------


async def test_update_contract(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)

    async with realdb.client(key="a", role="ap_manager") as c:
        contract_id = (await _create_contract(c, vendor_id)).json()["id"]
        resp = await c.patch(
            f"/api/contracts/{contract_id}",
            json={"title": "Renamed MSA", "spend_limit": "150000.00"},
        )
    assert resp.status_code == 200
    assert resp.json()["title"] == "Renamed MSA"
    assert resp.json()["spend_limit"] == 150000.0

    async with mk() as s:
        actions = (
            (await s.execute(select(AuditLog.action).where(AuditLog.action == "contract.updated")))
            .scalars()
            .all()
        )
        assert len(actions) >= 1


async def test_update_contract_audit_names_exactly_the_fields_that_changed(realdb):
    """A vendor re-point is audited (it used to be applied and never named, so a
    vendor-only edit wrote no row), a resent unchanged vendor is not, and a
    full-form save that changes nothing writes no row (#575)."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    other_vendor = await _add_vendor(mk, org_id, name="Initech Supply")

    async with realdb.client(key="a", role="ap_manager") as c:
        contract_id = (await _create_contract(c, vendor_id)).json()["id"]
        same = await c.patch(
            f"/api/contracts/{contract_id}",
            json={"vendor_id": vendor_id, "title": "Master Services Agreement"},
        )
        assert same.status_code == 200, same.text
        moved = await c.patch(
            f"/api/contracts/{contract_id}",
            json={"vendor_id": other_vendor, "title": "Master Services Agreement"},
        )
        assert moved.status_code == 200, moved.text

    async with mk() as s:
        rows = (
            (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.action == "contract.updated",
                        AuditLog.entity_id == uuid.UUID(contract_id),
                    )
                )
            )
            .scalars()
            .all()
        )
    assert [r.details["fields"] for r in rows] == [["vendor_id"]]


# ---------------------------------------------------------------------------
# the vendor link is entity-scoped
# ---------------------------------------------------------------------------


async def _add_entity_vendor(mk, org_id, entity_id, name) -> str:
    async with mk() as s:
        v = Vendor(
            organization_id=org_id, name=f"{name} {uuid.uuid4().hex[:6]}", entity_id=entity_id
        )
        s.add(v)
        await s.commit()
        return str(v.id)


async def _load_contract(mk, contract_id: str) -> Contract:
    async with mk() as s:
        return (
            await s.execute(select(Contract).where(Contract.id == uuid.UUID(contract_id)))
        ).scalar_one()


@pytest.mark.plan("scale")
async def test_create_refuses_another_entitys_vendor(realdb):
    """A contract created under subsidiary A cannot be struck against B's
    vendor: the same opaque 404 as an unknown id, and nothing written. A's own
    vendor and an unstamped (NULL-entity) one are both accepted."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    async with realdb.client(key="a", role="admin") as c:
        default_id, other_id = await two_entities(c, slug=f"ct-{uuid.uuid4().hex[:8]}")
        dflt, other = uuid.UUID(default_id), uuid.UUID(other_id)
        foreign = await _add_entity_vendor(mk, org_id, other, "UK Supplier")
        own = await _add_entity_vendor(mk, org_id, dflt, "US Supplier")
        unstamped = await _add_entity_vendor(mk, org_id, None, "Legacy Supplier")
        hdr = {"X-Entity-ID": default_id}

        number = f"CT-{uuid.uuid4().hex[:8]}"
        refused = await c.post(
            "/api/contracts",
            json={"contract_number": number, "title": "x", "vendor_id": foreign, "currency": "USD"},
            headers=hdr,
        )
        assert refused.status_code == 404, refused.text
        assert refused.json()["detail"] == "Vendor not found"
        async with mk() as s:
            written = (
                await s.execute(
                    select(func.count())
                    .select_from(Contract)
                    .where(Contract.contract_number == number)
                )
            ).scalar_one()
        assert written == 0

        ok = await c.post(
            "/api/contracts",
            json={"contract_number": number, "title": "x", "vendor_id": own, "currency": "USD"},
            headers=hdr,
        )
        assert ok.status_code == 201, ok.text
        legacy = await c.post(
            "/api/contracts",
            json={
                "contract_number": f"CT-{uuid.uuid4().hex[:8]}",
                "title": "x",
                "vendor_id": unstamped,
                "currency": "USD",
            },
            headers=hdr,
        )
        assert legacy.status_code == 201, legacy.text

    row = await _load_contract(mk, ok.json()["id"])
    assert row.entity_id == dflt
    assert str(row.vendor_id) == own


@pytest.mark.plan("scale")
async def test_update_refuses_another_entitys_vendor_even_from_consolidated_view(realdb):
    """A re-point is checked against the CONTRACT's entity, so the consolidated
    view (no selector) cannot move A's contract onto B's vendor either. The
    refused PATCH changes nothing and audits nothing; an unstamped vendor is
    still accepted."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    async with realdb.client(key="a", role="admin") as c:
        default_id, other_id = await two_entities(c, slug=f"cu-{uuid.uuid4().hex[:8]}")
        dflt, other = uuid.UUID(default_id), uuid.UUID(other_id)
        foreign = await _add_entity_vendor(mk, org_id, other, "UK Supplier")
        own = await _add_entity_vendor(mk, org_id, dflt, "US Supplier")
        unstamped = await _add_entity_vendor(mk, org_id, None, "Legacy Supplier")

        created = await _create_contract(c, own, contract_number=f"CT-{uuid.uuid4().hex[:8]}")
        assert created.status_code == 201, created.text
        contract_id = created.json()["id"]

        for headers in ({}, {"X-Entity-ID": default_id}):
            r = await c.patch(
                f"/api/contracts/{contract_id}",
                json={"vendor_id": foreign, "title": "Moved"},
                headers=headers,
            )
            assert r.status_code == 404, r.text
            assert r.json()["detail"] == "Vendor not found"

        row = await _load_contract(mk, contract_id)
        assert str(row.vendor_id) == own
        assert row.title == "Master Services Agreement"
        async with mk() as s:
            audits = (
                await s.execute(
                    select(func.count())
                    .select_from(AuditLog)
                    .where(
                        AuditLog.action == "contract.updated",
                        AuditLog.entity_id == uuid.UUID(contract_id),
                    )
                )
            ).scalar_one()
        assert audits == 0

        r = await c.patch(f"/api/contracts/{contract_id}", json={"vendor_id": unstamped})
        assert r.status_code == 200, r.text
        assert r.json()["vendor_id"] == unstamped


async def test_single_entity_tenant_vendor_link_unchanged(realdb):
    """With only the default entity, a vendor stamped to it links on create and
    update with or without the selector — the scope check is invisible."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    async with realdb.client(key="a", role="ap_manager") as c:
        listing = await c.get("/api/entities")
        assert listing.status_code == 200, listing.text
        entities = listing.json()
        assert len(entities) == 1
        default_id = entities[0]["id"]
        stamped = await _add_entity_vendor(mk, org_id, uuid.UUID(default_id), "Globex")
        other = await _add_entity_vendor(mk, org_id, uuid.UUID(default_id), "Initech")

        plain = await _create_contract(c, stamped, contract_number=f"CT-{uuid.uuid4().hex[:8]}")
        assert plain.status_code == 201, plain.text
        scoped = await c.post(
            "/api/contracts",
            json={
                "contract_number": f"CT-{uuid.uuid4().hex[:8]}",
                "title": "x",
                "vendor_id": stamped,
                "currency": "USD",
            },
            headers={"X-Entity-ID": default_id},
        )
        assert scoped.status_code == 201, scoped.text
        r = await c.patch(f"/api/contracts/{plain.json()['id']}", json={"vendor_id": other})
        assert r.status_code == 200, r.text
        assert r.json()["vendor_id"] == other


# ---------------------------------------------------------------------------
# lifecycle
# ---------------------------------------------------------------------------


async def test_lifecycle_activate_terminate(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)

    async with realdb.client(key="a", role="ap_manager") as c:
        contract_id = (await _create_contract(c, vendor_id)).json()["id"]

        activated = await c.post(f"/api/contracts/{contract_id}/activate")
        assert activated.status_code == 200
        assert activated.json()["status"] == "active"

        # Can't activate an already-active contract.
        again = await c.post(f"/api/contracts/{contract_id}/activate")
        assert again.status_code == 409

        terminated = await c.post(f"/api/contracts/{contract_id}/terminate")
        assert terminated.status_code == 200
        assert terminated.json()["status"] == "terminated"


async def test_renew_extends_and_clears_alert(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)

    async with realdb.client(key="a", role="ap_manager") as c:
        contract_id = (await _create_contract(c, vendor_id, end_date="2027-01-01")).json()["id"]
        await c.post(f"/api/contracts/{contract_id}/activate")

        # Renewing to an earlier date is rejected.
        bad = await c.post(f"/api/contracts/{contract_id}/renew", json={"end_date": "2026-06-01"})
        assert bad.status_code == 400

        renewed = await c.post(
            f"/api/contracts/{contract_id}/renew",
            json={"end_date": "2028-01-01", "spend_limit": "200000.00"},
        )
    assert renewed.status_code == 200
    assert renewed.json()["end_date"] == "2028-01-01"
    assert renewed.json()["status"] == "active"
    assert renewed.json()["renewal_alert_sent_at"] is None


# ---------------------------------------------------------------------------
# delete
# ---------------------------------------------------------------------------


async def test_delete_guarded_by_status(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)

    async with realdb.client(key="a", role="ap_manager") as c:
        contract_id = (await _create_contract(c, vendor_id)).json()["id"]
        await c.post(f"/api/contracts/{contract_id}/activate")

        # Active contract cannot be deleted.
        blocked = await c.delete(f"/api/contracts/{contract_id}")
        assert blocked.status_code == 409

        await c.post(f"/api/contracts/{contract_id}/cancel")
        ok = await c.delete(f"/api/contracts/{contract_id}")
        assert ok.status_code == 204


# ---------------------------------------------------------------------------
# RBAC + tenant isolation
# ---------------------------------------------------------------------------


async def test_clerk_cannot_create(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)

    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await _create_contract(c, vendor_id)
    assert resp.status_code == 403


async def test_tenant_isolation(realdb):
    mk_a = realdb.sessionmaker("a")
    org_a = realdb.info("a").org_id
    vendor_a = await _add_vendor(mk_a, org_a)

    async with realdb.client(key="a", role="ap_manager") as c:
        contract_id = (await _create_contract(c, vendor_a, contract_number="ISO-A")).json()["id"]

    # Tenant B must not see tenant A's contract.
    async with realdb.client(key="b", role="ap_manager") as c:
        resp = await c.get(f"/api/contracts/{contract_id}")
        assert resp.status_code == 404
        listing = await c.get("/api/contracts?search=ISO-A")
        assert listing.json()["total"] == 0


# ---------------------------------------------------------------------------
# document upload
# ---------------------------------------------------------------------------


async def test_upload_document(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)

    async with realdb.client(key="a", role="ap_manager") as c:
        contract_id = (await _create_contract(c, vendor_id)).json()["id"]
        resp = await c.post(
            f"/api/contracts/{contract_id}/upload",
            files={"file": ("contract.pdf", b"%PDF-1.4 fake", "application/pdf")},
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["file_key"].startswith(f"{org_id}/contracts/{contract_id}/")
    assert body["file_url"].startswith("/api/contracts/file/")

    async with mk() as s:
        actions = (
            await s.execute(
                select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.action == "contract.document_uploaded")
            )
        ).scalar()
        assert actions >= 1


# ---------------------------------------------------------------------------
# spend-to-contract linking (invoices router)
# ---------------------------------------------------------------------------


async def _add_invoice(mk, org_id, vendor_id, *, amount="500.00") -> str:
    import uuid

    async with mk() as s:
        inv = Invoice(
            organization_id=org_id,
            invoice_number=f"INV-{uuid.uuid4().hex[:6]}",
            vendor_name="Globex Industrial",
            amount=Decimal(amount),
            currency="USD",
            status=InvoiceStatus.approved,
            vendor_id=uuid.UUID(vendor_id),
        )
        s.add(inv)
        await s.commit()
        await s.refresh(inv)
        return str(inv.id)


async def test_link_and_unlink_contract(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)

    async with realdb.client(key="a", role="ap_manager") as c:
        contract_id = (await _create_contract(c, vendor_id, spend_limit="1000.00")).json()["id"]
        invoice_id = await _add_invoice(mk, org_id, vendor_id, amount="400.00")

        linked = await c.post(
            f"/api/invoices/{invoice_id}/link-contract", json={"contract_id": contract_id}
        )
        assert linked.status_code == 200, linked.text
        assert linked.json()["contract_id"] == contract_id

        # Spend rollup now reflects the linked invoice.
        detail = (await c.get(f"/api/contracts/{contract_id}")).json()
        assert detail["spend"]["invoiced_total"] == 400.0
        assert detail["spend"]["invoice_count"] == 1

        unlinked = await c.post(f"/api/invoices/{invoice_id}/unlink-contract")
        assert unlinked.status_code == 200
        assert unlinked.json()["contract_id"] is None

        detail2 = (await c.get(f"/api/contracts/{contract_id}")).json()
        assert detail2["spend"]["invoice_count"] == 0

    async with mk() as s:
        actions = (
            (
                await s.execute(
                    select(AuditLog.action).where(
                        AuditLog.action.in_(
                            ["invoice.contract_linked", "invoice.contract_unlinked"]
                        )
                    )
                )
            )
            .scalars()
            .all()
        )
        assert "invoice.contract_linked" in actions
        assert "invoice.contract_unlinked" in actions


async def test_compliance_over_not_to_exceed_limit(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)

    async with realdb.client(key="a", role="ap_manager") as c:
        contract_id = (
            await _create_contract(c, vendor_id, spend_limit="1000.00", not_to_exceed=True)
        ).json()["id"]
        invoice_id = await _add_invoice(mk, org_id, vendor_id, amount="1500.00")

        linked = await c.post(
            f"/api/invoices/{invoice_id}/link-contract", json={"contract_id": contract_id}
        )
    assert linked.status_code == 200
    warnings = linked.json()["warnings"] or []
    compliance = [w for w in warnings if w["type"] == "contract_noncompliant"]
    assert compliance, warnings
    assert any(w["severity"] == "error" for w in compliance)  # not_to_exceed → error

    # A contract_noncompliant exception was raised for the queue.
    async with mk() as s:
        from app.models.exception import Exception as APException

        cnt = (
            await s.execute(
                select(func.count())
                .select_from(APException)
                .where(APException.exception_type == "contract_noncompliant")
            )
        ).scalar()
        assert cnt >= 1


async def test_compliance_expired_contract(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)

    async with realdb.client(key="a", role="ap_manager") as c:
        # Contract already expired.
        contract_id = (
            await _create_contract(c, vendor_id, end_date="2020-01-01", spend_limit=None)
        ).json()["id"]
        invoice_id = await _add_invoice(mk, org_id, vendor_id, amount="100.00")

        linked = await c.post(
            f"/api/invoices/{invoice_id}/link-contract", json={"contract_id": contract_id}
        )
    warnings = linked.json()["warnings"] or []
    assert any(
        w["type"] == "contract_noncompliant" and "expired" in w["message"] for w in warnings
    ), warnings


async def test_link_unknown_contract_404(realdb):
    import uuid

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    invoice_id = await _add_invoice(mk, org_id, vendor_id)

    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            f"/api/invoices/{invoice_id}/link-contract",
            json={"contract_id": str(uuid.uuid4())},
        )
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# contract-based PO creation
# ---------------------------------------------------------------------------


async def test_create_po_from_contract(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)

    async with realdb.client(key="a", role="ap_manager") as c:
        contract_id = (
            await _create_contract(
                c,
                vendor_id,
                line_items=[
                    {
                        "description": "Licenses",
                        "quantity": "10",
                        "unit_price": "100.00",
                        "total": "1000.00",
                    },
                    {
                        "description": "Onboarding",
                        "quantity": "1",
                        "unit_price": "2500.00",
                        "total": "2500.00",
                    },
                ],
            )
        ).json()["id"]
        await c.post(f"/api/contracts/{contract_id}/activate")

        resp = await c.post(f"/api/contracts/{contract_id}/create-po", json={})
    assert resp.status_code == 201, resp.text
    po = resp.json()
    assert po["vendor_id"] == vendor_id
    # Total auto-derived from line-item totals: 1000 + 2500.
    assert po["total"] == 3500.0
    assert len(po["line_items"]) == 2
    assert po["contract_id"] == contract_id

    # PO persisted + audit row written.
    async with mk() as s:
        from app.models.procurement import PurchaseOrder

        stored = (
            await s.execute(select(PurchaseOrder).where(PurchaseOrder.id == uuid.UUID(po["id"])))
        ).scalar_one()
        assert stored.total == Decimal("3500.00")
        actions = (
            (
                await s.execute(
                    select(AuditLog.action).where(AuditLog.action == "contract.po_created")
                )
            )
            .scalars()
            .all()
        )
        assert len(actions) >= 1


async def test_create_po_from_contract_is_denominated_in_the_contracts_currency(realdb):
    """The PO's total is the contract's figures, so it carries the contract's code.

    Before `purchase_orders.currency` existed the PO recorded none, and every
    surface labelled a GBP contract's PO with the org's currency (decisions §197).
    """
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)

    async with realdb.client(key="a", role="ap_manager") as c:
        contract_id = (await _create_contract(c, vendor_id, currency="GBP")).json()["id"]
        await c.post(f"/api/contracts/{contract_id}/activate")
        resp = await c.post(f"/api/contracts/{contract_id}/create-po", json={})
    assert resp.status_code == 201, resp.text
    assert resp.json()["currency"] == "GBP"

    async with mk() as s:
        from app.models.procurement import PurchaseOrder

        stored = (
            await s.execute(
                select(PurchaseOrder).where(PurchaseOrder.id == uuid.UUID(resp.json()["id"]))
            )
        ).scalar_one()
    assert stored.currency == "GBP"


_TWO_LINES = [
    {"description": "Licenses", "quantity": "10", "unit_price": "100.00", "total": "1000.00"},
    {"description": "Onboarding", "quantity": "1", "unit_price": "2500.00", "total": "2500.00"},
]


async def _contract_line_ids(c, contract_id: str) -> dict[str, str]:
    body = (await c.get(f"/api/contracts/{contract_id}")).json()
    return {li["description"]: li["id"] for li in body["line_items"]}


async def test_create_po_with_a_stated_total_copies_no_lines(realdb):
    """A total the caller states is not the contract's lines: copying every
    line put 3,500 of lines on a 500 PO (decisions §831). With none named the
    PO carries none."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    async with realdb.client(key="a", role="ap_manager") as c:
        cid = (await _create_contract(c, vendor_id, line_items=_TWO_LINES)).json()["id"]
        await c.post(f"/api/contracts/{cid}/activate")
        resp = await c.post(f"/api/contracts/{cid}/create-po", json={"total": "500.00"})
    assert resp.status_code == 201, resp.text
    assert resp.json()["total"] == 500.0
    assert resp.json()["line_items"] == []


async def test_create_po_takes_only_the_named_lines(realdb):
    """Named lines are copied whole, and only they; with no stated total the PO
    is their sum."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    async with realdb.client(key="a", role="ap_manager") as c:
        cid = (await _create_contract(c, vendor_id, line_items=_TWO_LINES)).json()["id"]
        await c.post(f"/api/contracts/{cid}/activate")
        ids = await _contract_line_ids(c, cid)

        stated = await c.post(
            f"/api/contracts/{cid}/create-po",
            json={"total": "1200.00", "line_item_ids": [ids["Licenses"]]},
        )
        derived = await c.post(
            f"/api/contracts/{cid}/create-po", json={"line_item_ids": [ids["Onboarding"]]}
        )
    assert stated.status_code == 201, stated.text
    assert stated.json()["total"] == 1200.0
    assert [li["description"] for li in stated.json()["line_items"]] == ["Licenses"]
    assert stated.json()["line_items"][0]["total"] == 1000.0
    assert derived.status_code == 201, derived.text
    assert derived.json()["total"] == 2500.0
    assert [li["description"] for li in derived.json()["line_items"]] == ["Onboarding"]


async def test_create_po_refuses_named_lines_past_its_total(realdb):
    """A PO's lines never state more than the PO: named lines summing past the
    stated total are a coded 422 naming both figures, and nothing is made."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    async with realdb.client(key="a", role="ap_manager") as c:
        cid = (await _create_contract(c, vendor_id, line_items=_TWO_LINES)).json()["id"]
        await c.post(f"/api/contracts/{cid}/activate")
        ids = await _contract_line_ids(c, cid)
        resp = await c.post(
            f"/api/contracts/{cid}/create-po",
            json={"total": "3499.99", "line_item_ids": list(ids.values())},
        )
        exact = await c.post(
            f"/api/contracts/{cid}/create-po",
            json={"total": "3500.00", "line_item_ids": list(ids.values())},
        )
    assert resp.status_code == 422, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "contract_po_lines_exceed_total"
    assert detail["params"] == {"lines_total": "3500.00", "total": "3499.99", "currency": "USD"}
    assert exact.status_code == 201, exact.text
    assert len(exact.json()["line_items"]) == 2
    assert len(await _pos_of(mk, cid)) == 1


async def test_create_po_refuses_a_line_that_is_not_the_contracts(realdb):
    """Another contract's line, an unknown id, or one line named twice is a
    coded 422 — never silently dropped or copied twice."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    async with realdb.client(key="a", role="ap_manager") as c:
        cid = (await _create_contract(c, vendor_id, line_items=_TWO_LINES)).json()["id"]
        other = (
            await _create_contract(
                c, vendor_id, contract_number="MSA-OTHER", line_items=_TWO_LINES[:1]
            )
        ).json()["id"]
        await c.post(f"/api/contracts/{cid}/activate")
        ids = await _contract_line_ids(c, cid)
        foreign = (await _contract_line_ids(c, other))["Licenses"]
        for named in ([foreign], [str(uuid.uuid4())], [ids["Licenses"], ids["Licenses"]]):
            r = await c.post(
                f"/api/contracts/{cid}/create-po",
                json={"total": "5000.00", "line_item_ids": named},
            )
            assert r.status_code == 422, (named, r.text)
            assert r.json()["detail"]["code"] == "contract_po_line_unknown"
    assert await _pos_of(mk, cid) == []


async def test_renewal_alert_sweep(realdb):
    from datetime import date, timedelta

    from app.models.notification import Notification
    from app.services.contract_renewal import notify_renewals_once

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    today = date.today()

    async with realdb.client(key="a", role="ap_manager") as c:
        # Within the 30-day notice window → should alert.
        due_id = (
            await _create_contract(c, vendor_id, end_date=(today + timedelta(days=10)).isoformat())
        ).json()["id"]
        await c.post(f"/api/contracts/{due_id}/activate")
        # Far outside the window → should NOT alert.
        far_id = (
            await _create_contract(
                c,
                vendor_id,
                contract_number="FAR-001",
                end_date=(today + timedelta(days=900)).isoformat(),
            )
        ).json()["id"]
        await c.post(f"/api/contracts/{far_id}/activate")

    result = await notify_renewals_once(today=today)
    assert result.alerts_sent >= 1

    async with mk() as s:
        due_notes = (
            (
                await s.execute(
                    select(Notification).where(
                        Notification.event_type == "contract_renewal_due",
                        Notification.entity_id == uuid.UUID(due_id),
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(due_notes) >= 1
        assert due_notes[0].entity_type == "contract"

        far_notes = (
            await s.execute(
                select(func.count())
                .select_from(Notification)
                .where(Notification.entity_id == uuid.UUID(far_id))
            )
        ).scalar()
        assert far_notes == 0

        due = (
            await s.execute(select(Contract).where(Contract.id == uuid.UUID(due_id)))
        ).scalar_one()
        assert due.renewal_alert_sent_at is not None

    # Idempotent: a second sweep sends no new alert for the already-alerted one.
    before = len(due_notes)
    await notify_renewals_once(today=today)
    async with mk() as s:
        after = (
            await s.execute(
                select(func.count())
                .select_from(Notification)
                .where(
                    Notification.event_type == "contract_renewal_due",
                    Notification.entity_id == uuid.UUID(due_id),
                )
            )
        ).scalar()
    assert after == before


async def test_renewal_alert_not_stamped_when_dispatch_reached_nobody(realdb, monkeypatch):
    """`renewal_alert_sent_at` is the suppress-forever marker for a contract's
    whole remaining term — only `POST /api/contracts/{id}/renew` clears it — so
    it must record a warning that actually went out.

    `notify_event` never raises; with `FEOH_NOTIFICATIONS_ENABLED` off it
    returns having done nothing, and the sweep stamped the marker anyway and
    counted an `alerts_sent`. The AP manager was then never told this contract
    was coming up for renewal, and no failure was recorded anywhere.
    """
    from datetime import date, timedelta

    from app.config import settings as app_settings
    from app.models.notification import Notification
    from app.services.contract_renewal import notify_renewals_once

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    today = date.today()

    async with realdb.client(key="a", role="ap_manager") as c:
        cid = (
            await _create_contract(
                c,
                vendor_id,
                contract_number="MUTED-001",
                end_date=(today + timedelta(days=10)).isoformat(),
            )
        ).json()["id"]
        await c.post(f"/api/contracts/{cid}/activate")

    monkeypatch.setattr(app_settings, "notifications_enabled", False)
    result = await notify_renewals_once(today=today)

    async with mk() as s:
        contract = (
            await s.execute(select(Contract).where(Contract.id == uuid.UUID(cid)))
        ).scalar_one()
        notes = (
            await s.execute(
                select(func.count())
                .select_from(Notification)
                .where(Notification.entity_id == uuid.UUID(cid))
            )
        ).scalar()

    assert notes == 0  # nothing was actually sent…
    assert contract.renewal_alert_sent_at is None, (
        "the alert marker was stamped for a warning nobody received — the "
        "renewal would never be raised again for this term"
    )
    assert result.alerts_sent == 0


async def test_renewal_sweep_expires_overdue_contracts(realdb):
    """Issue #186 — ``expired`` was never set at runtime. The renewal sweep's
    end-of-term expiry pass must transition an over-term ``active`` contract
    to ``expired`` (audited, idempotent) while leaving a still-current, a
    ``terminated``, and a ``cancelled`` contract untouched."""
    from datetime import date, timedelta

    from app.models.contract import ContractStatus
    from app.services.contract_renewal import notify_renewals_once

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    today = date.today()

    async with realdb.client(key="a", role="ap_manager") as c:
        # Active, end_date in the past -> should expire.
        overdue_id = (
            await _create_contract(
                c,
                vendor_id,
                contract_number="OVERDUE-001",
                end_date=(today - timedelta(days=5)).isoformat(),
            )
        ).json()["id"]
        await c.post(f"/api/contracts/{overdue_id}/activate")

        # Active, end_date still in the future -> must stay active.
        future_id = (
            await _create_contract(
                c,
                vendor_id,
                contract_number="FUTURE-001",
                end_date=(today + timedelta(days=30)).isoformat(),
            )
        ).json()["id"]
        await c.post(f"/api/contracts/{future_id}/activate")

        # Already terminated, end_date in the past -> must stay terminated,
        # never get swept into `expired`.
        terminated_id = (
            await _create_contract(
                c,
                vendor_id,
                contract_number="TERMINATED-001",
                end_date=(today - timedelta(days=5)).isoformat(),
            )
        ).json()["id"]
        await c.post(f"/api/contracts/{terminated_id}/activate")
        await c.post(f"/api/contracts/{terminated_id}/terminate")

        # Already cancelled, end_date in the past -> must stay cancelled.
        cancelled_id = (
            await _create_contract(
                c,
                vendor_id,
                contract_number="CANCELLED-001",
                end_date=(today - timedelta(days=5)).isoformat(),
            )
        ).json()["id"]
        await c.post(f"/api/contracts/{cancelled_id}/cancel")

    result = await notify_renewals_once(today=today)
    assert result.contracts_expired >= 1

    async with mk() as s:
        overdue = (
            await s.execute(select(Contract).where(Contract.id == uuid.UUID(overdue_id)))
        ).scalar_one()
        assert overdue.status == ContractStatus.expired

        future = (
            await s.execute(select(Contract).where(Contract.id == uuid.UUID(future_id)))
        ).scalar_one()
        assert future.status == ContractStatus.active

        terminated = (
            await s.execute(select(Contract).where(Contract.id == uuid.UUID(terminated_id)))
        ).scalar_one()
        assert terminated.status == ContractStatus.terminated

        cancelled = (
            await s.execute(select(Contract).where(Contract.id == uuid.UUID(cancelled_id)))
        ).scalar_one()
        assert cancelled.status == ContractStatus.cancelled

        expired_actions = (
            (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.action == "contract.expired",
                        AuditLog.entity_id == uuid.UUID(overdue_id),
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(expired_actions) == 1

    # Idempotent: a second sweep on an already-expired contract is a no-op —
    # no re-expiry, no second audit row.
    result2 = await notify_renewals_once(today=today)
    assert result2.contracts_expired == 0

    async with mk() as s:
        expired_actions_after = (
            (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.action == "contract.expired",
                        AuditLog.entity_id == uuid.UUID(overdue_id),
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(expired_actions_after) == 1


async def test_run_renewal_loop_failure_logs_exception_class_not_message(caplog):
    """The contract-renewal background loop's top-level catch must log only
    the exception CLASS, never the raw message — an org/tenant-DB error
    string could carry PII (PII-out-of-logs invariant). DB-free: mirrors the
    equivalent loop-resilience tests in test_extraction_reaper.py /
    test_approval_escalation.py / test_audit_log_shipper.py."""
    import asyncio
    import logging
    from unittest.mock import patch

    from app.services import contract_renewal

    # Stands in for a fragment an org/tenant-DB error can carry in `str(exc)`.
    # Must never reach a log record — only the exception CLASS may.
    pii_sentinel = "SECRET_ACCOUNT_1234567890"

    async def flaky():
        raise RuntimeError(pii_sentinel)

    with (
        patch.object(contract_renewal, "notify_renewals_once", flaky),
        patch.object(contract_renewal.settings, "contract_renewal_interval_seconds", 0.01),
        caplog.at_level(logging.ERROR, logger=contract_renewal.logger.name),
    ):
        task = asyncio.create_task(contract_renewal.run_renewal_loop())
        await asyncio.sleep(0.05)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert errors, "expected an ERROR log for the failed sweep"
    for record in errors:
        assert pii_sentinel not in record.getMessage()
    assert any("RuntimeError" in r.getMessage() for r in errors)


async def test_create_po_from_cancelled_contract_409(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)

    async with realdb.client(key="a", role="ap_manager") as c:
        contract_id = (await _create_contract(c, vendor_id)).json()["id"]
        await c.post(f"/api/contracts/{contract_id}/cancel")
        resp = await c.post(f"/api/contracts/{contract_id}/create-po", json={})
    assert resp.status_code == 409


# ---------------------------------------------------------------------------
# An invoice recording no currency matches no contract (decisions §466).
# ---------------------------------------------------------------------------


class _ComplianceDb:
    """Answers `evaluate_contract_compliance`'s two queries in order: the
    contract load, then the prior-spend sum. Records how many ran."""

    def __init__(self, contract, prior):
        self._answers = [contract, prior]
        self.calls = 0

    async def execute(self, *_a, **_k):
        from types import SimpleNamespace

        value = self._answers[self.calls]
        self.calls += 1
        return SimpleNamespace(scalar_one_or_none=lambda: value, scalar=lambda: value)


def _usd_contract(**overrides):
    from types import SimpleNamespace

    from app.models.contract import ContractStatus

    fields = dict(
        id=uuid.uuid4(),
        contract_number="MSA-NTE",
        vendor_id=None,
        status=ContractStatus.active,
        start_date=None,
        end_date=None,
        currency="USD",
        spend_limit=Decimal("1000.00"),
        not_to_exceed=True,
        terms={},
    )
    fields.update(overrides)
    return SimpleNamespace(**fields)


def _contract_invoice(currency):
    from types import SimpleNamespace

    return SimpleNamespace(
        id=uuid.uuid4(),
        contract_id=uuid.uuid4(),
        invoice_date=None,
        vendor_id=None,
        amount=Decimal("1500.00"),
        currency=currency,
        gl_account=None,
    )


@pytest.mark.parametrize("currency", [None, "", "   ", "US", "12$"])
async def test_a_code_less_invoice_does_not_match_a_usd_contract(currency):
    """Its blank used to read as USD, so a code-less figure was summed with the
    contract's USD spend and measured against its USD limit. It now matches
    nothing: the spend query never runs and no USD finding is reported."""
    from app.services.contract_compliance import evaluate_contract_compliance

    db = _ComplianceDb(_usd_contract(), Decimal("0"))
    findings = await evaluate_contract_compliance(db, _contract_invoice(currency))

    assert db.calls == 1  # the contract load only; no USD spend sum
    assert not [f for f in findings if f["code"].startswith("contract_spend_limit")]


@pytest.mark.parametrize("currency", ["USD", " usd ", "usd"])
async def test_a_usd_invoice_still_matches_a_usd_contract(currency):
    from app.services.contract_compliance import evaluate_contract_compliance

    db = _ComplianceDb(_usd_contract(), Decimal("0"))
    findings = await evaluate_contract_compliance(db, _contract_invoice(currency))

    assert db.calls == 2
    assert [f["code"] for f in findings] == ["contract_spend_limit_exceeded_not_to_exceed"]


# ---------------------------------------------------------------------------
# An invoice the limit cannot measure says so (decisions §472).
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("not_to_exceed", "severity"), [(True, "error"), (False, "warning")])
async def test_an_other_currency_invoice_reports_the_unchecked_limit(not_to_exceed, severity):
    """A EUR invoice on a USD contract is neither summed nor converted: no
    spend query runs, and the finding names both codes at the severity the
    spend-limit finding would carry."""
    from app.services.contract_compliance import evaluate_contract_compliance

    db = _ComplianceDb(_usd_contract(not_to_exceed=not_to_exceed), Decimal("0"))
    findings = await evaluate_contract_compliance(db, _contract_invoice(" eur "))

    assert db.calls == 1  # no spend sum, so no rate was ever needed
    assert findings == [
        {
            "type": "contract_noncompliant",
            "severity": severity,
            "message": "Invoice is in EUR but contract MSA-NTE is in USD — "
            "its spend limit was not checked",
            "code": "contract_currency_mismatch",
            "params": {
                "invoiceCurrency": "EUR",
                "contractNumber": "MSA-NTE",
                "contractCurrency": "USD",
            },
        }
    ]


@pytest.mark.parametrize(("not_to_exceed", "severity"), [(True, "error"), (False, "warning")])
@pytest.mark.parametrize("currency", [None, "", "   ", "US", "12$"])
async def test_a_code_less_invoice_reports_the_unchecked_limit(currency, not_to_exceed, severity):
    from app.services.contract_compliance import evaluate_contract_compliance

    db = _ComplianceDb(_usd_contract(not_to_exceed=not_to_exceed), Decimal("0"))
    findings = await evaluate_contract_compliance(db, _contract_invoice(currency))

    assert db.calls == 1
    assert [(f["code"], f["severity"], f["params"]) for f in findings] == [
        (
            "contract_currency_mismatch_invoice_currency_unknown",
            severity,
            {"contractNumber": "MSA-NTE", "contractCurrency": "USD"},
        )
    ]


async def test_a_same_currency_invoice_is_measured_as_before_without_not_to_exceed():
    from app.services.contract_compliance import evaluate_contract_compliance

    db = _ComplianceDb(_usd_contract(not_to_exceed=False), Decimal("0"))
    findings = await evaluate_contract_compliance(db, _contract_invoice("USD"))

    assert db.calls == 2
    assert [(f["code"], f["severity"]) for f in findings] == [
        ("contract_spend_limit_exceeded", "warning")
    ]


async def test_a_same_currency_invoice_under_the_limit_reports_nothing():
    from app.services.contract_compliance import evaluate_contract_compliance

    db = _ComplianceDb(_usd_contract(spend_limit=Decimal("1500.00")), Decimal("0"))
    assert await evaluate_contract_compliance(db, _contract_invoice("USD")) == []
    assert db.calls == 2


@pytest.mark.parametrize("currency", ["EUR", None])
async def test_a_contract_without_a_limit_reports_no_currency_finding(currency):
    """Nothing to measure, so nothing unmeasured: the currency finding is about
    the limit, not about the contract's currency as such."""
    from app.services.contract_compliance import evaluate_contract_compliance

    db = _ComplianceDb(_usd_contract(spend_limit=None), Decimal("0"))
    assert await evaluate_contract_compliance(db, _contract_invoice(currency)) == []


def test_only_an_error_contract_finding_is_a_contract_cap():
    from types import SimpleNamespace

    from app.services.invoice_warning_catalog import warning
    from app.services.invoice_warnings import has_contract_cap_warning

    def inv(*ws):
        return SimpleNamespace(warnings=list(ws))

    mismatch = dict(invoiceCurrency="EUR", contractNumber="C-1", contractCurrency="USD")
    assert has_contract_cap_warning(inv(warning("contract_currency_mismatch", "error", **mismatch)))
    assert not has_contract_cap_warning(
        inv(warning("contract_currency_mismatch", "warning", **mismatch))
    )
    assert not has_contract_cap_warning(
        inv(warning("contract_vendor_mismatch", "warning", contractNumber="C-1"))
    )
    assert not has_contract_cap_warning(inv())
    assert not has_contract_cap_warning(SimpleNamespace(warnings=None))


async def _link_eur_invoice(realdb, *, not_to_exceed: bool):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    async with mk() as s:
        inv = Invoice(
            organization_id=org_id,
            invoice_number=f"INV-{uuid.uuid4().hex[:6]}",
            vendor_name="Globex Industrial",
            amount=Decimal("300.00"),
            currency="EUR",
            status=InvoiceStatus.ready_for_review,
            vendor_id=uuid.UUID(vendor_id),
        )
        s.add(inv)
        await s.commit()
        invoice_id = str(inv.id)
    async with realdb.client(key="a", role="ap_manager") as c:
        contract_id = (
            await _create_contract(c, vendor_id, spend_limit="1000.00", not_to_exceed=not_to_exceed)
        ).json()["id"]
        linked = await c.post(
            f"/api/invoices/{invoice_id}/link-contract", json={"contract_id": contract_id}
        )
    assert linked.status_code == 200, linked.text
    return mk, uuid.UUID(invoice_id), linked.json()["warnings"] or []


@pytest.mark.parametrize(
    ("not_to_exceed", "severity", "refusal"),
    [(True, "error", "contract_cap"), (False, "warning", None)],
)
async def test_linking_an_other_currency_invoice_warns_and_gates_unattended_approval(
    realdb, not_to_exceed, severity, refusal
):
    """Through the real link route: the EUR invoice on a USD contract carries
    the finding, and only a not-to-exceed contract stops the unattended doors
    (`po_match_hold_refusal`, which extraction's auto-approve and
    `/complete`'s floor both ask)."""
    from app.services.invoice_warnings import po_match_hold_refusal

    mk, invoice_id, warnings = await _link_eur_invoice(realdb, not_to_exceed=not_to_exceed)

    found = [w for w in warnings if w.get("code") == "contract_currency_mismatch"]
    assert [(w["severity"], w["params"]["invoiceCurrency"]) for w in found] == [(severity, "EUR")]
    assert not [w for w in warnings if w.get("code", "").startswith("contract_spend_limit")]

    async with mk() as s:
        invoice = (await s.execute(select(Invoice).where(Invoice.id == invoice_id))).scalar_one()
        assert await po_match_hold_refusal(s, invoice, approver_id=None, org_settings={}) == refusal


async def test_linking_a_same_currency_over_limit_invoice_gates_unattended_approval(realdb):
    """The same-currency breach through the real link route: a USD invoice over
    a USD not-to-exceed limit carries the error finding, and the unattended
    doors refuse it as `contract_cap`."""
    import uuid

    from app.services.invoice_warnings import po_match_hold_refusal

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    async with mk() as s:
        inv = Invoice(
            organization_id=org_id,
            invoice_number=f"INV-{uuid.uuid4().hex[:6]}",
            vendor_name="Globex Industrial",
            amount=Decimal("1500.00"),
            currency="USD",
            status=InvoiceStatus.ready_for_review,
            vendor_id=uuid.UUID(vendor_id),
        )
        s.add(inv)
        await s.commit()
        invoice_id = inv.id
    async with realdb.client(key="a", role="ap_manager") as c:
        contract_id = (
            await _create_contract(c, vendor_id, spend_limit="1000.00", not_to_exceed=True)
        ).json()["id"]
        linked = await c.post(
            f"/api/invoices/{invoice_id}/link-contract", json={"contract_id": contract_id}
        )
    assert linked.status_code == 200, linked.text
    found = [
        w
        for w in linked.json()["warnings"] or []
        if w.get("code") == "contract_spend_limit_exceeded_not_to_exceed"
    ]
    assert [w["severity"] for w in found] == ["error"]

    async with mk() as s:
        invoice = (await s.execute(select(Invoice).where(Invoice.id == invoice_id))).scalar_one()
        assert (
            await po_match_hold_refusal(s, invoice, approver_id=None, org_settings={})
            == "contract_cap"
        )


def test_a_same_currency_breach_at_error_is_a_contract_cap():
    from types import SimpleNamespace

    from app.services.invoice_warning_catalog import warning
    from app.services.invoice_warnings import has_contract_cap_warning

    def inv(severity):
        return SimpleNamespace(
            warnings=[
                warning(
                    "contract_spend_limit_exceeded_not_to_exceed",
                    severity,
                    **PARAMS,
                )
            ]
        )

    from app.services.invoice_warning_catalog import _BY_CODE

    PARAMS = {
        name: {"money": "1.00", "currency": "USD", "count": 1}.get(kind, "x")
        for name, kind in _BY_CODE["contract_spend_limit_exceeded_not_to_exceed"].params.items()
    }
    assert has_contract_cap_warning(inv("error"))
    assert not has_contract_cap_warning(inv("warning"))


# ---------------------------------------------------------------------------
# PATCH carries everything the edit form sends (round 61)
# ---------------------------------------------------------------------------


async def test_patch_replaces_line_items_and_audits_them(realdb):
    """The edit modal sends the whole line-item table on save. `ContractUpdate`
    had no `line_items` field, so pydantic dropped it: the edit answered 200,
    the toast said saved, and the lines (which `create-po` copies onto a PO)
    never changed."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)

    async with realdb.client(key="a", role="ap_manager") as c:
        created = await _create_contract(
            c,
            vendor_id,
            line_items=[{"description": "Old", "quantity": "1", "total": "10.00"}],
        )
        contract_id = created.json()["id"]
        resp = await c.patch(
            f"/api/contracts/{contract_id}",
            json={
                "line_items": [
                    {
                        "line_number": 1,
                        "description": "Tier 1",
                        "quantity": "2",
                        "unit_price": "100.10",
                        "total": "200.20",
                        "gl_account": "6000",
                    },
                    {
                        "line_number": 2,
                        "description": "Tier 2",
                        "quantity": "1",
                        "unit_price": "0.30",
                        "total": "0.30",
                    },
                ]
            },
        )
        assert resp.status_code == 200, resp.text
        assert [li["description"] for li in resp.json()["line_items"]] == ["Tier 1", "Tier 2"]

        # Re-sending the same table is not a change.
        same = await c.patch(
            f"/api/contracts/{contract_id}",
            json={"line_items": resp.json()["line_items"]},
        )
        assert same.status_code == 200, same.text

    async with mk() as s:
        from app.models.contract import ContractLineItem

        lines = (
            (
                await s.execute(
                    select(ContractLineItem)
                    .where(ContractLineItem.contract_id == uuid.UUID(contract_id))
                    .order_by(ContractLineItem.line_number)
                )
            )
            .scalars()
            .all()
        )
        assert [(li.description, li.total) for li in lines] == [
            ("Tier 1", Decimal("200.20")),
            ("Tier 2", Decimal("0.30")),
        ]
        rows = (
            (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.action == "contract.updated",
                        AuditLog.entity_id == uuid.UUID(contract_id),
                    )
                )
            )
            .scalars()
            .all()
        )
    assert [r.details["fields"] for r in rows] == [["line_items"]]


async def test_patch_sets_the_owner(realdb):
    """`owner_user_id` is in `ContractUpdate` but was never applied — the
    renewal alert's named recipient could not be changed after create."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    owner = str(realdb.info("a").users["cfo"])

    async with realdb.client(key="a", role="ap_manager") as c:
        contract_id = (await _create_contract(c, vendor_id)).json()["id"]
        resp = await c.patch(f"/api/contracts/{contract_id}", json={"owner_user_id": owner})
        assert resp.status_code == 200, resp.text
        assert resp.json()["owner_user_id"] == owner
        bad = await c.patch(f"/api/contracts/{contract_id}", json={"owner_user_id": "nope"})
        assert bad.status_code == 422, bad.text
        cleared = await c.patch(f"/api/contracts/{contract_id}", json={"owner_user_id": None})
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["owner_user_id"] is None


async def test_an_owner_who_is_not_an_active_user_here_is_refused(realdb):
    """The owner is who the renewal sweep alerts. An id naming nobody in this
    organisation (made up, another organisation's user, a deactivated one) was
    stored, so the alert reached no one; create and update now refuse it with
    422 and write nothing."""
    from sqlalchemy import update

    from app.models.user import User

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    other_org_user = str(realdb.info("b").users["cfo"])
    inactive = realdb.info("a").users["ap_clerk"]
    async with realdb.control_sessionmaker()() as s:
        await s.execute(update(User).where(User.id == inactive).values(is_active=False))
        await s.commit()
    try:
        async with realdb.client(key="a", role="ap_manager") as c:
            for owner in (str(uuid.uuid4()), other_org_user, str(inactive)):
                made = await _create_contract(
                    c,
                    vendor_id,
                    contract_number=f"OWN-{uuid.uuid4().hex[:6]}",
                    owner_user_id=owner,
                )
                assert made.status_code == 422, made.text
            contract_id = (await _create_contract(c, vendor_id)).json()["id"]
            for owner in (str(uuid.uuid4()), other_org_user, str(inactive)):
                resp = await c.patch(f"/api/contracts/{contract_id}", json={"owner_user_id": owner})
                assert resp.status_code == 422, resp.text
            kept = await c.get(f"/api/contracts/{contract_id}")
            assert kept.json()["owner_user_id"] is None
            owned = await _create_contract(
                c,
                vendor_id,
                contract_number=f"OWN-{uuid.uuid4().hex[:6]}",
                owner_user_id=str(realdb.info("a").users["cfo"]),
            )
            assert owned.status_code == 201, owned.text
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(update(User).where(User.id == inactive).values(is_active=True))
            await s.commit()
    async with mk() as s:
        rows = (
            await s.execute(
                select(func.count()).select_from(Contract).where(Contract.organization_id == org_id)
            )
        ).scalar_one()
    assert rows == 2


async def test_create_without_a_currency_is_refused(realdb):
    """A contract's caps and POs are measured in its currency, so a create that
    names none is a 422, never a contract silently in USD."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)

    async with realdb.client(key="a", role="ap_manager") as c:
        for currency in (None, "", "US"):
            body = {"contract_number": f"CUR-{uuid.uuid4().hex[:6]}", "vendor_id": vendor_id}
            if currency is not None:
                body["currency"] = currency
            resp = await c.post("/api/contracts", json=body)
            assert resp.status_code == 422, resp.text
        named = await _create_contract(c, vendor_id, currency="EUR")
    assert named.status_code == 201, named.text
    assert named.json()["currency"] == "EUR"
    async with mk() as s:
        rows = (
            await s.execute(
                select(func.count()).select_from(Contract).where(Contract.organization_id == org_id)
            )
        ).scalar_one()
    assert rows == 1


@pytest.mark.parametrize(
    "field",
    [
        "contract_number",
        "contract_type",
        "currency",
        "not_to_exceed",
        "auto_renew",
        "renewal_notice_days",
    ],
)
async def test_patch_refuses_null_on_a_required_field(realdb, field):
    """An explicit `null` on a column the contract cannot be without used to be
    written as-is: a 500 from the NOT NULL constraint, or (currency, type) a
    contract with no currency and a type that renders as "None"."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)

    async with realdb.client(key="a", role="ap_manager") as c:
        contract_id = (await _create_contract(c, vendor_id)).json()["id"]
        resp = await c.patch(f"/api/contracts/{contract_id}", json={field: None})
    assert resp.status_code == 422, resp.text
    contract = await _load_contract(mk, contract_id)
    assert contract.currency == "USD"
    assert contract.contract_number == "MSA-2026-001"


async def test_patch_moving_end_date_rearms_the_renewal_alert(realdb):
    """`renewal_alert_sent_at` marks the alert as sent for the CURRENT end date.
    Moving the end date through PATCH left the mark set, so the new term never
    got an alert (only `renew` cleared it)."""
    from datetime import UTC, datetime

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)

    async with realdb.client(key="a", role="ap_manager") as c:
        contract_id = (await _create_contract(c, vendor_id, end_date="2027-01-01")).json()["id"]
        async with mk() as s:
            row = await s.get(Contract, uuid.UUID(contract_id))
            row.renewal_alert_sent_at = datetime.now(UTC)
            await s.commit()
        # An edit that leaves the end date alone keeps the mark.
        kept = await c.patch(
            f"/api/contracts/{contract_id}", json={"title": "x", "end_date": "2027-01-01"}
        )
        assert kept.json()["renewal_alert_sent_at"] is not None
        moved = await c.patch(f"/api/contracts/{contract_id}", json={"end_date": "2027-06-01"})
    assert moved.status_code == 200, moved.text
    assert moved.json()["renewal_alert_sent_at"] is None


# ---------------------------------------------------------------------------
# concurrency — a lifecycle write serializes with the renewal sweep
# ---------------------------------------------------------------------------


async def _wait_for_lock_waiter(mk, *, timeout: float = 15.0) -> bool:
    """True once Postgres reports another backend here waiting on a lock —
    the server's own wait state, as `test_credit_memos.py` reads it."""
    import asyncio

    from sqlalchemy import text

    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        async with mk() as s:
            waiting = (
                await s.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE datname = current_database() "
                        "AND pid <> pg_backend_pid() "
                        "AND wait_event_type = 'Lock'"
                    )
                )
            ).scalar_one()
        if waiting:
            return True
        await asyncio.sleep(0.05)
    return False


async def test_renew_racing_the_expiry_sweep_leaves_the_contract_active(realdb):
    """The sweep expires a contract under `FOR UPDATE` while a renew is in
    flight. The renew read `active` unlocked, so its UPDATE carried only the
    columns it saw change (end date, alert mark) and queued behind the sweep's
    lock: the contract ended `expired` with a renewed end date, which the sweep
    never re-activates. Read under the lock, the renew sees `expired` and
    re-activates it as renew does from `expired`."""
    import asyncio

    from sqlalchemy import update

    from app.models.contract import ContractStatus

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    async with realdb.client(key="a", role="ap_manager") as c:
        contract_id = (await _create_contract(c, vendor_id, end_date="2026-01-01")).json()["id"]
        assert (await c.post(f"/api/contracts/{contract_id}/activate")).status_code == 200
    cid = uuid.UUID(contract_id)

    async with mk() as held:
        # Stand-in for the expiry sweep holding the row, mid-transaction.
        await held.execute(select(Contract).where(Contract.id == cid).with_for_update())
        await held.execute(
            update(Contract).where(Contract.id == cid).values(status=ContractStatus.expired)
        )
        async with realdb.client(key="a", role="ap_manager") as c:
            renew = asyncio.create_task(
                c.post(f"/api/contracts/{contract_id}/renew", json={"end_date": "2028-01-01"})
            )
            assert await _wait_for_lock_waiter(mk), "the renew never queued behind the sweep"
            await held.commit()
            resp = await renew

    assert resp.status_code == 200, resp.text
    contract = await _load_contract(mk, contract_id)
    assert contract.end_date.isoformat() == "2028-01-01"
    assert contract.status == ContractStatus.active


async def test_terminate_racing_a_terminate_writes_one_audit_row(realdb):
    """Two terminates in flight both read `active` unlocked and both wrote a
    `contract.terminated` row. Under the lock the second sees `terminated` and
    is refused."""
    import asyncio

    from sqlalchemy import update

    from app.models.contract import ContractStatus

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    async with realdb.client(key="a", role="ap_manager") as c:
        contract_id = (await _create_contract(c, vendor_id)).json()["id"]
        assert (await c.post(f"/api/contracts/{contract_id}/activate")).status_code == 200
    cid = uuid.UUID(contract_id)

    async with mk() as held:
        await held.execute(select(Contract).where(Contract.id == cid).with_for_update())
        await held.execute(
            update(Contract).where(Contract.id == cid).values(status=ContractStatus.terminated)
        )
        async with realdb.client(key="a", role="ap_manager") as c:
            second = asyncio.create_task(c.post(f"/api/contracts/{contract_id}/terminate"))
            assert await _wait_for_lock_waiter(mk), "the terminate never queued"
            await held.commit()
            resp = await second

    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "contract_status_refused"


@pytest.mark.plan("scale")
async def test_link_refuses_another_entitys_contract(realdb):
    """`link-contract` looked the contract up by id alone, so an invoice of
    subsidiary A could be attributed to B's contract — from A's own selector or
    the consolidated view — counting A's spend against B's limit and naming B's
    contract number in A's audit trail. The contract must sit in the invoice's
    entity (or be unstamped): the same opaque 404 as an unknown id, and nothing
    written."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    async with realdb.client(key="a", role="admin") as c:
        default_id, other_id = await two_entities(c, slug=f"cl-{uuid.uuid4().hex[:8]}")
        dflt, other = uuid.UUID(default_id), uuid.UUID(other_id)
        foreign_vendor = await _add_entity_vendor(mk, org_id, other, "UK Supplier")
        own_vendor = await _add_entity_vendor(mk, org_id, dflt, "US Supplier")
        foreign = await _create_contract(
            c, foreign_vendor, contract_number=f"CT-{uuid.uuid4().hex[:8]}"
        )
        own = await _create_contract(c, own_vendor, contract_number=f"CT-{uuid.uuid4().hex[:8]}")
        assert foreign.status_code == 201 and own.status_code == 201
        invoice_id = await _add_invoice(mk, org_id, own_vendor)
        async with mk() as s:
            inv = await s.get(Invoice, uuid.UUID(invoice_id))
            inv.entity_id = dflt
            await s.commit()

        for headers in ({}, {"X-Entity-ID": default_id}):
            r = await c.post(
                f"/api/invoices/{invoice_id}/link-contract",
                json={"contract_id": foreign.json()["id"]},
                headers=headers,
            )
            assert r.status_code == 404, r.text
            assert r.json()["detail"] == "Contract not found"
        async with mk() as s:
            assert (await s.get(Invoice, uuid.UUID(invoice_id))).contract_id is None

        ok = await c.post(
            f"/api/invoices/{invoice_id}/link-contract",
            json={"contract_id": own.json()["id"]},
            headers={"X-Entity-ID": default_id},
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["contract_id"] == own.json()["id"]


# ---------------------------------------------------------------------------
# create-po: the contract link, the not-to-exceed cap, and duplicates (round 61)
# ---------------------------------------------------------------------------


async def _pos_of(mk, contract_id: str):
    from app.models.procurement import PurchaseOrder

    async with mk() as s:
        return (
            (
                await s.execute(
                    select(PurchaseOrder)
                    .where(PurchaseOrder.contract_id == uuid.UUID(contract_id))
                    .order_by(PurchaseOrder.created_at)
                )
            )
            .scalars()
            .all()
        )


async def _active_contract(c, vendor_id, **overrides) -> str:
    created = await _create_contract(c, vendor_id, **overrides)
    assert created.status_code == 201, created.text
    contract_id = created.json()["id"]
    assert (await c.post(f"/api/contracts/{contract_id}/activate")).status_code == 200
    return contract_id


async def test_create_po_stamps_the_contract_and_holds_the_not_to_exceed_cap(realdb):
    """The PO names its contract, and a not-to-exceed contract's live POs may
    not pass `spend_limit`: exactly the cap is accepted, a cent over is a coded
    409 naming the figures, and a cancelled PO frees what it held."""
    from app.models.procurement import PurchaseOrder

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    async with realdb.client(key="a", role="ap_manager") as c:
        cid = await _active_contract(
            c, vendor_id, spend_limit="100.00", total_value="500.00", not_to_exceed=True
        )
        first = await c.post(f"/api/contracts/{cid}/create-po", json={"total": "60.00"})
        assert first.status_code == 201, first.text
        over = await c.post(f"/api/contracts/{cid}/create-po", json={"total": "40.01"})
        assert over.status_code == 409, over.text
        assert over.json()["detail"]["code"] == "contract_po_cap_exceeded"
        assert over.json()["detail"]["params"] == {
            "limit": "100.00",
            "committed": "60.00",
            "requested": "40.01",
            "currency": "USD",
        }
        exact = await c.post(f"/api/contracts/{cid}/create-po", json={"total": "40.00"})
        assert exact.status_code == 201, exact.text

        async with mk() as s:
            po = await s.get(PurchaseOrder, uuid.UUID(first.json()["id"]))
            po.status = "cancelled"
            await s.commit()
        freed = await c.post(f"/api/contracts/{cid}/create-po", json={"total": "60.00"})
        assert freed.status_code == 201, freed.text

    pos = await _pos_of(mk, cid)
    assert [p.total for p in pos] == [Decimal("60.00"), Decimal("40.00"), Decimal("60.00")]
    assert all(str(p.contract_id) == cid for p in pos)


async def test_create_po_cap_is_spend_limit_under_not_to_exceed_only(realdb):
    """The cap is the one the invoice-side check measures (§472): `spend_limit`
    under `not_to_exceed`. A not-to-exceed contract with no `spend_limit` has
    no cap (its `total_value` is a stated value, not a ceiling), and without
    `not_to_exceed` the limit is advisory."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    async with realdb.client(key="a", role="ap_manager") as c:
        value_only = await _active_contract(
            c, vendor_id, spend_limit=None, total_value="50.00", not_to_exceed=True
        )
        r = await c.post(f"/api/contracts/{value_only}/create-po", json={"total": "50.01"})
        assert r.status_code == 201, r.text

        advisory = await _active_contract(
            c, vendor_id, contract_number="ADV-1", spend_limit="10.00", not_to_exceed=False
        )
        r = await c.post(f"/api/contracts/{advisory}/create-po", json={"total": "999.00"})
        assert r.status_code == 201, r.text


async def test_create_po_cap_counts_a_po_committed_while_queued(realdb):
    """Two submits against one cap serialize on the contract row: a request
    queued behind one that commits a 60.00 PO sums it, and 60.00 more past a
    100.00 cap is refused. Read before the lock, both would pass."""
    import asyncio

    from app.models.procurement import PurchaseOrder

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    async with realdb.client(key="a", role="ap_manager") as c:
        cid = await _active_contract(c, vendor_id, spend_limit="100.00", not_to_exceed=True)

    async with mk() as held:
        await held.execute(select(Contract).where(Contract.id == uuid.UUID(cid)).with_for_update())
        held.add(
            PurchaseOrder(
                po_number="PO-HELD",
                vendor_id=uuid.UUID(vendor_id),
                total=Decimal("60.00"),
                currency="USD",
                status="open",
                organization_id=org_id,
                contract_id=uuid.UUID(cid),
            )
        )
        await held.flush()
        async with realdb.client(key="a", role="ap_manager") as c:
            queued = asyncio.create_task(
                c.post(f"/api/contracts/{cid}/create-po", json={"total": "60.00"})
            )
            assert await _wait_for_lock_waiter(mk), "the create-po never queued"
            await held.commit()
            resp = await queued

    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "contract_po_cap_exceeded"
    assert resp.json()["detail"]["params"]["committed"] == "60.00"
    assert len(await _pos_of(mk, cid)) == 1


async def test_create_po_cap_refuses_a_drawn_po_in_another_currency(realdb):
    """A live PO drawn from the contract in another currency can't be summed
    with the contract's own: the cap is unmeasurable and refused, never
    converted."""
    from app.models.procurement import PurchaseOrder

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    async with realdb.client(key="a", role="ap_manager") as c:
        cid = await _active_contract(c, vendor_id, spend_limit="1000.00", not_to_exceed=True)
        async with mk() as s:
            s.add(
                PurchaseOrder(
                    po_number="LEGACY-EUR",
                    vendor_id=uuid.UUID(vendor_id),
                    total=Decimal("1.00"),
                    currency="EUR",
                    status="open",
                    organization_id=org_id,
                    contract_id=uuid.UUID(cid),
                )
            )
            await s.commit()
        r = await c.post(f"/api/contracts/{cid}/create-po", json={"total": "1.00"})
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "contract_po_cap_unmeasurable"
    assert r.json()["detail"]["params"] == {"currency": "USD"}
    assert len(await _pos_of(mk, cid)) == 1


async def test_create_po_replays_an_idempotency_key_and_refuses_a_taken_number(realdb):
    """The form's key makes a double click one PO (the replay answers 200 with
    it, one audit row); a second PO under an explicit number already drawn from
    the contract is a coded 409."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    async with realdb.client(key="a", role="ap_manager") as c:
        cid = await _active_contract(c, vendor_id)
        hdr = {"Idempotency-Key": "form-1"}
        first = await c.post(f"/api/contracts/{cid}/create-po", json={}, headers=hdr)
        again = await c.post(f"/api/contracts/{cid}/create-po", json={}, headers=hdr)
        assert first.status_code == 201, first.text
        assert again.status_code == 200, again.text
        assert again.json()["id"] == first.json()["id"]

        named = await c.post(f"/api/contracts/{cid}/create-po", json={"po_number": "PO-77"})
        dup = await c.post(f"/api/contracts/{cid}/create-po", json={"po_number": " PO-77 "})
        assert named.status_code == 201, named.text
        assert dup.status_code == 409, dup.text
        assert dup.json()["detail"]["code"] == "contract_po_number_taken"
        assert dup.json()["detail"]["params"] == {"po_number": "PO-77"}

    assert len(await _pos_of(mk, cid)) == 2
    async with mk() as s:
        audits = (
            await s.execute(
                select(func.count())
                .select_from(AuditLog)
                .where(
                    AuditLog.action == "contract.po_created",
                    AuditLog.entity_id == uuid.UUID(cid),
                )
            )
        ).scalar_one()
    assert audits == 2


async def test_create_po_refuses_a_reused_key_with_a_different_request(realdb):
    """A replay returns the first PO only when it is the same request. The
    replay ignored the body, so a reused key with another total or number
    answered 200 with the old PO — telling the caller an order it never got
    exists. An identical replay still returns the first PO."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    async with realdb.client(key="a", role="ap_manager") as c:
        cid = await _active_contract(c, vendor_id)
        hdr = {"Idempotency-Key": "form-3"}
        body = {"total": "25.00", "po_number": "PO-K3"}
        first = await c.post(f"/api/contracts/{cid}/create-po", json=body, headers=hdr)
        assert first.status_code == 201, first.text
        same = await c.post(f"/api/contracts/{cid}/create-po", json=body, headers=hdr)
        assert same.status_code == 200, same.text
        assert same.json()["id"] == first.json()["id"]

        for changed in (
            {"total": "26.00", "po_number": "PO-K3"},
            {"total": "25.00", "po_number": "PO-K4"},
            {},  # derives the contract's own total, not 25.00
        ):
            r = await c.post(f"/api/contracts/{cid}/create-po", json=changed, headers=hdr)
            assert r.status_code == 409, (changed, r.text)
            assert r.json()["detail"]["code"] == "contract_po_request_key_reused"
            assert r.json()["detail"]["params"] == {"po_number": "PO-K3"}

    assert len(await _pos_of(mk, cid)) == 1


async def test_create_po_replay_compares_the_named_lines(realdb):
    """A reused key with the same total but other lines is a different order
    (409), and an exact replay returns the first PO even after a line it named
    was deleted: the replay is decided on the stated selection, before any
    line is resolved (decisions §831, migration 0186)."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    async with realdb.client(key="a", role="ap_manager") as c:
        cid = (await _create_contract(c, vendor_id, line_items=_TWO_LINES)).json()["id"]
        await c.post(f"/api/contracts/{cid}/activate")
        ids = await _contract_line_ids(c, cid)
        hdr = {"Idempotency-Key": "form-lines"}
        body = {"total": "1200.00", "line_item_ids": [ids["Licenses"]]}
        first = await c.post(f"/api/contracts/{cid}/create-po", json=body, headers=hdr)
        assert first.status_code == 201, first.text

        other = await c.post(
            f"/api/contracts/{cid}/create-po",
            json={"total": "1200.00", "line_item_ids": [ids["Onboarding"]]},
            headers=hdr,
        )
        assert other.status_code == 409, other.text
        assert other.json()["detail"]["code"] == "contract_po_request_key_reused"

        async with mk() as s:
            line = await s.get(ContractLineItem, uuid.UUID(ids["Licenses"]))
            await s.delete(line)
            await s.commit()
        replay = await c.post(f"/api/contracts/{cid}/create-po", json=body, headers=hdr)
    assert replay.status_code == 200, replay.text
    assert replay.json()["id"] == first.json()["id"]
    assert [li["description"] for li in replay.json()["line_items"]] == ["Licenses"]
    assert len(await _pos_of(mk, cid)) == 1


async def test_create_po_with_a_key_queued_behind_the_first_returns_it(realdb):
    """A replay in flight while the first submission holds the contract row
    waits for it and returns its PO, instead of reading "no PO yet" and making
    a second."""
    import asyncio

    from app.models.procurement import PurchaseOrder

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    async with realdb.client(key="a", role="ap_manager") as c:
        cid = await _active_contract(c, vendor_id)

    async with mk() as held:
        await held.execute(select(Contract).where(Contract.id == uuid.UUID(cid)).with_for_update())
        first = PurchaseOrder(
            po_number="PO-FIRST",
            vendor_id=uuid.UUID(vendor_id),
            total=Decimal("5.00"),
            currency="USD",
            status="open",
            organization_id=org_id,
            contract_id=uuid.UUID(cid),
            contract_request_key="form-2",
        )
        held.add(first)
        await held.flush()
        first_id = str(first.id)
        async with realdb.client(key="a", role="ap_manager") as c:
            replay = asyncio.create_task(
                c.post(
                    f"/api/contracts/{cid}/create-po",
                    # The same request the held submission made (5.00).
                    json={"total": "5.00"},
                    headers={"Idempotency-Key": "form-2"},
                )
            )
            assert await _wait_for_lock_waiter(mk), "the replay never queued"
            await held.commit()
            resp = await replay

    assert resp.status_code == 200, resp.text
    assert resp.json()["id"] == first_id
    assert len(await _pos_of(mk, cid)) == 1


# ---------------------------------------------------------------------------
# an ended contract's figures are locked (round 61)
# ---------------------------------------------------------------------------


def test_every_contract_patch_field_is_classified():
    """Each `ContractUpdate` field is either a locked figure or free on an
    ended contract — never both, never neither, so a new field is a decision."""
    from app.schemas.contract import ContractUpdate
    from app.services.contract_controls import (
        CONTRACT_LOCKED_FIGURE_FIELDS,
        CONTRACT_PATCH_FREE_FIELDS,
    )

    assert not CONTRACT_LOCKED_FIGURE_FIELDS & CONTRACT_PATCH_FREE_FIELDS
    assert set(ContractUpdate.model_fields) == (
        CONTRACT_LOCKED_FIGURE_FIELDS | CONTRACT_PATCH_FREE_FIELDS
    )


@pytest.mark.parametrize("ending", ["terminate", "cancel"])
async def test_patch_refuses_figures_on_an_ended_contract(realdb, ending):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    async with realdb.client(key="a", role="ap_manager") as c:
        cid = await _active_contract(c, vendor_id)
        assert (await c.post(f"/api/contracts/{cid}/{ending}")).status_code == 200
        status_name = "terminated" if ending == "terminate" else "cancelled"

        refused = await c.patch(
            f"/api/contracts/{cid}",
            json={"title": "Renamed", "total_value": "1.00", "end_date": "2030-01-01"},
        )
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"]["code"] == "contract_figures_locked"
        assert refused.json()["detail"]["params"] == {
            "status": status_name,
            "fields": ["end_date", "total_value"],
        }
        # Nothing of the refused request was written, the title included.
        row = await _load_contract(mk, cid)
        assert row.title == "Master Services Agreement"
        assert row.total_value == Decimal("120000.00")

        # A full-form resend of the same figures is no change and is accepted.
        ok = await c.patch(
            f"/api/contracts/{cid}",
            json={"title": "Renamed", "total_value": "120000.00", "currency": "USD"},
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["title"] == "Renamed"


async def test_patch_keeps_an_expired_contracts_figures_editable(realdb):
    from app.models.contract import ContractStatus

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _add_vendor(mk, org_id)
    async with realdb.client(key="a", role="ap_manager") as c:
        cid = await _active_contract(c, vendor_id)
        async with mk() as s:
            row = await s.get(Contract, uuid.UUID(cid))
            row.status = ContractStatus.expired
            await s.commit()
        r = await c.patch(f"/api/contracts/{cid}", json={"total_value": "1.00"})
    assert r.status_code == 200, r.text
    assert r.json()["total_value"] == 1.0
