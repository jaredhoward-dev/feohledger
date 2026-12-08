"""Ownership claims (#614 Phase 3, ``docs/decisions.md`` §703, Ownership claim).

* only an active independent admin who is not the owner starts one, with the
  account step-up, one at a time per workspace (two at once: one wins);
* the owner is emailed at once and then daily, and cancels with one click
  (owner only); a transfer cancels it too;
* after the wait, ownership moves to the claimant, unless the claimant is no
  longer an independent admin or the owner changed (the claim lapses);
* the wait is short when the owner is not independent themselves;
* once ownership moved, the old owner is no longer protected from erasure;
* a partner cannot name one of its own members as a client's owner.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from app.models.membership import Membership
from app.models.organization import Organization
from app.models.owner_claim import OwnerClaim
from app.services import owner_claims as svc
from tests.set_password_mail import capture_outbox
from tests.test_membership_invitations import (  # noqa: F401 — fixtures
    PASSWORD,
    cleanup,
    links,
    session_redis,
)
from tests.test_workspace_owner import (  # noqa: F401 — fixtures
    _code,
    _drop_child,
    _grant,
    _last_audit,
    _mfa_off,
    _mid,
    _owner_mid,
    _set_active,
    _set_owner,
    owners,
)

pytestmark = pytest.mark.asyncio

URL = "/api/organization/owner/claim"
STEP_UP = {"step_up": {"password": PASSWORD}}


@pytest.fixture
async def claims(realdb, owners):  # noqa: F811 — the imported fixture
    """No open claim before or after (the harness workspaces are shared)."""

    async def _clear():
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(OwnerClaim)
                .where(OwnerClaim.resolved_at.is_(None))
                .values(resolved_at=svc._now(), outcome="lapsed", resolution_reason="test")
            )
            await s.commit()

    await _clear()
    yield
    await _clear()


async def _claim_row(realdb, org_id) -> OwnerClaim | None:
    async with realdb.control_sessionmaker()() as s:
        return (
            await s.execute(
                select(OwnerClaim)
                .where(OwnerClaim.organization_id == org_id)
                .order_by(OwnerClaim.started_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()


async def _start(realdb, role="admin"):
    async with realdb.client(key="a", role=role) as c:
        return await c.post(URL, json=STEP_UP)


# ---------------------------------------------------------------------------
# Starting a claim
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("session_redis", "claims")
async def test_an_independent_admin_starts_a_claim_and_the_owner_hears_at_once(realdb, monkeypatch):
    sent = capture_outbox(monkeypatch)
    a = realdb.info("a")
    owner, claimant = a.users["cfo"], a.users["admin"]
    await _set_owner(realdb, a.org_id, owner)
    async with realdb.client(key="a", role="admin") as c:
        r = await c.post(URL, json={})
        assert r.status_code == 403 and _code(r) == "account_step_up_required"
        assert not sent
        r = await c.post(URL, json=STEP_UP)
        assert r.status_code == 201, r.text
        claim = r.json()["claim"]
        assert claim["claimant_user_id"] == str(claimant)
        assert claim["expedited"] is False
        # Only one open at a time.
        r = await c.post(URL, json=STEP_UP)
        assert r.status_code == 409 and _code(r) == "owner_claim_open"
        assert (await c.get(URL)).json()["claim"]["claimant_user_id"] == str(claimant)
    row = await _claim_row(realdb, a.org_id)
    assert row.completes_at - row.started_at == svc.CLAIM_WAIT
    assert row.last_notified_at is not None
    (mail,) = [m for m in sent if m.to == realdb.email("a", "cfo")]
    assert "claimed ownership" in mail.body_text and "Cancel claim" in mail.body_text
    audit = await _last_audit(realdb, "a", "workspace.owner_claim_started")
    assert audit.details["owner_user_id"] == str(owner)
    assert audit.details["step_up"] == ["password"]
    # The owner sees it on /me and on the roster read.
    async with realdb.client(key="a", role="cfo") as c:
        me = (await c.get("/api/auth/me")).json()
        assert me["owner_claim_by"] and me["owner_claim_completes_at"]
        assert (await c.get(URL)).json()["claim"] is not None
    # A non-admin, non-owner does not.
    async with realdb.client(key="a", role="ap_clerk") as c:
        assert (await c.get(URL)).status_code == 403
        assert (await c.get("/api/auth/me")).json()["owner_claim_by"] is None


@pytest.mark.usefixtures("session_redis", "claims")
async def test_only_an_independent_admin_other_than_the_owner_may_claim(realdb, monkeypatch):
    capture_outbox(monkeypatch)
    a = realdb.info("a")
    await _set_owner(realdb, a.org_id, a.users["admin"])
    # The owner themselves.
    r = await _start(realdb, "admin")
    assert r.status_code == 409 and _code(r) == "workspace_owner_already"
    # Not an admin at all.
    r = await _start(realdb, "ap_manager")
    assert r.status_code == 403 and _code(r) == "owner_claim_not_allowed"
    assert await _claim_row(realdb, a.org_id) is None or (
        (await _claim_row(realdb, a.org_id)).resolved_at is not None
    )


@pytest.mark.usefixtures("session_redis", "claims")
async def test_two_claims_at_once_one_wins(realdb, monkeypatch):
    capture_outbox(monkeypatch)
    a = realdb.info("a")
    await _set_owner(realdb, a.org_id, a.users["cfo"])
    async with _grant(realdb, a.users["ap_manager"], a.org_id):
        results = await asyncio.gather(_start(realdb, "admin"), _start(realdb, "ap_manager"))
    codes = sorted(r.status_code for r in results)
    assert codes == [201, 409], [r.text for r in results]
    loser = next(r for r in results if r.status_code == 409)
    assert _code(loser) == "owner_claim_open"
    async with realdb.control_sessionmaker()() as s:
        open_rows = (
            (
                await s.execute(
                    select(OwnerClaim).where(
                        OwnerClaim.organization_id == a.org_id, OwnerClaim.resolved_at.is_(None)
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(open_rows) == 1


@pytest.mark.usefixtures("session_redis", "claims")
async def test_the_wait_is_short_when_the_owner_is_not_independent(realdb, monkeypatch):
    capture_outbox(monkeypatch)
    a = realdb.info("a")
    await _set_owner(realdb, a.org_id, a.users["cfo"])

    async def _not_independent(db, org):
        return False

    monkeypatch.setattr(svc, "owner_is_independent", _not_independent)
    r = await _start(realdb)
    assert r.status_code == 201, r.text
    assert r.json()["claim"]["expedited"] is True
    row = await _claim_row(realdb, a.org_id)
    assert row.completes_at - row.started_at == svc.EXPEDITED_WAIT


async def test_owner_independence_ignores_ownership(realdb, owners):  # noqa: F811
    """The wait is short against an owner who is not the client's own: one
    a partner named and who has not confirmed it (here: unconfirmed, made
    admin by a partner's staffer), or a partner-path owner even when
    confirmed. A confirmed client owner is independent (§703)."""
    from app.services import admin_independence as ai

    a = realdb.info("a")
    owner = a.users["cfo"]
    mid = await _set_owner(realdb, a.org_id, owner)
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, a.org_id)
        assert await svc.owner_is_independent(s, org) is True
    # Unconfirmed, with a dependent grant.
    await _set_owner(realdb, a.org_id, owner, confirmed=False)
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership).where(Membership.id == mid).values(admin_grant_independent=False)
        )
        await s.commit()
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, a.org_id)
        assert await svc.owner_is_independent(s, org) is False
    # Confirmed, but partner-path.
    await _set_owner(realdb, a.org_id, owner)

    async def _owner_partner_users(db, org_id):
        return {owner}

    orig = ai.partner_path_user_ids
    ai.partner_path_user_ids = _owner_partner_users
    try:
        async with realdb.control_sessionmaker()() as s:
            org = await s.get(Organization, a.org_id)
            assert await svc.owner_is_independent(s, org) is False
    finally:
        ai.partner_path_user_ids = orig


# ---------------------------------------------------------------------------
# Reminders, cancel, transfer
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("session_redis", "claims")
async def test_the_owner_is_reminded_daily_and_cancels_with_one_click(realdb, monkeypatch):
    sent = capture_outbox(monkeypatch)
    a = realdb.info("a")
    owner = a.users["cfo"]
    await _set_owner(realdb, a.org_id, owner)
    assert (await _start(realdb)).status_code == 201
    row = await _claim_row(realdb, a.org_id)
    sent.clear()
    # Within the day: no second mail.
    result = await svc.sweep_once(now=row.started_at + timedelta(hours=6))
    assert result.reminded == 0 and not [m for m in sent if m.to == realdb.email("a", "cfo")]
    # A day later: one.
    result = await svc.sweep_once(now=row.started_at + timedelta(hours=25))
    assert result.reminded == 1
    assert len([m for m in sent if m.to == realdb.email("a", "cfo")]) == 1
    # Only the owner cancels.
    async with realdb.client(key="a", role="admin") as c:
        r = await c.post(f"{URL}/cancel")
        assert r.status_code == 403 and _code(r) == "workspace_owner_only"
    async with realdb.client(key="a", role="cfo") as c:
        r = await c.post(f"{URL}/cancel")
        assert r.status_code == 204, r.text
        r = await c.post(f"{URL}/cancel")
        assert r.status_code == 404 and _code(r) == "owner_claim_none"
    row = await _claim_row(realdb, a.org_id)
    assert row.outcome == "cancelled" and row.resolved_by_id == owner
    audit = await _last_audit(realdb, "a", "workspace.owner_claim_cancelled")
    assert audit.details["reason"] == "owner_cancelled"
    # A cancelled claim never completes.
    await svc.sweep_once(now=row.started_at + svc.CLAIM_WAIT + timedelta(minutes=1))
    assert await _owner_mid(realdb, a.org_id) == await _mid(realdb, owner, a.org_id)


@pytest.mark.usefixtures("session_redis", "claims")
async def test_the_other_independent_admins_are_told_when_a_claim_starts(realdb, monkeypatch):
    """N5: every other active independent admin hears once; the claimant
    does not, and the owner gets only their own notice."""
    sent = capture_outbox(monkeypatch)
    a = realdb.info("a")
    owner = a.users["cfo"]
    await _set_owner(realdb, a.org_id, owner)
    async with _grant(realdb, a.users["ap_manager"], a.org_id):
        assert (await _start(realdb)).status_code == 201
    to_other = [m for m in sent if m.to == realdb.email("a", "ap_manager")]
    assert len(to_other) == 1
    assert "has claimed ownership" in to_other[0].body_text
    assert "who can cancel it" in to_other[0].body_text
    assert not [m for m in sent if m.to == realdb.email("a", "admin")]
    assert len([m for m in sent if m.to == realdb.email("a", "cfo")]) == 1
    # A non-admin member is not told.
    assert not [m for m in sent if m.to == realdb.email("a", "ap_clerk")]


@pytest.mark.usefixtures("session_redis", "claims")
async def test_the_claimant_withdraws_their_own_claim(realdb, monkeypatch):
    """N4: only the claimant withdraws, with one click, audited; a withdrawn
    claim never completes."""
    capture_outbox(monkeypatch)
    a = realdb.info("a")
    owner, claimant = a.users["cfo"], a.users["admin"]
    await _set_owner(realdb, a.org_id, owner)
    assert (await _start(realdb)).status_code == 201
    # Not the claimant: the owner (who cancels instead) and another member.
    for role in ("cfo", "ap_manager"):
        async with realdb.client(key="a", role=role) as c:
            r = await c.post(f"{URL}/withdraw")
            assert r.status_code == 403, r.text
    assert (await _claim_row(realdb, a.org_id)).resolved_at is None
    async with realdb.client(key="a", role="admin") as c:
        r = await c.post(f"{URL}/withdraw")
        assert r.status_code == 204, r.text
        r = await c.post(f"{URL}/withdraw")
        assert r.status_code == 404 and _code(r) == "owner_claim_none"
        assert (await c.get(URL)).json()["claim"] is None
    row = await _claim_row(realdb, a.org_id)
    assert row.outcome == "cancelled" and row.resolution_reason == "claimant_withdrew"
    assert row.resolved_by_id == claimant
    audit = await _last_audit(realdb, "a", "workspace.owner_claim_withdrawn")
    assert audit.details["claimant_user_id"] == str(claimant)
    await svc.sweep_once(now=row.started_at + svc.CLAIM_WAIT + timedelta(minutes=1))
    assert await _owner_mid(realdb, a.org_id) == await _mid(realdb, owner, a.org_id)


@pytest.mark.usefixtures("session_redis", "claims")
async def test_a_transfer_cancels_the_claim(realdb, monkeypatch):
    capture_outbox(monkeypatch)
    a = realdb.info("a")
    owner, to = a.users["cfo"], a.users["ap_manager"]
    await _set_owner(realdb, a.org_id, owner)
    assert (await _start(realdb)).status_code == 201
    async with realdb.client(key="a", role="cfo") as c:
        r = await c.post("/api/organization/owner/transfer", json={"user_id": str(to), **STEP_UP})
        assert r.status_code == 200, r.text
    row = await _claim_row(realdb, a.org_id)
    assert row.outcome == "cancelled" and row.resolution_reason == "transferred"


# ---------------------------------------------------------------------------
# Completion and lapse
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("session_redis", "claims")
async def test_with_no_cancel_ownership_moves_after_the_wait(realdb, monkeypatch):
    from app.services.workspace_owner import refuse_if_owns_any

    sent = capture_outbox(monkeypatch)
    a = realdb.info("a")
    owner, claimant = a.users["cfo"], a.users["admin"]
    await _set_owner(realdb, a.org_id, owner)
    assert (await _start(realdb)).status_code == 201
    row = await _claim_row(realdb, a.org_id)
    # Not yet.
    result = await svc.sweep_once(now=row.completes_at - timedelta(minutes=1))
    assert result.claimed == 0
    sent.clear()
    result = await svc.sweep_once(now=row.completes_at + timedelta(seconds=1))
    assert result.claimed == 1
    assert await _owner_mid(realdb, a.org_id) == await _mid(realdb, claimant, a.org_id)
    row = await _claim_row(realdb, a.org_id)
    assert row.outcome == "claimed"
    audit = await _last_audit(realdb, "a", "workspace.owner_claimed")
    assert audit.details["claimant_user_id"] == str(claimant)
    # The old owner is told.
    assert realdb.email("a", "cfo") in {m.to for m in sent}
    # And is no longer held back from erasure as an owner.
    async with realdb.control_sessionmaker()() as s:
        await refuse_if_owns_any(s, owner)


@pytest.mark.usefixtures("session_redis", "claims")
async def test_a_claimant_no_longer_independent_lapses(realdb, monkeypatch):
    capture_outbox(monkeypatch)
    a = realdb.info("a")
    owner, claimant = a.users["cfo"], a.users["admin"]
    await _set_owner(realdb, a.org_id, owner)
    assert (await _start(realdb)).status_code == 201
    row = await _claim_row(realdb, a.org_id)
    await _set_active(realdb, claimant, a.org_id, False)
    try:
        result = await svc.sweep_once(now=row.completes_at + timedelta(seconds=1))
    finally:
        await _set_active(realdb, claimant, a.org_id, True)
    assert result.lapsed == 1 and result.claimed == 0
    assert await _owner_mid(realdb, a.org_id) == await _mid(realdb, owner, a.org_id)
    row = await _claim_row(realdb, a.org_id)
    assert row.outcome == "lapsed" and row.resolution_reason == "claimant_not_independent"
    assert await _last_audit(realdb, "a", "workspace.owner_claim_lapsed")


@pytest.mark.usefixtures("session_redis", "claims")
async def test_an_owner_changed_meanwhile_lapses_the_claim(realdb, monkeypatch):
    capture_outbox(monkeypatch)
    a = realdb.info("a")
    await _set_owner(realdb, a.org_id, a.users["cfo"])
    assert (await _start(realdb)).status_code == 201
    row = await _claim_row(realdb, a.org_id)
    # The operator (or a handover) set another owner.
    await _set_owner(realdb, a.org_id, a.users["ap_manager"])
    result = await svc.sweep_once(now=row.completes_at + timedelta(seconds=1))
    assert result.lapsed == 1
    assert await _owner_mid(realdb, a.org_id) == await _mid(realdb, a.users["ap_manager"], a.org_id)
    row = await _claim_row(realdb, a.org_id)
    assert row.resolution_reason == "owner_changed"


@pytest.mark.usefixtures("session_redis", "claims")
async def test_cancel_and_completion_at_once_agree(realdb, monkeypatch):
    """The org row lock serializes them: either the cancel landed first and
    the owner stays, or the completion did and the cancel is refused."""
    capture_outbox(monkeypatch)
    a = realdb.info("a")
    owner, claimant = a.users["cfo"], a.users["admin"]
    await _set_owner(realdb, a.org_id, owner)
    assert (await _start(realdb)).status_code == 201
    row = await _claim_row(realdb, a.org_id)

    async def _cancel():
        async with realdb.client(key="a", role="cfo") as c:
            return await c.post(f"{URL}/cancel")

    cancel, result = await asyncio.gather(
        _cancel(), svc.sweep_once(now=row.completes_at + timedelta(seconds=1))
    )
    row = await _claim_row(realdb, a.org_id)
    if row.outcome == "cancelled":
        assert cancel.status_code == 204 and result.claimed == 0
        assert await _owner_mid(realdb, a.org_id) == await _mid(realdb, owner, a.org_id)
    else:
        assert row.outcome == "claimed" and result.claimed == 1
        assert cancel.status_code in (403, 404)
        assert await _owner_mid(realdb, a.org_id) == await _mid(realdb, claimant, a.org_id)


# ---------------------------------------------------------------------------
# F5: a partner never names one of its own members as a client's owner
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("cleanup", "links", "session_redis")
async def test_a_partner_cannot_name_its_own_member_as_the_clients_owner(realdb, monkeypatch):
    from tests.partner_capability_helpers import granted_partner

    capture_outbox(monkeypatch)
    slug = f"st{uuid.uuid4().hex[:10]}"
    try:
        async with granted_partner(realdb, "a"), realdb.client(key="a", role="admin") as c:
            r = await c.post(
                "/api/partner/children/provision",
                json={"name": "Client Co", "slug": slug, "owner_email": realdb.email("a", "cfo")},
            )
            assert r.status_code == 422, r.text
            assert _code(r) == "partner_owner_email_is_staff"
        async with realdb.control_sessionmaker()() as s:
            assert (
                await s.execute(select(Organization.id).where(Organization.slug == slug))
            ).first() is None
    finally:
        await _drop_child(realdb, slug)
