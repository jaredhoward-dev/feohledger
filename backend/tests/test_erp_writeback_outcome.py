"""What each payment stores about its ERP write-back (decisions §909).

Driven through the real passes (`_sync_payments`, `write_back_settled_payment`,
`void_written_payment`, the sweep) over the `realdb` tenant, with the ERP adapter
faked as in `test_erp_payment_writeback.py`. Beside each outcome, the rule that
matters most: the stored outcome never stops a retry from asking the ERP again.
"""

from __future__ import annotations

import importlib.util
import re
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import settings
from app.models.invoice import Invoice
from app.models.organization import Organization
from app.models.payment import Payment
from app.models.workflow import WorkflowInstance
from app.services import config_suspension, erp_payment_writeback, payment_erp_sync
from app.services import erp_writeback_outcome as outcomes
from app.services.credential_crypto import CredentialCryptoError
from app.services.erp_adapters.base import ErpPostResult, erp_preflight_refusal, erp_refusal
from app.services.external_payment import EXTERNAL_PAYMENT_PROVIDER
from tests.test_erp_payment_writeback import REALM, FakeQbo, _configure, _seed, _sync

BACKEND = Path(__file__).resolve().parents[1]
WHEN = datetime(2026, 12, 23, tzinfo=UTC)
REFUSED = erp_preflight_refusal("quickbooks_online", "payment_account_not_mapped")
NO_ANSWER = ErpPostResult(success=False, message="x", retryable=True)


@pytest.fixture(autouse=True)
def _control_db(realdb, monkeypatch):
    monkeypatch.setattr(settings, "database_url", realdb.control_db_url())


async def _stored(realdb, pay_id) -> tuple[str | None, str | None]:
    async with realdb.sessionmaker("a")() as s:
        payment = await s.get(Payment, pay_id)
        assert (payment.erp_writeback_at is None) == (payment.erp_writeback_outcome is None)
        return payment.erp_writeback_outcome, payment.erp_writeback_code


async def _set(realdb, model, where, **values) -> None:
    async with realdb.sessionmaker("a")() as s:
        await s.execute(update(model).where(where).values(**values))
        await s.commit()


async def _set_erp(realdb, erp: dict) -> None:
    """Replace the workspace's `erp` block; `{}` removes it."""
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, realdb.info("a").org_id)
        org.settings = {**{k: v for k, v in (org.settings or {}).items() if k != "erp"}, **erp}
        await s.commit()


async def _void(realdb, pay_id, adapter) -> str:
    with patch("app.services.erp_adapters.get_erp_adapter", return_value=adapter):
        return await erp_payment_writeback.void_written_payment(realdb.info("a").org_id, pay_id)


async def _settled(realdb, pay_id, adapter) -> str:
    with patch("app.services.erp_adapters.get_erp_adapter", return_value=adapter):
        return await erp_payment_writeback.write_back_settled_payment(
            realdb.info("a").org_id, pay_id
        )


# --- each outcome ----------------------------------------------------------


async def test_a_payment_the_erp_took_is_written(realdb):
    await _configure(realdb)
    run_id, _, pay_id = await _seed(realdb)
    await _sync(realdb, run_id, FakeQbo())
    assert await _stored(realdb, pay_id) == ("written", None)


@pytest.mark.parametrize(
    ("result", "code"),
    [
        (REFUSED, "payment_account_not_mapped"),
        (ErpPostResult(success=False, message="x", not_posted=True), "erp_post_failed"),
        # May stand in the ERP: said to be unconfirmed, never written.
        (NO_ANSWER, "unconfirmed"),
    ],
)
async def test_a_write_that_did_not_land_keeps_its_code(realdb, result, code):
    await _configure(realdb)
    run_id, _, pay_id = await _seed(realdb)
    await _sync(realdb, run_id, FakeQbo(result))
    assert await _stored(realdb, pay_id) == ("failed", code)


@pytest.mark.parametrize(
    ("bill", "realm", "code"),
    [
        (None, None, "no_bill"),
        ("501", erp_payment_writeback.MOCK_BILL_REALM, "no_bill"),
        ("UNKNOWN", REALM, "bill_unidentified"),
        ("501", "quickbooks_online:sandbox-1", "bill_out_of_reach"),
    ],
)
async def test_a_payment_with_no_bill_to_write_to(realdb, bill, realm, code):
    await _configure(realdb)
    run_id, _, pay_id = await _seed(realdb, bill=bill, realm=realm)
    adapter = FakeQbo()
    await _sync(realdb, run_id, adapter)
    adapter.post_payment.assert_not_awaited()
    assert await _stored(realdb, pay_id) == ("not_needed", code)


