"""Outbound notification legs run AFTER the caller's transaction commits.

`workflow_engine.transition_invoice` used to `await` the whole notification
fan-out — one email per recipient, serially, then a Slack/Teams POST with a
10-second httpx timeout — *inside* the caller's still-open transaction.
`payment_erp_sync._sync_one_payment` holds `SELECT … FOR UPDATE` on the invoice
until after the transition returns, and `review.approve_invoice` holds it on the
`WorkflowInstance`, so a hung chat webhook held a row lock on a live invoice for
its full timeout and N recipients multiplied the email leg linearly.

The observable contract, which these tests pin:

  * nothing is sent before the caller commits;
  * everything is sent after it commits;
  * a transaction that ROLLS BACK sends nothing at all — we do not email people
    about a status change that never happened;
  * the in-app `Notification` rows still ride the caller's commit, because they
    are DB writes and should.

Plus a drift guard: the two dispatch modules must not regain a direct `await`
of a transport at module scope of the in-transaction path.
"""

from __future__ import annotations

import ast
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, insert, select, update

from app.models.invoice import Invoice, InvoiceStatus
from app.models.notification import EVENT_INVOICE_APPROVED, Notification
from app.services.post_commit import (
    drain_post_commit,
    enqueue_post_commit,
    move_post_commit_jobs,
    queued_post_commit_factories,
    uncommitted_work,
)
from app.services.workflow_engine import transition_invoice


@pytest_asyncio.fixture(autouse=True)
async def _fresh_control_factory(realdb, monkeypatch):
    """Same isolation the notification-dispatch tests use — see that file."""
    monkeypatch.setattr("app.database.control_session_factory", realdb.control_sessionmaker())
    yield


class _SpyAdapter:
    def __init__(self, sink: list) -> None:
        self._sink = sink

    async def send(self, message) -> None:  # noqa: ANN001
        self._sink.append(message)


async def _add_invoice(mk, org_id, *, uploaded_by_id, status=InvoiceStatus.ready_for_review):
    async with mk() as s:
        inv = Invoice(
            organization_id=org_id,
            invoice_number=f"INV-{uuid.uuid4().hex[:6]}",
            vendor_name="Globex Corp",
            amount=Decimal("500.00"),
            currency="USD",
            status=status,
            uploaded_by_id=uploaded_by_id,
        )
        s.add(inv)
        await s.commit()
        await s.refresh(inv)
        return inv.id


# ---------------------------------------------------------------------------
# The primitive
# ---------------------------------------------------------------------------


async def test_job_runs_only_after_commit(realdb):
    ran: list[str] = []

    async def _job() -> None:
        ran.append("yes")

    mk = realdb.sessionmaker("a")
    async with mk() as s:
        enqueue_post_commit(s, _job, name="unit")
        assert ran == []  # queued, not run
        await s.commit()
    await drain_post_commit()
    assert ran == ["yes"]


async def test_job_is_dropped_when_the_transaction_rolls_back(realdb):
    """The status change never happened, so nobody is told it did."""
    ran: list[str] = []

    async def _job() -> None:
        ran.append("yes")

    mk = realdb.sessionmaker("a")
    async with mk() as s:
        enqueue_post_commit(s, _job, name="unit-rollback")
        await s.rollback()
    await drain_post_commit()
    assert ran == []


@pytest.mark.parametrize("target_commits", [True, False])
async def test_a_moved_job_follows_the_other_session_s_commit(realdb, target_commits):
    """Decisions §962: a job moved to another session runs when THAT one
    commits and is dropped when it rolls back; the jobs left behind still run
    with their own session's commit."""
    ran: list[str] = []

    def _job(label: str):
        async def _run() -> None:
            ran.append(label)

        return _run

    moved, kept = _job("moved"), _job("kept")
    async with realdb.sessionmaker("a")() as source, realdb.control_sessionmaker()() as target:
        before = queued_post_commit_factories(source)
        enqueue_post_commit(source, moved, name="unit-moved")
        enqueue_post_commit(source, kept, name="unit-kept")
        assert queued_post_commit_factories(source) == [*before, moved, kept]
        move_post_commit_jobs(source, target, [moved])
        await source.commit()
        await drain_post_commit()
        assert ran == ["kept"]
        if target_commits:
            await target.commit()
        else:
            await target.rollback()
    await drain_post_commit()
    assert ran == (["kept", "moved"] if target_commits else ["kept"])


