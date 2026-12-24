# ruff: noqa: F811 -- shared fixtures imported from the membership test files
"""A person whose membership a workspace ends leaves its scheduled reports
(``docs/decisions.md`` §947), whichever door ended it, and the removal survives
a report being sent, a crash and a repeat."""

from __future__ import annotations

import ast
import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import delete, select, update

from app.models.audit_outbox import AuditOutbox
from app.models.membership import Membership
from app.models.scheduled_report import ScheduledReport
from app.models.user import User
from app.services import audit_outbox, report_leavers
from app.services.post_commit import drain_post_commit
from tests.set_password_mail import capture_outbox
from tests.test_audit_outbox import _staff_joins_b
from tests.test_membership_invitations import (  # noqa: F401 — fixtures
    _b_child_of_a,
    _scim_client,
    _scim_token,
    cleanup,
    links,
)
from tests.test_membership_sessions import (  # noqa: F401
    PASSWORD,
    _client_with,
    _sign_in,
    session_redis,
)
from tests.test_privacy_remaining_data import (  # noqa: F401
    _recipient_audits,
    _schedule,
    _schedule_row,
    no_wait,
)
from tests.test_privacy_two_workspaces import _erase_in, bookkeeper, sole_twin  # noqa: F401

APP = Path(__file__).resolve().parents[1] / "app"
STAYS = "outside@accountant.test"


@pytest.fixture
async def outbox_clean(realdb):
    yield
    await drain_post_commit()
    async with realdb.control_sessionmaker()() as s:
        await s.execute(delete(AuditOutbox).where(AuditOutbox.action == report_leavers.ACTION))
        await s.commit()


async def _owed(realdb, user_id) -> list[AuditOutbox]:
    async with realdb.control_sessionmaker()() as s:
        return list(
            (
                await s.execute(
                    select(AuditOutbox).where(
                        AuditOutbox.action == report_leavers.ACTION,
                        AuditOutbox.entity_id == user_id,
                    )
                )
            ).scalars()
        )


async def _owe(realdb, user_id, addresses: list[str]) -> uuid.UUID:
    """A removal ``a`` still owes, as an ending whose delivery failed left it."""
    row_id = uuid.uuid4()
    async with realdb.control_sessionmaker()() as s:
        s.add(
            AuditOutbox(
                id=row_id,
                organization_id=realdb.info("a").org_id,
                action=report_leavers.ACTION,
                entity_type="user",
                entity_id=user_id,
                details={"addresses": addresses},
            )
        )
        await s.commit()
    return row_id


async def _recipients(realdb, key: str, schedule_id) -> list[str]:
    return (await _schedule_row(realdb, key, schedule_id)).recipients


# ---------------------------------------------------------------------------
# Every door
# ---------------------------------------------------------------------------


async def _by_admin(realdb, method, url, body=None):
    async with realdb.client(key="a", role="admin") as c:
        return await c.request(method, url, json=body)


async def _by_scim(realdb, f, method, body=None):
    async with _scim_client(realdb, await _scim_token(realdb, "a")) as c:
        return await c.request(method, f"/api/scim/v2/Users/{f['user_id']}", json=body)


async def _leave(realdb, f):
    async with _client_with(realdb, "a", await _sign_in(realdb, "a", f)) as c:
        return await c.post("/api/auth/memberships/leave", json={"step_up": {"password": PASSWORD}})


DOORS = {
    "deactivate": lambda r, f: _by_admin(
        r, "PATCH", f"/api/admin/users/{f['user_id']}", {"is_active": False}
    ),
    "remove": lambda r, f: _by_admin(r, "DELETE", f"/api/admin/users/{f['user_id']}"),
    "bulk-remove": lambda r, f: _by_admin(
        r, "POST", "/api/admin/users/bulk-delete", {"user_ids": [str(f["user_id"])]}
    ),
    "scim-patch": lambda r, f: _by_scim(
        r, f, "PATCH", {"Operations": [{"op": "replace", "path": "active", "value": False}]}
    ),
    "scim-put": lambda r, f: _by_scim(
        r,
        f,
        "PUT",
        {
            "userName": f["email"],
            "name": {"givenName": "New", "familyName": "Name"},
            "emails": [{"value": f["email"], "primary": True}],
            "active": False,
        },
    ),
    "scim-delete": lambda r, f: _by_scim(r, f, "DELETE"),
    "leave": _leave,
}

#: A person's only workspace cannot be left (`membership_leave_only_workspace`).
CASES = [
    (door, who) for door in DOORS for who in ("shared", "sole") if (door, who) != ("leave", "sole")
]


