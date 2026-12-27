"""Editing a recurring template: whose vendor it may name, what two writes at
once may do to it, and which period a schedule edit may not lose
(decisions §1017). Real Postgres.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import date

import pytest

from app.models.entity import Entity
from app.models.recurring_invoice import STATUS_ENDED, RecurringInvoiceTemplate
from app.models.vendor import Vendor
from app.services import recurring_invoices as svc
from tests.test_recurring_invoices import (
    _add_vendor,
    _await_blocked_statement,
    _create_body,
    _invoices_for,
    _pin_today,
    _reload,
)

# --------------------------------------------------------------------------- #
# The vendor link
# --------------------------------------------------------------------------- #


async def _entity_with_vendor(realdb) -> tuple[uuid.UUID, uuid.UUID]:
    """A second subsidiary and a vendor that belongs to it."""
    org_id = realdb.info("a").org_id
    tag = uuid.uuid4().hex[:6]
    async with realdb.sessionmaker("a")() as s:
        entity = Entity(organization_id=org_id, name=f"Sub {tag}", slug=f"sub-{tag}")
        s.add(entity)
        await s.flush()
        vendor = Vendor(organization_id=org_id, name=f"Sub vendor {tag}", entity_id=entity.id)
        s.add(vendor)
        await s.commit()
        return entity.id, vendor.id


async def test_a_template_cannot_name_another_entitys_vendor(realdb):
    mk = realdb.sessionmaker("a")
    entity_id, foreign_vendor = await _entity_with_vendor(realdb)
    own_vendor = await _add_vendor(mk, realdb.info("a").org_id)

    async with realdb.client(key="a", role="ap_manager") as c:
        # No selector: the template lands in the default entity.
        refused = await c.post("/api/recurring", json=_create_body(vendor_id=str(foreign_vendor)))
        assert refused.status_code == 404, refused.text

        created = await c.post("/api/recurring", json=_create_body(vendor_id=own_vendor))
        assert created.status_code == 201, created.text
        tid = created.json()["id"]
        moved = await c.patch(f"/api/recurring/{tid}", json={"vendor_id": str(foreign_vendor)})
        assert moved.status_code == 404, moved.text

        # Its own entity may use it.
        ok = await c.post(
            "/api/recurring",
            json=_create_body(vendor_id=str(foreign_vendor), gl_account=None),
            headers={"X-Entity-ID": str(entity_id)},
        )
        assert ok.status_code == 201, ok.text
        assert ok.json()["entity_id"] == str(entity_id)

    template = await _reload(mk, uuid.UUID(tid))
    assert str(template.vendor_id) == own_vendor
    assert template.vendor_name == "Acme Towers"


async def test_a_template_already_naming_a_foreign_vendor_stays_editable(realdb):
    """The form re-sends every field, so an unchanged vendor is not judged."""
    mk = realdb.sessionmaker("a")
    _entity_id, foreign_vendor = await _entity_with_vendor(realdb)
    async with realdb.client(key="a", role="ap_manager") as c:
        tid = (await c.post("/api/recurring", json=_create_body())).json()["id"]
        async with mk() as s:
            t = await s.get(RecurringInvoiceTemplate, uuid.UUID(tid))
            t.vendor_id = foreign_vendor
            await s.commit()
        resp = await c.patch(
            f"/api/recurring/{tid}",
            json={"vendor_id": str(foreign_vendor), "notes": "checked"},
        )
    assert resp.status_code == 200, resp.text


@pytest.mark.parametrize(("vendor_id", "expected"), [(str(uuid.uuid4()), 404), ("not-a-uuid", 400)])
async def test_an_unusable_vendor_id_is_refused_not_a_500(realdb, vendor_id, expected):
    async with realdb.client(key="a", role="ap_manager") as c:
        created = await c.post("/api/recurring", json=_create_body(vendor_id=vendor_id))
        assert created.status_code == expected, created.text
        tid = (await c.post("/api/recurring", json=_create_body())).json()["id"]
        patched = await c.patch(f"/api/recurring/{tid}", json={"vendor_id": vendor_id})
        assert patched.status_code == expected, patched.text


# --------------------------------------------------------------------------- #
# Two writes at once
# --------------------------------------------------------------------------- #


async def _race(mk, tid, first_write, request):
    """Run ``request()`` while ``first_write(session, template)`` is done but
    uncommitted, let it queue on the row, commit, and return its response."""
    task = None
    first = mk()
    try:
        template = await first.get(RecurringInvoiceTemplate, tid, with_for_update=True)
        await first_write(first, template)
        await first.flush()
        task = asyncio.create_task(request())
        assert await _await_blocked_statement(mk) is not None
        await first.commit()
        return await asyncio.wait_for(task, timeout=30)
    finally:
        await first.close()
        if task is not None and not task.done():
            task.cancel()


async def test_two_editors_at_once_are_both_implicated(realdb):
    """`material_editor_ids` is what keeps an editor from approving what the
    template raises. Each PATCH wrote the whole list from its own unlocked
    read, so the later one erased the earlier editor."""
    mk = realdb.sessionmaker("a")
    other_editor = uuid.uuid4()
    async with realdb.client(key="a", role="ap_manager") as c:
        tid = uuid.UUID((await c.post("/api/recurring", json=_create_body())).json()["id"])

        async def other_edit(_s, template):
            template.cost_center = "CC-9"
            svc.record_material_editor(template, other_editor)

        resp = await _race(
            mk, tid, other_edit, lambda: c.patch(f"/api/recurring/{tid}", json={"amount": 7000})
        )
    assert resp.status_code == 200, resp.text
    editors = (await _reload(mk, tid)).material_editor_ids
    assert str(other_editor) in editors
    assert len(editors) == 2


async def test_a_pause_cannot_revive_a_template_ended_meanwhile(realdb):
    """`ended` is terminal. A pause that had read `active` wrote `paused` over
    it, and a paused template can be resumed."""
    mk = realdb.sessionmaker("a")
    async with realdb.client(key="a", role="ap_manager") as c:
        tid = uuid.UUID((await c.post("/api/recurring", json=_create_body())).json()["id"])

        async def end(_s, template):
            template.status = STATUS_ENDED
            template.next_run_on = None

        resp = await _race(mk, tid, end, lambda: c.post(f"/api/recurring/{tid}/pause"))
    assert resp.status_code == 409, resp.text
    assert (await _reload(mk, tid)).status == STATUS_ENDED


async def test_a_delete_racing_a_generation_answers_409(realdb):
    """It counted no invoices, then hit the foreign key: a 500."""
    mk = realdb.sessionmaker("a")
    vendor_id = await _add_vendor(mk, realdb.info("a").org_id)
    async with realdb.client(key="a", role="ap_manager") as c:
        tid = uuid.UUID(
            (await c.post("/api/recurring", json=_create_body(vendor_id=vendor_id))).json()["id"]
        )

        async def generate(s, template):
            assert await svc.generate_one(s, template, run_on=template.next_run_on) is not None

        resp = await _race(mk, tid, generate, lambda: c.delete(f"/api/recurring/{tid}"))
    assert resp.status_code == 409, resp.text
    assert len(await _invoices_for(mk, tid)) == 1


# --------------------------------------------------------------------------- #
# A schedule edit keeps the owed period
# --------------------------------------------------------------------------- #


def test_period_start_for():
    day = date(2028, 5, 31)
    assert svc.period_start_for("monthly", day) == date(2028, 5, 1)
    assert svc.period_start_for("quarterly", day) == date(2028, 4, 1)
    assert svc.period_start_for("quarterly", date(2028, 12, 1)) == date(2028, 10, 1)
    assert svc.period_start_for("annual", day) == date(2028, 1, 1)


async def _edit(realdb, *, today, create, patch_body, cursor=None, raised=None) -> dict:
    mk = realdb.sessionmaker("a")
    vendor_id = await _add_vendor(mk, realdb.info("a").org_id)
    with _pin_today(today):
        async with realdb.client(key="a", role="ap_manager") as c:
            created = await c.post(
                "/api/recurring", json=_create_body(vendor_id=vendor_id, **create)
            )
            assert created.status_code == 201, created.text
            tid = created.json()["id"]
            async with mk() as s:
                t = await s.get(RecurringInvoiceTemplate, uuid.UUID(tid))
                if cursor:
                    t.next_run_on = cursor
                t.last_period_key = raised
                await s.commit()
            resp = await c.patch(f"/api/recurring/{tid}", json=patch_body)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def test_moving_the_run_day_back_past_today_still_raises_this_period(realdb):
    """Due on the 15th, moved to the 5th on the 10th: the cursor went to next
    month and this month's rent was never raised."""
    body = await _edit(
        realdb,
        today=date(2026, 6, 10),
        create={"start_date": "2026-01-15", "day_of_period": 15},
        cursor=date(2026, 6, 15),
        raised="2026-05",
        patch_body={"day_of_period": 5},
    )
    assert body["next_run_on"] == "2026-06-05"

    mk = realdb.sessionmaker("a")
    await svc._sweep_tenant(realdb.info("a").db_name, date(2026, 6, 10))
    assert [i.recurring_period_key for i in await _invoices_for(mk, body["id"])] == ["2026-06"]
    assert (await _reload(mk, uuid.UUID(body["id"]))).next_run_on == date(2026, 7, 5)