async def test_a_job_queued_before_any_statement_is_dropped_by_the_rollback(realdb):
    """A session with no transaction begun fires no rollback event, so a job
    queued on it used to survive `rollback()` and run at the session's NEXT
    commit, announcing a decision that rolled back alongside whatever the
    next transaction did (decisions §821). Queueing begins the transaction."""
    ran: list[str] = []

    async def _job() -> None:
        ran.append("rolled-back")

    mk = realdb.sessionmaker("a")
    async with mk() as s:
        assert not s.in_transaction()
        enqueue_post_commit(s, _job, name="unit-idle-rollback")
        assert s.in_transaction()
        await s.rollback()
        # The same session goes on to commit an unrelated transaction.
        await s.execute(select(func.count()).select_from(Invoice))
        await s.commit()
    await drain_post_commit()
    assert ran == []


async def test_a_job_queued_on_an_idle_session_still_runs_at_its_commit(realdb):
    ran: list[str] = []

    async def _job() -> None:
        ran.append("yes")

    mk = realdb.sessionmaker("a")
    async with mk() as s:
        enqueue_post_commit(s, _job, name="unit-idle-commit")
        await s.commit()
    await drain_post_commit()
    assert ran == ["yes"]


async def test_a_job_does_not_outlive_a_session_closed_without_commit(realdb):
    """`close()` discards the transaction firing neither `after_commit` nor
    `after_rollback`; the queue on `Session.info` must go with it, not run at
    the next commit of the reused session."""
    ran: list[str] = []

    async def _job() -> None:
        ran.append("closed")

    mk = realdb.sessionmaker("a")
    async with mk() as s:
        await s.execute(select(func.count()).select_from(Invoice))
        enqueue_post_commit(s, _job, name="unit-closed")
        await s.close()
        await s.execute(select(func.count()).select_from(Invoice))
        await s.commit()
    await drain_post_commit()
    assert ran == []


async def test_a_savepoint_rollback_drops_only_the_jobs_queued_inside_it(realdb):
    """SQLAlchemy fires `after_rollback` (and `after_commit`, on release) for a
    SAVEPOINT too. Bulk approve skips a
    refused row by rolling back its savepoint; that used to drain every queued
    job, so the rows approved before it committed with no email, no chat post
    and no ERP auto-send."""
    ran: list[str] = []

    def _job(label: str):
        async def _run() -> None:
            ran.append(label)

        return _run

    mk = realdb.sessionmaker("a")
    async with mk() as s:
        enqueue_post_commit(s, _job("outer"), name="unit-outer")
        async with s.begin_nested():
            enqueue_post_commit(s, _job("kept-savepoint"), name="unit-kept")
        # Releasing a savepoint fires `after_commit` too, but nothing has
        # committed: the queue must not run inside the open outer transaction.
        await drain_post_commit()
        assert ran == []
        try:
            async with s.begin_nested():
                enqueue_post_commit(s, _job("rolled-back"), name="unit-rolled")
                async with s.begin_nested():
                    enqueue_post_commit(s, _job("rolled-back-child"), name="unit-child")
                raise RuntimeError("refused row")
        except RuntimeError:
            pass
        enqueue_post_commit(s, _job("after"), name="unit-after")
        await s.commit()
    await drain_post_commit()
    assert sorted(ran) == ["after", "kept-savepoint", "outer"]


async def test_a_failing_job_never_propagates(realdb):
    async def _boom() -> None:
        raise RuntimeError("smtp down")

    mk = realdb.sessionmaker("a")
    async with mk() as s:
        enqueue_post_commit(s, _boom, name="unit-boom")
        await s.commit()  # must not raise
    await drain_post_commit()


# ---------------------------------------------------------------------------
# uncommitted_work: may a "read-only" caller commit this session? (§816)
# ---------------------------------------------------------------------------


def _bare_invoice(org_id, uploaded_by_id) -> Invoice:
    return Invoice(
        organization_id=org_id,
        invoice_number=f"INV-{uuid.uuid4().hex[:6]}",
        vendor_name="Globex Corp",
        amount=Decimal("500.00"),
        currency="USD",
        status=InvoiceStatus.ready_for_review,
        uploaded_by_id=uploaded_by_id,
    )


async def test_uncommitted_work_is_none_for_a_read_only_session(realdb):
    mk = realdb.sessionmaker("a")
    async with mk() as s:
        assert uncommitted_work(s) is None
        await s.execute(select(func.count()).select_from(Invoice))
        assert uncommitted_work(s) is None
        # The sync Session behind it answers the same.
        assert uncommitted_work(s.sync_session) is None


