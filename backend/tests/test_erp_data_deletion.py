"""Deleting a disconnected QuickBooks company's data (decisions §1040): the
clock, what one run does to a tenant's records, its failure and retry, and the
admin routes."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import delete, func, select

from app.config import settings
from app.models.erp_data_deletion import ErpDataDeletion
from app.models.exception import Exception as InvoiceException
from app.models.gl_account import GLAccount
from app.models.invoice import Invoice
from app.models.invoice_status import InvoiceStatus
from app.models.notification import Notification
from app.models.organization import Organization
from app.models.payment import Payment
from app.models.procurement import POLineItem, PurchaseOrder
from app.models.vendor import Vendor, VendorErpLink
from app.models.webhook import WebhookDelivery, WebhookSubscription
from app.models.workflow import AuditLog, WorkflowDefinition, WorkflowInstance
from app.services import erp_connection_health as health
from app.services import erp_data_deletion as deletion
from app.services import erp_data_purge, erp_oauth
from app.services.erp import possibly_posted
from app.services.erp_adapters.base import GLAccountPayload
from app.services.erp_field_origin import PO_FIELDS, record_created, record_lines
from app.services.gl_account_sync import sync_chart_from_erp
from app.services.invoice_warning_catalog import warning
from app.services.provider_credentials import load_secrets, update_secrets
from app.services.vendor_sync import sync_vendors_from_erp

NOW = datetime(2027, 1, 2, 12, 0, tzinfo=UTC)
LATER = NOW + deletion.DELETE_AFTER
A = "quickbooks_online:company-a"
B = "quickbooks_online:company-b"
XERO = "xero:company-x"


@pytest.fixture(autouse=True)
async def _no_deletions_left(realdb):
    """The clock table is control-plane, which no per-test reset empties."""

    async def clear() -> None:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(delete(ErpDataDeletion))
            await s.commit()

    await clear()  # another file's disconnect may have left one
    yield
    await clear()


def _block(realm: str, **oauth) -> dict:
    provider, company = realm.split(":", 1)
    return {
        "type": provider,
        "integration_method": "direct",
        "oauth": {
            "provider": provider,
            "external_tenant_id": company,
            "connection_id": "conn-1",
            **oauth,
        },
    }


async def _set_erp(realdb, erp: dict | None, key: str = "a") -> None:
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, realdb.info(key).org_id)
        org.settings = {**(org.settings or {}), "erp": erp}
        await s.commit()


async def _schedule(realdb, realm: str = A, key: str = "a") -> uuid.UUID:
    async with realdb.control_sessionmaker()() as s:
        await deletion.start_clock(s, realdb.info(key).org_id, realm, "disconnect", now=NOW)
        await s.commit()
    return (await _rows(realdb, key))[-1].id


async def _rows(realdb, key: str = "a") -> list[ErpDataDeletion]:
    async with realdb.control_sessionmaker()() as s:
        return list(
            await s.scalars(
                select(ErpDataDeletion)
                .where(ErpDataDeletion.organization_id == realdb.info(key).org_id)
                .order_by(ErpDataDeletion.created_at)
            )
        )


async def _sync(realdb, realm: str, *records: dict, key: str = "a") -> None:
    async with realdb.sessionmaker(key)() as s:
        await sync_vendors_from_erp(s, realdb.info(key).org_id, list(records), realm=realm)
        await s.commit()


async def _vendor(realdb, name: str, key: str = "a") -> Vendor | None:
    async with realdb.sessionmaker(key)() as s:
        return await s.scalar(select(Vendor).where(Vendor.name == name))


async def _add(realdb, *rows, key: str = "a") -> None:
    async with realdb.sessionmaker(key)() as s:
        s.add_all(rows)
        await s.commit()


def _invoice(realdb, key: str = "a", **values) -> Invoice:
    return Invoice(
        **{
            "id": uuid.uuid4(),
            "organization_id": realdb.info(key).org_id,
            "invoice_number": f"INV-{uuid.uuid4().hex[:8]}",
            "vendor_name": "",
            "amount": Decimal("125.50"),
            "status": InvoiceStatus.approved,
            **values,
        },
        currency="USD",
    )


# ---------------------------------------------------------------------------
# What a run does
# ---------------------------------------------------------------------------


async def test_an_unused_synced_vendor_is_deleted_and_a_typed_one_is_not(realdb):
    await _add(
        realdb, Vendor(name="Typed By Hand", organization_id=realdb.info("a").org_id, phone="1")
    )
    await _sync(realdb, A, {"erp_vendor_id": "1", "name": "Synced Co", "phone": "555"})
    outcome = await deletion.run_deletion(await _schedule(realdb), now=LATER)
    assert (outcome.status, outcome.held, outcome.unknown) == ("completed", 0, 0)
    assert await _vendor(realdb, "Synced Co") is None
    assert (await _vendor(realdb, "Typed By Hand")).phone == "1"
    (row,) = await _rows(realdb)
    assert row.realm is None and row.counts["vendors_deleted"] == 1


async def test_a_referenced_vendor_falls_back_to_the_bills_own_name(realdb):
    await _sync(
        realdb,
        A,
        {"erp_vendor_id": "1", "name": "QB Display Name", "address": "1 Main", "phone": "555"},
    )
    vendor = await _vendor(realdb, "QB Display Name")
    bill = _invoice(realdb, vendor_id=vendor.id, vendor_name="Name On The Bill")
    copied = _invoice(
        realdb,
        vendor_id=vendor.id,
        vendor_name="QB Display Name",
        vendor_name_origin="record",
        meta={"audit_summary": {"text": "QB Display Name was paid"}, "other": 1},
    )
    told = Notification(
        organization_id=realdb.info("a").org_id,
        recipient_user_id=uuid.uuid4(),
        event_type="invoice_approved",
        entity_id=bill.id,
        title="Approved",
        body="INV-1 from QB Display Name was approved",
    )
    await _add(realdb, bill, copied, told)

    await deletion.run_deletion(await _schedule(realdb), now=LATER)

    async with realdb.sessionmaker("a")() as s:
        after = await s.get(Vendor, vendor.id)
        assert (after.name, after.address, after.phone) == ("Name On The Bill", None, None)
        assert (after.erp_vendor_id, after.erp_link_realm, after.erp_origin) == (None, None, None)
        assert after.payments_blocked is False
        kept, renamed = await s.get(Invoice, bill.id), await s.get(Invoice, copied.id)
        assert (kept.vendor_name, renamed.vendor_name) == ("Name On The Bill", "Name On The Bill")
        body = await s.scalar(select(Notification.body).where(Notification.entity_id == bill.id))
        assert body == "INV-1 from Name On The Bill was approved"
        # The money and the approval are untouched.
        assert (renamed.amount, renamed.status) == (Decimal("125.50"), InvoiceStatus.approved)
        assert renamed.vendor_id == vendor.id
        assert renamed.meta == {"other": 1}


async def test_a_vendor_nobody_else_named_gets_a_neutral_label_and_cannot_be_paid(realdb):
    await _sync(realdb, A, {"erp_vendor_id": "1", "name": "Only In QuickBooks"})
    vendor = await _vendor(realdb, "Only In QuickBooks")
    async with realdb.sessionmaker("a")() as s:
        (await s.get(Vendor, vendor.id)).screening_status = "clear"
        await s.commit()
    copied = _invoice(
        realdb, vendor_id=vendor.id, vendor_name="Only In QuickBooks", vendor_name_origin="record"
    )
    await _add(realdb, copied)
    await deletion.run_deletion(await _schedule(realdb), now=LATER)
    async with realdb.sessionmaker("a")() as s:
        after = await s.get(Vendor, vendor.id)
        assert after.name == f"Vendor {str(vendor.id)[:8]}"
        assert after.payments_blocked is True
        assert after.screening_status == "unscreened"
        actions = await s.scalars(select(AuditLog.action).where(AuditLog.entity_id == vendor.id))
        assert "vendor.payment_blocked" in set(actions)
        assert (await s.get(Invoice, copied.id)).vendor_name == after.name


async def test_what_a_person_typed_survives_a_sync_and_its_deletion(realdb):
    """A hand-entered vendor the sync adopted: each value goes back to the
    person's, and one they changed after the sync stays."""
    org_id = realdb.info("a").org_id
    await _add(realdb, Vendor(name="Acme", organization_id=org_id, phone="typed", code="V-1"))
    await _sync(realdb, A, {"erp_vendor_id": "1", "name": "Acme", "phone": "qb", "address": "qb"})
    # The company renames it, twice: the prior is still the person's name.
    for name in ("Acme QB", "Acme QB 2"):
        await _sync(realdb, A, {"erp_vendor_id": "1", "name": name, "phone": "qb"})
    async with realdb.sessionmaker("a")() as s:
        vendor = await s.scalar(select(Vendor).where(Vendor.name == "Acme QB 2"))
        vendor.address = "typed later"
        await s.commit()
    await deletion.run_deletion(await _schedule(realdb), now=LATER)
    after = await _vendor(realdb, "Acme")
    assert (after.phone, after.address, after.code) == ("typed", "typed later", "V-1")
    assert after.erp_vendor_id is None


