"""The owner makes a partner's former staffer the workspace's own (decisions
§949, ``services/partner_rehoming``).

``a`` is the partner, ``b`` its client, and ``a``'s clerk the staffer who
joined ``b`` as an admin through ``a``'s invitation. Each refusal is a way a
partner's person could otherwise end up counted as the client's own.
"""

from __future__ import annotations

import asyncio
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, func, select, text, update

from app.api.deps import create_access_token
from app.config import settings
from app.models.membership import Membership
from app.models.membership_invitation import INVITATION_VIA_PARTNER, MembershipInvitation
from app.models.organization import Organization
from app.models.workspace_config_write import WorkspaceConfigWrite
from app.services import admin_independence, membership_invitations, partner_staff
from tests.test_admin_independence import (  # noqa: F401 — fixtures
    _as_admin,
    _staffer_in_b,
    _standings,
    independence,
)
from tests.test_membership_invitations import (  # noqa: F401 — fixtures
    PASSWORD,
    _b_child_of_a,
    _token_client,
    cleanup,
    links,
    session_redis,
)
from tests.test_workspace_owner import _code, _last_audit, _set_owner, owners  # noqa: F401

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("cleanup", "independence", "owners", "links", "session_redis"),
]

URL = "/api/organization/owner/rehome"


@pytest.fixture(autouse=True)
def _mfa_off(monkeypatch):
    monkeypatch.setattr(settings, "mfa_enabled", False)


def _body(user_id) -> dict:
    return {"user_id": str(user_id), "step_up": {"password": PASSWORD}}


@asynccontextmanager
async def _client_with_staffer(realdb):
    """``b``, provisioned by ``a``, owned by its confirmed admin."""
    a, b = realdb.info("a"), realdb.info("b")
    staffer = a.users["ap_clerk"]
    async with _b_child_of_a(realdb, provisioned=True):
        mid = await _staffer_in_b(realdb, staffer)
        await _set_owner(realdb, b.org_id, b.users["admin"])
        yield a, b, staffer, mid


async def _set_active(realdb, user_id, org_id, value: bool) -> None:
    """The membership's switch alone, through the ORM as every writer does."""
    async with realdb.control_sessionmaker()() as s:
        m = (
            await s.execute(
                select(Membership).where(
                    Membership.user_id == user_id, Membership.organization_id == org_id
                )
            )
        ).scalar_one()
        m.is_active = value
        await s.commit()


def _leave_partner(user_id, partner_id):
    return delete(Membership).where(
        Membership.user_id == user_id, Membership.organization_id == partner_id
    )


async def _set_parent(realdb, org_id, parent_id) -> None:
    async with realdb.control_sessionmaker()() as s:
        (await s.get(Organization, org_id)).parent_org_id = parent_id
        await s.commit()


async def _patch_active(realdb, key: str, user_id, value: bool) -> dict:
    async with realdb.client(key=key, role="admin") as c:
        r = await c.patch(f"/api/admin/users/{user_id}", json={"is_active": value})
    assert r.status_code == 200, r.text
    return r.json()


async def _rehome(realdb, user_id, *, body=None):
    async with realdb.client(key="b", role="admin") as c:
        return await c.post(URL, json=body or _body(user_id))


async def _partner_path(realdb, org_id) -> set:
    async with realdb.control_sessionmaker()() as s:
        return await admin_independence.partner_path_user_ids(s, org_id)


async def _refused(realdb, user_id, status: int, code: str) -> None:
    b = realdb.info("b")
    async with realdb.client(key="b", role="admin") as c:
        roster = (await c.get("/api/admin/users", params={"page_size": 100})).json()["items"]
        assert not any(row["can_rehome"] for row in roster)
        r = await c.post(URL, json=_body(user_id))
    assert (r.status_code, _code(r)) == (status, code), r.text
    assert user_id in await _partner_path(realdb, b.org_id)


# ---------------------------------------------------------------------------
# The act
# ---------------------------------------------------------------------------