async def test_a_payment_made_outside_feohledger(realdb):
    await _configure(realdb)
    run_id, _, pay_id = await _seed(realdb)
    await _set(realdb, Payment, Payment.id == pay_id, provider=EXTERNAL_PAYMENT_PROVIDER)
    await _sync(realdb, run_id, FakeQbo())
    assert await _stored(realdb, pay_id) == ("not_needed", "recorded_outside")


@pytest.mark.parametrize("settled_path", [False, True])
@pytest.mark.parametrize(
    ("erp", "code"),
    [({}, "no_erp"), ({"erp": {"type": "mock"}}, "erp_takes_no_payments")],
)
async def test_a_tenant_whose_erp_takes_no_payments(realdb, erp, code, settled_path):
    """On the run pass and on an accepted short settlement alike."""
    await _set_erp(realdb, erp)
    run_id, inv_id, pay_id = await _seed(realdb)
    if settled_path:
        await _set(realdb, Invoice, Invoice.id == inv_id, status="paid")
        await erp_payment_writeback.write_back_settled_payment(realdb.info("a").org_id, pay_id)
    else:
        assert (await payment_erp_sync._sync_payments(run_id, realdb.info("a").org_id)).synced == 1
    assert await _stored(realdb, pay_id) == ("not_needed", code)


async def test_a_payment_still_in_flight_stores_nothing(realdb):
    await _configure(realdb)
    run_id, _, pay_id = await _seed(realdb)
    await _set(realdb, Payment, Payment.id == pay_id, status="submitted")
    await _sync(realdb, run_id, FakeQbo())
    assert await _stored(realdb, pay_id) == (None, None)


async def test_a_held_settlement_stores_nothing(realdb):
    """The invoice is not `paid`, so the write-back is still to come."""
    await _configure(realdb)
    run_id, _, pay_id = await _seed(realdb)
    await _set(
        realdb, Payment, Payment.id == pay_id, settled_amount="40.00", settled_currency="USD"
    )
    result = await _sync(realdb, run_id, FakeQbo())
    assert result.held == 1
    assert await _stored(realdb, pay_id) == (None, None)


async def test_a_leg_that_failed_before_its_write(realdb):
    await _configure(realdb)
    run_id, _, pay_id = await _seed(realdb)
    with patch("app.services.erp_adapters.get_erp_adapter", side_effect=ValueError("no adapter")):
        await payment_erp_sync._sync_payments(run_id, realdb.info("a").org_id)
    assert await _stored(realdb, pay_id) == ("failed", "payment_sync_back_failed")
    await _sync(realdb, run_id, FakeQbo())
    assert await _stored(realdb, pay_id) == ("written", None)


async def test_a_failed_leg_with_no_erp_claims_no_failed_write(realdb):
    await _set_erp(realdb, {})
    run_id, _, pay_id = await _seed(realdb)
    with patch("app.services.workflow_engine.transition_invoice", side_effect=RuntimeError("x")):
        result = await payment_erp_sync._sync_payments(run_id, realdb.info("a").org_id)
    assert result.failed == 1
    assert await _stored(realdb, pay_id) == (None, None)


async def test_a_settled_write_whose_credentials_would_not_open(realdb):
    await _configure(realdb)
    _, inv_id, pay_id = await _seed(realdb)
    await _set(realdb, Invoice, Invoice.id == inv_id, status="paid")
    with patch(
        "app.services.provider_credentials.provider_config", side_effect=CredentialCryptoError("x")
    ):
        outcome = await _settled(realdb, pay_id, FakeQbo())
    assert outcome == erp_payment_writeback.FAILED
    assert await _stored(realdb, pay_id) == ("failed", "payment_sync_back_failed")
    assert await _settled(realdb, pay_id, FakeQbo()) == erp_payment_writeback.WROTE
    assert await _stored(realdb, pay_id) == ("written", None)


