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
from sqlalchemy import delete, select, update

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
    """No claim on the harness workspaces before or after (they are shared,
    and a past cancel would start the next test inside its cooldown)."""

    async def _clear():
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                delete(OwnerClaim).where(
                    OwnerClaim.organization_id.in_(
                        [realdb.info("a").org_id, realdb.info("b").org_id]
                    )
                )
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
    # Only the owner cancels, and with their account step-up (§703).
    async with realdb.client(key="a", role="admin") as c:
        r = await c.post(f"{URL}/cancel", json=STEP_UP)
        assert r.status_code == 403 and _code(r) == "workspace_owner_only"
    async with realdb.client(key="a", role="cfo") as c:
        r = await c.post(f"{URL}/cancel")
        assert r.status_code == 403 and _code(r) == "account_step_up_required"
        r = await c.post(f"{URL}/cancel", json={"step_up": {"password": "not-the-password"}})
        assert r.status_code == 400
        assert (await _claim_row(realdb, a.org_id)).resolved_at is None
        r = await c.post(f"{URL}/cancel", json=STEP_UP)
        assert r.status_code == 204, r.text
        r = await c.post(f"{URL}/cancel", json=STEP_UP)
        assert r.status_code == 404 and _code(r) == "owner_claim_none"
    row = await _claim_row(realdb, a.org_id)
    assert row.outcome == "cancelled" and row.resolved_by_id == owner
    audit = await _last_audit(realdb, "a", "workspace.owner_claim_cancelled")
    assert audit.details["reason"] == "owner_cancelled"
    assert audit.details["step_up"] == ["password"]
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
            return await c.post(f"{URL}/cancel", json=STEP_UP)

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
# The cancellation cooldown and cap, the short wait with no owner, and a
# handover the partner never completed (security M2, L3; fraud round-4 N5)
# ---------------------------------------------------------------------------


async def _age_cancels(realdb, org_id, by: timedelta) -> None:
    """Move every resolved claim's end back by ``by``."""
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(OwnerClaim)
            .where(OwnerClaim.organization_id == org_id, OwnerClaim.resolved_at.is_not(None))
            .values(resolved_at=OwnerClaim.resolved_at - by)
        )
        await s.commit()


async def _cancel(realdb, role="cfo"):
    async with realdb.client(key="a", role=role) as c:
        return await c.post(f"{URL}/cancel", json=STEP_UP)


@pytest.mark.usefixtures("session_redis", "claims")
async def test_a_cancel_starts_a_cooldown_before_the_next_claim(realdb, monkeypatch):
    capture_outbox(monkeypatch)
    a = realdb.info("a")
    await _set_owner(realdb, a.org_id, a.users["cfo"])
    assert (await _start(realdb)).status_code == 201
    assert (await _cancel(realdb)).status_code == 204
    r = await _start(realdb)
    assert r.status_code == 409 and _code(r) == "owner_claim_cooldown"
    assert r.json()["detail"]["params"]["until"]
    await _age_cancels(realdb, a.org_id, svc.CANCEL_COOLDOWN - timedelta(minutes=1))
    assert _code(await _start(realdb)) == "owner_claim_cooldown"
    await _age_cancels(realdb, a.org_id, timedelta(minutes=2))
    assert (await _start(realdb)).status_code == 201
    # A new owner starts with no cooldown of the old one's making.
    assert (await _cancel(realdb)).status_code == 204
    await _set_owner(realdb, a.org_id, a.users["ap_manager"])
    assert (await _start(realdb)).status_code == 201


@pytest.mark.usefixtures("session_redis", "claims")
async def test_an_owner_who_answers_cancels_every_unbacked_claim(realdb, monkeypatch):
    """§709: the cancel cap is gone. An owner who answers cancels every
    claim a lone admin starts, whether or not they keep the admin role; only
    the cooldown spaces the claims out. A claim that should win is backed
    (``test_owner_claims_backed.py``)."""
    capture_outbox(monkeypatch)
    a = realdb.info("a")
    owner = a.users["cfo"]
    await _set_owner(realdb, a.org_id, owner)
    for _ in range(4):
        assert (await _start(realdb)).status_code == 201
        assert (await _cancel(realdb)).status_code == 204
        await _age_cancels(realdb, a.org_id, svc.CANCEL_COOLDOWN + timedelta(minutes=1))
    assert not hasattr(svc, "CANCEL_CAP")
    assert await _owner_mid(realdb, a.org_id) == await _mid(realdb, owner, a.org_id)


