# ruff: noqa: F811 -- shared fixtures imported from the two-workspace privacy tests
"""The member list after an erasure answers the same for a shared person and
a sole one (#614 Phase 5, ``docs/decisions.md`` §738).

Erasing a person only this workspace has tombstones the account, which keeps
its membership; erasing one other workspaces share deletes the membership.
A roster that listed the tombstone would tell the admin which happened, that
is, whether the person works elsewhere. So an erased account is listed
nowhere: not in the roster, not in its total, not in a people picker, not in
the access review.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select, update

from app.models.membership import Membership
from app.models.user import User, UserRole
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


@pytest.mark.plan("scale")
async def test_the_identity_provider_cannot_reach_an_erased_person_by_id_either(
    realdb, bookkeeper, sole_twin, session_redis
):
    """SCIM's by-id routes resolve the member through the same lookup
    (``load_listed_member``): an erased account is the IdP's 404, the same
    for a shared person and a sole one, and nothing is written to it."""
    from types import SimpleNamespace

    from fastapi import HTTPException

    from app.api import scim
    from app.models.organization import Organization
    from app.schemas.scim import SCIMPatchOp, SCIMPatchRequest, SCIMUserCreate

    for f in (bookkeeper, sole_twin):
        assert (await _erase_in(realdb, "a", f["email"])).status_code == 200
    request = SimpleNamespace(base_url="http://testserver/")
    answers = []
    for f in (bookkeeper, sole_twin):
        uid = f["user_id"]
        calls = (
            lambda org, s, uid=uid: scim.get_user(uid, request, org, s),
            lambda org, s, uid=uid: scim.patch_user(
                uid,
                SCIMPatchRequest(Operations=[SCIMPatchOp(op="replace", path="active", value=True)]),
                request,
                org,
                s,
            ),
            lambda org, s, uid=uid: scim.replace_user(
                uid,
                SCIMUserCreate(userName=f"revived-{uuid.uuid4().hex[:6]}@example.test"),
                request,
                org,
                s,
            ),
            lambda org, s, uid=uid: scim.delete_user(uid, org, s),
        )
        per_person = []
        for call in calls:
            async with realdb.control_sessionmaker()() as s:
                org = await s.get(Organization, realdb.info("a").org_id)
                with pytest.raises(HTTPException) as exc:
                    await call(org, s)
                await s.rollback()
            detail = dict(exc.value.detail)
            detail["detail"] = detail["detail"].replace(str(uid), "<id>")
            per_person.append((exc.value.status_code, detail))
        answers.append(per_person)
    assert answers[0] == answers[1]
    assert {status for status, _ in answers[0]} == {404}
    async with realdb.control_sessionmaker()() as s:
        # The sole person's tombstone was neither switched back on nor renamed.
        tombstone = await s.get(User, sole_twin["user_id"])
        assert tombstone.is_active is False
        assert tombstone.email.endswith("@redacted.invalid")
        # The shared person's account is b's too, and a's IdP joined it to
        # nothing: no membership in a came back.
        shared = await s.get(User, bookkeeper["user_id"])
        assert shared.email == bookkeeper["email"]
        assert (
            await s.execute(
                select(func.count())
                .select_from(Membership)
                .where(
                    Membership.user_id == bookkeeper["user_id"],
                    Membership.organization_id == realdb.info("a").org_id,
                )
            )
        ).scalar_one() == 0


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


async def test_the_erasure_stamps_erased_at_and_nothing_else_does(
    realdb, bookkeeper, sole_twin, session_redis
):
    """``users.erased_at`` is the mark every reader keys on (decisions §829):
    the account erasure sets it, and a membership-only erasure (the shared
    person) leaves the account unmarked, as it leaves it untouched."""
    for f in (bookkeeper, sole_twin):
        assert (await _erase_in(realdb, "a", f["email"])).status_code == 200
    async with realdb.control_sessionmaker()() as s:
        sole = await s.get(User, sole_twin["user_id"])
        shared = await s.get(User, bookkeeper["user_id"])
        assert sole.erased_at is not None and sole.erased_at.tzinfo is not None
        assert shared.erased_at is None
        stamped = sole.erased_at
    # A re-run is the idempotent no-op and does not move the stamp.
    rerun = await _erase_in(realdb, "a", str(sole_twin["user_id"]))
    assert rerun.status_code == 200, rerun.text
    assert rerun.json()["status"] == "noop"
    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(User, sole_twin["user_id"])).erased_at == stamped


async def _switch_off_with_tombstone_shape(realdb, f) -> None:
    """The old rule's two marks, written straight to the row: a tombstone-
    shaped address and the account switched off, with no erasure."""
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(User)
            .where(User.id == f["user_id"])
            .values(email=f"erased+{f['user_id']}@redacted.invalid", is_active=False)
        )
        await s.commit()


async def test_a_switched_off_member_with_a_tombstone_shaped_address_stays_listed(
    realdb, sole_twin, session_redis
):
    """Until §829 these two marks WERE "erased", so such an account vanished
    from the roster, the access review and the by-id routes. Only
    ``erased_at`` hides an account now."""
    f = sole_twin
    await _switch_off_with_tombstone_shape(realdb, f)
    roster = await _roster(realdb)
    assert str(f["user_id"]) in _ids(roster)
    org_id = realdb.info("a").org_id
    async with realdb.control_sessionmaker()() as s:
        everyone = await bound_members(s, members_query(org_id, active_only=False))
        assert f["user_id"] in {u.id for u in everyone}
    async with realdb.client(key="a", role="admin") as c:
        review = await c.get("/api/access-reviews")
        assert review.status_code == 200, review.text
        assert str(f["user_id"]) in {u["user_id"] for u in review.json()["users"]}
        # Reachable by id: the admin can switch the account back on.
        revived = await c.patch(f"/api/admin/users/{f['user_id']}", json={"is_active": True})
        assert revived.status_code == 200, revived.text


@pytest.mark.plan("scale")
async def test_the_identity_provider_still_reaches_a_switched_off_tombstone_shape(
    realdb, sole_twin, session_redis
):
    """SCIM's list and by-id lookup key on ``erased_at`` too (§829)."""
    from types import SimpleNamespace

    from app.api import scim
    from app.models.organization import Organization

    f = sole_twin
    await _switch_off_with_tombstone_shape(realdb, f)
    request = SimpleNamespace(base_url="http://testserver/")
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, realdb.info("a").org_id)
        found = await scim.get_user(f["user_id"], request, org, s)
        listed = await scim.list_users(
            request=request, filter=None, startIndex=1, count=500, org=org, db=s
        )
    assert found.id == str(f["user_id"])
    assert str(f["user_id"]) in {u.id for u in listed.Resources}


