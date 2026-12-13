"""Real-DB coverage for the `assigned_to_id` filter on `GET /api/invoices`
and `GET /api/invoices/ids`.

Backs the frontend's "Assigned to" filter and "My Approvals" quick view —
an approver narrowing the queue to invoices assigned to them (or to a
teammate) needs the backend to filter server-side; scanning the whole
queue client-side is unusable at any real team size. `assigned_to_id` is
an exact match on `Invoice.assigned_to_id`, shared by both endpoints via
`_invoice_list_filters` so "select all matching" under the same filter
can't silently widen past what's on screen.
"""

from decimal import Decimal

import pytest

from app.models.invoice import Invoice, InvoiceStatus


async def _add_invoice(mk, org_id, *, assigned_to_id=None, assigned_to=None, n=1) -> list[str]:
    objs: list[Invoice] = []
    async with mk() as s:
        for i in range(n):
            inv = Invoice(
                organization_id=org_id,
                invoice_number=f"INV-assign-{assigned_to_id}-{i}",
                vendor_name="Acme",
                amount=Decimal("100.00"),
                currency="USD",
                status=InvoiceStatus.ready_for_review,
                assigned_to_id=assigned_to_id,
                assigned_to=assigned_to,
            )
            s.add(inv)
            objs.append(inv)
        await s.flush()
        ids = [str(inv.id) for inv in objs]
        await s.commit()
    return ids