async def test_a_leaver_the_client_keeps_becomes_its_own(realdb):
    async with _client_with_staffer(realdb) as (a, b, staffer, _mid):
        # What the staffer configured is suspended when the firm lets them go.
        async with realdb.control_sessionmaker()() as s:
            s.add(
                WorkspaceConfigWrite(
                    id=uuid.uuid4(),
                    organization_id=b.org_id,
                    kind="sso",
                    item_key="sso",
                    written_by_id=staffer,
                    written_by_independent=False,
                    written_at=datetime.now(UTC),
                )
            )
            await s.commit()
        await _patch_active(realdb, "a", staffer, False)
        # The client takes them back: the row it gets offers the re-homing.
        assert (await _patch_active(realdb, "b", staffer, True))["can_rehome"] is True

        async with realdb.client(key="b", role="admin") as c:
            confirm = f"/api/admin/users/{staffer}/confirm-independent"
            r = await c.post(confirm, json={"step_up": {"password": PASSWORD}})
            assert _code(r) == admin_independence.PARTNER_MEMBER_NOT_CONFIRMABLE

            r = await c.post(URL, json=_body(staffer))
            assert r.status_code == 200, r.text
            row = await _last_audit(realdb, "b", "user.rehomed_from_partner")
            assert row.details["user_id"] == str(staffer) and row.details["step_up"]
            assert row.actor_id == b.users["admin"]

            # As any member somebody dependent made admin: not one of the
            # workspace's own until confirmed, and now confirmable.
            assert staffer not in await _partner_path(realdb, b.org_id)
            assert (await _standings(realdb, b.org_id))[staffer] is False
            again = await c.post(URL, json=_body(staffer))
            assert _code(again) == "rehome_not_partner_member"
            r = await c.post(confirm, json={"step_up": {"password": PASSWORD}})
            assert r.status_code == 200 and r.json()["independent"] is True
            assert r.json()["can_rehome"] is False

        async with realdb.control_sessionmaker()() as s:
            write = (
                await s.execute(
                    select(WorkspaceConfigWrite).where(
                        WorkspaceConfigWrite.organization_id == b.org_id
                    )
                )
            ).scalar_one()
            assert write.suspended_at is not None and write.confirmed_at is None

        # The client ending and restoring them does not give them back.
        await _patch_active(realdb, "b", staffer, False)
        await _patch_active(realdb, "b", staffer, True)
        assert staffer not in await _partner_path(realdb, b.org_id)


async def test_a_detached_workspace_may_keep_someone_the_firm_still_employs(realdb):
    async with _client_with_staffer(realdb) as (_a, b, staffer, _mid):
        await _set_parent(realdb, b.org_id, None)
        assert (await _rehome(realdb, staffer)).status_code == 200
        assert staffer not in await _partner_path(realdb, b.org_id)


async def test_the_account_step_up_is_required(realdb):
    async with _client_with_staffer(realdb) as (a, b, staffer, _mid):
        await _set_active(realdb, staffer, a.org_id, False)
        for step_up, status in ((None, 403), ({"password": "not-the-password"}, 400)):
            r = await _rehome(realdb, staffer, body={"user_id": str(staffer), "step_up": step_up})
            assert r.status_code == status, r.text
        assert staffer in await _partner_path(realdb, b.org_id)


async def test_an_act_the_trail_cannot_record_is_not_made(realdb, monkeypatch):
    async def _down(**_kw):
        raise RuntimeError("no trail")

    monkeypatch.setattr("app.api.workspace_rehome.record_auth_audit_or_raise", _down)
    async with _client_with_staffer(realdb) as (a, b, staffer, _mid):
        await _set_active(realdb, staffer, a.org_id, False)
        assert (await _rehome(realdb, staffer)).status_code == 503
        assert staffer in await _partner_path(realdb, b.org_id)


# ---------------------------------------------------------------------------
# Refusals: who asks
# ---------------------------------------------------------------------------


async def test_only_the_owner_not_another_independent_admin(realdb):
    async with _client_with_staffer(realdb) as (a, b, staffer, _mid):
        await _set_active(realdb, staffer, a.org_id, False)
        async with _as_admin(realdb, b.users["cfo"], b.org_id, via="member", independent=True):
            assert (await _standings(realdb, b.org_id))[b.users["cfo"]] is True
            async with realdb.client(key="b", role="cfo") as c:
                r = await c.post(URL, json=_body(staffer))
                assert (r.status_code, _code(r)) == (403, "workspace_owner_only")
                roster = (await c.get("/api/admin/users")).json()["items"]
                assert not any(row["can_rehome"] for row in roster)


async def test_the_partners_interim_owner_cannot_rehome_themselves(realdb):
    async with _client_with_staffer(realdb) as (a, b, staffer, mid):
        await _set_owner(realdb, b.org_id, staffer)  # stamped confirmed, still partner-path
        await _set_active(realdb, staffer, a.org_id, False)
        async with _token_client(realdb, "b", create_access_token(staffer, b.org_id, mid)) as c:
            r = await c.post(URL, json=_body(staffer))
        assert (r.status_code, _code(r)) == (403, "rehome_owner_unconfirmed")


