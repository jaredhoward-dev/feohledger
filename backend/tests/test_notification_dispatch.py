"""Real-DB coverage for the notification dispatch hook.

Asserts that the centralized `transition_invoice` hook (and the explicit
`assign_reviewer` hook) create the right `Notification` rows for the right
recipients, respect each recipient's per-membership `notification_prefs`, and never let a failing
email adapter roll back the status transition or its audit row.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest_asyncio
from sqlalchemy import func, select, update

from app.models.invoice import Invoice, InvoiceStatus
from app.models.membership import Membership
from app.models.notification import (
    EVENT_INVOICE_APPROVED,
    EVENT_INVOICE_PAID,
    Notification,
)
from app.models.workflow import AuditLog
from app.services.workflow_engine import transition_invoice


@pytest_asyncio.fixture(autouse=True)
async def _fresh_control_factory(realdb, monkeypatch):
    """Point `control_session_factory` (used by notify_event /
    resolve_role_user_ids) at a fresh engine bound to THIS test's event loop
    AND this slot's own control-plane DB.

    The production code reads control-plane users through the module-global
    `control_session_factory`, whose engine is bound to whichever loop first
    touched it. Across function-scoped async tests that stale binding raises
    asyncpg's "another operation is in progress". Patching it per test mirrors
    how the audit-dispatch tests already isolate `control_session_factory`, and
    leaves the production call path unchanged. Goes through
    ``realdb.control_sessionmaker()`` (not a bare
    ``create_async_engine(settings.database_url)``) because the harness's orgs
    live in this process's per-slot control-plane database, not the real,
    shared one — see ``control_db_name_for_slot`` in conftest.py.
    """
    monkeypatch.setattr("app.database.control_session_factory", realdb.control_sessionmaker())
    yield


async def _add_invoice(
    mk,
    org_id,
    *,
    uploaded_by_id=None,
    status=InvoiceStatus.ready_for_review,
    amount="500.00",
    po_number=None,
):
    async with mk() as s:
        inv = Invoice(
            organization_id=org_id,
            invoice_number=f"INV-{uuid.uuid4().hex[:6]}",
            vendor_name="Globex Corp",
            amount=Decimal(amount),
            currency="USD",
            status=status,
            uploaded_by_id=uploaded_by_id,
            po_number=po_number,
        )
        s.add(inv)
        await s.commit()
        await s.refresh(inv)
        return inv.id


async def _set_prefs(ctrl_mk, user_id, prefs):
    """Set the person's preferences on their membership(s): they are per
    workspace (#614 Phase 5), and each harness user has the one."""
    async with ctrl_mk() as s:
        await s.execute(
            update(Membership).where(Membership.user_id == user_id).values(notification_prefs=prefs)
        )
        await s.commit()


async def _reset_prefs(ctrl_mk, user_id):
    await _set_prefs(ctrl_mk, user_id, {})


async def _notifications_for(mk, recipient_id, event_type=None):
    async with mk() as s:
        q = select(Notification).where(Notification.recipient_user_id == recipient_id)
        if event_type:
            q = q.where(Notification.event_type == event_type)
        return (await s.execute(q)).scalars().all()


async def test_approved_notifies_uploader(realdb):
    mk = realdb.sessionmaker("a")
    ctrl_mk = realdb.control_sessionmaker()
    org_id = realdb.info("a").org_id
    uploader = realdb.info("a").users["ap_clerk"]
    await _reset_prefs(ctrl_mk, uploader)

    inv_id = await _add_invoice(mk, org_id, uploaded_by_id=uploader)

    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
        await transition_invoice(s, inv, InvoiceStatus.approved, action_name="invoice.approved")
        await s.commit()

    rows = await _notifications_for(mk, uploader, EVENT_INVOICE_APPROVED)
    assert len(rows) == 1
    assert rows[0].entity_id == inv_id
    assert "INV-" in rows[0].title


async def test_paid_notifies_uploader_and_ap_managers(realdb):
    mk = realdb.sessionmaker("a")
    ctrl_mk = realdb.control_sessionmaker()
    org_id = realdb.info("a").org_id
    uploader = realdb.info("a").users["ap_clerk"]
    ap_manager = realdb.info("a").users["ap_manager"]
    await _reset_prefs(ctrl_mk, uploader)
    await _reset_prefs(ctrl_mk, ap_manager)

    # Reach `paid` from `payment_scheduled` (a valid transition).
    inv_id = await _add_invoice(
        mk, org_id, uploaded_by_id=uploader, status=InvoiceStatus.payment_scheduled
    )

    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
        await transition_invoice(s, inv, InvoiceStatus.paid, action_name="invoice.paid")
        await s.commit()

    assert len(await _notifications_for(mk, uploader, EVENT_INVOICE_PAID)) == 1
    assert len(await _notifications_for(mk, ap_manager, EVENT_INVOICE_PAID)) == 1


async def test_in_app_false_suppresses_row(realdb):
    mk = realdb.sessionmaker("a")
    ctrl_mk = realdb.control_sessionmaker()
    org_id = realdb.info("a").org_id
    uploader = realdb.info("a").users["ap_clerk"]
    await _set_prefs(ctrl_mk, uploader, {"invoice_approved": {"email": True, "in_app": False}})

    inv_id = await _add_invoice(mk, org_id, uploaded_by_id=uploader)
    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
        await transition_invoice(s, inv, InvoiceStatus.approved, action_name="invoice.approved")
        await s.commit()

    assert await _notifications_for(mk, uploader, EVENT_INVOICE_APPROVED) == []
    await _reset_prefs(ctrl_mk, uploader)


async def test_email_false_suppresses_send_but_keeps_in_app(realdb, monkeypatch):
    sent: list = []

    class _SpyAdapter:
        async def send(self, message):
            sent.append(message)

    monkeypatch.setattr(
        "app.services.notification_dispatch.get_email_adapter",
        lambda: _SpyAdapter(),
        raising=False,
    )
    # get_email_adapter is imported lazily inside _send_email_best_effort, so
    # patch the source module the import resolves to.
    monkeypatch.setattr("app.services.email_adapters.get_email_adapter", lambda: _SpyAdapter())

    mk = realdb.sessionmaker("a")
    ctrl_mk = realdb.control_sessionmaker()
    org_id = realdb.info("a").org_id
    uploader = realdb.info("a").users["ap_clerk"]
    await _set_prefs(ctrl_mk, uploader, {"invoice_approved": {"email": False, "in_app": True}})

    inv_id = await _add_invoice(mk, org_id, uploaded_by_id=uploader)
    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
        await transition_invoice(s, inv, InvoiceStatus.approved, action_name="invoice.approved")
        await s.commit()

    assert len(await _notifications_for(mk, uploader, EVENT_INVOICE_APPROVED)) == 1
    assert sent == []  # email suppressed by pref
    await _reset_prefs(ctrl_mk, uploader)


async def test_failing_email_does_not_break_transition_or_audit(realdb, monkeypatch):
    class _BoomAdapter:
        async def send(self, message):
            raise RuntimeError("smtp down")

    monkeypatch.setattr("app.services.email_adapters.get_email_adapter", lambda: _BoomAdapter())

    mk = realdb.sessionmaker("a")
    ctrl_mk = realdb.control_sessionmaker()
    org_id = realdb.info("a").org_id
    uploader = realdb.info("a").users["ap_clerk"]
    await _reset_prefs(ctrl_mk, uploader)  # email on by default

    inv_id = await _add_invoice(mk, org_id, uploaded_by_id=uploader)
    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
        await transition_invoice(s, inv, InvoiceStatus.approved, action_name="invoice.approved")
        await s.commit()

    # Transition committed despite the email blowing up.
    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
        assert inv.status == InvoiceStatus.approved
        audit = (
            await s.execute(
                select(func.count())
                .select_from(AuditLog)
                .where(
                    AuditLog.entity_id == inv_id,
                    AuditLog.action == "invoice.approved",
                )
            )
        ).scalar()
        assert audit == 1
    # In-app row still landed.
    assert len(await _notifications_for(mk, uploader, EVENT_INVOICE_APPROVED)) == 1


async def test_kill_switch_suppresses_all(realdb, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "notifications_enabled", False)

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    uploader = realdb.info("a").users["ap_clerk"]

    inv_id = await _add_invoice(mk, org_id, uploaded_by_id=uploader)
    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
        await transition_invoice(s, inv, InvoiceStatus.approved, action_name="invoice.approved")
        await s.commit()

    assert await _notifications_for(mk, uploader, EVENT_INVOICE_APPROVED) == []


async def test_paid_notification_logs_a_failed_manager_lookup_by_class(monkeypatch, caplog):
    """A failed AP-manager lookup still notifies the uploader, and is logged by
    exception CLASS (never the message, which may carry an address) instead of
    silently dropping the managers."""
    from types import SimpleNamespace

    import app.services.notification_dispatch as dispatch
    import app.services.vendor_notifications as vendor_notifications
    from app.services import workflow_engine

    secret = "manager@example.test"
    sent: dict = {}

    async def _lookup_fails(_org_id, _role):
        raise LookupError(secret)

    async def _capture(_db, **kw):
        sent.update(kw)

    async def _no_vendor(*_a, **_k):
        return None

    monkeypatch.setattr(dispatch, "resolve_role_user_ids", _lookup_fails)
    monkeypatch.setattr(dispatch, "notify_event", _capture)
    monkeypatch.setattr(vendor_notifications, "notify_vendor_of_invoice_event", _no_vendor)

    uploader = uuid.uuid4()
    invoice = SimpleNamespace(
        id=uuid.uuid4(),
        organization_id=uuid.uuid4(),
        correlation_id=uuid.uuid4(),
        uploaded_by_id=uploader,
        invoice_number="INV-1",
        vendor_name="Acme",
        amount=Decimal("10.00"),
        currency="USD",
    )
    with caplog.at_level("WARNING", logger="app.services.workflow_engine"):
        await workflow_engine._maybe_notify_transition(
            None, invoice, InvoiceStatus.paid, actor_id=None, details=None
        )
    assert sent["recipient_user_ids"] == [uploader]
    assert "LookupError" in caplog.text
    assert secret not in caplog.text


# ---------------------------------------------------------------------------
# Entering review tells the approvers (decisions §667)
# ---------------------------------------------------------------------------


def _snapshot(approval_config: dict) -> dict:
    return {
        "steps": [
            {"number": 1, "type": "extraction", "enabled": True, "config": {}},
            {"number": 2, "type": "approval", "enabled": True, "config": approval_config},
            {"number": 3, "type": "erp_export", "enabled": False, "config": {}},
        ]
    }


async def _draft_with_snapshot(mk, org_id, uploader, approval_config: dict, **invoice_kwargs):
    from app.services.workflow_engine import create_workflow_instance

    inv_id = await _add_invoice(
        mk, org_id, uploaded_by_id=uploader, status=InvoiceStatus.new, **invoice_kwargs
    )
    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
        instance = await create_workflow_instance(s, inv)
        instance.steps_config_snapshot = _snapshot(approval_config)
        await s.commit()
    return inv_id


async def _submit(mk, inv_id, actor_id):
    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
        await transition_invoice(
            s,
            inv,
            InvoiceStatus.ready_for_review,
            actor_id=actor_id,
            action_name="invoice.submitted_for_review",
        )
        await s.commit()


async def _assigned(mk, recipient_id, inv_id):
    from app.models.notification import EVENT_INVOICE_ASSIGNED

    return [
        n
        for n in await _notifications_for(mk, recipient_id, EVENT_INVOICE_ASSIGNED)
        if n.entity_id == inv_id
    ]


async def test_entering_review_notifies_a_specific_steps_named_approvers(realdb):
    """`specific`: the named approvers are told; the uploader (segregation
    refuses them) is not."""
    mk = realdb.sessionmaker("a")
    ctrl_mk = realdb.control_sessionmaker()
    org_id = realdb.info("a").org_id
    users = realdb.info("a").users
    clerk, manager, cfo = users["ap_clerk"], users["ap_manager"], users["cfo"]
    for uid in (clerk, manager, cfo):
        await _reset_prefs(ctrl_mk, uid)

    inv_id = await _draft_with_snapshot(
        mk,
        org_id,
        clerk,
        {"approver_strategy": "specific", "approver_ids": [str(manager), str(clerk)]},
    )
    await _submit(mk, inv_id, clerk)

    assert len(await _assigned(mk, manager, inv_id)) == 1
    assert await _assigned(mk, clerk, inv_id) == []
    assert await _assigned(mk, cfo, inv_id) == []


async def test_entering_review_under_manual_notifies_nobody(realdb):
    """`manual`: the submitter picks the approver and `assign_reviewer`
    notifies exactly them, so entering review sends nothing (no double)."""
    mk = realdb.sessionmaker("a")
    ctrl_mk = realdb.control_sessionmaker()
    org_id = realdb.info("a").org_id
    users = realdb.info("a").users
    clerk, manager = users["ap_clerk"], users["ap_manager"]
    await _reset_prefs(ctrl_mk, manager)

    inv_id = await _draft_with_snapshot(mk, org_id, clerk, {"approver_strategy": "manual"})
    await _submit(mk, inv_id, clerk)

    assert await _assigned(mk, manager, inv_id) == []


async def test_entering_review_under_auto_notifies_every_approver_but_the_uploader(realdb):
    mk = realdb.sessionmaker("a")
    ctrl_mk = realdb.control_sessionmaker()
    org_id = realdb.info("a").org_id
    users = realdb.info("a").users
    for uid in users.values():
        await _reset_prefs(ctrl_mk, uid)

    inv_id = await _draft_with_snapshot(
        mk, org_id, users["ap_manager"], {"approver_strategy": "auto"}
    )
    await _submit(mk, inv_id, users["ap_manager"])

    # Holders of `invoice.approve`, less the uploader.
    assert len(await _assigned(mk, users["cfo"], inv_id)) == 1
    assert await _assigned(mk, users["ap_manager"], inv_id) == []
    assert await _assigned(mk, users["ap_clerk"], inv_id) == []


async def test_a_chain_tells_level_one_on_entry_and_level_two_when_it_clears(realdb):
    """`chain`: entering review tells level 1 only; the level-1 approval that
    moves the chain on tells level 2, once."""
    mk = realdb.sessionmaker("a")
    ctrl_mk = realdb.control_sessionmaker()
    org_id = realdb.info("a").org_id
    users = realdb.info("a").users
    clerk, manager, cfo = users["ap_clerk"], users["ap_manager"], users["cfo"]
    for uid in (clerk, manager, cfo):
        await _reset_prefs(ctrl_mk, uid)

    inv_id = await _draft_with_snapshot(
        mk,
        org_id,
        clerk,
        {
            "approver_strategy": "chain",
            "approval_chain": [
                {"name": "Manager", "approver_ids": [str(manager)], "required_approvals": 1},
                {"name": "CFO", "approver_ids": [str(cfo)], "required_approvals": 1},
            ],
        },
    )
    await _submit(mk, inv_id, clerk)
    assert len(await _assigned(mk, manager, inv_id)) == 1
    assert await _assigned(mk, cfo, inv_id) == []

    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(f"/api/invoices/{inv_id}/approve", json={})
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "ready_for_review"

    assert len(await _assigned(mk, cfo, inv_id)) == 1
    # The level-1 approver is not told again.
    assert len(await _assigned(mk, manager, inv_id)) == 1


async def _po_with_evidence(mk, org_id, *, receipt_by=None, inspection_by=None) -> str:
    """A PO in the default entity, with a hand-entered receipt and / or a
    hand-entered inspection recorded by the given users."""
    from app.models.entity import Entity
    from app.models.procurement import GR_SOURCE_MANUAL, GoodsReceipt, PurchaseOrder
    from app.models.quality_inspection import INSPECTION_SOURCE_MANUAL, QualityInspection

    number = f"PO-RN-{uuid.uuid4().hex[:8]}"
    async with mk() as s:
        entity_id = (await s.execute(select(Entity.id).where(Entity.is_default))).scalar_one()
        po = PurchaseOrder(
            po_number=number,
            total=Decimal("500.00"),
            currency="USD",
            status="open",
            organization_id=org_id,
            entity_id=entity_id,
        )
        s.add(po)
        await s.flush()
        if receipt_by is not None:
            s.add(
                GoodsReceipt(
                    gr_number=f"GR-{uuid.uuid4().hex[:6]}",
                    po_id=po.id,
                    status="received",
                    source=GR_SOURCE_MANUAL,
                    recorded_by_user_id=receipt_by,
                    organization_id=org_id,
                    entity_id=entity_id,
                )
            )
        if inspection_by is not None:
            s.add(
                QualityInspection(
                    inspection_number=f"QI-{uuid.uuid4().hex[:6]}",
                    po_id=po.id,
                    result="pass",
                    source=INSPECTION_SOURCE_MANUAL,
                    recorded_by_user_id=inspection_by,
                    organization_id=org_id,
                    entity_id=entity_id,
                )
            )
        await s.commit()
    return number


async def test_a_receipt_recorder_is_not_told(realdb):
    """Whoever hand-recorded a receipt on the invoice's PO cannot approve it
    (decisions §267), so entering review does not ask them to."""
    mk = realdb.sessionmaker("a")
    ctrl_mk = realdb.control_sessionmaker()
    org_id = realdb.info("a").org_id
    users = realdb.info("a").users
    for uid in users.values():
        await _reset_prefs(ctrl_mk, uid)

    po_number = await _po_with_evidence(mk, org_id, receipt_by=users["ap_manager"])
    inv_id = await _draft_with_snapshot(
        mk, org_id, users["ap_clerk"], {"approver_strategy": "auto"}, po_number=po_number
    )
    await _submit(mk, inv_id, users["ap_clerk"])

    assert await _assigned(mk, users["ap_manager"], inv_id) == []
    assert len(await _assigned(mk, users["cfo"], inv_id)) == 1


async def test_an_inspection_recorder_is_not_told(realdb):
    """Whoever hand-recorded a quality inspection of the goods cannot approve
    the invoice (decisions §404), so entering review does not ask them to."""
    mk = realdb.sessionmaker("a")
    ctrl_mk = realdb.control_sessionmaker()
    org_id = realdb.info("a").org_id
    users = realdb.info("a").users
    for uid in users.values():
        await _reset_prefs(ctrl_mk, uid)

    po_number = await _po_with_evidence(mk, org_id, inspection_by=users["cfo"])
    inv_id = await _draft_with_snapshot(
        mk, org_id, users["ap_clerk"], {"approver_strategy": "auto"}, po_number=po_number
    )
    await _submit(mk, inv_id, users["ap_clerk"])

    assert await _assigned(mk, users["cfo"], inv_id) == []
    assert len(await _assigned(mk, users["ap_manager"], inv_id)) == 1


async def test_above_the_cfo_threshold_only_cfos_are_told(realdb):
    """Above `require_cfo_above` the approve door accepts only a CFO, so only a
    CFO is told the invoice awaits them."""
    mk = realdb.sessionmaker("a")
    ctrl_mk = realdb.control_sessionmaker()
    org_id = realdb.info("a").org_id
    users = realdb.info("a").users
    for uid in users.values():
        await _reset_prefs(ctrl_mk, uid)

    inv_id = await _draft_with_snapshot(
        mk,
        org_id,
        users["ap_clerk"],
        {"approver_strategy": "auto", "require_cfo_above": 1000},
        amount="5000.00",
    )
    await _submit(mk, inv_id, users["ap_clerk"])

    assert len(await _assigned(mk, users["cfo"], inv_id)) == 1
    assert await _assigned(mk, users["ap_manager"], inv_id) == []
    assert await _assigned(mk, users["admin"], inv_id) == []


async def test_a_failed_recipient_query_leaves_the_transition_committed(realdb, monkeypatch):
    """Recipient resolution queries the tenant session. A statement that fails
    there rolls back only its savepoint: the status change and its audit row
    still commit, and nobody is told."""
    from sqlalchemy import text

    mk = realdb.sessionmaker("a")
    ctrl_mk = realdb.control_sessionmaker()
    org_id = realdb.info("a").org_id
    users = realdb.info("a").users
    for uid in users.values():
        await _reset_prefs(ctrl_mk, uid)

    async def _failing_lookup(db, invoice):
        await db.execute(text("SELECT 1 / 0"))

    monkeypatch.setattr("app.services.approval_chain.receipt_recorders", _failing_lookup)

    inv_id = await _draft_with_snapshot(
        mk, org_id, users["ap_clerk"], {"approver_strategy": "auto"}
    )
    await _submit(mk, inv_id, users["ap_clerk"])

    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
        assert inv.status == InvoiceStatus.ready_for_review
        audit = (
            await s.execute(
                select(func.count())
                .select_from(AuditLog)
                .where(
                    AuditLog.entity_id == inv_id,
                    AuditLog.action == "invoice.submitted_for_review",
                )
            )
        ).scalar_one()
    assert audit == 1
    assert await _assigned(mk, users["cfo"], inv_id) == []


async def test_a_payment_run_notice_emails_each_recipient_in_their_own_locale(monkeypatch):
    """The payment-run notices are pre-rendered (no invoice context), so the
    dispatcher re-renders the EMAIL per recipient through `localized` and ends
    it with the Runs-tab link; the in-app row keeps the default-locale copy."""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock

    from app.config import settings
    from app.models.notification import EVENT_PAYMENT_RUN_AWAITING_CFO
    from app.services import notification_dispatch as nd
    from app.services.branding import get_brand_context
    from app.services.notification_templates import render_payment_run_awaiting_cfo
    from app.services.post_commit import _JOBS_KEY

    run_id = uuid.uuid4()
    de_cfo, en_cfo = uuid.uuid4(), uuid.uuid4()
    recipients = {
        de_cfo: SimpleNamespace(
            id=de_cfo,
            email="de@x.test",
            is_active=True,
            locale="de",
            membership=SimpleNamespace(id=uuid.uuid4(), notification_prefs=None, device_tokens={}),
        ),
        en_cfo: SimpleNamespace(
            id=en_cfo,
            email="en@x.test",
            is_active=True,
            # Email off: in-app only.
            membership=SimpleNamespace(
                id=uuid.uuid4(),
                notification_prefs={EVENT_PAYMENT_RUN_AWAITING_CFO: {"email": False}},
                device_tokens={},
            ),
            locale=None,
        ),
    }
    monkeypatch.setattr(nd, "_load_recipients", AsyncMock(return_value=recipients))
    monkeypatch.setattr(nd, "_resolve_org_link_context", AsyncMock(return_value=("acme", {})))
    monkeypatch.setattr(nd, "_resolve_org_brand", AsyncMock(return_value=get_brand_context(None)))
    monkeypatch.setattr(settings, "tenant_url_template", "https://{slug}.app.test")
    sent: list[tuple[str, str, str]] = []

    async def _send(to, subject, text, html, **_kw):
        sent.append((to, subject, text))

    monkeypatch.setattr(nd, "_send_email_best_effort", _send)

    def _render(locale=None):
        return render_payment_run_awaiting_cfo(
            run_id=run_id,
            total=Decimal("12345.60"),
            currency="EUR",
            payment_count=3,
            locale=locale,
        )

    session = MagicMock()
    session.info = {}
    notified = await nd.notify_event(
        session,
        correlation_id=uuid.uuid4(),
        organization_id=uuid.uuid4(),
        event_type=EVENT_PAYMENT_RUN_AWAITING_CFO,
        entity_id=run_id,
        entity_type="payment_run",
        recipient_user_ids=list(recipients),
        rendered=_render(),
        localized=_render,
    )
    assert notified == 2
    rows = [call.args[0] for call in session.add.call_args_list]
    assert {r.recipient_user_id for r in rows} == {de_cfo, en_cfo}
    assert all(r.entity_type == "payment_run" and r.entity_id == run_id for r in rows)
    title = f"Payment run {str(run_id)[:8]} is waiting for your approval"
    assert all(r.title == title for r in rows)
    assert "EUR 12,345.60 is above" in rows[0].body
    assert "Payments in the run: 3." in rows[0].body

    for _name, factory, _savepoint in session.info[_JOBS_KEY]:
        await factory()
    assert len(sent) == 1
    to, subject, text = sent[0]
    assert to == "de@x.test"
    assert subject == f"Zahlungslauf {str(run_id)[:8]} wartet auf Ihre Freigabe"
    assert f"Zahlungsläufe öffnen: https://acme.app.test/payments?tab=runs&run={run_id}" in text