@pytest.mark.asyncio
async def test_list_filters_by_assigned_to_id(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    manager_id = realdb.info("a").users["ap_manager"]
    cfo_id = realdb.info("a").users["cfo"]

    mine = await _add_invoice(mk, org_id, assigned_to_id=manager_id, assigned_to="AP Manager", n=2)
    await _add_invoice(mk, org_id, assigned_to_id=cfo_id, assigned_to="CFO", n=3)
    await _add_invoice(mk, org_id, n=1)  # unassigned

    async with realdb.client(key="a") as c:
        resp = await c.get("/api/invoices", params={"assigned_to_id": str(manager_id)})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 2
    returned_ids = {row["id"] for row in body["items"]}
    assert returned_ids == set(mine)
    # The response already carries the display name — no separate lookup
    # needed to render an assignee column/cell.
    assert all(row["assigned_to"] == "AP Manager" for row in body["items"])


@pytest.mark.asyncio
async def test_list_assigned_to_id_excludes_unassigned_and_other_users(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    manager_id = realdb.info("a").users["ap_manager"]
    cfo_id = realdb.info("a").users["cfo"]

    await _add_invoice(mk, org_id, assigned_to_id=cfo_id, n=2)
    await _add_invoice(mk, org_id, n=2)  # unassigned

    async with realdb.client(key="a") as c:
        resp = await c.get("/api/invoices", params={"assigned_to_id": str(manager_id)})
    assert resp.status_code == 200, resp.text
    assert resp.json()["total"] == 0


@pytest.mark.asyncio
async def test_ids_endpoint_honours_assigned_to_id(realdb):
    """Same filter set as the list endpoint, so "select all matching" under
    an assignee filter resolves the identical set the table shows."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    manager_id = realdb.info("a").users["ap_manager"]
    cfo_id = realdb.info("a").users["cfo"]

    mine = await _add_invoice(mk, org_id, assigned_to_id=manager_id, n=3)
    await _add_invoice(mk, org_id, assigned_to_id=cfo_id, n=2)

    async with realdb.client(key="a") as c:
        resp = await c.get("/api/invoices/ids", params={"assigned_to_id": str(manager_id)})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 3
    assert set(body["ids"]) == set(mine)


@pytest.mark.asyncio
async def test_assigned_to_id_composes_with_status_filter(realdb):
    """`assigned_to_id` is one more AND clause, not a replacement — the
    "My Approvals" view still respects an active status chip."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    manager_id = realdb.info("a").users["ap_manager"]

    ready = await _add_invoice(mk, org_id, assigned_to_id=manager_id, n=1)
    async with mk() as s:
        approved = Invoice(
            organization_id=org_id,
            invoice_number="INV-assign-approved",
            vendor_name="Acme",
            amount=Decimal("50.00"),
            currency="USD",
            status=InvoiceStatus.approved,
            assigned_to_id=manager_id,
        )
        s.add(approved)
        await s.commit()

    async with realdb.client(key="a") as c:
        resp = await c.get(
            "/api/invoices",
            params={"assigned_to_id": str(manager_id), "status": "ready_for_review"},
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 1
    assert body["items"][0]["id"] == ready[0]


# ---------------------------------------------------------------------------
# `awaiting_my_decision` — the "My Approvals" queue (decisions §673): invoices
# in review whose decision is the caller's turn (assignee, a named seat or its
# delegate, or an unnamed seat) AND that the approve door would accept.
# ---------------------------------------------------------------------------


async def _add_routed(
    mk,
    org_id,
    *,
    number,
    config,
    status=InvoiceStatus.ready_for_review,
    assigned_to_id=None,
    uploaded_by_id=None,
    state_data=None,
    amount="100.00",
    currency="USD",
) -> str:
    """An invoice whose workflow snapshot's approval step is ``config``."""
    from app.models.workflow import WorkflowDefinition, WorkflowInstance

    snapshot = {"steps": [{"number": 2, "type": "approval", "enabled": True, "config": config}]}
    async with mk() as s:
        defn = WorkflowDefinition(
            name=f"WF {number}",
            steps_config=snapshot,
            is_active=False,
            is_default=False,
            organization_id=org_id,
        )
        s.add(defn)
        inv = Invoice(
            organization_id=org_id,
            invoice_number=number,
            vendor_name="Queue Vendor",
            amount=Decimal(amount),
            currency=currency,
            status=status,
            assigned_to_id=assigned_to_id,
            uploaded_by_id=uploaded_by_id,
        )
        s.add(inv)
        await s.flush()
        s.add(
            WorkflowInstance(
                correlation_id=inv.correlation_id,
                definition_id=defn.id,
                invoice_id=inv.id,
                current_step=1,
                state="active",
                steps_config_snapshot=snapshot,
                state_data=state_data or {},
            )
        )
        await s.commit()
        return str(inv.id)


@pytest.mark.asyncio
async def test_awaiting_my_decision_is_whose_turn_it_is_not_who_was_assigned(realdb):
    mk = realdb.sessionmaker("a")
    info = realdb.info("a")
    org_id = info.org_id
    me = str(info.users["ap_manager"])
    cfo = str(info.users["cfo"])
    manual = {"approver_strategy": "manual"}

    # In: assigned to me and in review; a `specific` step naming me; a chain
    # whose current level names me.
    assigned = await _add_routed(
        mk,
        org_id,
        number="Q-ASSIGNED",
        config=manual,
        assigned_to_id=info.users["ap_manager"],
        amount="4000.10",
    )
    specific = await _add_routed(
        mk,
        org_id,
        number="Q-SPECIFIC",
        config={"approver_strategy": "specific", "approver_ids": [me]},
        amount="309.90",
    )
    chain_cfg = {
        "approver_strategy": "chain",
        "approval_chain": [
            {"name": "L0", "approver_ids": [me]},
            {"name": "L1", "approver_ids": [cfo]},
        ],
    }
    chain_mine = await _add_routed(
        mk, org_id, number="Q-CHAIN-MINE", config=chain_cfg, amount="75.00", currency="EUR"
    )
    # Out: assigned to me but already approved (history); a chain whose
    # current level names the CFO (I signed L0 already); my own upload
    # assigned to me (segregation: the door refuses me); someone else's seat.
    await _add_routed(
        mk,
        org_id,
        number="Q-HISTORY",
        config=manual,
        status=InvoiceStatus.approved,
        assigned_to_id=info.users["ap_manager"],
    )
    await _add_routed(
        mk,
        org_id,
        number="Q-CHAIN-NEXT",
        config=chain_cfg,
        state_data={
            "approval_levels": {
                "current_level": 1,
                "levels": [
                    {
                        "level": 0,
                        "name": "L0",
                        "required": 1,
                        "approver_ids": [me],
                        "approvals": [{"user_id": me}],
                        "parallel_mode": "any",
                    },
                    {
                        "level": 1,
                        "name": "L1",
                        "required": 1,
                        "approver_ids": [cfo],
                        "approvals": [],
                        "parallel_mode": "any",
                    },
                ],
            }
        },
    )
    await _add_routed(
        mk,
        org_id,
        number="Q-OWN",
        config=manual,
        assigned_to_id=info.users["ap_manager"],
        uploaded_by_id=info.users["ap_manager"],
    )
    await _add_routed(
        mk,
        org_id,
        number="Q-THEIRS",
        config={"approver_strategy": "specific", "approver_ids": [cfo]},
    )

    params = {"awaiting_my_decision": "true", "search": "Q-"}
    async with realdb.client(key="a", role="ap_manager") as c:
        listed = await c.get("/api/invoices", params=params)
        counts = await c.get("/api/invoices/counts", params=params)
        ids = await c.get("/api/invoices/ids", params=params)
    assert listed.status_code == 200, listed.text
    expected = {assigned, specific, chain_mine}
    assert {row["id"] for row in listed.json()["items"]} == expected
    # The chips and "select all" describe the same set as the table.
    assert counts.json()["counts"] == {"ready_for_review": 3}
    assert set(ids.json()["ids"]) == expected
    # What the queue is worth: the money of exactly those three rows, per
    # currency, and none of the four the queue leaves out (100.00 USD each).
    assert counts.json()["total"] == listed.json()["total"] == 3
    assert counts.json()["totals"] == [
        {"currency": "EUR", "amount": "75.00", "count": 1},
        {"currency": "USD", "amount": "4310.00", "count": 2},
    ]
    # Each approver's own queue: the CFO's holds the two rows that name them.
    async with realdb.client(key="a", role="cfo") as c:
        theirs = (await c.get("/api/invoices/counts", params=params)).json()
    assert theirs["total"] == 2
    assert theirs["totals"] == [{"currency": "USD", "amount": "200.00", "count": 2}]


@pytest.mark.asyncio
async def test_awaiting_my_decision_is_empty_for_a_user_who_cannot_approve(realdb):
    mk = realdb.sessionmaker("a")
    info = realdb.info("a")
    await _add_routed(
        mk,
        info.org_id,
        number="Q-CLERK",
        config={"approver_strategy": "manual"},
        assigned_to_id=info.users["ap_clerk"],
    )
    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.get("/api/invoices", params={"awaiting_my_decision": "true"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["total"] == 0
    # No queue, so nothing to total: a well-formed zero, not the tenant's book.
    async with realdb.client(key="a", role="ap_clerk") as c:
        counts = await c.get("/api/invoices/counts", params={"awaiting_my_decision": "true"})
    assert counts.json() == {"counts": {}, "total": 0, "totals": []}