async def test_a_vendor_two_companies_share_keeps_the_other_companys_data(realdb):
    same = {"erp_vendor_id": "1", "name": "Shared Supplier", "phone": "555"}
    await _sync(realdb, A, same)
    await _sync(realdb, B, {**same, "address": "From B"})
    async with realdb.sessionmaker("a")() as s:
        # A's link is kept for a return; B's is on the row.
        assert await s.scalar(select(func.count()).select_from(VendorErpLink)) == 1
    await deletion.run_deletion(await _schedule(realdb, A), now=LATER)
    after = await _vendor(realdb, "Shared Supplier")
    assert (after.phone, after.address) == ("555", "From B")
    assert (after.erp_vendor_id, after.erp_link_realm) == ("1", B)
    assert A not in str(after.erp_origin)
    async with realdb.sessionmaker("a")() as s:
        assert await s.scalar(select(func.count()).select_from(VendorErpLink)) == 0


async def test_a_merged_vendors_name_leaves_the_invoices_the_merge_moved(realdb):
    org_id = realdb.info("a").org_id
    await _sync(realdb, A, {"erp_vendor_id": "1", "name": "QB Duplicate"})
    typed = Vendor(id=uuid.uuid4(), name="Typed Survivor", organization_id=org_id)
    await _add(realdb, typed)
    moved = _invoice(
        realdb, vendor_id=typed.id, vendor_name="QB Duplicate", vendor_name_origin="record"
    )
    await _add(realdb, moved)
    async with realdb.sessionmaker("a")() as s:
        duplicate = await s.scalar(select(Vendor).where(Vendor.name == "QB Duplicate"))
        duplicate.merged_into_vendor_id = typed.id
        await s.commit()
    await deletion.run_deletion(await _schedule(realdb), now=LATER)
    async with realdb.sessionmaker("a")() as s:
        assert (await s.get(Invoice, moved.id)).vendor_name == "Typed Survivor"
    assert await _vendor(realdb, "QB Duplicate") is None