@pytest.mark.parametrize(
    ("record", "code"),
    [
        ({"bill_id": "501", "attempts": 12}, "retries_exhausted"),
        ({"bill_id": "501", "attempts": 12, "exhausted": True}, "retries_exhausted"),
        ({"bill_id": "499", "attempts": 1}, "bill_changed"),
    ],
)
async def test_a_write_that_may_not_be_sent_again_says_why(realdb, record, code):
    await _configure(realdb)
    run_id, inv_id, pay_id = await _seed(realdb)
    state = {
        "erp_reference": "501",
        "erp_realm": REALM,
        erp_payment_writeback.PENDING_WRITES_KEY: {str(pay_id): record},
    }
    await _set(realdb, WorkflowInstance, WorkflowInstance.invoice_id == inv_id, state_data=state)
    adapter = FakeQbo()
    await _sync(realdb, run_id, adapter)
    adapter.post_payment.assert_not_awaited()
    assert await _stored(realdb, pay_id) == ("failed", code)


# --- what may replace what -------------------------------------------------


@pytest.mark.parametrize("first", [REFUSED, NO_ANSWER])
async def test_a_retry_asks_the_erp_again_and_its_success_replaces_the_failure(realdb, first):
    await _configure(realdb)
    run_id, _, pay_id = await _seed(realdb)
    await _sync(realdb, run_id, FakeQbo(first))
    adapter = FakeQbo()
    await _sync(realdb, run_id, adapter)
    adapter.post_payment.assert_awaited_once()
    assert await _stored(realdb, pay_id) == ("written", None)


@pytest.mark.parametrize("late", [REFUSED, NO_ANSWER])
async def test_a_late_failure_leaves_written_and_the_erp_was_still_asked(realdb, late):
    await _configure(realdb)
    run_id, _, pay_id = await _seed(realdb)
    await _sync(realdb, run_id, FakeQbo())
    adapter = FakeQbo(late)
    await _sync(realdb, run_id, adapter)
    adapter.post_payment.assert_awaited_once()
    assert await _stored(realdb, pay_id) == ("written", None)


async def test_a_disconnected_erp_does_not_unwrite_a_payment(realdb):
    await _configure(realdb)
    run_id, _, pay_id = await _seed(realdb)
    await _sync(realdb, run_id, FakeQbo())
    await _set_erp(realdb, {})
    await payment_erp_sync._sync_payments(run_id, realdb.info("a").org_id)
    assert await _stored(realdb, pay_id) == ("written", None)


async def test_the_erp_saying_our_payment_was_voided_there_replaces_written(realdb):
    """Not a late failure: news about the very payment that was written."""
    await _configure(realdb)
    run_id, _, pay_id = await _seed(realdb)
    await _sync(realdb, run_id, FakeQbo())
    await _sync(realdb, run_id, FakeQbo(erp_refusal("quickbooks_online", "bill_payment_voided")))
    assert await _stored(realdb, pay_id) == ("failed", "bill_payment_voided")


@pytest.mark.parametrize("code", ["bill_not_in_erp", "payment_exceeds_balance"])
async def test_a_payment_no_longer_on_its_bill_replaces_written(realdb, code):
    """The ERP was asked for our payment and has none on this bill."""
    await _configure(realdb)
    run_id, _, pay_id = await _seed(realdb)
    await _sync(realdb, run_id, FakeQbo())
    await _sync(realdb, run_id, FakeQbo(erp_refusal("quickbooks_online", code)))
    assert await _stored(realdb, pay_id) == ("failed", code)


async def test_a_missing_answer_never_undoes_a_write_recorded_since(realdb):
    await _configure(realdb)
    run_id, _, pay_id = await _seed(realdb)
    await _sync(realdb, run_id, FakeQbo())
    async with realdb.sessionmaker("a")() as s:
        before = await outcomes.read_seen_at(s, pay_id)
        await outcomes.record_written(s, pay_id)
        assert not await outcomes.record_failed(s, pay_id, "bill_not_in_erp", seen_at=before)
    assert await _stored(realdb, pay_id) == ("written", None)


@pytest.mark.parametrize("name", ["xero", "quickbooks_online", "netsuite"])
def test_an_adapter_looks_for_our_payment_before_it_reads_the_balance(name):
    """What lets `payment_exceeds_balance` mean "ours is not on the bill"."""
    path = Path(outcomes.__file__).parent / "erp_adapters" / f"{name}.py"
    source = path.read_text()
    start = source.index("async def post_payment(")
    body = source[start : source.index("async def ", start + 10)]
    lookup = re.search(r"await self\._our_(bill_payment|payments|payment)\(", body)
    assert lookup and lookup.start() < body.index("PAYMENT_EXCEEDS_BALANCE)")


