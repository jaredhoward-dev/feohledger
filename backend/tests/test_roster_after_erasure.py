# ruff: noqa: F811 -- shared fixtures imported from the two-workspace privacy tests
"""The member list after an erasure answers the same for a shared person and
a sole one (#614 Phase 5, ``docs/decisions.md`` §NEW-G-5).

Erasing a person only this workspace has tombstones the account, which keeps
its membership; erasing one other workspaces share deletes the membership.
A roster that listed the tombstone would tell the admin which happened, that
is, whether the person works elsewhere. So an erased account is listed
nowhere: not in the roster, not in its total, not in a people picker, not in
the access review.
"""

from __future__ import annotations

import pytest

from app.models.user import User
from app.services.memberships import bound_members, list_members, members_query
from tests.test_membership_sessions import session_redis  # noqa: F401
from tests.test_privacy_two_workspaces import (  # noqa: F401
    _erase_in,
    bookkeeper,
    sole_twin,
)

pytestmark = pytest.mark.asyncio


async def _roster(realdb, search: str | None = None) -> dict:
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.get("/api/admin/users", params={"search": search} if search else None)
        assert resp.status_code == 200, resp.text
        return resp.json()


def _ids(body: dict) -> set[str]:
    return {item["id"] for item in body["items"]}


async def test_the_roster_lists_neither_erased_person_and_counts_them_the_same(
    realdb, bookkeeper, sole_twin, session_redis
):
    shared, sole = bookkeeper, sole_twin
    before = await _roster(realdb)
    assert {str(shared["user_id"]), str(sole["user_id"])} <= _ids(before)

    assert (await _erase_in(realdb, "a", shared["email"])).status_code == 200
    after_shared = await _roster(realdb)
    assert (await _erase_in(realdb, "a", sole["email"])).status_code == 200
    after_both = await _roster(realdb)

    # Each erasure takes exactly one row and one off the total.
    assert after_shared["total"] == before["total"] - 1
    assert after_both["total"] == before["total"] - 2
    assert str(shared["user_id"]) not in _ids(after_shared)
    assert not {str(shared["user_id"]), str(sole["user_id"])} & _ids(after_both)
    rendered = str(after_both)
    assert "redacted" not in rendered
    assert "Bea Bookkeeper" not in rendered

    # Searching for either, by the name they had or by the tombstone, finds
    # nothing in both cases.
    for term in ("Bea Bookkeeper", "redacted", "erased+"):
        found = await _roster(realdb, term)
        assert found["total"] == 0 and found["items"] == [], term


async def test_the_roster_query_itself_leaves_tombstones_out(
    realdb, bookkeeper, sole_twin, session_redis
):
    """``members_query`` is the one roster query: pickers, the access review,
    notifications and SCIM's list are built on it."""
    org_id = realdb.info("a").org_id
    for f in (bookkeeper, sole_twin):
        assert (await _erase_in(realdb, "a", f["email"])).status_code == 200
    gone = {bookkeeper["user_id"], sole_twin["user_id"]}
    async with realdb.control_sessionmaker()() as s:
        everyone = await bound_members(s, members_query(org_id, active_only=False))
        active = await list_members(s, org_id)
        # The tombstoned account still exists, with its membership: it is the
        # query that leaves it out, so the audit trail can still resolve it.
        assert (await s.get(User, sole_twin["user_id"])).email.endswith("@redacted.invalid")
    assert not gone & {u.id for u in everyone}
    assert not gone & {u.id for u in active}
    assert everyone, "the workspace's other members are still listed"


async def test_the_access_review_and_the_assignee_picker_list_neither(
    realdb, bookkeeper, sole_twin, session_redis
):
    for f in (bookkeeper, sole_twin):
        assert (await _erase_in(realdb, "a", f["email"])).status_code == 200
    async with realdb.client(key="a", role="admin") as c:
        review = await c.get("/api/access-reviews")
        reviewers = await c.get("/api/invoices/assignable-reviewers")
        mentions = await c.get("/api/invoices/chat/mentionable-users")
    for resp in (review, reviewers, mentions):
        assert resp.status_code == 200, resp.text
        for f in (bookkeeper, sole_twin):
            assert str(f["user_id"]) not in resp.text
        assert "redacted" not in resp.text


async def test_an_erased_person_cannot_be_reached_by_id_either(
    realdb, bookkeeper, sole_twin, session_redis
):
    """The ids stay readable in the audit trail. Acting on one answers the
    same for both people, so the answer does not say which kind of erasure
    it was, and a tombstone cannot be switched back on or given roles."""
    for f in (bookkeeper, sole_twin):
        assert (await _erase_in(realdb, "a", f["email"])).status_code == 200
    answers = []
    async with realdb.client(key="a", role="admin") as c:
        for f in (bookkeeper, sole_twin):
            uid = f["user_id"]
            answers.append(
                [
                    (r.status_code, r.json())
                    for r in (
                        await c.patch(f"/api/admin/users/{uid}", json={"is_active": True}),
                        await c.patch(f"/api/admin/users/{uid}", json={"role_names": ["admin"]}),
                        await c.post(f"/api/admin/users/{uid}/reset-password"),
                        await c.delete(f"/api/admin/users/{uid}"),
                    )
                ]
            )
    assert answers[0] == answers[1]
    assert {status for status, _ in answers[0]} == {404}
    async with realdb.control_sessionmaker()() as s:
        tombstone = await s.get(User, sole_twin["user_id"])
        assert tombstone.is_active is False
        assert tombstone.email.endswith("@redacted.invalid")


async def test_a_live_member_with_a_tombstone_shaped_address_stays_listed(realdb, sole_twin):
    """The address alone does not make an account erased: an admin or an IdP
    can set an address, and a member who can still act must not drop off the
    roster and the access review."""
    f = sole_twin
    async with realdb.control_sessionmaker()() as s:
        (await s.get(User, f["user_id"])).email = f"erased+{f['user_id']}@redacted.invalid"
        await s.commit()
    roster = await _roster(realdb)
    assert str(f["user_id"]) in _ids(roster)
    async with realdb.client(key="a", role="admin") as c:
        review = (await c.get("/api/access-reviews")).json()
    assert str(f["user_id"]) in {u["user_id"] for u in review["users"]}