@pytest.mark.parametrize(("door", "who"), CASES)
async def test_every_door_takes_the_person_off_this_workspaces_reports(
    realdb, bookkeeper, sole_twin, session_redis, outbox_clean, door, who
):
    f = bookkeeper if who == "shared" else sole_twin
    email = f["email"]
    listed = await _schedule(realdb, "a", [f" {email.upper()} ", STAYS])
    alone = await _schedule(realdb, "a", [email])
    elsewhere = await _schedule(realdb, "b", [email])

    resp = await DOORS[door](realdb, f)
    assert resp.status_code in (200, 204), resp.text
    if door == "bulk-remove":
        assert resp.json()["deleted"] == [str(f["user_id"])], resp.text
    await drain_post_commit()

    assert await _recipients(realdb, "a", listed) == [STAYS]
    emptied = await _schedule_row(realdb, "a", alone)
    # Paused: it neither fails every run nor passes for a working report.
    assert (emptied.recipients, emptied.enabled) == ([], False)
    assert await _recipients(realdb, "b", elsewhere) == [email]
    (row,) = await _recipient_audits(realdb, "a", listed)
    assert row.details["reason"] == report_leavers.REASON
    assert row.details["user_id"] == str(f["user_id"])
    assert row.details["name"] == "Weekly register"
    assert email.lower() not in str(row.details).lower()
    # Acted on, and the queue keeps no copy of the address.
    owed = await _owed(realdb, f["user_id"])
    assert owed and all(o.delivered_at and o.details == {} for o in owed)


@pytest.mark.parametrize("door", ["offboard", "detach"])
async def test_a_partners_leaver_goes_off_the_clients_reports(
    realdb, monkeypatch, links, session_redis, cleanup, outbox_clean, door
):
    sent = capture_outbox(monkeypatch)
    b = realdb.info("b")
    async with _b_child_of_a(realdb, provisioned=True):
        staffer = await _staff_joins_b(realdb, sent)
        email = realdb.email("a", "ap_clerk")
        client = await _schedule(realdb, "b", [email, STAYS])
        partner = await _schedule(realdb, "a", [email])
        async with realdb.client(key="a", role="admin") as c:
            if door == "offboard":
                r = await c.patch(f"/api/admin/users/{staffer}", json={"is_active": False})
            else:
                r = await c.delete(f"/api/partner/children/{b.org_id}")
        assert r.status_code == 200, r.text
        await drain_post_commit()

        assert await _recipients(realdb, "b", client) == [STAYS]
        # A detach ends the client membership only.
        assert await _recipients(realdb, "a", partner) == ([] if door == "offboard" else [email])


# ---------------------------------------------------------------------------
# What the removal survives
# ---------------------------------------------------------------------------


async def test_ending_access_does_not_wait_for_a_report_being_sent(
    realdb, sole_twin, session_redis, outbox_clean, no_wait, caplog
):
    """The account is deleted, so the queued row is the only copy of the
    address, and the sweep finishes the job."""
    f = sole_twin
    sending = await _schedule(realdb, "a", [f["email"], STAYS])
    with caplog.at_level(logging.INFO):
        async with realdb.sessionmaker("a")() as sender:
            await sender.get(ScheduledReport, sending, with_for_update=True)
            gone = await asyncio.wait_for(DOORS["remove"](realdb, f), 20)
            assert gone.status_code == 204, gone.text
            await drain_post_commit()
            await sender.rollback()
    assert await _recipients(realdb, "a", sending) == [f["email"], STAYS]
    (owed,) = await _owed(realdb, f["user_id"])
    assert (owed.delivered_at, owed.last_error_kind) == (None, "ReportBeingSent")
    # An ordinary wait pages nobody, and no log line names the person.
    assert not [
        r
        for r in caplog.records
        if r.levelno >= logging.ERROR and audit_outbox.ALERT_ENQUEUED in r.getMessage()
    ]
    assert f["email"].lower() not in " ".join(
        r.getMessage() for r in caplog.records if r.name.startswith("app.")
    )

    await audit_outbox.drain_once(now=datetime.now(UTC) + timedelta(hours=2))
    assert await _recipients(realdb, "a", sending) == [STAYS]


async def test_a_repeat_leaves_an_address_an_admin_put_back(
    realdb, sole_twin, session_redis, outbox_clean
):
    f = sole_twin
    schedule_id = await _schedule(realdb, "a", [f["email"], STAYS])
    assert (await DOORS["deactivate"](realdb, f)).status_code == 200
    await drain_post_commit()
    assert await _recipients(realdb, "a", schedule_id) == [STAYS]
    put_back = await _by_admin(
        realdb,
        "PATCH",
        f"/api/analytics/scheduled-reports/{schedule_id}",
        {"recipients": [f["email"], STAYS]},
    )
    assert put_back.status_code == 200, put_back.text

    # The crash between the tenant's commit and the stamp.
    (row,) = await _owed(realdb, f["user_id"])
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(AuditOutbox)
            .where(AuditOutbox.id == row.id)
            .values(delivered_at=None, details={"addresses": [f["email"]]})
        )
        await s.commit()
    await audit_outbox.deliver_now([row.id])

    assert await _recipients(realdb, "a", schedule_id) == [f["email"], STAYS]
    (row,) = await _owed(realdb, f["user_id"])
    assert row.delivered_at is not None and row.details == {}