async def test_a_payment_settled_with_no_erp_is_written_once_there_is_one(realdb):
    """`not_needed` was true when it was stored; it refuses nothing later."""
    await _set_erp(realdb, {})
    run_id, _, pay_id = await _seed(realdb)
    await payment_erp_sync._sync_payments(run_id, realdb.info("a").org_id)
    assert await _stored(realdb, pay_id) == ("not_needed", "no_erp")
    await _configure(realdb)
    adapter = FakeQbo()
    await _sync(realdb, run_id, adapter)
    adapter.post_payment.assert_awaited_once()
    assert await _stored(realdb, pay_id) == ("written", None)


# --- the void --------------------------------------------------------------


@pytest.mark.parametrize("document", ["BP-9", None])
async def test_a_finished_erp_void_ends_written(realdb, document):
    """Voided there, or already gone when we looked: not in the ERP either way."""
    await _configure(realdb)
    run_id, _, pay_id = await _seed(realdb)
    adapter = FakeQbo()
    await _sync(realdb, run_id, adapter)
    await _set(realdb, Payment, Payment.id == pay_id, status="voided")
    adapter.void_payment.return_value = ErpPostResult(success=True, erp_document_id=document)
    await _void(realdb, pay_id, adapter)
    assert await _stored(realdb, pay_id) == ("voided", None)


async def test_a_refused_erp_void_leaves_written_until_one_succeeds(realdb):
    """The ERP still shows the payment, so the row still says so."""
    await _configure(realdb)
    run_id, _, pay_id = await _seed(realdb)
    adapter = FakeQbo()
    await _sync(realdb, run_id, adapter)
    await _set(realdb, Payment, Payment.id == pay_id, status="voided")
    adapter.void_payment.return_value = NO_ANSWER
    await _void(realdb, pay_id, adapter)
    assert await _stored(realdb, pay_id) == ("written", None)
    adapter.void_payment.return_value = ErpPostResult(success=True, erp_document_id="BP-9")
    await _void(realdb, pay_id, adapter)
    assert await _stored(realdb, pay_id) == ("voided", None)


async def test_a_void_that_found_nothing_invents_no_erp_payment(realdb):
    await _configure(realdb)
    run_id, _, pay_id = await _seed(realdb)
    await _sync(realdb, run_id, FakeQbo(REFUSED))
    await _set(realdb, Payment, Payment.id == pay_id, status="voided")
    adapter = FakeQbo()
    adapter.void_payment.return_value = ErpPostResult(success=True)
    await _void(realdb, pay_id, adapter)
    assert await _stored(realdb, pay_id) == ("failed", "payment_account_not_mapped")


async def test_a_write_landing_during_the_void_is_not_called_voided(realdb):
    """The void looked before our payment existed; the write-back recorded it
    meanwhile. The re-armed void settles it (§581), not this one."""
    await _configure(realdb)
    _, _, pay_id = await _seed(realdb)
    await _set(realdb, Payment, Payment.id == pay_id, status="voided")
    adapter = FakeQbo()

    async def lands_meanwhile(_payload):
        async with realdb.sessionmaker("a")() as s:
            await outcomes.record_written(s, pay_id)
        return ErpPostResult(success=True)

    adapter.void_payment.side_effect = lands_meanwhile
    await _void(realdb, pay_id, adapter)
    assert await _stored(realdb, pay_id) == ("written", None)


# --- what it may not do ----------------------------------------------------


async def test_no_row_lock_is_held_while_the_erp_is_asked(realdb):
    await _configure(realdb)
    run_id, inv_id, pay_id = await _seed(realdb)
    adapter = FakeQbo()

    async def rows_are_free(_payload):
        async with realdb.sessionmaker("a")() as s:
            for model, row_id in ((Payment, pay_id), (Invoice, inv_id)):
                await s.execute(
                    select(model.id).where(model.id == row_id).with_for_update(nowait=True)
                )
        return ErpPostResult(success=True, erp_document_id="BP-9")

    adapter.post_payment.side_effect = rows_are_free
    adapter.void_payment.side_effect = rows_are_free
    await _sync(realdb, run_id, adapter)
    # A lock wait in the adapter would have been stored as unconfirmed.
    assert await _stored(realdb, pay_id) == ("written", None)
    await _void(realdb, pay_id, adapter)
    assert await _stored(realdb, pay_id) == ("voided", None)


