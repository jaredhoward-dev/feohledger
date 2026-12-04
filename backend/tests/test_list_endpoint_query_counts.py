"""Per-row query fan-out guards for the money-side list endpoints.

The vendor lists have their own file (`test_vendor_list_query_counts.py`); this
one holds the same property over the rest of the high-traffic list surfaces:
`GET /api/invoices`, `/api/payments`, `/api/payments/queue`,
`/api/payments/runs/`, `/api/exceptions` and `/api/credit-memos`.

**The number of statements a list endpoint issues must not grow with the size
of the page it returns.** Every one of these is batched today — joined rows,
a `selectinload`, or one grouped `IN` over the page's ids — and each was
measured at page_size 2 vs 20 with identical counts. The guard exists so it
stays that way: a per-row lookup added to any of them (a vendor name, a
"latest" child row, a refusal reason) fails here with the offending statements
printed, rather than shipping as latency no slow-query log ever shows.

Plus one payload guard: the invoice list reads only the two extraction-result
columns `_priors_summary` uses, never `raw_result` — the provider's entire
response, tens of KB per extraction (`docs/decisions.md` §218).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.credit_memo import CreditMemo
from app.models.entity import Entity
from app.models.exception import Exception as APException
from app.models.invoice import Invoice, InvoiceExtractionResult, InvoiceStatus
from app.models.payment import Payment, PaymentRun, PaymentSchedule
from app.models.vendor import Vendor
from tests.query_counter import QueryCounter

pytestmark = pytest.mark.asyncio

TENANT = "a"
ROWS = 24
SMALL, BIG = 2, 20


async def _default_entity_id(session) -> uuid.UUID:
    return (
        await session.execute(select(Entity.id).where(Entity.is_default.is_(True)))
    ).scalar_one()


def _invoice(org_id, ent, i: int, *, status=InvoiceStatus.approved, vendor_id=None) -> Invoice:
    today = datetime.now(UTC).date()
    return Invoice(
        organization_id=org_id,
        entity_id=ent,
        vendor_id=vendor_id,
        invoice_number=f"LQ-{i:03d}",
        vendor_name=f"LQ Vendor {i:03d}",
        amount=Decimal("250.00"),
        currency="USD",
        status=status,
        uploaded_by_id=None,  # seeded fixture rows, no employee author
        due_date=today + timedelta(days=i),
        created_at=datetime.now(UTC) - timedelta(minutes=i),
    )


async def _assert_constant(client, path: str, *, expect_rows: str = "items") -> QueryCounter:
    """Fetch `path` at two page sizes; fail if the statement count differs.

    Returns the big page's counter so a caller can pin a specific statement.
    """
    sep = "&" if "?" in path else "?"
    await client.get(f"{path}{sep}page=1&page_size=1")  # warm per-process setup
    with QueryCounter() as small:
        r_small = await client.get(f"{path}{sep}page=1&page_size={SMALL}")
    with QueryCounter() as big:
        r_big = await client.get(f"{path}{sep}page=1&page_size={BIG}")

    assert r_small.status_code == 200, r_small.text
    assert r_big.status_code == 200, r_big.text
    assert len(r_small.json()[expect_rows]) == SMALL
    assert len(r_big.json()[expect_rows]) == BIG, "fixture too small to prove anything"
    assert len(small) == len(big), (
        f"GET {path} issues more SQL statements for a bigger page — an N+1: "
        f"{len(small)} for {SMALL} rows vs {len(big)} for {BIG}.\n"
        f"page_size={BIG} statements:\n" + "\n".join(big.statements)
    )
    return big


async def test_invoice_list_is_constant_and_never_reads_raw_extraction_payloads(realdb):
    info = realdb.info(TENANT)
    async with realdb.sessionmaker(TENANT)() as s:
        ent = await _default_entity_id(s)
        for i in range(ROWS):
            inv = _invoice(info.org_id, ent, i)
            s.add(inv)
            await s.flush()
            # Two extractions per invoice: the summary must come from the
            # NEWER one, and the older carries a different priors shape so a
            # wrong pick would show.
            for k, meta in enumerate(
                ({"rag_neighbors": [{}]}, {"vendor_cache_applied": ["currency", "tax_rate"]})
            ):
                s.add(
                    InvoiceExtractionResult(
                        invoice_id=inv.id,
                        method="aws_textract",
                        raw_result={"Blocks": [{"Text": "x" * 64}] * 50},
                        priors_metadata=meta,
                        created_at=datetime.now(UTC) - timedelta(minutes=10 - k),
                    )
                )
        await s.commit()

    async with realdb.client(key=TENANT, role="admin") as client:
        big = await _assert_constant(client, "/api/invoices")
        body = (await client.get(f"/api/invoices?page=1&page_size={BIG}")).json()

    extraction_reads = big.matching(r"FROM invoice_extraction_results")
    assert len(extraction_reads) == 1
    assert "raw_result" not in extraction_reads[0], (
        "the invoice list fetches every extraction's raw provider payload just to "
        "count priors — project the columns `_priors_summary` reads"
    )
    assert {it["priors_summary"]["cache"] for it in body["items"]} == {2}
    assert {it["priors_summary"]["rag"] for it in body["items"]} == {0}


async def test_payment_list_is_constant(realdb):
    info = realdb.info(TENANT)
    async with realdb.sessionmaker(TENANT)() as s:
        ent = await _default_entity_id(s)
        for i in range(ROWS):
            inv = _invoice(info.org_id, ent, i, status=InvoiceStatus.paid)
            s.add(inv)
            await s.flush()
            s.add(
                Payment(
                    invoice_id=inv.id,
                    entity_id=ent,
                    amount=Decimal("250.00"),
                    status="completed",
                    method="ach",
                )
            )
        await s.commit()

    async with realdb.client(key=TENANT, role="admin") as client:
        await _assert_constant(client, "/api/payments")


async def test_payment_queue_is_constant(realdb):
    """Every queue row carries a run-refusal verdict; those must be resolved
    for the page in one batched pass, not per row."""
    info = realdb.info(TENANT)
    async with realdb.sessionmaker(TENANT)() as s:
        ent = await _default_entity_id(s)
        vendor = Vendor(
            name="LQ Queue Vendor",
            organization_id=info.org_id,
            entity_id=ent,
            status="active",
            source="manual",
        )
        s.add(vendor)
        await s.flush()
        for i in range(ROWS):
            inv = _invoice(info.org_id, ent, i, vendor_id=vendor.id)
            s.add(inv)
            await s.flush()
            s.add(
                PaymentSchedule(
                    invoice_id=inv.id,
                    due_date=inv.due_date,
                    discount_date=inv.due_date,
                    discount_percent=Decimal("2.00"),
                )
            )
            if i % 3 == 0:  # blocked rows exercise the refusal lookups
                s.add(
                    APException(
                        invoice_id=inv.id,
                        organization_id=info.org_id,
                        entity_id=ent,
                        exception_type="duplicate",
                        severity="error",
                        status="open",
                    )
                )
            if i % 4 == 0:
                s.add(
                    CreditMemo(
                        memo_number=f"LQ-CM-{i:03d}",
                        vendor_id=vendor.id,
                        invoice_id=inv.id,
                        organization_id=info.org_id,
                        entity_id=ent,
                        amount=Decimal("10.00"),
                        currency="USD",
                        status="applied",
                    )
                )
        await s.commit()

    async with realdb.client(key=TENANT, role="admin") as client:
        await _assert_constant(client, "/api/payments/queue")


async def test_payment_run_list_is_constant(realdb):
    info = realdb.info(TENANT)
    async with realdb.sessionmaker(TENANT)() as s:
        ent = await _default_entity_id(s)
        for i in range(ROWS):
            run = PaymentRun(
                organization_id=info.org_id,
                entity_id=ent,
                status="approved",
                requires_cfo_approval=False,
                created_at=datetime.now(UTC) - timedelta(minutes=i),
            )
            s.add(run)
            await s.flush()
            for j in range(3):
                inv = _invoice(info.org_id, ent, i * 10 + j, status=InvoiceStatus.payment_scheduled)
                s.add(inv)
                await s.flush()
                s.add(
                    Payment(
                        invoice_id=inv.id,
                        payment_run_id=run.id,
                        entity_id=ent,
                        amount=Decimal("250.00"),
                        status=("completed", "pending", "processing")[j],
                        method="ach",
                    )
                )
        await s.commit()

    async with realdb.client(key=TENANT, role="admin") as client:
        big = await _assert_constant(client, "/api/payments/runs/")
    # Two grouped queries over the page's run ids, each once per page whatever
    # its size: the per-run status rollup, and the ERP-synced count beside it
    # (`run_erp_synced_counts`, decisions §675).
    assert big.count_matching(r"FROM payments.*GROUP BY payments\.payment_run_id") == 2


async def test_exception_list_is_constant(realdb):
    info = realdb.info(TENANT)
    async with realdb.sessionmaker(TENANT)() as s:
        ent = await _default_entity_id(s)
        for i in range(ROWS):
            inv = _invoice(info.org_id, ent, i, status=InvoiceStatus.ready_for_review)
            s.add(inv)
            await s.flush()
            s.add(
                APException(
                    invoice_id=inv.id if i % 5 else None,  # invoice-less rows too
                    organization_id=info.org_id,
                    entity_id=ent,
                    exception_type="po_mismatch",
                    severity="warning",
                    status="open",
                    # A distinct timestamp per row, so the list's default
                    # `created_at DESC` puts row 0 (invoice-less) then row 1
                    # (linked) on the small page every run. Left to the server
                    # default, all 24 share one transaction's `now()`, the
                    # order falls to the random-UUID tie-break, and ~4% of runs
                    # drew a small page of two invoice-less rows: the page's
                    # one batched `workflow_instances` read is (correctly)
                    # skipped when no row needs a chain, so 5 statements vs 6
                    # read as an N+1 that is not there.
                    created_at=datetime.now(UTC) - timedelta(minutes=i),
                )
            )
        await s.commit()

    async with realdb.client(key=TENANT, role="admin") as client:
        await _assert_constant(client, "/api/exceptions")


async def test_credit_memo_list_is_constant(realdb):
    info = realdb.info(TENANT)
    async with realdb.sessionmaker(TENANT)() as s:
        ent = await _default_entity_id(s)
        for i in range(ROWS):
            vendor = Vendor(
                name=f"LQ CM Vendor {i:03d}",
                organization_id=info.org_id,
                entity_id=ent,
                status="active",
                source="manual",
            )
            s.add(vendor)
            await s.flush()
            inv = _invoice(info.org_id, ent, i, vendor_id=vendor.id)
            s.add(inv)
            await s.flush()
            s.add(
                CreditMemo(
                    memo_number=f"LQ-CM-{i:03d}",
                    vendor_id=vendor.id,
                    invoice_id=inv.id if i % 2 else None,
                    organization_id=info.org_id,
                    entity_id=ent,
                    amount=Decimal("10.00"),
                    currency="USD",
                    status="applied" if i % 2 else "open",
                )
            )
        await s.commit()

    async with realdb.client(key=TENANT, role="admin") as client:
        await _assert_constant(client, "/api/credit-memos")


async def _seed_review_rows(realdb, n: int, *, offset: int) -> None:
    """``n`` of each review-row shape the "awaiting my decision" queue judges
    for the ap_manager: an instance-less row assigned to them (email intake,
    PEPPOL: config from the active definition), a ``specific`` step naming
    them, the same but uploaded by them (a segregation refusal, so the
    ``named_others`` lookup runs), and an ``any`` chain level naming them that
    their own upload strands (the chain-conflict delegate lookup)."""
    from app.models.workflow import WorkflowDefinition, WorkflowInstance

    info = realdb.info(TENANT)
    me = info.users["ap_manager"]
    cfo = str(info.users["cfo"])
    specific = {"approver_strategy": "specific", "approver_ids": [str(me), cfo]}
    chain = {
        "approver_strategy": "chain",
        "approval_chain": [
            {"name": "L0", "approver_ids": [str(me), cfo], "parallel_mode": "any", "required": 2}
        ],
    }
    async with realdb.sessionmaker(TENANT)() as s:
        ent = await _default_entity_id(s)
        for i in range(offset, offset + n):
            for shape, config, uploader in (
                ("bare", None, None),
                ("spec", specific, None),
                ("own", specific, me),
                ("chain", chain, me),
            ):
                inv = _invoice(info.org_id, ent, i, status=InvoiceStatus.ready_for_review)
                inv.invoice_number = f"AQ-{shape}-{i:03d}"
                inv.uploaded_by_id = uploader
                if config is None:
                    inv.assigned_to_id = me
                    inv.assigned_to = "AP Manager"
                s.add(inv)
                await s.flush()
                if config is None:
                    continue
                snapshot = {"steps": [{"type": "approval", "enabled": True, "config": config}]}
                defn = WorkflowDefinition(
                    name=f"AQ {shape} {i}",
                    steps_config=snapshot,
                    is_active=False,
                    is_default=False,
                    organization_id=info.org_id,
                )
                s.add(defn)
                await s.flush()
                s.add(
                    WorkflowInstance(
                        correlation_id=inv.correlation_id,
                        definition_id=defn.id,
                        invoice_id=inv.id,
                        current_step=1,
                        state="active",
                        steps_config_snapshot=snapshot,
                        state_data={},
                    )
                )
        await s.commit()


async def test_awaiting_my_decision_is_constant_in_the_review_backlog(realdb):
    """The "My Approvals" queue judges every review row in scope, on the list,
    its ``/counts`` chips and its ``/ids`` select-all, so its cost must not grow
    with the backlog: instance-less rows share one active-definition lookup,
    and the named approvers' delegates and standing are read once per request
    (decisions §673). Measured at 2 and 20 of each row shape."""
    urls = (
        "/api/invoices?awaiting_my_decision=true&include=review_actions&page=1&page_size=100",
        "/api/invoices/counts?awaiting_my_decision=true",
        "/api/invoices/ids?awaiting_my_decision=true",
    )

    async def measure(client) -> tuple[list[QueryCounter], int]:
        counters = []
        for url in urls:
            with QueryCounter() as counter:
                resp = await client.get(url)
            assert resp.status_code == 200, (url, resp.text)
            counters.append(counter)
        listed = (await client.get(urls[0])).json()
        return counters, listed["total"]

    await _seed_review_rows(realdb, SMALL, offset=0)
    async with realdb.client(key=TENANT, role="ap_manager") as client:
        await client.get(urls[0])  # warm per-process setup
        small, small_total = await measure(client)
    await _seed_review_rows(realdb, BIG - SMALL, offset=SMALL)
    async with realdb.client(key=TENANT, role="ap_manager") as client:
        big, big_total = await measure(client)

    # The bare and `specific` rows are the caller's to sign; their own uploads
    # are refused by segregation and left out.
    assert small_total == 2 * SMALL
    assert big_total == 2 * BIG, "fixture too small to prove anything"
    for url, s_count, b_count in zip(urls, small, big, strict=True):
        assert len(s_count) == len(b_count), (
            f"GET {url} issues more SQL statements for a bigger review backlog — "
            f"an N+1: {len(s_count)} for {SMALL} rows of each shape vs "
            f"{len(b_count)} for {BIG}.\nstatements:\n" + "\n".join(b_count.statements)
        )
