"""No outside call while an approval holds its invoice (decisions §994).

``POST /invoices/{id}/approve`` with field corrections re-runs the invoice's
checks, which can need an exchange rate and the LLM anomaly rule's answer. Both
are asked with the row unlocked and no tenant transaction open, and the approval
is then judged again from the top: who may sign, the money gates, the chain. An
approval without corrections re-runs nothing and asks nothing. Real Postgres;
the provider and the model are fakes that can look at, and change, the database
while they "think". The exception agents that approve with corrections are in
``test_exception_agents_outside_answers.py``.
"""

from __future__ import annotations

import json
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.models.gl_account import GLAccount
from app.models.invoice import Invoice, InvoiceStatus
from app.models.procurement import GoodsReceipt, PurchaseOrder
from app.models.vendor_priors import VendorExtractionPrior
from app.models.workflow import AuditLog, WorkflowInstance
from app.services import audit, outside_answers, post_commit
from app.services.approval_chain import get_chain_progress
from app.services.workflow_engine import create_workflow_instance
from tests.test_invoice_save_outside_answers import (
    CLEAN,
    FLAGGED,
    RATES,
    _assert_nothing_held,
    _holds,
    _invoice,
    _model,
    _platform_claude,  # noqa: F401 — an autouse fixture
    _provider,
    _set,
    _setup,
)


async def _steps(mk, invoice_id, config):
    """Freeze an approval step carrying ``config`` onto the invoice."""
    async with mk() as s:
        instance = await create_workflow_instance(s, await s.get(Invoice, invoice_id))
        instance.steps_config_snapshot = {
            "steps": [{"number": 1, "type": "approval", "enabled": True, "config": config}]
        }
        await s.commit()


async def _approve(realdb, invoice_id, *, role="ap_manager", **body):
    async with realdb.client(key="a", role=role) as c:
        return await c.post(f"/api/invoices/{invoice_id}/approve", json=body)


async def _actions(mk, invoice_id):
    async with mk() as s:
        rows = await s.execute(select(AuditLog.action).where(AuditLog.entity_id == invoice_id))
        return sorted(rows.scalars())


async def _assert_not_approved(mk, invoice_id):
    invoice = await _invoice(mk, invoice_id)
    assert invoice.status == InvoiceStatus.ready_for_review
    assert (invoice.approved_by, invoice.approved_by_user_id) == (None, None)
    assert not {"invoice.approved", "invoice.approval_step"} & set(await _actions(mk, invoice_id))
    return invoice


def _code(resp):
    return resp.json()["detail"]["code"]


async def test_nothing_is_held_while_an_approval_asks_and_it_signs_once(realdb, monkeypatch):
    mk, invoice_id = await _setup(realdb)
    await _steps(mk, invoice_id, {})
    free: list[str] = []
    # What `lambda` audit mode would already have sent, out of a rollback's reach.
    sent: list[str] = []
    log_action = audit.log_action

    async def _log(db, **kwargs):
        sent.append(kwargs["action"])
        return await log_action(db, **kwargs)

    monkeypatch.setattr(audit, "log_action", _log)
    # The jobs a commit releases: a rolled-back attempt must leave none behind.
    ran: list[str] = []
    run_jobs = post_commit._run_jobs

    def _run(jobs):
        ran.extend(name for name, _factory in jobs)
        return run_jobs(jobs)

    monkeypatch.setattr(post_commit, "_run_jobs", _run)

    async def probe(name):
        await _assert_nothing_held(mk, invoice_id)
        await _assert_not_approved(mk, invoice_id)
        assert (sent, ran) == ([], [])
        free.append(name)

    asked = _provider(monkeypatch, during=lambda _n: probe("rate"))
    fake = _model(monkeypatch, FLAGGED, during=lambda _n: probe("model"))
    resp = await _approve(realdb, invoice_id, amount="640.25", cost_center="CC-9")
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "approved"

    # The callers swallow errors, so the probes must be seen to have passed.
    assert free == ["rate", "model"]
    assert asked == [("EUR", "USD")]
    assert "640.25" in json.dumps(fake.calls[0]["messages"])  # as corrected
    assert sent.count("invoice.approved") == 1
    assert len(ran) == len(set(ran))
    invoice = await _invoice(mk, invoice_id)
    assert (invoice.status, invoice.amount) == (InvoiceStatus.approved, Decimal("640.25"))
    assert invoice.approved_by_user_id == realdb.info("a").users["ap_manager"]
    assert invoice.reporting_amount == (Decimal("640.25") * RATES["EUR"]).quantize(Decimal("0.01"))
    [hold] = await _holds(mk, invoice_id)
    assert (hold.status, hold.exception_type) == ("open", "fraud_flag")
    async with mk() as s:
        [approved] = (
            await s.execute(
                select(AuditLog).where(
                    AuditLog.entity_id == invoice_id, AuditLog.action == "invoice.approved"
                )
            )
        ).scalars()
        assert set(approved.details["changes"]) == {"amount", "cost_center"}
        # Learned from once, not once per attempt.
        assert (
            await s.scalar(
                select(VendorExtractionPrior.correction_count).where(
                    VendorExtractionPrior.field_name == "cost_center"
                )
            )
            == 1
        )