@pytest.mark.usefixtures("session_redis", "claims")
async def test_the_wait_is_short_when_the_workspace_has_no_owner(realdb, monkeypatch):
    capture_outbox(monkeypatch)
    a = realdb.info("a")
    assert await _owner_mid(realdb, a.org_id) is None
    r = await _start(realdb)
    assert r.status_code == 201, r.text
    assert r.json()["claim"]["expedited"] is True
    row = await _claim_row(realdb, a.org_id)
    assert row.completes_at - row.started_at == svc.EXPEDITED_WAIT


async def _owner_invitation(realdb, org_id, email, *, expires_at) -> uuid.UUID:
    from app.models.membership_invitation import MembershipInvitation

    async with realdb.control_sessionmaker()() as s:
        row = MembershipInvitation(
            organization_id=org_id,
            email=email,
            full_name="Named Owner",
            role_ids=[],
            token_hash=uuid.uuid4().hex + uuid.uuid4().hex,
            via="admin",
            expires_at=expires_at,
            makes_owner=True,
        )
        s.add(row)
        await s.execute(
            update(Organization).where(Organization.id == org_id).values(owner_handover_email=email)
        )
        await s.commit()
        return row.id


@pytest.mark.usefixtures("cleanup", "session_redis", "claims")
async def test_a_handover_nobody_completes_stops_blocking_the_claim(realdb, monkeypatch):
    """Fraud round-4 N5 (§703): while the named owner may still accept, a
    claim waits. Once the owner invitation has been expired for a week with
    no re-send, an admin who is not the partner's staff may claim, with the
    full wait when not independent; completion ends the handover; a re-send
    lapses the claim."""
    from app.models.membership_invitation import MembershipInvitation
    from app.services import admin_independence as ai

    sent = capture_outbox(monkeypatch)
    a = realdb.info("a")
    claimant = a.users["admin"]
    email = "named-owner@example.test"
    now = svc._now()
    inv = await _owner_invitation(realdb, a.org_id, email, expires_at=now + timedelta(days=1))
    r = await _start(realdb)
    assert r.status_code == 409 and _code(r) == "workspace_owner_handover_pending"
    # Expired, but not yet for a week.
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(MembershipInvitation)
            .where(MembershipInvitation.id == inv)
            .values(expires_at=now - svc.STALE_HANDOVER_AFTER + timedelta(hours=1))
        )
        await s.commit()
    assert _code(await _start(realdb)) == "workspace_owner_handover_pending"
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(MembershipInvitation)
            .where(MembershipInvitation.id == inv)
            .values(expires_at=now - svc.STALE_HANDOVER_AFTER - timedelta(hours=1))
        )
        # The claimant is a dependent admin: a partner's staffer made them one.
        await s.execute(
            update(Membership)
            .where(Membership.user_id == claimant, Membership.organization_id == a.org_id)
            .values(admin_grant_independent=False)
        )
        await s.commit()
    async with realdb.control_sessionmaker()() as s:
        mid = await _mid(realdb, claimant, a.org_id)
        assert mid not in await ai.independent_membership_ids(s, a.org_id)
    r = await _start(realdb)
    assert r.status_code == 201, r.text
    # Not independent: the full wait, even with no owner.
    assert r.json()["claim"]["expedited"] is False
    row = await _claim_row(realdb, a.org_id)
    assert row.completes_at - row.started_at == svc.CLAIM_WAIT
    assert (await _last_audit(realdb, "a", "workspace.owner_claim_started")).details[
        "handover_stale"
    ] is True

    # A re-send (the expiry moves forward) ends the claim.
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(MembershipInvitation)
            .where(MembershipInvitation.id == inv)
            .values(expires_at=now + timedelta(days=7))
        )
        await s.commit()
    result = await svc.sweep_once(now=now + timedelta(hours=1))
    assert result.lapsed == 1
    assert (await _claim_row(realdb, a.org_id)).resolution_reason == "claimant_not_independent"

    # Stale again and left alone, it completes: the claimant owns the
    # workspace, unconfirmed, and the handover is over.
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(MembershipInvitation)
            .where(MembershipInvitation.id == inv)
            .values(expires_at=now - svc.STALE_HANDOVER_AFTER - timedelta(hours=1))
        )
        await s.commit()
    assert (await _start(realdb)).status_code == 201
    row = await _claim_row(realdb, a.org_id)
    result = await svc.sweep_once(now=row.completes_at + timedelta(seconds=1))
    assert result.claimed == 1
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, a.org_id)
        assert org.owner_membership_id == await _mid(realdb, claimant, a.org_id)
        assert org.owner_handover_email is None and org.owner_confirmed_at is None
    del sent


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


