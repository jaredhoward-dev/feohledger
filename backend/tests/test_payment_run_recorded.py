"""`GET /api/payments/runs/` says what reached the accounting system
(`payments_recorded` / `payments_recordable`, decisions §777 amending §675).

A settled payment is RECORDED only on evidence: its invoice is `paid` / `done`
AND no open `erp_reconciliation` flag says the write-back failed, the sync leg
failed or the write-back is deferred. It is RECORDABLE only when FeohLedger made
it and its invoice has a bill in the connected company. `payments_recorded` is
`None` — no claim — for a tenant whose adapter does not write payments back,
with no connected company, or whose credential is suspended."""

import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import update

from app.models.exception import Exception as APException
from app.models.invoice import Invoice, InvoiceStatus
from app.models.organization import Organization
from app.models.payment import Payment, PaymentRun
from app.models.workflow import WorkflowDefinition, WorkflowInstance
from app.models.workspace_config_write import WorkspaceConfigWrite
from app.services import config_suspension
from app.services.erp_status_sync import erp_finding
from app.services.external_payment import EXTERNAL_PAYMENT_PROVIDER
from app.services.invoice_warning_catalog import exception_finding
from app.services.payment_erp_sync import ERP_SYNC_FAILURE_EXCEPTION_TYPE
from tests.test_config_suspension import _written_by

SETTLED_AT = datetime(2026, 10, 2, 15, 0, tzinfo=UTC)
COMPANY = "9777"
REALM = f"quickbooks_online:{COMPANY}"


async def _set_erp(realdb, erp: dict | None) -> None:
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, realdb.info("a").org_id)
        settings = dict(org.settings or {})
        settings.pop("erp", None)
        if erp is not None:
            settings["erp"] = erp
        org.settings = settings
        await s.commit()


def _quickbooks() -> dict:
    """An adapter that writes payments back, connected to one company."""
    return {
        "type": "quickbooks_online",
        "integration_method": "direct",
        "oauth": {
            "provider": "quickbooks_online",
            "external_tenant_id": COMPANY,
            "connection_id": "conn-1",
        },
    }


async def _suspend_erp_credential(realdb) -> None:
    org_id = realdb.info("a").org_id
    await _written_by(realdb, org_id, config_suspension.KIND_CREDENTIAL, "erp", None)
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(WorkspaceConfigWrite)
            .where(
                WorkspaceConfigWrite.organization_id == org_id,
                WorkspaceConfigWrite.kind == config_suspension.KIND_CREDENTIAL,
                WorkspaceConfigWrite.item_key == "erp",
            )
            .values(suspended_at=datetime.now(UTC), suspended_reason="partner_staff_removed")
        )
        await s.commit()