@pytest.mark.parametrize(
    ("role", "status_code"), [("ap_manager", 403), ("cfo", 200)], ids=["manager", "cfo"]
)
async def test_the_cfo_gate_reads_the_rate_asked_ahead(realdb, monkeypatch, role, status_code):
    """950.00 EUR is under the 1,000.00 USD threshold by its bare number only."""
    mk, invoice_id = await _setup(realdb, rule=False)
    await _steps(mk, invoice_id, {"require_cfo_above": 1000})
    asked = _provider(monkeypatch)
    resp = await _approve(realdb, invoice_id, role=role, amount="950.00")
    assert resp.status_code == status_code, resp.text
    assert asked == [("EUR", "USD")]
    if status_code == 403:
        assert _code(resp) == "approval_cfo_required"
        invoice = await _assert_not_approved(mk, invoice_id)
        assert (invoice.amount, invoice.reporting_amount) == (Decimal("512.34"), None)
    else:
        assert (await _invoice(mk, invoice_id)).reporting_amount == Decimal("1045.00")


@pytest.mark.parametrize("token", [True, False], ids=["with a token", "without"])
async def test_an_invoice_edited_during_the_ask_is_not_signed(realdb, monkeypatch, token):
    """The approver has not seen the new figures, whether or not their client
    said which version it showed them."""
    mk, invoice_id = await _setup(realdb, rule=False)
    body = {"description": "Mine"}
    if token:
        body["expected_updated_at"] = (await _invoice(mk, invoice_id)).updated_at.isoformat()

    async def during(_n):
        await _set(mk, invoice_id, amount=Decimal("99999.00"))

    asked = _provider(monkeypatch, during=during)
    resp = await _approve(realdb, invoice_id, **body)
    assert (resp.status_code, _code(resp)) == (409, "invoice_stale_approval")
    assert asked == [("EUR", "USD")]
    invoice = await _assert_not_approved(mk, invoice_id)
    assert (invoice.amount, invoice.description) == (Decimal("99999.00"), None)


async def test_an_invoice_someone_else_decided_during_the_ask_is_left_alone(realdb, monkeypatch):
    mk, invoice_id = await _setup(realdb, rule=False)
    first: list[int] = []

    async def during(n):
        if n == 1:  # the CFO signs it meanwhile, with nothing to ask
            first.append((await _approve(realdb, invoice_id, role="cfo")).status_code)

    _provider(monkeypatch, during=during)
    resp = await _approve(realdb, invoice_id, description="Mine")
    assert first == [200]
    assert (resp.status_code, _code(resp)) == (409, "invoice_not_in_review")
    invoice = await _invoice(mk, invoice_id)
    assert invoice.approved_by_user_id == realdb.info("a").users["cfo"]
    assert invoice.description is None
    assert (await _actions(mk, invoice_id)).count("invoice.approved") == 1


async def test_segregation_is_judged_again_after_the_ask(realdb, monkeypatch):
    """The approver records the goods in while the rate is read. That touches no
    invoice column, so only running the gate again can find it."""
    mk, invoice_id = await _setup(realdb, rule=False)
    manager = realdb.info("a").users["ap_manager"]
    async with mk() as s:
        invoice = await s.get(Invoice, invoice_id)
        po = PurchaseOrder(
            organization_id=invoice.organization_id,
            entity_id=invoice.entity_id,
            po_number="PO-APPR",
            vendor_id=invoice.vendor_id,
            total=invoice.amount,
            currency=invoice.currency,
            status="open",
        )
        s.add(po)
        invoice.po_number = "PO-APPR"
        await s.commit()
        po_id, org_id, entity_id = po.id, invoice.organization_id, invoice.entity_id

    async def during(_n):
        async with mk() as s:
            s.add(
                GoodsReceipt(
                    gr_number=f"GR-{uuid.uuid4().hex[:6]}",
                    po_id=po_id,
                    status="received",
                    source="manual",
                    recorded_by_user_id=manager,
                    organization_id=org_id,
                    entity_id=entity_id,
                )
            )
            await s.commit()

    _provider(monkeypatch, during=during)
    resp = await _approve(realdb, invoice_id, description="Mine")
    assert (resp.status_code, _code(resp)) == (403, "approval_segregation_receiver")
    await _assert_not_approved(mk, invoice_id)


async def test_an_approval_whose_checks_never_settle_is_refused(realdb, monkeypatch):
    """The vendor's approved history moves after every answer."""
    mk, invoice_id = await _setup(realdb, currency="USD")
    async with mk() as s:
        old_id = await s.scalar(select(Invoice.id).where(Invoice.invoice_number == "OLD-1"))

    async def during(n):
        await _set(mk, old_id, amount=Decimal(1000 + n))

    limit = outside_answers.OUTSIDE_ASK_ATTEMPTS
    fake = _model(monkeypatch, *[CLEAN] * (limit + 1), during=during)
    resp = await _approve(realdb, invoice_id, amount="640.25")
    assert (resp.status_code, _code(resp)) == (503, "invoice_checks_unsettled")
    assert len(fake.calls) == limit
    assert (await _assert_not_approved(mk, invoice_id)).amount == Decimal("512.34")


