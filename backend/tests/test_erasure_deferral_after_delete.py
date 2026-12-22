# ruff: noqa: F811 -- shared fixtures imported from the erasure and step-up tests
"""An admin deletes a member whose erasure is deferred (``docs/decisions.md``
§876).

A delete is not an erasure: it takes the account, or only the membership when
other workspaces share it, and leaves this workspace's records of the person.
So the request stays open and the history says why (``subject_removed``); an
admin's retry erases what is left and only then is it closed.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.models.data_subject_request import STATUS_SUPERSEDED, DataSubjectRequest
from app.models.invoice import InvoiceStatus
from app.models.membership import Membership
from app.models.notification import Notification
from app.models.user import User
from app.services import erasure_deferral_sweep, privacy_erasure
from tests.test_erasure_open_records import (  # noqa: F401
    _audit,
    _deferrals,
    _drop,
    _invoice,
    _person,
    _set_status,
    pat,
    session_redis,
)
from tests.test_erasure_override import _deferred, _delete_override, _override
from tests.test_privacy_unmasked_step_up import admin_with_totp  # noqa: F401

pytestmark = pytest.mark.asyncio


@pytest.fixture(params=["sole", "shared"])
async def person(realdb, request):
    f = await _person(realdb, also_in_b=request.param == "shared")
    yield {**f, "sole": request.param == "sole"}
    await _drop(realdb, f["user_id"])


async def _notify(realdb, uid: uuid.UUID) -> None:
    async with realdb.sessionmaker("a")() as s:
        s.add(
            Notification(
                organization_id=realdb.info("a").org_id,
                correlation_id=uuid.uuid4(),
                recipient_user_id=uid,
                event_type="invoice_assigned",
                entity_type="invoice",
                entity_id=uuid.uuid4(),
                title="An invoice needs your approval",
            )
        )
        await s.commit()


async def _notifications(realdb, uid: uuid.UUID) -> int:
    async with realdb.sessionmaker("a")() as s:
        rows = await s.execute(select(Notification.id).where(Notification.recipient_user_id == uid))
        return len(rows.all())


async def _own_deferral(realdb, uid: uuid.UUID) -> uuid.UUID:
    info = realdb.info("a")
    return await privacy_erasure.record_deferred_erasure_in(
        info.db_name,
        organization_id=info.org_id,
        subject_id=uid,
        requested_by=uid,
        holds={"open_invoices": 1},
        note=None,
        requested_by_subject=True,
    )


async def _shown(realdb, request_id: uuid.UUID) -> dict:
    async with realdb.client(key="a", role="admin") as c:
        r = await c.get("/api/privacy/requests")
    assert r.status_code == 200, r.text
    return next(row for row in r.json()["requests"] if row["id"] == str(request_id))


async def _try_again(realdb, uid: uuid.UUID):
    async with realdb.client(key="a", role="admin") as c:
        return await c.post(
            "/api/privacy/erasure",
            json={"subject_type": "user", "identifier": str(uid), "confirm": True},
        )


async def _delete(realdb, uid: uuid.UUID, door: str) -> None:
    if door == "override":
        r = await _delete_override(realdb, uid)
        assert r.status_code == 204, r.text
        return
    async with realdb.client(key="a", role="admin") as c:
        if door == "delete":
            r = await c.delete(f"/api/admin/users/{uid}")
            assert r.status_code == 204, r.text
        else:
            r = await c.post("/api/admin/users/bulk-delete", json={"user_ids": [str(uid)]})
            assert r.json()["deleted"] == [str(uid)], r.text


@pytest.mark.parametrize("door", ["delete", "bulk", "override"])
async def test_a_delete_leaves_the_request_open_until_the_retry_erases_what_is_left(
    realdb, person, admin_with_totp, session_redis, door
):
    uid = person["user_id"]
    invoice_id = await _invoice(realdb, uploaded_by_id=uid)
    deferred = await _deferred(realdb, uid)
    own = await _own_deferral(realdb, uid)
    await _notify(realdb, uid)
    before = await _shown(realdb, deferred.id)
    assert before["subject_removed"] is False
    if door != "override":
        await _set_status(realdb, invoice_id, InvoiceStatus.paid)

    await _delete(realdb, uid, door)

    async with realdb.control_sessionmaker()() as s:
        # A sole member's account goes; a shared one loses this membership.
        assert (await s.get(User, uid) is None) is person["sole"]
        left = await s.execute(
            select(Membership.id).where(
                Membership.user_id == uid, Membership.organization_id == realdb.info("a").org_id
            )
        )
        assert left.first() is None
    # Personal data is still here, so neither request reads as carried out.
    assert await _notifications(realdb, uid) == 1
    assert (await erasure_deferral_sweep.close_answered_deferrals_once()).failures == 0
    assert {d.id for d in await _deferrals(realdb, uid)} == {deferred.id, own}
    for request_id in (deferred.id, own):
        shown = await _shown(realdb, request_id)
        assert (shown["status"], shown["subject_removed"]) == ("deferred", True)
    after = await _shown(realdb, deferred.id)
    # Still owed, on the date it always was.
    assert after["answer_due"] == before["answer_due"]

    retried = await _try_again(realdb, uid)

    assert retried.status_code == 200, retried.text
    assert retried.json()["status"] == "completed"
    assert await _notifications(realdb, uid) == 0
    assert await _deferrals(realdb, uid) == []
    async with realdb.sessionmaker("a")() as s:
        for request_id in (deferred.id, own):
            assert (await s.get(DataSubjectRequest, request_id)).status == STATUS_SUPERSEDED
    assert (await _shown(realdb, deferred.id))["subject_removed"] is False


async def test_with_nothing_left_the_retry_still_answers_the_request(realdb, pat, admin_with_totp):
    uid = pat["user_id"]
    await _invoice(realdb, uploaded_by_id=uid)
    await _deferred(realdb, uid)
    await _delete(realdb, uid, "override")

    retried = await _try_again(realdb, uid)

    assert retried.status_code == 200, retried.text
    assert retried.json()["status"] == "noop"
    assert await _deferrals(realdb, uid) == []


async def test_a_delete_that_fails_changes_nothing(realdb, pat, admin_with_totp, monkeypatch):
    from app.api import admin

    uid = pat["user_id"]
    await _invoice(realdb, uploaded_by_id=uid)
    deferred = await _deferred(realdb, uid)
    before = await _shown(realdb, deferred.id)

    async def _down(**_kwargs):
        raise ConnectionError("the trail cannot be written")

    with monkeypatch.context() as m:
        m.setattr(admin, "record_auth_audit_or_raise", _down)
        r = await _delete_override(realdb, uid)

    assert r.status_code == 503, r.text
    assert await _shown(realdb, deferred.id) == before
    async with realdb.control_sessionmaker()() as s:
        assert await s.get(User, uid) is not None


async def test_an_override_for_a_deleted_member_records_no_override(realdb, pat, admin_with_totp):
    """Nothing holds a former member's erasure, so nothing is proceeded past."""
    uid = pat["user_id"]
    await _invoice(realdb, uploaded_by_id=uid)
    deferred = await _deferred(realdb, uid)
    async with realdb.control_sessionmaker()() as s:
        # Deleted, without spending the step-up code the override needs.
        await s.delete(await s.get(User, uid))
        await s.commit()

    r = await _override(realdb, deferred.id)

    assert r.status_code == 200, r.text
    assert r.json()["override_recorded"] is False
    assert await _deferrals(realdb, uid) == []
    assert await _audit(realdb, "privacy.erasure.override", entity_id=deferred.id) == []


async def test_a_member_switched_off_is_still_held(realdb, pat):
    """An ended membership is still one: the open records do hold it."""
    uid = pat["user_id"]
    await _invoice(realdb, uploaded_by_id=uid)
    deferred = await _deferred(realdb, uid)
    async with realdb.control_sessionmaker()() as s:
        (await s.get(Membership, pat["membership_a"])).is_active = False
        await s.commit()
    assert (await _shown(realdb, deferred.id))["subject_removed"] is False