async def test_uncommitted_work_sees_an_unflushed_add(realdb):
    mk = realdb.sessionmaker("a")
    info = realdb.info("a")
    async with mk() as s:
        s.add(_bare_invoice(info.org_id, info.users["ap_clerk"]))
        assert uncommitted_work(s) == "unflushed writes"
        await s.rollback()
        assert uncommitted_work(s) is None


async def test_uncommitted_work_remembers_a_flushed_write(realdb):
    mk = realdb.sessionmaker("a")
    info = realdb.info("a")
    async with mk() as s:
        s.add(_bare_invoice(info.org_id, info.users["ap_clerk"]))
        await s.flush()
        # Nothing pending on the session any more, but the transaction wrote.
        assert not (s.new or s.dirty or s.deleted)
        assert uncommitted_work(s) == "flushed writes"
        await s.rollback()


@pytest.mark.parametrize("kind", ["insert", "update", "delete"])
async def test_uncommitted_work_sees_an_orm_dml_statement(realdb, kind):
    mk = realdb.sessionmaker("a")
    info = realdb.info("a")
    async with mk() as s:
        if kind == "insert":
            stmt = insert(Invoice).values(
                organization_id=info.org_id,
                invoice_number=f"INV-{uuid.uuid4().hex[:6]}",
                vendor_name="Globex Corp",
                amount=Decimal("1.00"),
                currency="USD",
                status=InvoiceStatus.ready_for_review,
                uploaded_by_id=info.users["ap_clerk"],
            )
        elif kind == "update":
            stmt = (
                update(Invoice)
                .where(Invoice.vendor_name == "no-such-vendor")
                .values(vendor_name="x")
                .execution_options(synchronize_session=False)
            )
        else:
            stmt = (
                delete(Invoice)
                .where(Invoice.vendor_name == "no-such-vendor")
                .execution_options(synchronize_session=False)
            )
        assert uncommitted_work(s) is None
        await s.execute(stmt)
        # Even a statement that matched no row counts: the check is conservative.
        assert uncommitted_work(s) == "flushed writes"
        await s.rollback()


async def test_uncommitted_work_sees_a_queued_post_commit_job(realdb):
    async def _job() -> None:
        return None

    mk = realdb.sessionmaker("a")
    async with mk() as s:
        assert uncommitted_work(s) is None
        enqueue_post_commit(s, _job, name="unit-uncommitted")
        assert uncommitted_work(s) == "queued post-commit jobs"
        await s.rollback()
        assert uncommitted_work(s) is None


async def test_uncommitted_work_sees_an_open_savepoint(realdb):
    mk = realdb.sessionmaker("a")
    async with mk() as s:
        async with s.begin_nested():
            assert uncommitted_work(s) == "an open savepoint"
        # Released, and nothing was written inside it.
        assert uncommitted_work(s) is None
        await s.rollback()


async def test_the_write_flag_clears_on_the_outermost_commit(realdb):
    mk = realdb.sessionmaker("a")
    info = realdb.info("a")
    async with mk() as s:
        s.add(_bare_invoice(info.org_id, info.users["ap_clerk"]))
        await s.flush()
        assert uncommitted_work(s) == "flushed writes"
        await s.commit()
        assert uncommitted_work(s) is None


async def test_the_write_flag_clears_on_the_outermost_rollback(realdb):
    mk = realdb.sessionmaker("a")
    async with mk() as s:
        await s.execute(
            update(Invoice)
            .where(Invoice.vendor_name == "no-such-vendor")
            .values(vendor_name="x")
            .execution_options(synchronize_session=False)
        )
        assert uncommitted_work(s) == "flushed writes"
        await s.rollback()
        assert uncommitted_work(s) is None


async def test_the_write_flag_survives_the_end_of_a_savepoint(realdb):
    """A savepoint ending ends nothing the caller could commit away: the outer
    transaction still holds the write, released or rolled back."""
    mk = realdb.sessionmaker("a")
    info = realdb.info("a")
    async with mk() as s:
        async with s.begin_nested():
            s.add(_bare_invoice(info.org_id, info.users["ap_clerk"]))
        # Released: the write is in the outer transaction now.
        assert uncommitted_work(s) == "flushed writes"
        try:
            async with s.begin_nested():
                await s.execute(
                    update(Invoice)
                    .where(Invoice.vendor_name == "no-such-vendor")
                    .values(vendor_name="x")
                    .execution_options(synchronize_session=False)
                )
                raise RuntimeError("refused")
        except RuntimeError:
            pass
        # Rolled back: still counted (conservative), and the first write stands.
        assert uncommitted_work(s) == "flushed writes"
        await s.rollback()
        assert uncommitted_work(s) is None