async def test_a_schedule_edit_keeps_the_backlog(realdb):
    body = await _edit(
        realdb,
        today=date(2026, 6, 10),
        create={"start_date": "2026-03-01"},
        patch_body={"day_of_period": 5},
    )
    assert body["next_run_on"] == "2026-03-05"


async def test_an_annual_anchor_moved_back_keeps_the_year(realdb):
    body = await _edit(
        realdb,
        today=date(2026, 3, 10),
        create={"start_date": "2025-06-01", "cadence": "annual"},
        cursor=date(2026, 6, 1),
        raised="2025",
        patch_body={"start_date": "2025-02-01"},
    )
    assert body["next_run_on"] == "2026-02-01"


async def test_a_period_already_raised_is_not_offered_again(realdb):
    body = await _edit(
        realdb,
        today=date(2026, 6, 10),
        create={"start_date": "2026-01-01"},
        cursor=date(2026, 7, 1),
        raised="2026-06",
        patch_body={"day_of_period": 15},
    )
    assert body["next_run_on"] == "2026-07-15"


async def test_a_new_cadence_starts_from_today(realdb):
    """Quarterly to monthly must not raise the quarter's earlier months."""
    body = await _edit(
        realdb,
        today=date(2026, 5, 10),
        create={"start_date": "2026-02-15", "day_of_period": 15, "cadence": "quarterly"},
        cursor=date(2026, 5, 15),
        raised="2026-Q1",
        patch_body={"cadence": "monthly"},
    )
    assert body["next_run_on"] == "2026-05-15"
