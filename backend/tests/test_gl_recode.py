"""Tests for `services.gl_recode.bulk_recode_gl`.

The dry-run tests mock the DB session: `_load_active_chart`, `_select_scope`
and `_load_priors` are stubbed so each test only declares the rows that
matter. A pass that writes locks and commits per invoice (decisions §1002),
so those tests run on real Postgres; what happens when something else gets to
an invoice meanwhile is in `test_gl_recode_concurrency.py`.

The AI fallback path is exercised via the `ai_runner` injection point.
We don't go anywhere near boto3 / Anthropic in these tests; that's
covered by the regular extraction test suite.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import select

from app.models.gl_account import GLAccount
from app.models.invoice import Invoice, InvoiceStatus
from app.models.vendor import Vendor
from app.models.vendor_priors import VendorExtractionPrior
from app.models.workflow import AuditLog
from app.services.gl_recode import (
    RecodeFilter,
    RecodeReport,
    bulk_recode_gl,
)

# ---------- Fixtures ------------------------------------------------------


def _make_invoice(
    *,
    vendor_id=None,
    gl_account=None,
    status=InvoiceStatus.ready_for_review,
    invoice_number="INV-1",
    invoice_date=None,
    entity_id=None,
):
    return SimpleNamespace(
        id=uuid.uuid4(),
        organization_id=uuid.uuid4(),
        vendor_id=vendor_id,
        gl_account=gl_account,
        status=status,
        invoice_number=invoice_number,
        vendor_name="Acme Corp",
        invoice_date=invoice_date,
        entity_id=entity_id,
        amount=Decimal("100.00"),
        currency="USD",
        file_key=None,
        file_sha256=None,
        warnings=None,
    )


class _Stub:
    """Sequence-driven AsyncMock for db.execute().

    Each call returns the next pre-built result.  Result objects expose
    `.scalars().all()` and a callable `.all()` for the priors join."""

    def __init__(self, results: list):
        self._results = list(results)
        self._idx = 0

    async def __call__(self, *_args, **_kwargs):
        if self._idx >= len(self._results):
            raise AssertionError("execute() called more times than the test set up")
        out = self._results[self._idx]
        self._idx += 1
        return out


def _scalars_all(rows: list):
    """Fake .scalars().all() chain — returns `rows`."""
    obj = MagicMock()
    obj.scalars = MagicMock(return_value=MagicMock(all=MagicMock(return_value=rows)))
    return obj


def _all_rows(rows: list):
    """Fake plain `.all()` for tuple-returning queries (priors join)."""
    obj = MagicMock()
    obj.all = MagicMock(return_value=rows)
    return obj


def _scalar(value):
    """Fake `.scalar()` for COUNT-returning queries."""
    obj = MagicMock()
    obj.scalar = MagicMock(return_value=value)
    return obj


def _make_db_for(
    *,
    active_codes,
    eligible_invoices,
    priors,
    skipped_immutable: int = 0,
    skipped_no_vendor: int = 0,
    skipped_still_extracting: int = 0,
):
    """Sequence the SELECTs `bulk_recode_gl` issues:
    1. _load_active_chart           → list of (code, entity_id) tuples
                                      (a bare string in `active_codes` is
                                      treated as a SHARED account, entity_id
                                      NULL — preserves single-entity tests)
    2. _select_scope eligible       → list of Invoice rows
                                      (already pre-filtered for
                                      status NOT IN immutable AND
                                      vendor_id IS NOT NULL — that's
                                      the SQL's job now)
    3. _select_scope immutable count
    4. _select_scope no-vendor count
    5. _select_scope still-being-read count
    6. _load_priors                 → list of (vendor_id, value) tuples
    """
    chart_rows = [c if isinstance(c, tuple) else (c, None) for c in active_codes]
    db = MagicMock()
    db.commit = AsyncMock()
    db.add = MagicMock()
    db.execute = _Stub(
        [
            _all_rows(chart_rows),
            _scalars_all(eligible_invoices),
            _scalar(skipped_immutable),
            _scalar(skipped_no_vendor),
            _scalar(skipped_still_extracting),
            _all_rows([(vid, val) for vid, val in priors.items()]),
        ]
    )
    return db


async def _seed(realdb, *rows, codes=("6100", "6200")) -> list[uuid.UUID]:
    """Invoices in tenant ``a``, each with its own vendor. A row is
    ``(gl_account, learned code or None)``."""
    org_id = realdb.info("a").org_id
    ids = []
    async with realdb.sessionmaker("a")() as s:
        s.add_all([GLAccount(organization_id=org_id, code=c, name=c) for c in codes])
        for n, (gl_account, learned) in enumerate(rows):
            vendor = Vendor(id=uuid.uuid4(), organization_id=org_id, name=f"Vendor {n}")
            s.add(vendor)
            await s.flush()
            if learned:
                s.add(
                    VendorExtractionPrior(
                        vendor_id=vendor.id, field_name="gl_account", value=learned
                    )
                )
            invoice = Invoice(
                id=uuid.uuid4(),
                organization_id=org_id,
                invoice_number=f"INV-{n}",
                vendor_name=vendor.name,
                vendor_id=vendor.id,
                amount=Decimal("100.00"),
                currency="USD",
                status=InvoiceStatus.ready_for_review,
                gl_account=gl_account,
            )
            s.add(invoice)
            ids.append(invoice.id)
        await s.commit()
    return ids


async def _recode(realdb, **kwargs) -> RecodeReport:
    async with realdb.sessionmaker("a")() as s:
        return await bulk_recode_gl(
            s,
            organization_id=realdb.info("a").org_id,
            filt=RecodeFilter(),
            dry_run=False,
            **kwargs,
        )


async def _gl(realdb, invoice_id) -> str | None:
    async with realdb.sessionmaker("a")() as s:
        return (await s.get(Invoice, invoice_id)).gl_account


# ---------- Eligibility ---------------------------------------------------


@pytest.mark.asyncio
async def test_immutable_status_count_surfaces_in_report():
    """Re-coding a posted/paid invoice would drift from the ERP.
    Eligibility is now SQL-side, so we mock the count query and assert
    it lands in `skipped_immutable` for the operator's report panel."""
    org_id = uuid.uuid4()
    inv_ready = _make_invoice(
        vendor_id=uuid.uuid4(), status=InvoiceStatus.ready_for_review, gl_account="6100"
    )

    db = _make_db_for(
        active_codes=["6100", "6200"],
        eligible_invoices=[inv_ready],  # SQL pre-filters paid/posted out
        priors={inv_ready.vendor_id: "6200"},
        skipped_immutable=2,  # the COUNT(*) query saw 2 immutable rows
    )

    report = await bulk_recode_gl(db, organization_id=org_id, filt=RecodeFilter(), dry_run=True)

    assert report.skipped_immutable == 2
    assert report.matched == 1
    assert len(report.changes) == 1


@pytest.mark.asyncio
async def test_no_vendor_count_surfaces_in_report():
    """Same shape as immutable — vendor-less invoices are filtered out
    in SQL, but the count is reported so the operator knows how many
    fell through that bucket."""
    org_id = uuid.uuid4()
    inv_with_vendor = _make_invoice(vendor_id=uuid.uuid4(), gl_account=None)

    db = _make_db_for(
        active_codes=["6100"],
        eligible_invoices=[inv_with_vendor],
        priors={inv_with_vendor.vendor_id: "6100"},
        skipped_no_vendor=1,
    )
    report = await bulk_recode_gl(db, organization_id=org_id, filt=RecodeFilter(), dry_run=True)

    assert report.skipped_no_vendor == 1
    assert report.matched == 1
    assert len(report.changes) == 1
    assert report.changes[0].source == "vendor_prior"


# ---------- Priors path --------------------------------------------------


@pytest.mark.asyncio
async def test_prior_applied_when_in_active_chart_and_changes_value(realdb):
    """Happy priors path: cached '6200', invoice has '6100', chart has
    both — record the change, increment by_source['vendor_prior']."""
    (invoice_id,) = await _seed(realdb, ("6100", "6200"))

    report = await _recode(realdb)

    assert len(report.changes) == 1
    change = report.changes[0]
    assert change.old_gl == "6100"
    assert change.new_gl == "6200"
    assert change.source == "vendor_prior"
    assert report.by_source["vendor_prior"] == 1
    assert await _gl(realdb, invoice_id) == "6200"


@pytest.mark.asyncio
async def test_an_empty_chart_still_refuses_another_entitys_code():
    """Entity A has no chart, so any code nobody owns is accepted, but B's own
    code is never right on an A invoice (§199). The save refuses it, so the
    preview must not promise it."""
    entity_a, entity_b, vendor_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    inv = _make_invoice(vendor_id=vendor_id, entity_id=entity_a)
    db = _make_db_for(
        active_codes=[("6000", entity_b)], eligible_invoices=[inv], priors={vendor_id: "6000"}
    )
    report = await bulk_recode_gl(db, organization_id=uuid.uuid4(), filt=RecodeFilter())
    assert report.changes == []
    assert report.skipped_invalid_code == 1


@pytest.mark.asyncio
async def test_dry_run_does_not_mutate_invoice():
    """Belt-and-braces: dry_run=True must leave inv.gl_account
    untouched even though the change is reported."""
    vendor_id = uuid.uuid4()
    inv = _make_invoice(vendor_id=vendor_id, gl_account=None)

    db = _make_db_for(
        active_codes=["6100"],
        eligible_invoices=[inv],
        priors={vendor_id: "6100"},
    )
    report = await bulk_recode_gl(
        db, organization_id=uuid.uuid4(), filt=RecodeFilter(), dry_run=True
    )

    assert len(report.changes) == 1
    assert inv.gl_account is None  # not persisted
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_prior_skipped_when_already_matches_invoice():
    """No-op invoices shouldn't pollute the change list; they go in the
    skipped_no_change bucket so the operator can see total churn vs.
    actual movement."""
    vendor_id = uuid.uuid4()
    inv = _make_invoice(vendor_id=vendor_id, gl_account="6100")

    db = _make_db_for(
        active_codes=["6100"],
        eligible_invoices=[inv],
        priors={vendor_id: "6100"},
    )
    report = await bulk_recode_gl(
        db, organization_id=uuid.uuid4(), filt=RecodeFilter(), dry_run=True
    )

    assert report.skipped_no_change == 1
    assert report.changes == []


@pytest.mark.asyncio
async def test_prior_with_stale_code_skipped_or_routed_to_ai():
    """A cached value pointing at a now-deactivated GL must not be
    applied. With AI fallback off it's just skipped; with AI on it
    becomes an AI candidate."""
    vendor_id = uuid.uuid4()
    inv = _make_invoice(vendor_id=vendor_id, gl_account=None)

    db = _make_db_for(
        active_codes=["6100"],  # 5500 no longer active
        eligible_invoices=[inv],
        priors={vendor_id: "5500"},
    )
    report = await bulk_recode_gl(
        db,
        organization_id=uuid.uuid4(),
        filt=RecodeFilter(),
        dry_run=True,
        include_ai_fallback=False,
    )

    assert report.skipped_invalid_code == 1
    # The vendor HAS a learned code — it's just not live in the chart — so it
    # must not also be filed under "no learned code". One invoice, one bucket:
    # the skip counters have to reconcile against `matched`.
    assert report.skipped_no_prior_no_ai == 0
    assert report.changes == []
    assert (
        report.skipped_invalid_code + report.skipped_no_prior_no_ai + len(report.changes)
        == report.matched
    )


@pytest.mark.asyncio
async def test_no_prior_skipped_when_ai_fallback_disabled():
    vendor_id = uuid.uuid4()
    inv = _make_invoice(vendor_id=vendor_id, gl_account=None)

    db = _make_db_for(
        active_codes=["6100"],
        eligible_invoices=[inv],
        priors={},  # no prior for this vendor
    )
    report = await bulk_recode_gl(
        db,
        organization_id=uuid.uuid4(),
        filt=RecodeFilter(),
        dry_run=True,
        include_ai_fallback=False,
    )

    assert report.skipped_no_prior_no_ai == 1
    assert report.changes == []


@pytest.mark.asyncio
async def test_skip_buckets_partition_the_matched_set():
    """Every matched invoice lands in exactly ONE terminal bucket, so an
    operator can reconcile the report against `matched`. Previously an invoice
    whose prior was rejected by the chart was counted twice — once as
    `invalid_code` and again as `no_prior_no_ai`, the bucket the UI labels
    "no learned code" — so the panel added up to more invoices than it
    matched."""
    stale_vendor, absent_vendor, good_vendor, coded_vendor = (uuid.uuid4() for _ in range(4))
    inv_stale = _make_invoice(vendor_id=stale_vendor, gl_account=None, invoice_number="STALE")
    inv_absent = _make_invoice(vendor_id=absent_vendor, gl_account=None, invoice_number="ABSENT")
    inv_good = _make_invoice(vendor_id=good_vendor, gl_account=None, invoice_number="GOOD")
    inv_same = _make_invoice(vendor_id=coded_vendor, gl_account="6100", invoice_number="SAME")

    db = _make_db_for(
        active_codes=["6100", "6200"],
        eligible_invoices=[inv_stale, inv_absent, inv_good, inv_same],
        priors={
            stale_vendor: "5500",  # not in the chart
            good_vendor: "6200",  # applies
            coded_vendor: "6100",  # already coded → no change
        },
    )
    report = await bulk_recode_gl(
        db,
        organization_id=uuid.uuid4(),
        filt=RecodeFilter(),
        dry_run=True,
        include_ai_fallback=False,
    )

    assert report.matched == 4
    assert len(report.changes) == 1
    assert report.skipped_no_change == 1
    assert report.skipped_invalid_code == 1
    assert report.skipped_no_prior_no_ai == 1
    assert (
        len(report.changes)
        + report.skipped_no_change
        + report.skipped_invalid_code
        + report.skipped_no_prior_no_ai
        + report.skipped_ai_failed
        == report.matched
    )


@pytest.mark.asyncio
async def test_rejected_prior_is_an_ai_candidate_not_a_skip():
    """With AI fallback on, an out-of-chart prior is just "no usable prior" —
    the AI pass owns the invoice's disposition, so it is a candidate, not a
    terminal skip. Counting it as both inflated the panel."""
    stale_vendor = uuid.uuid4()
    inv = _make_invoice(vendor_id=stale_vendor, gl_account=None)

    db = _make_db_for(
        active_codes=["6100"],
        eligible_invoices=[inv],
        priors={stale_vendor: "5500"},
    )
    report = await bulk_recode_gl(
        db,
        organization_id=uuid.uuid4(),
        filt=RecodeFilter(),
        dry_run=True,
        include_ai_fallback=True,
        ai_runner=AsyncMock(),
    )

    assert report.matched == 1
    assert report.ai_candidates == 1
    assert report.skipped_invalid_code == 0
    assert report.skipped_no_prior_no_ai == 0


# ---------- AI fallback ---------------------------------------------------


@pytest.mark.asyncio
async def test_dry_run_with_ai_fallback_does_not_call_ai():
    """Critical honesty contract: dry-run + AI must NOT call the AI
    runner. `run_extraction` writes line items, vendor priors, RAG
    rows, audit entries, and may transition the invoice's status —
    none of that is cleanly reversible. A dry-run that secretly
    mutates the DB is worse than one that doesn't try.

    Operators get an `ai_candidates` count instead so they can decide
    whether to re-issue with `dry_run=false`.
    """
    vendor_with_prior = uuid.uuid4()
    vendor_without_prior = uuid.uuid4()
    inv_priored = _make_invoice(vendor_id=vendor_with_prior, gl_account=None)
    inv_no_prior = _make_invoice(vendor_id=vendor_without_prior, gl_account=None)

    ai_mock = AsyncMock()

    db = _make_db_for(
        active_codes=["6100", "6200"],
        eligible_invoices=[inv_priored, inv_no_prior],
        priors={vendor_with_prior: "6200"},
    )

    report = await bulk_recode_gl(
        db,
        organization_id=uuid.uuid4(),
        filt=RecodeFilter(),
        dry_run=True,
        include_ai_fallback=True,
        ai_runner=ai_mock,
    )

    assert ai_mock.await_count == 0, "dry-run must not call the AI runner"
    # The prior-covered invoice still produces a vendor_prior change.
    assert report.by_source == {"vendor_prior": 1, "ai": 0}
    # The no-prior invoice is reported as an AI candidate so the
    # operator can size the cost of a non-dry pass.
    assert report.ai_candidates == 1


@pytest.mark.asyncio
async def test_non_dry_run_invokes_ai_for_no_prior_invoices_only(realdb):
    """Cheap path is preferred — the AI runner should NOT run for an
    invoice the prior covers, even in non-dry mode. Locks the priors-
    first ordering so a refactor can't accidentally double-bill."""
    priored, unpriored = await _seed(realdb, (None, "6200"), (None, None))
    ai_mock = AsyncMock(return_value="6100")

    report = await _recode(realdb, include_ai_fallback=True, ai_runner=ai_mock)

    assert ai_mock.await_count == 1
    assert ai_mock.await_args.args[1].id == unpriored
    assert report.by_source == {"vendor_prior": 1, "ai": 1}
    assert [c.source for c in report.changes] == ["vendor_prior", "ai"]
    assert report.ai_candidates == 0  # only populated in dry-run
    assert (await _gl(realdb, priored), await _gl(realdb, unpriored)) == ("6200", "6100")


@pytest.mark.asyncio
async def test_the_default_ai_runner_is_called_the_way_it_accepts(realdb):
    """The injected fakes accepted any kwargs, so nothing noticed the default
    runner was called with a `ctrl_db=` the real one did not take: every real
    AI re-code raised TypeError and was reported as `ai_failed`. An autospec
    of the REAL default refuses a call it could not accept."""
    from unittest.mock import create_autospec

    from app.services import gl_recode

    await _seed(realdb, (None, None))
    runner = create_autospec(gl_recode.suggest_gl_with_ai, return_value=None)

    with patch.object(gl_recode, "suggest_gl_with_ai", runner):
        report = await _recode(realdb, include_ai_fallback=True, ctrl_db=AsyncMock())

    assert runner.await_count == 1
    assert (report.skipped_ai_failed, report.skipped_no_change) == (0, 1)


@pytest.mark.asyncio
async def test_an_ai_recode_changes_the_gl_code_and_nothing_else(realdb, monkeypatch):
    """The AI fallback used to run the whole extraction pipeline, which
    overwrote a hand-keyed draft's amount and vendor with the document's,
    replaced its line items and transitioned it (possibly to `approved`). A
    re-code changes the GL code; everything a human keyed stays."""
    from sqlalchemy import func

    from app.models.invoice import InvoiceLineItem
    from app.models.usage import ExtractionUsage

    async def _pdf(_key):
        return b"%PDF-1.4 not a real document", "application/pdf"

    monkeypatch.setattr("app.services.storage._get_object", _pdf)
    org_id = realdb.info("a").org_id
    inv_id = uuid.uuid4()
    vendor_id = uuid.uuid4()
    async with realdb.sessionmaker("a")() as s:
        s.add(GLAccount(organization_id=org_id, code="6100", name="Services"))
        s.add(Vendor(id=vendor_id, organization_id=org_id, name="Hand Keyed Ltd"))
        await s.flush()
        s.add(
            Invoice(
                id=inv_id,
                organization_id=org_id,
                invoice_number="HAND-1",
                vendor_name="Hand Keyed Ltd",
                vendor_id=vendor_id,
                amount=Decimal("100.00"),
                currency="EUR",
                status=InvoiceStatus.new,
                file_key=f"{org_id}/invoices/{inv_id}/doc.pdf",
            )
        )
        await s.commit()

    async with realdb.sessionmaker("a")() as s:
        report = await bulk_recode_gl(
            s,
            organization_id=org_id,
            filt=RecodeFilter(),
            dry_run=False,
            include_ai_fallback=True,
            org_settings={},
        )

    assert report.by_source.get("ai") == 1, report
    async with realdb.sessionmaker("a")() as s:
        inv = await s.get(Invoice, inv_id)
        lines = (
            await s.execute(select(func.count()).where(InvoiceLineItem.invoice_id == inv_id))
        ).scalar_one()
        usage = (
            await s.execute(select(func.count()).where(ExtractionUsage.invoice_id == inv_id))
        ).scalar_one()
    assert inv.gl_account == "6100"
    assert (inv.amount, inv.currency) == (Decimal("100.00"), "EUR")
    assert (inv.vendor_name, inv.vendor_id) == ("Hand Keyed Ltd", vendor_id)
    assert inv.status == InvoiceStatus.new
    assert lines == 0
    assert usage == 1  # still a read, still metered


@pytest.mark.asyncio
async def test_ai_fallback_failure_counted_not_raised(realdb):
    """One AI call going wrong must not abort the whole bulk run.
    Now that dry-run skips AI, this scenario only applies in non-dry
    mode."""
    first, second = await _seed(realdb, (None, None), (None, None))
    ai_mock = AsyncMock(side_effect=[RuntimeError("simulated quota exceeded"), "6100"])

    report = await _recode(realdb, include_ai_fallback=True, ai_runner=ai_mock)

    assert report.skipped_ai_failed == 1
    assert len(report.changes) == 1
    assert sorted([await _gl(realdb, first) or "", await _gl(realdb, second) or ""]) == ["", "6100"]


# ---------- Audit log ----------------------------------------------------


@pytest.mark.asyncio
async def test_non_dry_run_writes_audit_log_per_change(realdb):
    """Every persisted change leaves an audit row on the invoice's history.
    SOC 2 cares about this — bulk operations on financially-relevant fields
    can't be invisible."""
    ids = await _seed(realdb, (None, "6100"), ("6200", "6100"), ("6100", "6100"))
    actor_id = realdb.info("a").users["admin"]

    await _recode(realdb, actor_id=actor_id)

    async with realdb.sessionmaker("a")() as s:
        rows = (
            (await s.execute(select(AuditLog).where(AuditLog.action == "invoice.gl_recoded")))
            .scalars()
            .all()
        )
    assert {r.entity_id: r.details["old_gl"] for r in rows} == {ids[0]: None, ids[1]: "6200"}
    for row in rows:
        assert (row.entity_type, row.actor_id) == ("invoice", actor_id)
        assert row.organization_id == realdb.info("a").org_id
        assert (row.details["new_gl"], row.details["source"]) == ("6100", "vendor_prior")
    # One pass, one stamp.
    assert len({r.details["bulk_run_at"] for r in rows}) == 1


@pytest.mark.asyncio
async def test_dry_run_does_not_write_audit_log(monkeypatch):
    from app.services import audit

    log_calls: list[dict] = []

    async def fake_log(db_, **kwargs):
        log_calls.append(kwargs)

    monkeypatch.setattr(audit, "log_action", fake_log)

    vendor_id = uuid.uuid4()
    inv = _make_invoice(vendor_id=vendor_id, gl_account=None)
    db = _make_db_for(
        active_codes=["6100"],
        eligible_invoices=[inv],
        priors={vendor_id: "6100"},
    )
    await bulk_recode_gl(
        db,
        organization_id=uuid.uuid4(),
        filt=RecodeFilter(),
        dry_run=True,
    )
    assert log_calls == []


# ---------- Report shape ------------------------------------------------


def test_report_dict_uses_would_change_in_dry_run_else_applied():
    """The frontend toggles its banner copy based on the key name.
    Don't change this shape without coordinating with the UI."""
    dry = RecodeReport(dry_run=True).as_dict()
    assert "would_change" in dry and "applied" not in dry
    assert "ai_candidates" in dry  # always present, even when 0

    wet = RecodeReport(dry_run=False).as_dict()
    assert "applied" in wet and "would_change" not in wet
    assert "ai_candidates" in wet


@pytest.mark.asyncio
async def test_audit_routes_through_dispatch_audit_not_raw_log_action(realdb, monkeypatch):
    """Recode audit rows must go through the mode-aware `dispatch_audit`
    chokepoint (so `lambda` audit mode ships them to SQS like every other
    mutation), not the low-level `log_action` shim directly."""
    (invoice_id,) = await _seed(realdb, (None, "6100"))
    # Imported lazily by the service, so the fake goes on its own module.
    dispatch = AsyncMock()
    monkeypatch.setattr("app.services.audit_dispatch.dispatch_audit", dispatch)

    await _recode(realdb, actor_id=uuid.uuid4())

    dispatch.assert_awaited_once()
    sent = dispatch.await_args.kwargs
    assert (sent["action"], sent["entity_id"]) == ("invoice.gl_recoded", invoice_id)
    assert "correlation_id" in sent