# ---------------------------------------------------------------------------
# The real path
# ---------------------------------------------------------------------------


async def test_transition_sends_no_email_until_the_caller_commits(realdb, monkeypatch):
    sent: list = []
    monkeypatch.setattr("app.services.email_adapters.get_email_adapter", lambda: _SpyAdapter(sent))

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    uploader = realdb.info("a").users["ap_clerk"]
    inv_id = await _add_invoice(mk, org_id, uploaded_by_id=uploader)

    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
        await transition_invoice(s, inv, InvoiceStatus.approved, action_name="invoice.approved")
        # THE ASSERTION. The transition has run its whole notification hook and
        # the transaction — with its row locks — is still open. Not one byte has
        # gone to a third party.
        assert sent == []
        await s.commit()

    await drain_post_commit()
    assert [m.to for m in sent]  # ...and now it has.


async def test_in_app_rows_still_ride_the_callers_commit(realdb, monkeypatch):
    """Only the outbound legs moved. The DB writes did not."""
    monkeypatch.setattr("app.services.email_adapters.get_email_adapter", lambda: _SpyAdapter([]))

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    uploader = realdb.info("a").users["ap_clerk"]
    inv_id = await _add_invoice(mk, org_id, uploaded_by_id=uploader)

    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
        await transition_invoice(s, inv, InvoiceStatus.approved, action_name="invoice.approved")
        # Added to the caller's session, so it is visible in-transaction and
        # commits atomically with the status change.
        pending = (
            await s.execute(
                select(func.count())
                .select_from(Notification)
                .where(
                    Notification.recipient_user_id == uploader,
                    Notification.event_type == EVENT_INVOICE_APPROVED,
                    Notification.entity_id == inv_id,
                )
            )
        ).scalar_one()
        assert pending == 1
        await s.commit()
    await drain_post_commit()


async def test_rolled_back_transition_emails_nobody(realdb, monkeypatch):
    sent: list = []
    monkeypatch.setattr("app.services.email_adapters.get_email_adapter", lambda: _SpyAdapter(sent))

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    uploader = realdb.info("a").users["ap_clerk"]
    inv_id = await _add_invoice(mk, org_id, uploaded_by_id=uploader)

    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
        await transition_invoice(s, inv, InvoiceStatus.approved, action_name="invoice.approved")
        await s.rollback()

    await drain_post_commit()
    assert sent == []
    # And the invoice really did not move.
    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
        assert inv.status == InvoiceStatus.ready_for_review


# ---------------------------------------------------------------------------
# Drift guard
# ---------------------------------------------------------------------------

_APP = Path(__file__).resolve().parent.parent / "app"

# (module, function that must not send, transports it must not await directly)
_GUARDED = [
    ("services/notification_dispatch.py", "notify_event", {"_send_email_best_effort"}),
    (
        "services/vendor_notifications.py",
        "notify_vendor_of_invoice_event",
        {"_send_vendor_email_best_effort"},
    ),
]


def _direct_calls_in_body(fn: ast.AsyncFunctionDef) -> set[str]:
    """Names called in `fn`'s own body, NOT inside a nested function.

    The post-commit closure is a nested `async def`, so anything it calls is
    correctly excluded — that is exactly the distinction being guarded.
    """
    nested = {
        n
        for node in ast.walk(fn)
        if isinstance(node, ast.AsyncFunctionDef | ast.FunctionDef) and node is not fn
        for n in ast.walk(node)
    }
    names: set[str] = set()
    for node in ast.walk(fn):
        if node in nested or not isinstance(node, ast.Call):
            continue
        target = node.func
        if isinstance(target, ast.Name):
            names.add(target.id)
        elif isinstance(target, ast.Attribute):
            names.add(target.attr)
    return names


@pytest.mark.parametrize(("rel_path", "fn_name", "transports"), _GUARDED)
def test_dispatch_does_not_send_inside_the_callers_transaction(rel_path, fn_name, transports):
    tree = ast.parse((_APP / rel_path).read_text())
    fn = next(
        n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == fn_name
    )
    called = _direct_calls_in_body(fn)

    offenders = called & transports
    assert not offenders, (
        f"{rel_path}::{fn_name} awaits {sorted(offenders)} directly. That runs a "
        "third-party transport inside the caller's open transaction, holding its "
        "row locks. Move it into the post-commit closure."
    )
    assert "enqueue_post_commit" in called, (
        f"{rel_path}::{fn_name} no longer queues its outbound legs post-commit."
    )