async def test_switching_the_membership_back_on_does_not_put_the_address_back(
    realdb, sole_twin, session_redis, outbox_clean
):
    f = sole_twin
    schedule_id = await _schedule(realdb, "a", [f["email"], STAYS])
    url = f"/api/admin/users/{f['user_id']}"
    assert (await _by_admin(realdb, "PATCH", url, {"is_active": False})).status_code == 200
    await drain_post_commit()
    assert (await _by_admin(realdb, "PATCH", url, {"is_active": True})).status_code == 200
    await drain_post_commit()
    assert await _recipients(realdb, "a", schedule_id) == [STAYS]
    # The trail says which report they were on.
    assert len(await _recipient_audits(realdb, "a", schedule_id)) == 1


async def test_an_address_a_member_in_force_has_stays(realdb, sole_twin, outbox_clean):
    """Back in force, or a shared mailbox handed on, before the row was acted on."""
    holder = realdb.email("a", "cfo")
    schedule_id = await _schedule(realdb, "a", [holder])
    row_id = await _owe(realdb, sole_twin["user_id"], [holder.lower()])
    await audit_outbox.deliver_now([row_id])
    assert await _recipients(realdb, "a", schedule_id) == [holder]


async def test_an_ending_that_rolls_back_changes_nothing(realdb, sole_twin, outbox_clean):
    f = sole_twin
    schedule_id = await _schedule(realdb, "a", [f["email"]])
    async with realdb.control_sessionmaker()() as s:
        membership = await s.get(Membership, f["membership_a"])
        membership.is_active = False
        await s.flush()
        await s.rollback()
    await drain_post_commit()
    assert await _recipients(realdb, "a", schedule_id) == [f["email"]]
    assert await _owed(realdb, f["user_id"]) == []


async def test_a_rename_in_the_same_write_does_not_hide_the_address(
    realdb, sole_twin, outbox_clean
):
    """An identity provider can rename and deactivate in one request."""
    f = sole_twin
    schedule_id = await _schedule(realdb, "a", [f["email"], STAYS])
    async with realdb.control_sessionmaker()() as s:
        membership = await s.get(Membership, f["membership_a"])
        user = await s.get(User, f["user_id"])
        membership.is_active = False
        user.email = f"renamed-{uuid.uuid4().hex}@bookkeeping.test"
        await s.commit()
    await drain_post_commit()
    assert await _recipients(realdb, "a", schedule_id) == [STAYS]


@pytest.mark.parametrize("who", ["shared", "sole"])
async def test_an_erasure_queues_nothing_and_takes_what_was_still_owed(
    realdb, bookkeeper, sole_twin, session_redis, outbox_clean, who
):
    f = bookkeeper if who == "shared" else sole_twin
    former = f"former-{uuid.uuid4().hex}@bookkeeping.test"
    schedule_id = await _schedule(realdb, "a", [f["email"], former, STAYS])
    await _owe(realdb, f["user_id"], [former])
    resp = await _erase_in(realdb, "a", f["email"])
    assert resp.status_code == 200, resp.text
    await drain_post_commit()
    assert await _recipients(realdb, "a", schedule_id) == [STAYS]
    assert await _owed(realdb, f["user_id"]) == []


# ---------------------------------------------------------------------------
# No other way to end one
# ---------------------------------------------------------------------------

#: Statements the flush hook cannot see. The first calls `owe` itself; the
#: others delete a whole workspace, or undo one that was never finished.
_CORE_ENDINGS = {
    ("services/memberships.py", "delete"),
    ("services/tenant_provisioning.py", "delete"),
    ("services/tenant_deletion.py", "raw"),
}


def _core_endings(source: str) -> set[str]:
    """How ``source`` ends a membership without the ORM: a Core ``delete`` of
    memberships or accounts, an ``update`` setting ``is_active``, or raw SQL."""
    found = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            sql = " ".join(node.value.lower().split())
            if sql.startswith(("delete from memberships", "delete from users")) or (
                sql.startswith(("update memberships", "update users")) and "is_active" in sql
            ):
                found.add("raw")
        if not isinstance(node, ast.Call):
            continue
        text = ast.unparse(node)
        for model in ("Membership", "User"):
            if text.startswith(
                (f"delete({model})", f"sa_delete({model})", f"{model}.__table__.delete(")
            ):
                found.add("delete")
            if text.startswith(
                (f"update({model})", f"sa_update({model})", f"{model}.__table__.update(")
            ) and any(k.arg == "is_active" for k in node.keywords):
                found.add("update")
    return found


def test_the_scan_sees_each_shape():
    assert _core_endings("delete(Membership).where(x)") == {"delete"}
    assert _core_endings("User.__table__.delete().where(x)") == {"delete"}
    assert _core_endings("update(Membership).where(x).values(is_active=False)") == {"update"}
    assert _core_endings("text('DELETE FROM memberships WHERE a = 1')") == {"raw"}
    assert _core_endings("update(Membership).where(Membership.is_active).values(x=1)") == set()


def test_no_other_statement_ends_a_membership_behind_the_hook():
    found = {
        (str(module.relative_to(APP)), shape)
        for module in APP.rglob("*.py")
        for shape in _core_endings(module.read_text())
    }
    assert found == _CORE_ENDINGS
    assert "run_sync(owe," in (APP / "services/memberships.py").read_text()