async def test_another_erps_vendors_and_links_are_untouched(realdb):
    await _sync(realdb, XERO, {"erp_vendor_id": "9", "name": "Xero Supplier", "phone": "9"})
    async with realdb.sessionmaker("a")() as s:
        vendor = await s.scalar(select(Vendor))
        before = (vendor.erp_vendor_id, vendor.erp_link_realm, vendor.erp_origin)
    await deletion.run_deletion(await _schedule(realdb, A), now=LATER)
    after = await _vendor(realdb, "Xero Supplier")
    assert (after.erp_vendor_id, after.erp_link_realm, after.erp_origin) == before


async def test_a_deletion_never_reaches_another_tenant(realdb):
    record = {"erp_vendor_id": "1", "name": "In Both Tenants"}
    await _sync(realdb, A, record)
    await _sync(realdb, A, record, key="b")
    await deletion.run_deletion(await _schedule(realdb), now=LATER)
    assert await _vendor(realdb, "In Both Tenants") is None
    assert (await _vendor(realdb, "In Both Tenants", key="b")).erp_link_realm == A


async def test_rows_from_before_origins_were_recorded_are_reported_then_deleted_on_request(realdb):
    org_id = realdb.info("a").org_id
    old = Vendor(
        name="Synced Long Ago",
        organization_id=org_id,
        erp_vendor_id="1",
        erp_link_realm=A,
        source="erp_sync",
        erp_origin={"unknown": True},
    )
    await _add(realdb, old)
    row_id = await _schedule(realdb)
    outcome = await deletion.run_deletion(row_id, now=LATER)
    assert (outcome.status, outcome.unknown) == ("completed", 1)
    left = await _vendor(realdb, "Synced Long Ago")
    assert left is not None and left.erp_vendor_id is None  # the ERP id is not in doubt

    outcome = await deletion.run_deletion(row_id, include_unknown=True, now=LATER)
    assert outcome.unknown == 0
    assert await _vendor(realdb, "Synced Long Ago") is None


@pytest.mark.parametrize("current", [XERO, A])
async def test_an_undecided_vendor_another_connection_uses_is_never_guessed_at(realdb, current):
    """Its values may be the other ERP's, or those a reconnected company just
    synced: it stays, and stays reported."""
    await _add(
        realdb,
        Vendor(
            name="Kept Name",
            email="kept@example.com",
            organization_id=realdb.info("a").org_id,
            erp_vendor_id="1",
            erp_link_realm=A,
            erp_origin={"unknown": True},
        ),
    )
    row_id = await _schedule(realdb)
    await deletion.run_deletion(row_id, now=LATER)
    async with realdb.sessionmaker("a")() as s:
        vendor = await s.scalar(select(Vendor).where(Vendor.name == "Kept Name"))
        vendor.erp_vendor_id, vendor.erp_link_realm = "9", current
        await s.commit()
    outcome = await deletion.run_deletion(row_id, include_unknown=True, now=LATER)
    assert outcome.unknown == 1
    kept = await _vendor(realdb, "Kept Name")
    assert (kept.email, kept.erp_vendor_id) == ("kept@example.com", "9")