async def _seed_run(realdb) -> uuid.UUID:
    """One run. Active settled legs FeohLedger made, each with a bill in the
    connected company unless noted:

    - A: invoice `paid`, no flag                          -> recorded
    - B: invoice `payment_scheduled` (stranded)           -> recordable only
    - R: invoice `paid`, OPEN write-back-refused flag     -> recordable only
    - T: invoice `paid`, ESCALATED sync-leg-failed flag   -> recordable only
    - S: invoice `paid`, RESOLVED write-back flag         -> recorded
    - N: invoice `paid`, NO bill (direct schedule)        -> neither
    - E: invoice `paid`, paid OUTSIDE FeohLedger          -> neither
    Plus X (completed, superseded by the processing retry Y) and D (processing),
    which are not settled active legs at all.
    """
    info = realdb.info("a")
    run_id = uuid.uuid4()
    async with realdb.sessionmaker("a")() as s:
        s.add(PaymentRun(id=run_id, status="completed", organization_id=info.org_id))
        defn = WorkflowDefinition(organization_id=info.org_id, name="d", steps_config={"steps": []})
        s.add(defn)
        await s.flush()

        def invoice(status, *, bill=True):
            corr = uuid.uuid4()
            inv = Invoice(
                id=uuid.uuid4(),
                correlation_id=corr,
                invoice_number=f"REC-{uuid.uuid4().hex[:6]}",
                vendor_name="Vendor Co",
                amount=Decimal("100.00"),
                currency="USD",
                status=status,
                organization_id=info.org_id,
            )
            s.add(inv)
            if bill:
                s.add(
                    WorkflowInstance(
                        correlation_id=corr,
                        definition_id=defn.id,
                        invoice_id=inv.id,
                        state="completed",
                        state_data={"erp_reference": "501", "erp_realm": REALM},
                    )
                )
            return inv

        inv_a = invoice(InvoiceStatus.paid)
        inv_b = invoice(InvoiceStatus.payment_scheduled)
        inv_r = invoice(InvoiceStatus.paid)
        inv_t = invoice(InvoiceStatus.paid)
        inv_s = invoice(InvoiceStatus.paid)
        inv_n = invoice(InvoiceStatus.paid, bill=False)
        inv_e = invoice(InvoiceStatus.paid)
        inv_x = invoice(InvoiceStatus.paid)
        inv_d = invoice(InvoiceStatus.payment_scheduled)
        await s.flush()

        def flag(inv, finding, status):
            s.add(
                APException(
                    invoice_id=inv.id,
                    organization_id=info.org_id,
                    exception_type=ERP_SYNC_FAILURE_EXCEPTION_TYPE,
                    severity="error",
                    description=finding["message"],
                    description_code=finding["code"],
                    description_params=finding["params"],
                    status=status,
                )
            )

        # The same codes production stores (`erp_payment_writeback.py`,
        # `payment_erp_sync._flag_sync_failure`), built the same way.
        flag(inv_r, erp_finding("erp_payment_writeback_failed", "quickbooks_online"), "open")
        flag(inv_t, exception_finding("erp_sync_back_failed"), "escalated")
        flag(inv_s, erp_finding("erp_payment_writeback_failed", "quickbooks_online"), "resolved")

        def payment(inv, status, **extra):
            return Payment(
                id=uuid.uuid4(),
                invoice_id=inv.id,
                payment_run_id=run_id,
                amount=Decimal("100.00"),
                method="ach",
                status=status,
                completed_at=extra.pop(
                    "completed_at", SETTLED_AT if status == "completed" else None
                ),
                **extra,
            )

        # The attempt a retry supersedes is terminal (`uq_payments_one_live_per_invoice`
        # allows one live payment per invoice); it carries a `completed_at` like any
        # failed leg and is excluded by its status and by being superseded.
        x = payment(inv_x, "failed", completed_at=SETTLED_AT)
        s.add_all(
            [
                payment(inv_a, "completed"),
                payment(inv_b, "completed"),
                payment(inv_r, "completed"),
                payment(inv_t, "completed"),
                payment(inv_s, "completed"),
                payment(inv_n, "completed"),
                payment(inv_e, "completed", provider=EXTERNAL_PAYMENT_PROVIDER),
                x,
                payment(inv_d, "processing"),
            ]
        )
        await s.flush()
        s.add(payment(inv_x, "processing", retry_of_payment_id=x.id))
        await s.commit()
    return run_id


async def _run_item(realdb, run_id: uuid.UUID) -> dict:
    async with realdb.client(key="a") as c:
        resp = await c.get("/api/payments/runs/")
    assert resp.status_code == 200, resp.text
    items = [r for r in resp.json()["items"] if r["id"] == str(run_id)]
    assert len(items) == 1, resp.text
    return items[0]


async def test_recorded_needs_a_paid_bill_and_no_open_not_in_books_flag(realdb):
    await _set_erp(realdb, _quickbooks())
    run_id = await _seed_run(realdb)
    item = await _run_item(realdb, run_id)
    # Recordable: A, B, R, T, S — settled, FeohLedger-made, with a bill. N has
    # no bill, E was paid outside FeohLedger, X is superseded, Y/D not settled.
    assert item["payments_recordable"] == 5
    # Recorded: A and S only. B is not `paid`; R's write-back was refused and
    # T's sync leg failed — both flags still open — so `paid` alone does not
    # count them (§675). S's flag was resolved.
    assert item["payments_recorded"] == 2
    # The outcome tallies still count every settled active leg.
    assert item["payments_completed"] == 7


async def test_no_accounting_system_means_no_claim(realdb):
    await _set_erp(realdb, None)
    run_id = await _seed_run(realdb)
    item = await _run_item(realdb, run_id)
    assert item["payments_recorded"] is None
    assert item["payments_recordable"] == 0


async def test_an_empty_erp_block_means_no_claim(realdb):
    # `settings.erp = {}` — the block present but holding nothing (a connection
    # cleared, or a workspace that never finished one) — names no adapter, so it
    # reads exactly as no accounting system at all: no count, no claim.
    await _set_erp(realdb, {})
    run_id = await _seed_run(realdb)
    item = await _run_item(realdb, run_id)
    assert item["payments_recorded"] is None
    assert item["payments_recordable"] == 0


async def test_an_adapter_that_does_not_write_payments_back_means_no_claim(realdb):
    # `mock` never writes a payment back (`reports_status_back` False), so a
    # count would describe nothing the tenant's books can show.
    await _set_erp(realdb, {"type": "mock"})
    run_id = await _seed_run(realdb)
    item = await _run_item(realdb, run_id)
    assert item["payments_recorded"] is None


async def test_a_suspended_credential_means_no_claim(realdb):
    # Every write-back is deferred while the credential is suspended (§703):
    # nothing can have reached the books since, so no count is given.
    await _set_erp(realdb, _quickbooks())
    await _suspend_erp_credential(realdb)
    run_id = await _seed_run(realdb)
    item = await _run_item(realdb, run_id)
    assert item["payments_recorded"] is None