async def test_an_outcome_that_cannot_be_stored_does_not_fail_the_leg(realdb):
    await _configure(realdb)
    run_id, inv_id, pay_id = await _seed(realdb)
    # Longer than the column: the UPDATE itself fails, inside the savepoint.
    with patch.object(outcomes, "WRITTEN", "w" * 40):
        result = await _sync(realdb, run_id, FakeQbo())
    assert (result.synced, result.failed) == (1, 0)
    assert await _stored(realdb, pay_id) == (None, None)
    async with realdb.sessionmaker("a")() as s:
        state = (
            await s.execute(
                select(WorkflowInstance.state_data).where(WorkflowInstance.invoice_id == inv_id)
            )
        ).scalar_one()
    # The rest of the bookkeeping still ran on the same session.
    assert erp_payment_writeback.PENDING_WRITES_KEY not in state


def test_only_the_writer_and_the_run_display_read_the_columns():
    """A gate, a transition or a retry that read the outcome would be §675's
    defect again: a needed write-back skipped on a display fact."""
    reads = re.compile(r"\b\w+\.erp_writeback_(?:outcome|code)\b(?! import)")
    found = {}
    for file in (BACKEND / "app").rglob("*.py"):
        # `erp_writeback_outcome.<name>` is the module, not the column.
        source = re.sub(r"app\.services\.erp_writeback_outcome", "", file.read_text())
        if hits := reads.findall(source):
            found[str(file.relative_to(BACKEND / "app"))] = len(hits)
    assert set(found) == {"api/payments.py", "services/erp_writeback_outcome.py"}
    # The grouped count (recorded, unknown) and the dialog's two leg fields.
    assert found["api/payments.py"] == 4


def test_the_codes_shared_with_their_owners_agree():
    assert outcomes.CREDENTIAL_SUSPENDED == config_suspension.CREDENTIAL_SUSPENDED
    assert outcomes.SYNC_BACK_FAILED == payment_erp_sync.ERP_REPORT_SYNC_BACK_FAILED


# --- migration 0194 --------------------------------------------------------


def _migration():
    file = BACKEND / "alembic/versions/0194_payment_erp_writeback.py"
    spec = importlib.util.spec_from_file_location("_mig_0194", file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _run(engine, fn) -> None:
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    def _do(sync_conn):
        with Operations.context(MigrationContext.configure(sync_conn)):
            fn()

    async with engine.begin() as conn:
        await conn.run_sync(_do)


async def _columns(engine) -> set[str]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' "
                "AND table_name = 'payments' AND column_name LIKE 'erp_writeback%'"
            )
        )
        return set(rows.scalars())


def test_the_model_and_the_migration_state_one_check():
    mig = _migration()
    [check] = [c for c in Payment.__table__.constraints if c.name == mig.CONSTRAINT]
    assert str(check.sqltext) == mig.CHECK
    assert len(mig.revision) <= 32


async def test_0194_adds_the_columns_and_leaves_old_payments_unknown(realdb):
    from app.database import _make_tenant_url

    mig = _migration()
    _, _, pay_id = await _seed(realdb)
    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        await _run(engine, mig.downgrade)
        await _run(engine, mig.downgrade)
        assert await _columns(engine) == set()
        await _run(engine, mig.upgrade)
        await _run(engine, mig.upgrade)
        assert await _columns(engine) == {name for name, _ in mig.COLUMNS}
        assert await _stored(realdb, pay_id) == (None, None)
    finally:
        await _run(engine, mig.upgrade)
        await engine.dispose()


async def test_0194_is_a_no_op_on_the_control_plane(realdb):
    mig = _migration()
    engine = create_async_engine(realdb.control_db_url())
    try:
        await _run(engine, mig.upgrade)
        await _run(engine, mig.downgrade)
        assert await _columns(engine) == set()
    finally:
        await engine.dispose()


@pytest.mark.parametrize(
    "values",
    [
        {"erp_writeback_outcome": "written"},
        {"erp_writeback_code": "no_bill"},
        {"erp_writeback_at": WHEN},
        {"erp_writeback_code": "no_bill", "erp_writeback_at": WHEN},
        {"erp_writeback_outcome": "failed", "erp_writeback_at": WHEN},
        {"erp_writeback_outcome": "synced", "erp_writeback_at": WHEN},
    ],
)
async def test_the_check_refuses_a_partial_outcome(realdb, values):
    _, _, pay_id = await _seed(realdb, accounts=False)
    with pytest.raises(IntegrityError):
        await _set(realdb, Payment, Payment.id == pay_id, **values)