# ---------------------------------------------------------------------------
# A held admin is no admin (round 5, §703)
# ---------------------------------------------------------------------------


async def _hold(realdb, org_id, user_id) -> None:
    """Hold the member's money roles (`admin` among them); the `owners`
    fixture lifts it afterwards."""
    from datetime import UTC, datetime

    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership)
            .where(Membership.user_id == user_id, Membership.organization_id == org_id)
            .values(roles_held_at=datetime.now(UTC), roles_held_by_event="test")
        )
        await s.commit()


@pytest.mark.usefixtures("session_redis", "claims")
async def test_a_held_admin_cannot_claim(realdb, monkeypatch):
    """An admin whose roles are held is not one of the workspace's admins
    until confirmed, so it is not eligible, and it neither counts as an
    independent admin for the owner's recovery nor keeps the last-admin
    guard satisfied."""
    from app.services import admin_independence as ai
    from app.services.admin_lockout import org_has_active_admin_outside

    sent = capture_outbox(monkeypatch)
    a = realdb.info("a")
    await _set_owner(realdb, a.org_id, a.users["cfo"])
    await _hold(realdb, a.org_id, a.users["admin"])
    r = await _start(realdb)
    assert r.status_code == 403 and _code(r) == "owner_claim_not_allowed"
    assert await _claim_row(realdb, a.org_id) is None
    assert not sent
    async with realdb.control_sessionmaker()() as s:
        assert await ai.admin_standings(s, a.org_id) == []
        assert not await ai.has_independent_admin(s, a.org_id)
        assert not await org_has_active_admin_outside(s, a.org_id, excluded_user_ids=[])
    # So the owner may recover their admin access, as with no admin at all.
    async with realdb.client(key="a", role="cfo") as c:
        me = (await c.get("/api/auth/me")).json()
        assert me["is_owner"] is True and me["can_recover_admin"] is True


@pytest.mark.usefixtures("cleanup", "session_redis", "claims")
async def test_a_held_admin_cannot_claim_a_stale_handover_either(realdb, monkeypatch):
    """The stale-handover branch (any admin not the partner's staff) reads
    the same definition: a held admin is not an admin there either."""
    capture_outbox(monkeypatch)
    a = realdb.info("a")
    claimant = a.users["admin"]
    now = svc._now()
    await _owner_invitation(
        realdb, a.org_id, "stale-owner@example.test", expires_at=now - timedelta(days=30)
    )
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership)
            .where(Membership.user_id == claimant, Membership.organization_id == a.org_id)
            .values(admin_grant_independent=False)
        )
        await s.commit()
    await _hold(realdb, a.org_id, claimant)
    r = await _start(realdb)
    assert r.status_code == 403 and _code(r) == "owner_claim_not_allowed"
    assert await _claim_row(realdb, a.org_id) is None


@pytest.mark.usefixtures("cleanup", "claims")
async def test_revoking_or_erasing_the_owner_invitation_never_holds_a_handover_open(realdb):
    """Round 5 (§703): staleness runs from the later of the newest owner
    invitation's expiry, a revoked one included, and the handover's own
    stamp. A revoke or an erasure moves neither, so withdrawing what was
    sent cannot keep the workspace waiting for ever."""
    from app.models.membership_invitation import MembershipInvitation

    a = realdb.info("a")
    now = svc._now()
    inv = await _owner_invitation(
        realdb, a.org_id, "gone-owner@example.test", expires_at=now - timedelta(days=30)
    )

    async def _stale(at, **org_values) -> bool:
        async with realdb.control_sessionmaker()() as s:
            if org_values:
                await s.execute(
                    update(Organization).where(Organization.id == a.org_id).values(**org_values)
                )
                await s.commit()
            return await svc.handover_stale(s, await s.get(Organization, a.org_id), now=at)

    # Sent (named or re-sent) a day ago: waiting, whatever the old expiry.
    assert not await _stale(now, owner_handover_sent_at=now - timedelta(days=1))
    assert await _stale(now + svc.STALE_HANDOVER_AFTER)
    # Revoked: the clock is where it was.
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(MembershipInvitation)
            .where(MembershipInvitation.id == inv)
            .values(revoked_at=now, expires_at=now + timedelta(days=1))
        )
        await s.commit()
    assert not await _stale(now + svc.STALE_HANDOVER_AFTER)
    assert await _stale(now + timedelta(days=1) + svc.STALE_HANDOVER_AFTER)
    # Erased: the stamp alone dates it.
    async with realdb.control_sessionmaker()() as s:
        await s.execute(delete(MembershipInvitation).where(MembershipInvitation.id == inv))
        await s.commit()
    assert not await _stale(now + timedelta(days=5))
    assert await _stale(now + svc.STALE_HANDOVER_AFTER)
    # Nothing dates it at all: still waiting.
    assert not await _stale(now + timedelta(days=365), owner_handover_sent_at=None)