async def test_a_second_pass_that_is_held_is_scheduled_again(realdb):
    vendor = Vendor(
        name="Old Link",
        organization_id=realdb.info("a").org_id,
        erp_vendor_id="1",
        erp_link_realm=A,
        erp_origin={"unknown": True},
    )
    await _add(realdb, vendor)
    row_id = await _schedule(realdb)
    await deletion.run_deletion(row_id, now=LATER)
    pushing = _invoice(realdb, vendor_id=vendor.id, status=InvoiceStatus.sending_to_erp)
    await _add(realdb, pushing)
    outcome = await deletion.run_deletion(row_id, include_unknown=True, now=LATER)
    assert (outcome.status, outcome.held) == ("scheduled", 1)
    async with realdb.sessionmaker("a")() as s:
        (await s.get(Invoice, pushing.id)).status = InvoiceStatus.failed
        await s.commit()
    swept = await deletion.run_data_deletion_once(now=LATER + timedelta(days=1))
    assert swept.deletions_completed == 1
    assert await _vendor(realdb, "Old Link") is None


async def test_a_failed_pushs_bill_goes_with_the_company_it_was_sent_to(realdb):
    async def failed(realms: list[str] | None) -> uuid.UUID:
        invoice_id = await _pushed(realdb, InvoiceStatus.failed)
        async with realdb.sessionmaker("a")() as s:
            (await s.get(Invoice, invoice_id)).erp_document_id = None
            instance = await s.scalar(
                select(WorkflowInstance).where(WorkflowInstance.invoice_id == invoice_id)
            )
            instance.state_data = {
                "erp_orphan_document_id": "88",
                **({"erp_attempt_realms": realms} if realms else {}),
            }
            await s.commit()
        return invoice_id

    ours, both, before = await failed([A]), await failed([A, B]), await failed(None)
    outcome = await deletion.run_deletion(await _schedule(realdb), now=LATER)
    assert outcome.unknown == 2
    async with realdb.sessionmaker("a")() as s:
        states = {
            i.invoice_id: i.state_data
            for i in await s.scalars(
                select(WorkflowInstance).where(
                    WorkflowInstance.invoice_id.in_([ours, both, before])
                )
            )
        }
    assert states[ours] == {"erp_record_deleted": True}
    assert states[both]["erp_orphan_document_id"] == "88"
    assert states[before]["erp_orphan_document_id"] == "88"


async def test_a_synced_name_leaves_findings_and_the_log_of_sent_webhooks(realdb):
    await _sync(realdb, A, {"erp_vendor_id": "1", "name": "Quoted Co"})
    vendor = await _vendor(realdb, "Quoted Co")
    quoted = _invoice(
        realdb, vendor_id=vendor.id, vendor_name="Quoted Co", vendor_name_origin="record"
    )
    finding = warning(
        "duplicate_similar",
        "warning",
        similarity="91",
        crossEntityCount=0,
        invoiceNumber="1",
        vendorName="Quoted Co",
    )
    flagged = _invoice(realdb, warnings=[finding])
    await _add(realdb, quoted, flagged)
    await _add(
        realdb,
        InvoiceException(
            organization_id=realdb.info("a").org_id,
            invoice_id=flagged.id,
            exception_type="duplicate",
            severity="warning",
            status="open",
            description=finding["message"],
            description_code=finding["code"],
            description_params=finding["params"],
        ),
    )
    org_id = realdb.info("a").org_id
    async with realdb.control_sessionmaker()() as s:
        hook = WebhookSubscription(
            organization_id=org_id,
            name="Log",
            target_url="https://example.com/h",
            signing_secret="x",
            secret_prefix="x",
        )
        s.add(hook)
        await s.flush()
        hook_id = hook.id
        for status in ("delivered", "pending"):
            s.add(
                WebhookDelivery(
                    subscription_id=hook_id,
                    organization_id=org_id,
                    event_id=f"evt-{uuid.uuid4().hex}",
                    event_type="invoice.approved",
                    status=status,
                    payload={
                        "data": {
                            "invoice_id": str(quoted.id),
                            "vendor_name": "Quoted Co",
                            "amount": "1",
                        }
                    },
                )
            )
        await s.commit()
    try:
        await deletion.run_deletion(await _schedule(realdb), now=LATER)
        async with realdb.sessionmaker("a")() as s:
            name = (await s.get(Vendor, vendor.id)).name
            (w,) = (await s.get(Invoice, flagged.id)).warnings
            assert w["params"]["vendorName"] == name
            assert w["message"] == finding["message"].replace("Quoted Co", name)
            row = await s.scalar(
                select(InvoiceException).where(InvoiceException.invoice_id == flagged.id)
            )
            assert row.description == w["message"]
            assert row.description_params == w["params"]
        async with realdb.control_sessionmaker()() as s:
            sent = {
                d.status: d.payload["data"]
                for d in await s.scalars(
                    select(WebhookDelivery).where(WebhookDelivery.subscription_id == hook_id)
                )
            }
        assert sent["delivered"] == {
            "invoice_id": str(quoted.id),
            "vendor_name": None,
            "amount": "1",
        }
        assert sent["pending"]["vendor_name"] == "Quoted Co"
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(delete(WebhookSubscription).where(WebhookSubscription.id == hook_id))
            await s.commit()