async def test_an_owner_the_partner_named_confirms_first(realdb):
    async with _client_with_staffer(realdb) as (a, b, staffer, _mid):
        await _set_active(realdb, staffer, a.org_id, False)
        await _set_owner(realdb, b.org_id, b.users["admin"], confirmed=False)
        await _refused(realdb, staffer, 403, "rehome_owner_unconfirmed")


async def test_not_while_a_backed_claim_says_the_owner_left(realdb, monkeypatch):
    from types import SimpleNamespace

    async def _claim(_db, _org_id):
        return SimpleNamespace(backing="domain")

    async with _client_with_staffer(realdb) as (a, _b, staffer, _mid):
        await _set_active(realdb, staffer, a.org_id, False)
        monkeypatch.setattr("app.services.owner_claims.open_claim", _claim)
        r = await _rehome(realdb, staffer)
        assert (r.status_code, _code(r)) == (409, "rehome_ownership_claimed")


# ---------------------------------------------------------------------------
# Refusals: the tie to the partner
# ---------------------------------------------------------------------------


async def test_someone_still_on_the_partners_staff_is_refused(realdb):
    """Ended and restored by the client, which says nothing about where they
    work."""
    async with _client_with_staffer(realdb) as (_a, _b, staffer, _mid):
        await _patch_active(realdb, "b", staffer, False)
        await _patch_active(realdb, "b", staffer, True)
        await _refused(realdb, staffer, 409, "rehome_partner_not_ended")


async def test_someone_off_the_roster_but_working_another_client_is_refused(realdb):
    async with _client_with_staffer(realdb) as (a, b, staffer, _mid):
        await _set_active(realdb, staffer, a.org_id, False)
        other, now = uuid.uuid4(), datetime.now(UTC)
        slug = f"oth{uuid.uuid4().hex[:8]}"
        async with realdb.control_sessionmaker()() as s:
            s.add(
                Organization(
                    id=other,
                    name="Other",
                    slug=slug,
                    db_name=f"feoh_{slug}",
                    parent_org_id=a.org_id,
                )
            )
            await s.flush()
            s.add(Membership(user_id=staffer, organization_id=other, accepted_at=now))
            s.add(
                MembershipInvitation(
                    organization_id=other,
                    email="staffer@example.com",
                    invited_user_id=staffer,
                    full_name="Staffer",
                    token_hash=membership_invitations.hash_token(slug),
                    via=INVITATION_VIA_PARTNER,
                    partner_org_id=a.org_id,
                    expires_at=now,
                    accepted_at=now,
                    accepted_user_id=staffer,
                )
            )
            await s.commit()
        try:
            await _refused(realdb, staffer, 409, "rehome_partner_not_ended")
            # That client lets them go too: nothing ties them to the partner.
            await _set_active(realdb, staffer, other, False)
            assert (await _rehome(realdb, staffer)).status_code == 200
        finally:
            async with realdb.control_sessionmaker()() as s:
                await s.execute(delete(Membership).where(Membership.organization_id == other))
                await s.execute(delete(Organization).where(Organization.id == other))
                await s.commit()


async def test_only_an_active_member_a_partner_brought_in(realdb):
    async with _client_with_staffer(realdb) as (a, b, staffer, _mid):
        r = await _rehome(realdb, b.users["ap_clerk"])
        assert (r.status_code, _code(r)) == (409, "rehome_not_partner_member")
        await _patch_active(realdb, "a", staffer, False)  # ends them here too
        for nobody in (staffer, uuid.uuid4(), a.users["cfo"]):
            assert (await _rehome(realdb, nobody)).status_code == 404


async def test_a_reactivation_at_the_partner_in_flight_is_waited_for(realdb):
    """The partner's restore holds only the membership row: the re-homing waits
    for it and is refused, rather than both committing."""
    async with _client_with_staffer(realdb) as (a, b, staffer, _mid):
        await _set_active(realdb, staffer, a.org_id, False)
        mk = realdb.control_sessionmaker()
        async with mk() as s:
            m = (
                await s.execute(
                    select(Membership).where(
                        Membership.user_id == staffer, Membership.organization_id == a.org_id
                    )
                )
            ).scalar_one()
            pid = (await s.execute(text("SELECT pg_backend_pid()"))).scalar_one()
            m.is_active = True
            await s.flush()
            act = asyncio.create_task(_rehome(realdb, staffer))
            try:
                assert await _somebody_waits_for(mk, pid)
            finally:
                await s.commit()
        r = await act
        assert (r.status_code, _code(r)) == (409, "rehome_partner_not_ended"), r.text
        assert staffer in await _partner_path(realdb, b.org_id)