@pytest.mark.usefixtures("session_redis", "claims")
async def test_a_withdrawal_holds_back_the_same_claimants_next_claim(realdb, monkeypatch):
    """Round 5 (§703): withdrawing starts the claimant's own cooldown, so
    start and withdraw cannot be traded to mail the owner and the admins on
    demand. Another admin is not held back by it."""
    sent = capture_outbox(monkeypatch)
    a = realdb.info("a")
    await _set_owner(realdb, a.org_id, a.users["cfo"])
    assert (await _start(realdb)).status_code == 201
    async with realdb.client(key="a", role="admin") as c:
        assert (await c.post(f"{URL}/withdraw")).status_code == 204
    sent.clear()
    r = await _start(realdb)
    assert r.status_code == 409 and _code(r) == "owner_claim_withdrawn_cooldown"
    assert r.json()["detail"]["params"]["until"]
    assert not sent  # nobody was mailed by the refused start
    async with _grant(realdb, a.users["ap_manager"], a.org_id):
        r = await _start(realdb, "ap_manager")
        assert r.status_code == 201, r.text
        async with realdb.client(key="a", role="ap_manager") as c:
            assert (await c.post(f"{URL}/withdraw")).status_code == 204
    # Past the cooldown, the first claimant may claim again.
    await _age_cancels(realdb, a.org_id, svc.CANCEL_COOLDOWN)
    assert (await _start(realdb)).status_code == 201


@pytest.mark.usefixtures("claims")
async def test_a_claim_whose_claimant_and_a_cosigner_have_left_names_neither(realdb):
    """``claim_view`` names members of THIS workspace only (decisions §734).
    A claimant whose membership here is gone since (their account still a
    member of another workspace) is shown with no name and no address, and a
    co-signer who left is not listed; one still here is."""
    from datetime import UTC, datetime

    from app.models.owner_claim import OwnerClaimCosignature
    from app.models.user import User
    from tests.members import add_member

    a, b = realdb.info("a"), realdb.info("b")
    gone_ids = [uuid.uuid4(), uuid.uuid4()]
    async with realdb.control_sessionmaker()() as s:
        for uid, name in zip(gone_ids, ("Departed Claimant", "Departed Cosigner"), strict=True):
            user = User(
                id=uid,
                email=f"departed-{uid}@example.test",
                full_name=name,
                hashed_password=None,
                organization_id=b.org_id,
                is_active=True,
                must_change_password=False,
            )
            s.add(user)
            await s.flush()
            # A member of b only: whatever they were in a has ended.
            await add_member(s, user, organization_id=b.org_id)
        present = a.users["ap_manager"]
        present_mid = (
            await s.execute(
                select(Membership.id).where(
                    Membership.user_id == present, Membership.organization_id == a.org_id
                )
            )
        ).scalar_one()
        now = datetime.now(UTC)
        claim = OwnerClaim(
            organization_id=a.org_id,
            claimant_membership_id=uuid.uuid4(),
            claimant_user_id=gone_ids[0],
            completes_at=now + timedelta(days=7),
        )
        s.add(claim)
        await s.flush()
        for uid, mid, at in (
            (gone_ids[1], uuid.uuid4(), now - timedelta(minutes=2)),
            (present, present_mid, now - timedelta(minutes=1)),
        ):
            s.add(
                OwnerClaimCosignature(
                    claim_id=claim.id,
                    organization_id=a.org_id,
                    user_id=uid,
                    membership_id=mid,
                    signed_at=at,
                )
            )
        await s.commit()
    try:
        async with realdb.control_sessionmaker()() as s:
            view = await svc.claim_view(s, a.org_id)
            present_name = (await s.get(User, present)).full_name
        assert view is not None and view.claimant_user_id == gone_ids[0]
        assert (view.claimant_name, view.claimant_email) == ("", "")
        assert [(c.user_id, c.name) for c in view.cosigners] == [(present, present_name)]
        assert "Departed" not in repr(view) and "departed-" not in repr(view)
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                delete(OwnerClaimCosignature).where(
                    OwnerClaimCosignature.organization_id == a.org_id
                )
            )
            await s.execute(delete(User).where(User.id.in_(gone_ids)))
            await s.commit()


