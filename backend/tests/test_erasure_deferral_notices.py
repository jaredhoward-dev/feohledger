# ruff: noqa: F811 -- shared fixtures imported from the open-records tests
"""A person's own erasure, deferred by a workspace's open records, is told to
that workspace's admins, with the date an answer is due (decisions §866).

Pinned: the due date is one calendar month after receipt (end-of-month
clamped); the notice reaches the workspace's admins only, once per deferral,
in each workspace whose records hold it, on that workspace's own database; a
repeat that records nothing tells nobody again; a notice that fails never
fails the person's request; and the privacy history carries the due date on a
deferred erasure only.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.api import account_privacy
from app.models.notification import EVENT_ERASURE_DEFERRED, Notification
from app.services import notification_dispatch
from app.services.erasure_deferral_notices import answer_due
from tests.test_erasure_open_records import (  # noqa: F401
    _deferrals,
    _invoice,
    _own_erase,
    pat,
)
from tests.test_membership_sessions import _sign_in, session_redis  # noqa: F401


@pytest.fixture(autouse=True)
def _notifications_on(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "notifications_enabled", True)


@pytest.mark.parametrize(
    ("received", "due"),
    [
        (date(2026, 1, 15), date(2026, 2, 15)),
        (date(2026, 1, 31), date(2026, 2, 28)),
        (date(2028, 1, 31), date(2028, 2, 29)),
        (date(2026, 3, 31), date(2026, 4, 30)),
        (date(2026, 12, 31), date(2027, 1, 31)),
        (date(2026, 2, 28), date(2026, 3, 28)),
    ],
)
def test_an_answer_is_due_one_calendar_month_after_receipt(received, due):
    assert answer_due(received) == due


def test_a_timestamp_is_read_on_its_utc_date():
    # 23:30 on 31 January in New York is 1 February in UTC.
    late = datetime(2026, 1, 31, 23, 30, tzinfo=timezone(timedelta(hours=-5)))
    assert answer_due(late) == date(2026, 3, 1)
    assert answer_due(datetime(2026, 1, 31, 12, 0, tzinfo=UTC)) == date(2026, 2, 28)


async def _notices(realdb, key: str) -> list[Notification]:
    async with realdb.sessionmaker(key)() as s:
        return list(
            (
                await s.execute(
                    select(Notification).where(Notification.event_type == EVENT_ERASURE_DEFERRED)
                )
            )
            .scalars()
            .all()
        )


async def _admins(org_id: uuid.UUID) -> set[uuid.UUID]:
    from app.api.deps import ROLE_ADMIN

    return set(await notification_dispatch.resolve_role_user_ids(org_id, ROLE_ADMIN))


@pytest.mark.asyncio
async def test_the_workspace_s_admins_are_told_once_with_the_date_an_answer_is_due(
    realdb, pat, session_redis
):
    uid, a = pat["user_id"], realdb.info("a")
    await _invoice(realdb, uploaded_by_id=uid)
    token = await _sign_in(realdb, "a", pat)
    before = {n.id for n in await _notices(realdb, "a")}

    resp = await _own_erase(realdb, token, password=None)
    assert resp.status_code == 409, resp.text
    (deferral,) = await _deferrals(realdb, uid)
    due = answer_due(deferral.created_at)

    sent = [n for n in await _notices(realdb, "a") if n.id not in before]
    admins = await _admins(a.org_id)
    assert a.users["admin"] in admins and uid not in admins
    assert {n.recipient_user_id for n in sent} == admins
    assert len(sent) == len(admins)
    assert all(
        (n.entity_type, n.entity_id) == ("privacy_request", deferral.id) for n in sent
    )
    assert all(due.isoformat() in n.body and "1 open records" in n.body for n in sent)
    # Counts and dates only: nothing that names the person.
    assert all(pat["email"] not in f"{n.title} {n.body}" for n in sent)
    assert all("Pat" not in f"{n.title} {n.body}" for n in sent)

    # Asked again with nothing changed: nothing more recorded, nobody told again.
    again = await _own_erase(realdb, token, password=None)
    assert again.status_code == 409, again.text
    assert len(await _deferrals(realdb, uid)) == 1
    assert {n.id for n in await _notices(realdb, "a") if n.id not in before} == {
        n.id for n in sent
    }

    # The history shows the due date on the deferred erasure.
    async with realdb.client(key="a", role="admin") as c:
        history = (await c.get("/api/privacy/requests")).json()["requests"]
    (row,) = [r for r in history if r["id"] == str(deferral.id)]
    assert row["answer_due"] == due.isoformat()
    assert all(r["answer_due"] is None for r in history if r["status"] != "deferred")


@pytest.mark.asyncio
async def test_each_workspace_holding_it_tells_its_own_admins(realdb, pat):
    """Another workspace's deferral is recorded and announced on that
    workspace's own database, to that workspace's admins only."""
    uid, a, b = pat["user_id"], realdb.info("a"), realdb.info("b")
    before = {k: {n.id for n in await _notices(realdb, k)} for k in ("a", "b")}
    blockers = [
        {"kind": "open_invoices", "count": 2, "slug": a.slug},
        {"kind": "open_expenses", "count": 1, "slug": b.slug},
    ]
    async with realdb.sessionmaker("a")() as tenant_db, realdb.control_sessionmaker()() as ctrl:
        await account_privacy._record_deferrals(
            tenant_db, ctrl, here=(a.org_id, a.slug), user_id=uid, blockers=blockers
        )

    for key, info, body in (
        ("a", a, "2 open records"),
        ("b", b, "1 open records"),
    ):
        sent = [n for n in await _notices(realdb, key) if n.id not in before[key]]
        assert {n.recipient_user_id for n in sent} == await _admins(info.org_id)
        assert len(sent) == len(await _admins(info.org_id))
        assert all(n.organization_id == info.org_id and body in n.body for n in sent)


@pytest.mark.asyncio
async def test_a_notice_that_fails_never_fails_the_request(realdb, pat, session_redis, monkeypatch):
    uid = pat["user_id"]
    await _invoice(realdb, uploaded_by_id=uid)
    token = await _sign_in(realdb, "a", pat)
    before = {n.id for n in await _notices(realdb, "a")}

    async def _down(*_args, **_kwargs):
        raise ConnectionError("control plane unreachable")

    monkeypatch.setattr(notification_dispatch, "resolve_role_user_ids", _down)
    resp = await _own_erase(realdb, token, password=None)

    # The person gets the same answer, and the deferral is on the record.
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "account_erasure_blocked"
    assert len(await _deferrals(realdb, uid)) == 1
    assert [n for n in await _notices(realdb, "a") if n.id not in before] == []