async def test_gl_codes_are_renamed_wherever_they_are_written(realdb):
    org_id = realdb.info("a").org_id
    async with realdb.sessionmaker("a")() as s:
        await sync_chart_from_erp(
            s,
            organization_id=org_id,
            entity_id=None,
            realm=A,
            accounts=[
                GLAccountPayload(erp_account_id="1", code="Travel", name="Travel"),
                GLAccountPayload(erp_account_id="2", code="Unused", name="Unused"),
                GLAccountPayload(erp_account_id="3", code="Ruled", name="Ruled"),
            ],
        )
        s.add(GLAccount(code="6000", name="Typed", organization_id=org_id))
        s.add(
            WorkflowDefinition(
                organization_id=org_id,
                name="rules",
                steps_config={"steps": [{"when": {"gl_account": "Ruled"}}]},
            )
        )
        s.add(_invoice(realdb, invoice_number="CODED", gl_account="Travel"))
        await s.commit()
    row_id = await _schedule(realdb)
    outcome = await deletion.run_deletion(row_id, now=LATER)
    # An approval rule names one: renaming it would switch the rule off.
    assert (outcome.status, outcome.held) == ("scheduled", 1)
    async with realdb.sessionmaker("a")() as s:
        accounts = {a.code: a for a in await s.scalars(select(GLAccount))}
        coded = await s.scalar(select(Invoice).where(Invoice.invoice_number == "CODED"))
        assert set(accounts) == {"6000", "Ruled", coded.gl_account}
        assert coded.gl_account.startswith("GL-")
        assert accounts[coded.gl_account].name.startswith("Account ")
        await s.execute(delete(WorkflowDefinition))
        await s.commit()
    assert (await deletion.run_deletion(row_id, now=LATER)).status == "completed"


async def test_purchase_orders_go_or_keep_their_amounts(realdb):
    org_id = realdb.info("a").org_id

    def order(number: str) -> tuple[PurchaseOrder, POLineItem]:
        po = PurchaseOrder(
            id=uuid.uuid4(),
            po_number=number,
            total=Decimal("40.00"),
            currency="USD",
            organization_id=org_id,
        )
        record_created(po, A, PO_FIELDS)
        record_lines(po, A)
        return po, POLineItem(po_id=po.id, description="Widgets", sku="W1", total=Decimal("40.00"))

    unused, cited = order("PO-UNUSED"), order("PO-CITED")
    typed = PurchaseOrder(
        po_number="PO-TYPED", total=Decimal("1.00"), currency="USD", organization_id=org_id
    )
    await _add(realdb, unused[0], cited[0], typed)
    await _add(realdb, unused[1], cited[1], _invoice(realdb, po_number="PO-CITED"))
    await deletion.run_deletion(await _schedule(realdb), now=LATER)
    async with realdb.sessionmaker("a")() as s:
        orders = {p.po_number: p for p in await s.scalars(select(PurchaseOrder))}
        assert set(orders) == {"PO-CITED", "PO-TYPED"}
        assert orders["PO-CITED"].total == Decimal("40.00")
        (line,) = (await s.scalars(select(POLineItem))).all()
        assert (line.description, line.sku, line.total) == (None, None, Decimal("40.00"))