# ---------------------------------------------------------------------------
# `/api/auth/me` `can_claim_owner`: the route's own verdict (decisions §898)
# ---------------------------------------------------------------------------


async def _offer(realdb, role="admin") -> tuple[bool, bool]:
    """``(can_claim_owner, workspace_without_owner)`` as ``/me`` tells ``role``."""
    async with realdb.client(key="a", role=role) as c:
        me = (await c.get("/api/auth/me")).json()
    return me["can_claim_owner"], me["workspace_without_owner"]


@pytest.mark.usefixtures("session_redis", "claims")
async def test_me_offers_the_claim_to_an_admin_of_a_workspace_with_no_owner(realdb, monkeypatch):
    capture_outbox(monkeypatch)
    a = realdb.info("a")
    assert await _owner_mid(realdb, a.org_id) is None
    assert await _offer(realdb) == (True, True)
    # Not an admin: nothing to offer, though the workspace still has no owner.
    assert await _offer(realdb, "cfo") == (False, True)
    # The route agrees, and an open claim ends the offer for its claimant.
    assert (await _start(realdb)).status_code == 201
    assert await _offer(realdb) == (False, True)


@pytest.mark.usefixtures("session_redis", "claims")
async def test_me_offers_the_claim_against_an_owner_and_never_to_the_owner(realdb, monkeypatch):
    capture_outbox(monkeypatch)
    a = realdb.info("a")
    await _set_owner(realdb, a.org_id, a.users["admin"])
    assert await _offer(realdb) == (False, False)
    r = await _start(realdb)
    assert r.status_code == 409 and _code(r) == "workspace_owner_already"
    await _set_owner(realdb, a.org_id, a.users["cfo"])
    assert await _offer(realdb) == (True, False)
    assert await _offer(realdb, "cfo") == (False, False)


@pytest.mark.usefixtures("session_redis", "claims")
async def test_me_does_not_offer_the_claim_to_a_held_admin(realdb, monkeypatch):
    capture_outbox(monkeypatch)
    a = realdb.info("a")
    await _set_owner(realdb, a.org_id, a.users["cfo"])
    await _hold(realdb, a.org_id, a.users["admin"])
    assert await _offer(realdb) == (False, False)
    assert _code(await _start(realdb)) == "owner_claim_not_allowed"


@pytest.mark.usefixtures("cleanup", "session_redis", "claims")
async def test_me_offers_the_claim_only_once_the_handover_is_stale(realdb, monkeypatch):
    """A dependent admin is offered the claim exactly when the route would
    take it: not while the named owner may still accept, then once the
    handover has gone stale."""
    from app.models.membership_invitation import MembershipInvitation

    capture_outbox(monkeypatch)
    a = realdb.info("a")
    now = svc._now()
    inv = await _owner_invitation(
        realdb, a.org_id, "named-owner@example.test", expires_at=now + timedelta(days=1)
    )
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership)
            .where(Membership.user_id == a.users["admin"], Membership.organization_id == a.org_id)
            .values(admin_grant_independent=False)
        )
        await s.commit()
    assert await _offer(realdb) == (False, True)
    assert _code(await _start(realdb)) == "workspace_owner_handover_pending"
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(MembershipInvitation)
            .where(MembershipInvitation.id == inv)
            .values(expires_at=now - svc.STALE_HANDOVER_AFTER - timedelta(hours=1))
        )
        await s.commit()
    assert await _offer(realdb) == (True, True)
    assert (await _start(realdb)).status_code == 201


@pytest.mark.usefixtures("session_redis", "claims")
async def test_a_cooldown_does_not_hide_the_offer_whose_refusal_names_the_date(realdb, monkeypatch):
    capture_outbox(monkeypatch)
    a = realdb.info("a")
    await _set_owner(realdb, a.org_id, a.users["cfo"])
    assert (await _start(realdb)).status_code == 201
    assert (await _cancel(realdb)).status_code == 204
    assert await _offer(realdb) == (True, False)
    r = await _start(realdb)
    assert r.status_code == 409 and r.json()["detail"]["params"]["until"]
