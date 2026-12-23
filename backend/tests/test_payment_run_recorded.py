"""A payment run says what reached the accounting system (`payments_recorded` /
`payments_recordable` / `payments_record_unknown`), on the list and in the
dialog, counted from the write-back outcome each payment stores (decisions §909,
replacing §777's reading of failure flags).

Only a stored `written` counts as recorded. NULL is unknown and counted apart.
A payment is recordable only when FeohLedger made it and its invoice has a bill
in the connected company. `payments_recorded` is `None`, no claim, for a tenant
whose adapter does not write payments back, with no connected company, or whose
credential is suspended."""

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

    - A: outcome `written`                                 -> recorded
    - B: invoice `payment_scheduled`, no outcome (held)    -> recordable only
    - R: outcome `failed`                                  -> recordable only
    - T: outcome `not_needed` (the ERP was disconnected)   -> recordable only
    - S: outcome `written`, an open failure flag beside it -> recorded
    - U: invoice `paid`, no outcome (before 0194)          -> unknown
    - N: invoice `paid`, NO bill (direct schedule)         -> neither
    - E: invoice `paid`, paid OUTSIDE FeohLedger           -> neither
    - V: outcome `written`, then voided                    -> neither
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
        inv_u = invoice(InvoiceStatus.paid)
        inv_v = invoice(InvoiceStatus.approved)
        inv_n = invoice(InvoiceStatus.paid, bill=False)
        inv_e = invoice(InvoiceStatus.paid)
        inv_x = invoice(InvoiceStatus.paid)
        inv_d = invoice(InvoiceStatus.payment_scheduled)
        await s.flush()

        # A retry that failed after the write landed: its flag is a person's to
        # clear, and says nothing about the payment already on the bill.
        finding = erp_finding("erp_payment_writeback_failed", "quickbooks_online")
        s.add(
            APException(
                invoice_id=inv_s.id,
                organization_id=info.org_id,
                exception_type=ERP_SYNC_FAILURE_EXCEPTION_TYPE,
                severity="error",
                description=finding["message"],
                description_code=finding["code"],
                description_params=finding["params"],
                status="open",
            )
        )

        def outcome(value, code=None):
            return {
                "erp_writeback_outcome": value,
                "erp_writeback_code": code,
                "erp_writeback_at": SETTLED_AT,
            }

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
                payment(inv_a, "completed", **outcome("written")),
                payment(inv_b, "completed"),
                payment(inv_r, "completed", **outcome("failed", "payment_account_not_mapped")),
                payment(inv_t, "completed", **outcome("not_needed", "no_erp")),
                payment(inv_s, "completed", **outcome("written")),
                payment(inv_u, "completed"),
                payment(inv_v, "voided", **outcome("written")),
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


async def test_only_a_stored_write_counts_as_recorded(realdb):
    await _set_erp(realdb, _quickbooks())
    run_id = await _seed_run(realdb)
    item = await _run_item(realdb, run_id)
    # A, B, R, T, S, U: settled, FeohLedger-made, with a bill.
    assert item["payments_recordable"] == 6
    # A and S. `paid` alone is no evidence (§675), and V was voided.
    assert item["payments_recorded"] == 2
    # U only: B's invoice is not `paid`, so its write-back has not started.
    assert item["payments_record_unknown"] == 1
    # The outcome tallies still count every settled active leg.
    assert item["payments_completed"] == 8


async def test_the_dialog_and_the_row_carry_the_same_figures(realdb):
    await _set_erp(realdb, _quickbooks())
    run_id = await _seed_run(realdb)
    item = await _run_item(realdb, run_id)
    async with realdb.client(key="a") as c:
        detail = (await c.get(f"/api/payments/runs/{run_id}")).json()
    for key in ("payments_recordable", "payments_recorded", "payments_record_unknown"):
        assert detail[key] == item[key], key
    legs = {(p["erp_writeback_outcome"], p["erp_writeback_code"]) for p in detail["payments"]}
    assert {("written", None), ("failed", "payment_account_not_mapped"), (None, None)} <= legs


async def test_the_counts_are_one_query_for_any_number_of_runs(realdb):
    from sqlalchemy import event

    from app.api.payments import _run_recorded_counts

    run_ids = [await _seed_run(realdb) for _ in range(3)]
    async with realdb.sessionmaker("a")() as s:
        connection = (await s.connection()).sync_connection
        statements: list[str] = []

        def count(_conn, _cur, statement, *_):
            statements.append(statement)

        event.listen(connection, "before_cursor_execute", count)
        counts = await _run_recorded_counts(s, run_ids, realm=REALM)
        event.remove(connection, "before_cursor_execute", count)
    assert counts == {run_id: (2, 6, 1) for run_id in run_ids}
    assert len(statements) == 1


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