async def _pushed(realdb, status: InvoiceStatus, realm: str = A, **values) -> uuid.UUID:
    invoice = _invoice(
        realdb, status=status, erp_document_id="77", erp_document_url="https://qb/77", **values
    )
    definition = WorkflowDefinition(
        id=uuid.uuid4(),
        organization_id=realdb.info("a").org_id,
        name=f"flow {invoice.id}",
        steps_config={"steps": []},
    )
    await _add(realdb, invoice, definition)
    await _add(
        realdb,
        WorkflowInstance(
            definition_id=definition.id,
            invoice_id=invoice.id,
            state_data={"erp_reference": "77", "erp_realm": realm, "rejection_count": 1},
        ),
        InvoiceException(
            invoice_id=invoice.id,
            organization_id=realdb.info("a").org_id,
            exception_type="payment_reconciliation",
            status="open",
            erp_report={"kind": "partly_paid", "erp_type": "quickbooks_online", "balance": "10"},
        ),
        InvoiceException(
            invoice_id=invoice.id,
            organization_id=realdb.info("a").org_id,
            exception_type="payment_reconciliation",
            status="resolved",
            erp_report={"kind": "card_settled", "settled_amount": "10"},
        ),
    )
    return invoice.id


async def test_a_bills_ids_and_report_go_but_its_hold_and_the_doubt_stay(realdb):
    ours = await _pushed(realdb, InvoiceStatus.paid)
    theirs = await _pushed(realdb, InvoiceStatus.paid, realm=B)
    await deletion.run_deletion(await _schedule(realdb), now=LATER)
    async with realdb.sessionmaker("a")() as s:
        invoice = await s.get(Invoice, ours)
        assert (invoice.erp_document_id, invoice.erp_document_url) == (None, None)
        state = await s.scalar(
            select(WorkflowInstance.state_data).where(WorkflowInstance.invoice_id == ours)
        )
        assert state == {"rejection_count": 1, "erp_record_deleted": True}
        assert possibly_posted(state)
        rows = await s.scalars(select(InvoiceException).where(InvoiceException.invoice_id == ours))
        assert {row.status: row.erp_report for row in rows} == {
            "open": None,
            # Our own record of a card payment, not the ERP's.
            "resolved": {"kind": "card_settled", "settled_amount": "10"},
        }
        assert (await s.get(Invoice, theirs)).erp_document_id == "77"


async def test_a_payment_in_flight_holds_its_records_until_it_settles(realdb):
    await _sync(realdb, A, {"erp_vendor_id": "1", "name": "Being Paid"})
    vendor = await _vendor(realdb, "Being Paid")
    invoice_id = await _pushed(
        realdb, InvoiceStatus.payment_scheduled, vendor_id=vendor.id, vendor_name="Being Paid"
    )
    payment = Payment(
        id=uuid.uuid4(),
        invoice_id=invoice_id,
        amount=Decimal("125.50"),
        status="processing",
    )
    await _add(realdb, payment)
    row_id = await _schedule(realdb)
    outcome = await deletion.run_deletion(row_id, now=LATER)
    assert (outcome.status, outcome.held) == ("scheduled", 2)
    assert (await _vendor(realdb, "Being Paid")).erp_vendor_id == "1"
    (row,) = await _rows(realdb)
    assert (row.held_count, row.due_at) == (2, LATER)

    async with realdb.sessionmaker("a")() as s:
        (await s.get(Payment, payment.id)).status = "completed"
        await s.commit()
    assert (await deletion.run_deletion(row_id, now=LATER)).status == "completed"


async def test_the_audit_row_holds_counts_only(realdb):
    await _sync(realdb, A, {"erp_vendor_id": "1", "name": "Secret Supplier"})
    await deletion.run_deletion(await _schedule(realdb), now=LATER)
    async with realdb.sessionmaker("a")() as s:
        (row,) = (
            await s.scalars(
                select(AuditLog).where(AuditLog.action == "organization.erp_data_deleted")
            )
        ).all()
    assert "Secret" not in str(row.details) and "company-a" not in str(row.details)
    assert row.details["vendors_deleted"] == 1


# ---------------------------------------------------------------------------
# Failure, retry, the sweep
# ---------------------------------------------------------------------------


