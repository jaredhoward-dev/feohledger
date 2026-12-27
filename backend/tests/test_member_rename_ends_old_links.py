"""Somebody else moving a member's address ends what the old mailbox holds.

An administrator's rename and a directory's (SCIM ``PUT`` and ``PATCH``) ended
the approve / reject links (decisions §973) and left the set-password link, the
reset link, the emailed sign-in code and a waiting change of address, so a
reader of the former mailbox could still set the account's password. They end
in the same request now, before its commit (decisions §1004).

Every case runs through all three doors, on real Postgres.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import delete, select, text

from app.api.scim import patch_user, replace_user
from app.models.email_change import EmailChangeRequest
from app.models.membership import Membership
from app.models.organization import Organization
from app.models.user import User
from app.models.workflow import AuditLog
from app.schemas.scim import SCIMPatchOp, SCIMPatchRequest, SCIMUserCreate
from app.services import email_change, mfa, password_reset
from tests.members import add_member

pytestmark = [pytest.mark.asyncio, pytest.mark.plan("scale")]

_REQUEST = SimpleNamespace(base_url="http://testserver/")


@pytest.fixture(params=["admin", "put", "patch"])
def rename(request, realdb):
    """``await rename(user_id, address)`` through one door: ``(status, detail)``."""

    async def _admin(user_id, address):
        async with realdb.client(key="a", role="admin") as c:
            r = await c.patch(f"/api/admin/users/{user_id}", json={"email": address})
        return r.status_code, r.json().get("detail")

    async def _scim(user_id, address):
        async with realdb.control_sessionmaker()() as s:
            org = await s.get(Organization, realdb.info("a").org_id)
            try:
                if request.param == "put":
                    await replace_user(user_id, SCIMUserCreate(userName=address), _REQUEST, org, s)
                else:
                    op = SCIMPatchOp(op="replace", path="userName", value=address)
                    await patch_user(user_id, SCIMPatchRequest(Operations=[op]), _REQUEST, org, s)
            except HTTPException as exc:
                return exc.status_code, exc.detail
        return 200, None

    run = _admin if request.param == "admin" else _scim
    run.door = request.param
    return run


@pytest_asyncio.fixture
async def member(realdb):
    """A clerk of tenant A and of nowhere else."""
    uid = uuid.uuid4()
    email = f"rename-{uid.hex[:10]}@old.test"
    async with realdb.control_sessionmaker()() as s:
        user = User(
            id=uid,
            email=email,
            full_name="Rena Moved",
            organization_id=realdb.info("a").org_id,
            is_active=True,
            must_change_password=False,
        )
        s.add(user)
        await s.flush()
        await add_member(s, user)
        await s.commit()
    yield SimpleNamespace(id=uid, email=email, new=f"rename-{uid.hex[:10]}@new.test")
    async with realdb.control_sessionmaker()() as s:
        await s.execute(delete(User).where(User.id == uid))
        await s.commit()


async def _mailed(realdb, member) -> SimpleNamespace:
    """What the old mailbox holds: a reset link, a 72-hour set-password link, a
    sign-in code, and a change of address the person asked for."""
    org_id = realdb.info("a").org_id
    async with realdb.control_sessionmaker()() as s:
        user = await s.get(User, member.id)
        asked, _ = await email_change.record_request(
            s, user, new_email=f"wanted-{member.id.hex[:8]}@new.test", now=datetime.now(UTC)
        )
        await s.commit()
    return SimpleNamespace(
        reset=await password_reset.issue_reset_token(member.id, organization_id=org_id),
        set_password=await password_reset.issue_reset_token(
            member.id,
            organization_id=org_id,
            ttl_seconds=password_reset.set_password_link_ttl_seconds(),
        ),
        code=await mfa.issue_email_otp(member.id),
        asked=asked,
    )


async def _links_live(member, held) -> list[bool]:
    return [
        await password_reset.peek_reset_token(t) == member.id
        for t in (held.reset, held.set_password)
    ]


async def _address(realdb, member) -> str:
    async with realdb.control_sessionmaker()() as s:
        return await s.scalar(select(User.email).where(User.id == member.id))


async def _waiting_change(realdb, member) -> bool:
    async with realdb.control_sessionmaker()() as s:
        found = await s.scalar(
            select(EmailChangeRequest.id).where(EmailChangeRequest.user_id == member.id)
        )
    return found is not None


async def _trail(realdb, member) -> list[dict]:
    async with realdb.sessionmaker("a")() as s:
        rows = await s.execute(
            select(AuditLog.details).where(
                AuditLog.action == "user.updated", AuditLog.entity_id == member.id
            )
        )
        return [dict(d or {}) for d in rows.scalars()]


async def test_a_rename_ends_everything_the_old_mailbox_holds(realdb, member, rename):
    held = await _mailed(realdb, member)
    assert await _links_live(member, held) == [True, True]

    status, detail = await rename(member.id, member.new)
    assert status == 200, detail
    assert await _address(realdb, member) == member.new

    assert await _links_live(member, held) == [False, False]
    assert await password_reset.consume_reset_token(held.set_password) is None
    assert await mfa.verify_email_otp(member.id, held.code) is False
    assert await _waiting_change(realdb, member) is False
    assert "late_links_ended" not in (await _trail(realdb, member))[-1]
    # Only the old mailbox's: a link sent to the new address works.
    fresh = await password_reset.issue_reset_token(member.id)
    assert await password_reset.peek_reset_token(fresh) == member.id


async def test_a_waiting_change_does_not_come_back_with_the_old_address(realdb, member, rename):
    """Renamed away and back within the hour: the request was asked from the
    address the account has again, and its link must stay dead."""
    held = await _mailed(realdb, member)
    for address in (member.new, member.email):
        status, detail = await rename(member.id, address)
        assert status == 200, detail
    async with realdb.control_sessionmaker()() as s:
        with pytest.raises(email_change.RequestInvalid):
            await email_change.confirm(
                s, user_id=member.id, token=held.asked, now=datetime.now(UTC)
            )
        await s.rollback()


async def test_the_same_address_resent_ends_nothing(realdb, member, rename):
    """A directory resends ``userName`` on every sync."""
    held = await _mailed(realdb, member)
    status, detail = await rename(member.id, member.email.upper())
    assert status == 200, detail
    assert await _links_live(member, held) == [True, True]
    assert await _waiting_change(realdb, member) is True
    assert await mfa.verify_email_otp(member.id, held.code) is True


async def test_a_refused_rename_ends_nothing(realdb, member, rename):
    held = await _mailed(realdb, member)
    status, _ = await rename(member.id, realdb.email("a", "ap_clerk"))
    assert status == 409
    assert await _links_live(member, held) == [True, True]
    assert await _waiting_change(realdb, member) is True


@pytest.mark.parametrize("broken", ["links", "code"])
async def test_nothing_changes_when_the_store_cannot_be_reached(
    realdb, member, rename, monkeypatch, broken
):
    await _mailed(realdb, member)

    async def _down(user_id):
        raise ConnectionError("store down")

    if broken == "links":
        monkeypatch.setattr(password_reset, "revoke_outstanding", _down)
    else:
        monkeypatch.setattr(mfa, "clear_email_otp", _down)
    status, detail = await rename(member.id, member.new)
    assert status == 503
    if rename.door == "admin":
        assert detail["code"] == "member_email_change_unavailable"
    else:
        assert detail["status"] == "503" and detail["schemas"]
    assert await _address(realdb, member) == member.email
    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(User, member.id)).email_changed_at is None
    assert await _waiting_change(realdb, member) is True
    assert await _trail(realdb, member) == []


async def test_a_link_minted_before_the_commit_dies_too(realdb, member, rename, monkeypatch):
    """Forgot-password reads the old address until the rename commits, so a
    link minted after the first ending still goes to the old mailbox."""
    real, minted = email_change.end_mailed_links, []

    async def _then_one_more(user_id):
        await real(user_id)
        if not minted:
            minted.append(await password_reset.issue_reset_token(user_id))
            assert await password_reset.peek_reset_token(minted[0]) == user_id

    monkeypatch.setattr(email_change, "end_mailed_links", _then_one_more)
    status, detail = await rename(member.id, member.new)
    assert status == 200, detail
    assert minted and await password_reset.peek_reset_token(minted[0]) is None


async def test_a_failure_after_the_commit_is_on_the_trail_not_in_the_answer(
    realdb, member, rename, monkeypatch
):
    """The change is made: a 5xx would say otherwise, and a directory would
    retry a rename that is now no change."""
    real, calls = email_change.end_mailed_links, []

    async def _second_fails(user_id):
        calls.append(1)
        if len(calls) > 1:
            raise ConnectionError("store down")
        await real(user_id)

    monkeypatch.setattr(email_change, "end_mailed_links", _second_fails)
    status, detail = await rename(member.id, member.new)
    assert status == 200, detail
    assert len(calls) == 2
    assert await _address(realdb, member) == member.new
    assert (await _trail(realdb, member))[-1]["late_links_ended"] is False


async def test_the_roster_stops_promising_a_link_that_died(realdb, member, rename):
    """Someone who never joined was sent a set-password link at the old
    address. It ends, so the row reads as expired and offers a new one."""
    async with realdb.control_sessionmaker()() as s:
        row = await s.scalar(select(Membership).where(Membership.user_id == member.id))
        row.accepted_at = None
        row.invite_expires_at = datetime.now(UTC) + timedelta(hours=70)
        await s.commit()
    status, detail = await rename(member.id, member.new)
    assert status == 200, detail
    async with realdb.control_sessionmaker()() as s:
        row = await s.scalar(select(Membership).where(Membership.user_id == member.id))
        assert row.invite_expires_at <= datetime.now(UTC)


async def test_a_confirmation_racing_the_rename_is_refused(realdb, member, rename, monkeypatch):
    """The person presses Confirm while the rename is between its writes and
    its commit. The confirmation waits for the account's row, then finds its
    request gone; neither deadlocks."""
    held = await _mailed(realdb, member)
    real = email_change.end_mailed_links
    inside, go = asyncio.Event(), asyncio.Event()

    async def _held_open(user_id):
        await real(user_id)
        inside.set()
        await go.wait()

    monkeypatch.setattr(email_change, "end_mailed_links", _held_open)
    renaming = asyncio.create_task(rename(member.id, member.new))
    async with realdb.control_sessionmaker()() as s, realdb.control_sessionmaker()() as watch:
        try:
            await asyncio.wait_for(inside.wait(), 20)
            pid = await s.scalar(text("SELECT pg_backend_pid()"))
            confirming = asyncio.create_task(
                email_change.confirm(s, user_id=member.id, token=held.asked, now=datetime.now(UTC))
            )
            async with asyncio.timeout(20):
                while not await watch.scalar(
                    text("SELECT cardinality(pg_blocking_pids(:pid)) > 0"), {"pid": pid}
                ):
                    assert not confirming.done()
                    await asyncio.sleep(0.02)
        finally:
            go.set()
        assert (await renaming)[0] == 200
        with pytest.raises(email_change.RequestInvalid):
            await confirming
        await s.rollback()
    assert await _address(realdb, member) == member.new