async def test_a_question_that_cannot_be_put_is_not_signed_past(realdb, monkeypatch):
    """It used to be swallowed, and the invoice approved with the check undone."""
    mk, invoice_id = await _setup(realdb, currency="USD")

    async def _away(*_args, **_kwargs):
        raise RuntimeError("control plane away")

    monkeypatch.setattr("app.services.llm_fraud_detection.resolve_anomaly_llm_config", _away)
    with pytest.raises(RuntimeError, match="control plane away"):
        await _approve(realdb, invoice_id, amount="640.25")
    await _assert_not_approved(mk, invoice_id)


async def test_a_chain_level_signs_once_and_the_next_level_is_still_owed(realdb, monkeypatch):
    mk, invoice_id = await _setup(realdb)
    users = realdb.info("a").users
    await _steps(
        mk,
        invoice_id,
        {
            "approver_strategy": "chain",
            "approval_chain": [
                {"level": 1, "name": "L1", "approver_ids": [str(users["ap_manager"])]},
                {"level": 2, "name": "L2", "approver_ids": [str(users["cfo"])]},
            ],
        },
    )
    asked, fake = _provider(monkeypatch), _model(monkeypatch, CLEAN)
    resp = await _approve(realdb, invoice_id, amount="640.25")
    assert resp.status_code == 200, resp.text
    assert (asked, len(fake.calls)) == ([("EUR", "USD")], 1)
    invoice = await _invoice(mk, invoice_id)
    assert (invoice.status, invoice.approved_by) == (InvoiceStatus.ready_for_review, None)
    actions = await _actions(mk, invoice_id)
    assert actions.count("invoice.approval_step") == 1
    assert "invoice.approved" not in actions
    async with mk() as s:
        chain = get_chain_progress(
            await s.scalar(
                select(WorkflowInstance).where(WorkflowInstance.invoice_id == invoice_id)
            )
        )
    assert chain["current_level"] == 1
    assert [[a["user_id"] for a in level["approvals"]] for level in chain["levels"]] == [
        [str(users["ap_manager"])],
        [],
    ]


@pytest.mark.parametrize("why", ["not in review", "uploader", "gl code"])
async def test_a_refused_approval_asks_nothing(realdb, monkeypatch, why):
    status = InvoiceStatus.new if why == "not in review" else InvoiceStatus.ready_for_review
    mk, invoice_id = await _setup(realdb, status=status)
    body = {"amount": "640.25"}
    if why == "uploader":
        await _steps(mk, invoice_id, {})
        await _set(mk, invoice_id, uploaded_by_id=realdb.info("a").users["ap_manager"])
    if why == "gl code":
        async with mk() as s:
            s.add(GLAccount(organization_id=realdb.info("a").org_id, code="6100", name="Travel"))
            await s.commit()
        body = {"gl_account": "9999"}
    asked, fake = _provider(monkeypatch), _model(monkeypatch, CLEAN)
    resp = await _approve(realdb, invoice_id, **body)
    expected = {"not in review": 409, "uploader": 403, "gl code": 422}[why]
    assert resp.status_code == expected, resp.text
    assert (asked, fake.calls) == ([], [])
    assert (await _invoice(mk, invoice_id)).status == status


@pytest.mark.parametrize("corrected", [True, False])
async def test_an_approval_with_nothing_to_ask_is_one_attempt(realdb, monkeypatch, corrected):
    """Corrections on a bill in the reporting currency with the rule off, and any
    approval without corrections, which re-runs no check at all."""
    from app.api import workflow as workflow_api

    mk, invoice_id = (
        await _setup(realdb, currency="USD", rule=False) if corrected else await _setup(realdb)
    )
    locks = []
    lock = workflow_api.get_invoice_for_update

    async def _lock(*args, **kwargs):
        locks.append(True)
        return await lock(*args, **kwargs)

    monkeypatch.setattr(workflow_api, "get_invoice_for_update", _lock)
    asked, fake = _provider(monkeypatch), _model(monkeypatch, CLEAN)
    resp = await _approve(realdb, invoice_id, **({"description": "Mine"} if corrected else {}))
    assert resp.status_code == 200, resp.text
    assert (len(locks), asked, fake.calls) == (1, [], [])
    assert (await _actions(mk, invoice_id)).count("invoice.approved") == 1


async def test_a_vendor_the_correction_creates_is_made_once(realdb, monkeypatch):
    """The first attempt's vendor is rolled back with it."""
    from app.models.vendor import Vendor

    mk, invoice_id = await _setup(realdb, rule=False)
    _provider(monkeypatch)
    resp = await _approve(realdb, invoice_id, vendor="Zebra Quarry Works")
    assert resp.status_code == 200, resp.text
    async with mk() as s:
        assert (
            await s.scalar(
                select(func.count()).select_from(Vendor).where(Vendor.name == "Zebra Quarry Works")
            )
            == 1
        )