async def test_a_failed_run_changes_nothing_keeps_its_date_and_is_retried(realdb, monkeypatch):
    await _sync(realdb, A, {"erp_vendor_id": "1", "name": "Still Here"})
    await _schedule(realdb)
    real = erp_data_purge._Purge.vendors

    async def breaks_after_the_work(self):
        await real(self)
        await self.db.flush()
        raise RuntimeError("the database went away")

    monkeypatch.setattr(erp_data_purge._Purge, "vendors", breaks_after_the_work)
    result = await deletion.run_data_deletion_once(now=LATER)
    assert (result.failures, result.deletions_completed) == (1, 0)
    assert await _vendor(realdb, "Still Here") is not None
    (row,) = await _rows(realdb)
    assert (row.status, row.due_at, row.last_error, row.attempts) == (
        "scheduled",
        LATER,
        "RuntimeError",
        1,
    )
    # Past the provider's deadline it needs an operator.
    overdue = await deletion.run_data_deletion_once(now=NOW + deletion.DEADLINE)
    assert overdue.deletions_overdue == 1

    monkeypatch.setattr(erp_data_purge._Purge, "vendors", real)
    result = await deletion.run_data_deletion_once(now=LATER + timedelta(days=1))
    assert (result.failures, result.deletions_completed, result.deletions_overdue) == (0, 1, 0)
    assert await _vendor(realdb, "Still Here") is None
    # Idempotent: nothing is due, and a repeat of the finished run does nothing.
    assert (await deletion.run_data_deletion_once(now=LATER)).deletions_run == 0
    assert (await deletion.run_deletion(row.id, now=LATER)).status == "completed"


async def test_the_sweep_waits_for_day_25_and_never_deletes_a_connected_company(realdb):
    await _sync(realdb, A, {"erp_vendor_id": "1", "name": "Early"})
    row_id = await _schedule(realdb)
    early = await deletion.run_data_deletion_once(now=LATER - timedelta(minutes=1))
    assert early.deletions_run == 0
    await _set_erp(realdb, _block(A))
    with pytest.raises(deletion.CompanyStillConnected):
        await deletion.run_deletion(row_id, now=LATER)
    assert await _vendor(realdb, "Early") is not None


async def test_a_dead_grants_metadata_goes_with_the_data(realdb):
    await _set_erp(realdb, {**_block(A, needs_reconnect=True), "legacy_link_realm": A})
    org_id = realdb.info("a").org_id
    async with realdb.control_sessionmaker()() as s:
        await update_secrets(s, org_id, "erp", {"oauth.refresh_token": "r"}, [])
        await s.commit()
    result = await deletion.run_data_deletion_once(now=NOW)
    assert result.clocks_started == 1  # the backstop when the health sweep is off
    await deletion.run_data_deletion_once(now=LATER)
    async with realdb.control_sessionmaker()() as s:
        erp = (await s.get(Organization, org_id)).settings["erp"]
        assert not await load_secrets(org_id, "erp", db=s)
    assert erp == {"type": "quickbooks_online", "integration_method": "direct"}


# ---------------------------------------------------------------------------
# The clock
# ---------------------------------------------------------------------------


async def test_reconnecting_cancels_only_the_same_companys_deletion(realdb):
    org_id = realdb.info("a").org_id
    await _schedule(realdb, A)
    async with realdb.control_sessionmaker()() as s:
        assert await deletion.cancel_clock(s, org_id, B) is False
        assert await deletion.start_clock(s, org_id, A, "disconnect", now=LATER) is False
        await s.commit()
    (row,) = await _rows(realdb)
    assert (row.status, row.disconnected_at) == ("scheduled", NOW)
    async with realdb.control_sessionmaker()() as s:
        assert await deletion.cancel_clock(s, org_id, A) is True
        await s.commit()
    assert [r.status for r in await _rows(realdb)] == ["cancelled"]
    # A later disconnect starts a fresh clock.
    await _schedule(realdb, A)
    assert sorted(r.status for r in await _rows(realdb)) == ["cancelled", "scheduled"]


async def test_no_other_erp_gets_a_clock(realdb):
    async with realdb.control_sessionmaker()() as s:
        assert not await deletion.start_clock(
            s, realdb.info("a").org_id, XERO, "disconnect", now=NOW
        )
        await s.commit()
    assert await _rows(realdb) == []


async def _check_health(realdb, refresh) -> health.ConnectionHealthResult:
    result = health.ConnectionHealthResult()
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, realdb.info("a").org_id)
    with (
        patch.object(health, "notify_org_admins", AsyncMock(return_value=True)),
        patch.object(health.erp_oauth, "get_access_token", refresh),
        patch.object(health, "_resolved_erp", AsyncMock(return_value={"x": 1})),
    ):
        await health.check_connection(org, now=NOW, result=result)
    return result


@pytest.mark.parametrize(
    "reported", [{"refresh_token_expires_at": (NOW + timedelta(days=90)).isoformat()}, {}]
)
async def test_a_disconnect_made_at_intuit_starts_the_clock_on_the_next_pass(realdb, reported):
    """A quiet connection, months from its keep-alive: the daily check still
    asks, and the provider's refusal is a disconnect."""
    block = _block(A, **reported)
    await _set_erp(realdb, block)

    async def refused(*_a, **_k):
        await _set_erp(realdb, {**block, "oauth": {**block["oauth"], "needs_reconnect": True}})
        raise erp_oauth.ErpNotConnectedError("gone")

    await _check_health(realdb, AsyncMock(side_effect=refused))
    (row,) = await _rows(realdb)
    assert (row.source, row.realm, row.due_at) == ("provider_revoked", A, LATER)
    await _check_health(realdb, AsyncMock())
    assert len(await _rows(realdb)) == 1