async def _somebody_waits_for(mk, pid: int) -> bool:
    stmt = text("SELECT 1 FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid))")
    async with asyncio.timeout(10):
        while True:
            async with mk() as s:
                if (await s.execute(stmt, {"pid": pid})).first() is not None:
                    return True
            await asyncio.sleep(0.05)


# ---------------------------------------------------------------------------
# It does not launder: the partner comes back
# ---------------------------------------------------------------------------


async def test_rejoining_the_partner_ends_it_for_good(realdb):
    async with _client_with_staffer(realdb) as (a, b, staffer, _mid):
        await _patch_active(realdb, "a", staffer, False)
        await _patch_active(realdb, "b", staffer, True)
        assert (await _rehome(realdb, staffer)).status_code == 200
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Membership)
                .where(Membership.user_id == staffer, Membership.organization_id == b.org_id)
                .values(client_confirmed_at=func.now())
            )
            await s.commit()
        assert (await _standings(realdb, b.org_id))[staffer] is True

        await _patch_active(realdb, "a", staffer, True)
        assert (await _standings(realdb, b.org_id))[staffer] is False
        # Leaving again does not bring it back; only the owner's act does.
        await _patch_active(realdb, "a", staffer, False)
        assert (await _standings(realdb, b.org_id))[staffer] is False
        assert (await _rehome(realdb, staffer)).status_code == 200


async def test_a_new_membership_at_the_partner_ends_it(realdb):
    async with _client_with_staffer(realdb) as (a, b, staffer, _mid):
        async with realdb.control_sessionmaker()() as s:
            await s.execute(_leave_partner(staffer, a.org_id))
            await s.commit()
        assert (await _rehome(realdb, staffer)).status_code == 200
        async with realdb.control_sessionmaker()() as s:
            s.add(Membership(user_id=staffer, organization_id=a.org_id))
            await s.commit()
        await _set_active(realdb, staffer, a.org_id, False)
        assert staffer in await _partner_path(realdb, b.org_id)
        # Gone again, so `cleanup` puts the harness member back with its role.
        async with realdb.control_sessionmaker()() as s:
            await s.execute(_leave_partner(staffer, a.org_id))
            await s.commit()


async def test_adoption_by_a_partner_they_work_for_ends_it_for_good(realdb):
    async with _client_with_staffer(realdb) as (a, b, staffer, _mid):
        await _set_parent(realdb, b.org_id, None)
        assert (await _rehome(realdb, staffer)).status_code == 200
        await _set_parent(realdb, b.org_id, a.org_id)
        assert staffer in await _partner_path(realdb, b.org_id)
        await _set_parent(realdb, b.org_id, None)
        assert staffer in await _partner_path(realdb, b.org_id)


async def test_the_reader_does_not_rely_on_the_listeners(realdb):
    """A bulk UPDATE fires no mapper event: the person is on the managing
    partner's staff, so they are partner-path while they are."""
    async with _client_with_staffer(realdb) as (a, b, staffer, _mid):
        await _set_active(realdb, staffer, a.org_id, False)
        assert (await _rehome(realdb, staffer)).status_code == 200
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Membership)
                .where(Membership.user_id == staffer, Membership.organization_id == a.org_id)
                .values(is_active=True)
            )
            await s.commit()
        assert staffer in await _partner_path(realdb, b.org_id)


async def test_the_partner_cannot_bring_back_someone_the_client_then_removed(realdb):
    async with _client_with_staffer(realdb) as (a, b, staffer, _mid):
        await _set_active(realdb, staffer, a.org_id, False)
        assert (await _rehome(realdb, staffer)).status_code == 200
        await _patch_active(realdb, "b", staffer, False)
        async with realdb.control_sessionmaker()() as s:
            assert await partner_staff.ended_by_workspace(s, child_id=b.org_id, user_id=staffer)


async def test_rehoming_one_person_does_not_vouch_for_the_others(realdb):
    """An admin grant nobody recorded is trusted only where no partner ever
    was. Once the only partner-path person is re-homed in a detached
    workspace, a partner still was."""
    async with _client_with_staffer(realdb) as (_a, b, staffer, _mid):
        async with _as_admin(realdb, b.users["cfo"], b.org_id):
            async with realdb.control_sessionmaker()() as s:
                org = await s.get(Organization, b.org_id)
                org.parent_org_id = org.provisioned_by_org_id = None
                await s.commit()
            assert (await _standings(realdb, b.org_id))[b.users["cfo"]] is False
            assert (await _rehome(realdb, staffer)).status_code == 200
            assert (await _standings(realdb, b.org_id))[b.users["cfo"]] is False
