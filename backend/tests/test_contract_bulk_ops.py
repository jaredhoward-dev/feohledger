"""Real-DB coverage for the contract bulk-operation endpoints.

`/api/contracts/ids` (the "select all N matching" resolver), `/bulk/status`
(bulk activate/terminate/cancel), and `/bulk/export` (CSV) — the power-user
volume affordances `/contracts` shipped without despite being one of the
five primary list pages. `/bulk/status` routes each contract through the
SAME `_transition` helper the single-row lifecycle endpoints use, so it
can't reach a state (or skip an audit row) they wouldn't — and shares the
skip-and-report partial-success contract with the sibling bulk endpoints.
"""

import uuid

import pytest
from sqlalchemy import select

from app.models.contract import Contract
from app.models.entity import Entity
from app.models.vendor import Vendor
from app.models.workflow import AuditLog
from tests.entity_scope_probe import two_entities

TENANT = "a"


async def _add_vendor(mk, org_id, name="Bulk Contract Vendor") -> str:
    async with mk() as s:
        v = Vendor(organization_id=org_id, name=name)
        s.add(v)
        await s.commit()
        await s.refresh(v)
        return str(v.id)


async def _add_contract(mk, org_id, vendor_id, *, number, status="draft") -> str:
    async with mk() as s:
        c = Contract(
            organization_id=org_id,
            contract_number=number,
            vendor_id=uuid.UUID(vendor_id),
            status=status,
            currency="USD",
        )
        s.add(c)
        await s.commit()
        await s.refresh(c)
        return str(c.id)


# ---------------------------------------------------------------------------
# GET /contracts/ids
# ---------------------------------------------------------------------------


async def test_contract_ids_matches_list_filters(realdb):
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    vendor_id = await _add_vendor(mk, org_id)
    matching = [await _add_contract(mk, org_id, vendor_id, number=f"MSA-IDS-{i}") for i in range(3)]
    other_vendor = await _add_vendor(mk, org_id, name="Other Vendor")
    await _add_contract(mk, org_id, other_vendor, number="MSA-OTHER-1")

    async with realdb.client(key=TENANT) as c:
        resp = await c.get("/api/contracts/ids", params={"vendor_id": vendor_id})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 3
    assert set(body["ids"]) == set(matching)


async def test_contract_ids_exceeds_single_page(realdb):
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    vendor_id = await _add_vendor(mk, org_id)
    created = [await _add_contract(mk, org_id, vendor_id, number=f"MSA-VOL-{i}") for i in range(25)]

    async with realdb.client(key=TENANT) as c:
        resp = await c.get("/api/contracts/ids", params={"vendor_id": vendor_id})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 25
    assert body["truncated"] is False
    assert set(body["ids"]) == set(created)


# ---------------------------------------------------------------------------
# POST /contracts/bulk/status
# ---------------------------------------------------------------------------