async def _custom_role(c) -> tuple[str, str]:
    name = f"Reviewer {uuid.uuid4().hex[:8]}"
    created = await c.post("/api/admin/roles", json={"name": name, "permissions": []})
    assert created.status_code == 201, created.text
    return created.json()["id"], name


async def _grants(realdb, role_id: str) -> int:
    async with realdb.control_sessionmaker()() as s:
        return (
            await s.execute(
                select(func.count()).select_from(UserRole).where(UserRole.role_id == role_id)
            )
        ).scalar_one()


async def test_a_custom_role_only_erased_people_held_can_be_deleted(
    realdb, bookkeeper, sole_twin, session_redis
):
    """A role's "assigned to N users" counts the people the roster shows. An
    erased person is on no roster and cannot be edited by id, so a grant left
    on a tombstone would hold the role with nobody to detach it from. The
    erasure takes the grants with it, for a shared person and a sole one
    alike, and says the same of both."""
    async with realdb.client(key="a", role="admin") as c:
        role_id, role_name = await _custom_role(c)
        for f in (bookkeeper, sole_twin):
            r = await c.patch(
                f"/api/admin/users/{f['user_id']}", json={"role_names": ["ap_clerk", role_name]}
            )
            assert r.status_code == 200, r.text
        held = await c.delete(f"/api/admin/roles/{role_id}")
        assert held.status_code == 409
        assert held.json()["detail"]["code"] == "role_in_use"
        assert held.json()["detail"]["params"] == {"count": 2}

    erasures = [await _erase_in(realdb, "a", f["email"]) for f in (bookkeeper, sole_twin)]
    assert [r.status_code for r in erasures] == [200, 200]
    # Neither answer says more than the other about role grants.
    assert erasures[0].json()["record_counts"].keys() == erasures[1].json()["record_counts"].keys()
    assert await _grants(realdb, role_id) == 0

    async with realdb.client(key="a", role="admin") as c:
        deleted = await c.delete(f"/api/admin/roles/{role_id}")
    assert deleted.status_code == 204, deleted.text


async def test_a_grant_left_on_a_tombstone_does_not_hold_the_role(realdb, sole_twin, session_redis):
    """An account erased before the erasure removed grants still carries
    them. The role's count leaves such a holder out, as the roster does, and
    deleting the role takes the leftover grant with it."""
    async with realdb.client(key="a", role="admin") as c:
        role_id, _ = await _custom_role(c)
    assert (await _erase_in(realdb, "a", sole_twin["email"])).status_code == 200
    async with realdb.control_sessionmaker()() as s:
        s.add(UserRole(membership_id=sole_twin["membership_a"], role_id=uuid.UUID(role_id)))
        await s.commit()
    assert await _grants(realdb, role_id) == 1

    async with realdb.client(key="a", role="admin") as c:
        deleted = await c.delete(f"/api/admin/roles/{role_id}")
    assert deleted.status_code == 204, deleted.text
    assert await _grants(realdb, role_id) == 0