async def test_a_transient_health_failure_starts_nothing(realdb):
    await _set_erp(
        realdb, _block(A, refresh_token_expires_at=(NOW + timedelta(days=90)).isoformat())
    )
    timeout = AsyncMock(side_effect=erp_oauth.ErpTokenRefreshError("quickbooks_online", "timeout"))
    await _check_health(realdb, timeout)
    assert timeout.await_count == 1
    assert await _rows(realdb) == []


async def test_a_sync_that_outlives_the_connection_saves_nothing(realdb):
    """A sync read the company before the disconnect; its commit would put the
    data back after the deletion."""
    from fastapi import HTTPException

    await _set_erp(realdb, {"type": "quickbooks_online", "integration_method": "direct"})
    org_id = realdb.info("a").org_id
    async with realdb.sessionmaker("a")() as s, realdb.control_sessionmaker()() as ctrl:
        await sync_vendors_from_erp(s, org_id, [{"erp_vendor_id": "1", "name": "Late"}], realm=A)
        with pytest.raises(HTTPException) as refused:
            await deletion.refuse_if_disconnected(s, ctrl, org_id, A)
        assert refused.value.detail["code"] == deletion.ERP_DISCONNECTED_DURING_SYNC
        await s.commit()
    assert await _vendor(realdb, "Late") is None


# ---------------------------------------------------------------------------
# The admin routes
# ---------------------------------------------------------------------------

URL = "/api/organization/erp/data-deletions"


async def test_no_date_is_given_while_the_sweep_is_off(realdb, monkeypatch):
    await _schedule(realdb)
    for enabled in (False, True):
        monkeypatch.setattr(settings, "erp_data_deletion_enabled", enabled)
        async with realdb.client(key="a", role="admin") as c:
            body = (await c.get(URL)).json()
        assert body["automatic"] is enabled
        (item,) = body["items"]
        assert (item["due_at"] is not None) is enabled
        assert item["company_id"] == "company-a"
    async with realdb.client(key="b", role="admin") as c:
        assert (await c.get(URL)).json()["items"] == []


async def test_a_company_disconnected_before_clocks_is_listed_and_can_be_deleted(realdb):
    await _sync(realdb, A, {"erp_vendor_id": "1", "name": "Left Behind"})
    async with realdb.client(key="a", role="admin") as c:
        (item,) = (await c.get(URL)).json()["items"]
        assert (item["id"], item["status"], item["company_id"]) == (
            None,
            "unscheduled",
            "company-a",
        )
        done = await c.post(f"{URL}/run", json={"company_id": "company-a"})
        assert done.status_code == 200, done.text
        assert done.json()["status"] == "completed"
        assert (await c.get(URL)).json()["items"] == []
    assert await _vendor(realdb, "Left Behind") is None


async def test_delete_now_is_refused_while_connected_for_others_and_for_non_admins(realdb):
    await _sync(realdb, A, {"erp_vendor_id": "1", "name": "In Use"})
    await _set_erp(realdb, _block(A))
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(f"{URL}/run", json={"company_id": "company-a"})
        assert (resp.status_code, resp.json()["detail"]["code"]) == (
            409,
            "erp_data_company_connected",
        )
    await _set_erp(realdb, None)
    row_id = await _schedule(realdb)
    async with realdb.client(key="b", role="admin") as c:
        assert (await c.post(f"{URL}/run", json={"id": str(row_id)})).status_code == 404
    for role in ("ap_manager", "cfo", "ap_clerk"):
        async with realdb.client(key="a", role=role) as c:
            assert (await c.get(URL)).status_code == 403
            assert (await c.post(f"{URL}/run", json={"id": str(row_id)})).status_code == 403
    assert await _vendor(realdb, "In Use") is not None


async def test_delete_now_asks_for_a_second_factor(realdb, monkeypatch):
    from tests.step_up_totp import admin_totp

    row_id = await _schedule(realdb)
    async with (
        admin_totp(realdb, monkeypatch) as totp,
        realdb.client(key="a", role="admin") as c,
    ):
        refused = await c.post(f"{URL}/run", json={"id": str(row_id)})
        assert refused.status_code == 403
        assert (await _rows(realdb))[0].status == "scheduled"
        done = await c.post(f"{URL}/run", json={"id": str(row_id), "step_up": {"code": totp.now()}})
        assert done.status_code == 200, done.text