async def test_bulk_activate_updates_and_audits(realdb):
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    actor_id = realdb.info(TENANT).users["admin"]
    vendor_id = await _add_vendor(mk, org_id)
    ids = [await _add_contract(mk, org_id, vendor_id, number=f"MSA-ACT-{i}") for i in range(3)]

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.post("/api/contracts/bulk/status", json={"ids": ids, "action": "activate"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["updated"] == 3
    assert body["skipped"] == []

    async with mk() as s:
        rows = (await s.execute(select(Contract).where(Contract.id.in_(ids)))).scalars().all()
        assert all(str(c.status) == "active" for c in rows)
        audit_rows = (
            (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.action == "contract.active",
                        AuditLog.entity_id.in_(ids),
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(audit_rows) == 3
        assert all(r.actor_id == actor_id for r in audit_rows)


async def test_bulk_status_skips_illegal_and_missing_rows_not_the_whole_batch(realdb):
    """Same partial-success contract as the invoice/expense/vendor bulk
    endpoints: an already-active contract can't `activate` again (mirrors
    the single-row endpoint's 409), a stale id doesn't resolve — neither
    should stop the other, valid, row in the SAME batch from landing."""
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    vendor_id = await _add_vendor(mk, org_id)
    good_id = await _add_contract(mk, org_id, vendor_id, number="MSA-GOOD-1", status="draft")
    already_active_id = await _add_contract(
        mk, org_id, vendor_id, number="MSA-ALREADY-1", status="active"
    )
    missing_id = str(uuid.uuid4())

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.post(
            "/api/contracts/bulk/status",
            json={"ids": [good_id, already_active_id, missing_id], "action": "activate"},
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["updated"] == 1
    skipped_ids = {s["id"] for s in body["skipped"]}
    assert skipped_ids == {already_active_id, missing_id}

    async with mk() as s:
        good = (await s.execute(select(Contract).where(Contract.id == good_id))).scalar_one()
        assert str(good.status) == "active"


async def test_bulk_status_rejects_out_of_scope_action(realdb):
    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.post(
            "/api/contracts/bulk/status", json={"ids": [str(uuid.uuid4())], "action": "renew"}
        )
    # `renew` isn't in `ContractBulkAction` (it needs a per-contract
    # end_date and isn't a bulk fit) — refused by Pydantic before the
    # endpoint runs.
    assert resp.status_code == 422, resp.text


async def test_bulk_status_requires_manager_role(realdb):
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    vendor_id = await _add_vendor(mk, org_id)
    cid = await _add_contract(mk, org_id, vendor_id, number="MSA-RBAC-1")

    async with realdb.client(key=TENANT, role="ap_clerk") as c:
        resp = await c.post("/api/contracts/bulk/status", json={"ids": [cid], "action": "activate"})
    assert resp.status_code == 403


# ---------------------------------------------------------------------------
# POST /contracts/bulk/export
# ---------------------------------------------------------------------------


async def test_bulk_export_returns_csv(realdb):
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    vendor_id = await _add_vendor(mk, org_id, name="CSV Export Vendor")
    ids = [await _add_contract(mk, org_id, vendor_id, number=f"MSA-CSV-{i}") for i in range(2)]

    async with realdb.client(key=TENANT) as c:
        resp = await c.post("/api/contracts/bulk/export", json={"ids": ids})
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("text/csv")
    text = resp.text
    assert "MSA-CSV-0" in text
    assert "MSA-CSV-1" in text
    assert "CSV Export Vendor" in text


async def test_bulk_export_unknown_ids_404(realdb):
    async with realdb.client(key=TENANT) as c:
        resp = await c.post("/api/contracts/bulk/export", json={"ids": [str(uuid.uuid4())]})
    assert resp.status_code == 404


async def test_bulk_export_malformed_id_is_422(realdb):
    async with realdb.client(key=TENANT) as c:
        resp = await c.post("/api/contracts/bulk/export", json={"ids": ["not-a-uuid"]})
    assert resp.status_code == 422


async def _stamp_default_entity(mk, contract_id: str) -> None:
    async with mk() as s:
        default_id = (await s.execute(select(Entity.id).where(Entity.is_default))).scalar_one()
        contract = await s.get(Contract, uuid.UUID(contract_id))
        contract.entity_id = default_id
        await s.commit()


# Multi-entity is plan-gated (decisions §258): a second entity needs Scale.
@pytest.mark.plan("scale")
async def test_bulk_export_drops_contracts_outside_the_entity_selector(realdb):
    """An id in another entity is dropped exactly as a nonexistent one: it is
    left out of a mixed export, and a selection of only such ids is the same
    404 an all-missing one gets (decisions §507)."""
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    vendor_id = await _add_vendor(mk, org_id, name="Scoped Export Vendor")
    tag = uuid.uuid4().hex[:6]
    in_scope = await _add_contract(mk, org_id, vendor_id, number=f"MSA-IN-{tag}")
    out_of_scope = await _add_contract(mk, org_id, vendor_id, number=f"MSA-OUT-{tag}")
    await _stamp_default_entity(mk, out_of_scope)

    async with realdb.client(key=TENANT, role="admin") as c:
        _default_id, other_id = await two_entities(c, slug=f"cx-{tag}")
        async with mk() as s:
            contract = await s.get(Contract, uuid.UUID(in_scope))
            contract.entity_id = uuid.UUID(other_id)
            await s.commit()
        scoped = {"X-Entity-ID": other_id}

        mixed = await c.post(
            "/api/contracts/bulk/export", json={"ids": [in_scope, out_of_scope]}, headers=scoped
        )
        only_out = await c.post(
            "/api/contracts/bulk/export", json={"ids": [out_of_scope]}, headers=scoped
        )
        missing = await c.post(
            "/api/contracts/bulk/export", json={"ids": [str(uuid.uuid4())]}, headers=scoped
        )
        consolidated = await c.post(
            "/api/contracts/bulk/export", json={"ids": [in_scope, out_of_scope]}
        )

    assert mixed.status_code == 200, mixed.text
    assert f"MSA-IN-{tag}" in mixed.text
    assert f"MSA-OUT-{tag}" not in mixed.text
    assert only_out.status_code == 404
    assert only_out.json() == missing.json()
    # The consolidated view (no selector) still sees both.
    assert consolidated.status_code == 200, consolidated.text
    assert f"MSA-IN-{tag}" in consolidated.text and f"MSA-OUT-{tag}" in consolidated.text


# ---------------------------------------------------------------------------
# concurrency — two bulk calls over the same contracts (round 61 review)
# ---------------------------------------------------------------------------


async def _wait_for_lock_waiters(mk, n: int, *, timeout: float = 15.0) -> bool:
    """True once Postgres reports at least ``n`` other backends here waiting on
    a lock — the server's own wait state, as `test_contracts.py` reads it."""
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
        if waiting >= n:
            return True
        await asyncio.sleep(0.05)
    return False


async def test_bulk_status_in_opposite_orders_does_not_deadlock(realdb):
    """`_transition` locks the row before its gate. A refused row kept that
    lock while the loop went on to the next id, in the caller's order — so two
    bulk calls over the same two contracts in opposite orders each held one the
    other was waiting for. Postgres killed one as a deadlock: a 500, and the
    rest of its batch never ran.

    Forced deterministically: a third session holds X; call A ([X, Y]) queues
    on X holding nothing; call B ([Y, X]) locks and is refused on Y, then
    queues on X. Released, A takes X, is refused, and wanted Y, which B kept.
    Both rows are refused (already terminated), so both calls must finish 200
    with both rows skipped for that reason."""
    import asyncio

    from app.models.contract import ContractStatus

    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    vendor_id = await _add_vendor(mk, org_id, name="Deadlock Vendor")
    # X sorts before Y, so a stable (sorted) order takes X first in both calls.
    x = uuid.UUID(f"00000000-0000-4000-8000-{uuid.uuid4().hex[:12]}")
    y = uuid.UUID(f"ffffffff-0000-4000-8000-{uuid.uuid4().hex[:12]}")
    async with mk() as s:
        for cid, number in ((x, "MSA-DL-X"), (y, "MSA-DL-Y")):
            s.add(
                Contract(
                    id=cid,
                    organization_id=org_id,
                    contract_number=f"{number}-{cid.hex[-6:]}",
                    vendor_id=uuid.UUID(vendor_id),
                    status=ContractStatus.terminated,
                    currency="USD",
                )
            )
        await s.commit()

    async with mk() as held:
        await held.execute(select(Contract).where(Contract.id == x).with_for_update())
        async with realdb.client(key=TENANT, role="ap_manager") as c:
            a = asyncio.create_task(
                c.post(
                    "/api/contracts/bulk/status",
                    json={"ids": [str(x), str(y)], "action": "terminate"},
                )
            )
            assert await _wait_for_lock_waiters(mk, 1), "call A never queued on X"
            b = asyncio.create_task(
                c.post(
                    "/api/contracts/bulk/status",
                    json={"ids": [str(y), str(x)], "action": "terminate"},
                )
            )
            assert await _wait_for_lock_waiters(mk, 2), "call B never queued on X"
            await held.rollback()
            resp_a, resp_b = await asyncio.wait_for(asyncio.gather(a, b), timeout=30)

    reason = "Cannot terminate a contract in 'terminated' status"
    for resp, order in ((resp_a, [x, y]), (resp_b, [y, x])):
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["updated"] == 0
        # Reported in the caller's order, whatever order the rows ran in.
        assert body["skipped"] == [{"id": str(cid), "reason": reason} for cid in order]
