# ruff: noqa: F811 -- shared fixtures imported from test_membership_sessions
"""A person changing their own account's address (decisions §952).

Written from the abuse cases: each test names what somebody would try.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, func, select, update

from app.models.audit_outbox import AuditOutbox
from app.models.email_change import EmailChangeRequest
from app.models.membership import Membership
from app.models.membership_invitation import MembershipInvitation
from app.models.organization import Organization
from app.models.owner_claim import OwnerClaim
from app.models.signup import EmailVerification
from app.models.user import Role, User
from app.models.workflow import AuditLog
from app.services import audit_outbox, email_change, report_leavers
from app.services.post_commit import drain_post_commit
from app.utils.detached_tasks import drain_detached
from app.utils.passwords import pwd_context
from tests.members import add_member
from tests.test_membership_sessions import (  # noqa: F401
    PASSWORD,
    _client_with,
    _idp_session,
    _sign_in,
    session_redis,
)
from tests.test_privacy_remaining_data import _recipient_audits, _schedule, _schedule_row

pytestmark = pytest.mark.asyncio

URL = "/api/auth/account/email"
STEP_UP = {"password": PASSWORD}


@pytest.fixture
def outbox(monkeypatch):
    from app.config import settings
    from app.services.email_adapters.console_adapter import ConsoleAdapter

    monkeypatch.setattr(settings, "tenant_url_template", "https://{slug}.feohledger.test")
    sent: list = []

    async def _send(self, message):
        sent.append(message)

    monkeypatch.setattr(ConsoleAdapter, "send", _send)
    return sent


@pytest.fixture
async def person(realdb, session_redis, outbox):
    """One account: a clerk in ``a`` and in ``b``. Everything it left behind on
    the control plane goes with it."""
    a, b = realdb.info("a"), realdb.info("b")
    uid = uuid.uuid4()
    email = f"addr-{uid.hex[:10]}@old.test"
    async with realdb.control_sessionmaker()() as s:
        clerk = await s.scalar(
            select(Role.id).where(Role.name == "ap_clerk", Role.organization_id.is_(None))
        )
        user = User(
            id=uid,
            email=email,
            full_name="Ada Address",
            hashed_password=pwd_context.hash(PASSWORD),
            is_active=True,
            organization_id=a.org_id,
            must_change_password=False,
        )
        s.add(user)
        await s.flush()
        in_a = await add_member(s, user, role_ids=[clerk])
        user.membership = None
        in_b = await add_member(s, user, organization_id=b.org_id, role_ids=[clerk])
        await s.commit()
        f = {
            "user_id": uid,
            "email": email,
            "new": f"addr-{uid.hex[:10]}@new.test",
            "a": a,
            "b": b,
            "membership_a": in_a.id,
            "membership_b": in_b.id,
        }
    yield f
    await drain_detached()
    await drain_post_commit()
    async with realdb.control_sessionmaker()() as s:
        await s.execute(delete(AuditOutbox).where(AuditOutbox.entity_id == uid))
        await s.execute(delete(OwnerClaim).where(OwnerClaim.claimant_user_id == uid))
        await s.execute(
            delete(MembershipInvitation).where(MembershipInvitation.email.in_([email, f["new"]]))
        )
        await s.execute(
            delete(EmailVerification).where(EmailVerification.email.in_([email, f["new"]]))
        )
        await s.execute(delete(User).where(User.email.in_([email, f["new"]])))
        await s.commit()


async def _account(realdb, uid) -> User:
    async with realdb.control_sessionmaker()() as s:
        return await s.get(User, uid)


async def _set_org(realdb, org_id, **values) -> None:
    async with realdb.control_sessionmaker()() as s:
        await s.execute(update(Organization).where(Organization.id == org_id).values(**values))
        await s.commit()


async def _trail(realdb, key, action, uid) -> list[dict]:
    async with realdb.sessionmaker(key)() as s:
        rows = await s.execute(
            select(AuditLog.details).where(AuditLog.action == action, AuditLog.actor_id == uid)
        )
        return [dict(d or {}) for d in rows.scalars()]


def _token(outbox, to: str) -> str:
    found = [re.search(r"confirm-email\?token=(\S+)", m.body_text) for m in outbox if m.to == to]
    return [x for x in found if x][-1].group(1)


async def _ask(realdb, f, token, **over):
    async with _client_with(realdb, "a", token) as c:
        r = await c.post(URL, json={"new_email": f["new"], "step_up": STEP_UP, **over})
    await drain_detached()
    return r


async def _confirm(realdb, token, mailed, key="a"):
    async with _client_with(realdb, key, token) as c:
        r = await c.post(f"{URL}/confirm", json={"token": mailed})
    await drain_detached()
    return r


def _code(r) -> str:
    return r.json()["detail"]["code"]


async def _login(realdb, email, password=PASSWORD, key="a"):
    async with realdb.client(key=key, role=None) as c:
        return await c.post("/api/auth/login", json={"email": email, "password": password})


# --- who may ask --------------------------------------------------------------


async def test_a_workspaces_identity_provider_reaches_none_of_it(realdb, person, outbox):
    """Its session says one thing on every route, whatever else is true of the
    account, and leaves no request behind."""
    idp = await _idp_session(person, "a")
    async with _client_with(realdb, "a", idp) as c:
        asked = await c.post(URL, json={"new_email": person["new"], "step_up": STEP_UP})
        cancelled = await c.delete(URL)
        confirmed = await c.post(f"{URL}/confirm", json={"token": "x"})
        seen = await c.get(URL)
    for r in (asked, cancelled, confirmed):
        assert (r.status_code, _code(r)) == (403, "account_proof_required")
    assert seen.json() == {
        "can_change": False,
        "reason": "account_proof_required",
        "pending": None,
    }
    await drain_detached()
    assert outbox == []


async def test_a_waiting_request_is_not_shown_to_an_identity_providers_session(realdb, person):
    own = await _sign_in(realdb, "a", person)
    assert (await _ask(realdb, person, own)).status_code == 202
    async with _client_with(realdb, "b", await _idp_session(person, "b")) as c:
        assert (await c.get(URL)).json()["pending"] is None
    async with _client_with(realdb, "a", own) as c:
        assert (await c.get(URL)).json()["pending"]["new_email"] == person["new"]


@pytest.mark.parametrize("step_up", [None, {"password": "not-the-password"}])
async def test_a_stolen_session_without_the_password_asks_for_nothing(
    realdb, person, outbox, step_up
):
    r = await _ask(realdb, person, await _sign_in(realdb, "a", person), step_up=step_up)
    assert r.status_code in (400, 401, 403)
    assert outbox == []
    async with realdb.control_sessionmaker()() as s:
        assert (
            await s.scalar(
                select(func.count())
                .select_from(EmailChangeRequest)
                .where(EmailChangeRequest.user_id == person["user_id"])
            )
            == 0
        )


@pytest.mark.parametrize(
    ("typed", "code"),
    [
        ("", "email_change_address_invalid"),
        ("nobody", "email_change_address_invalid"),
        ("erased+1@redacted.invalid", "email_change_address_invalid"),
        ("a@b.test\nBcc: c@d.test", "email_change_address_invalid"),
        ("SAME", "email_change_same_address"),
    ],
)
async def test_addresses_that_are_refused(realdb, person, typed, code):
    typed = f"  {person['email'].upper()} " if typed == "SAME" else typed
    r = await _ask(realdb, person, await _sign_in(realdb, "a", person), new_email=typed)
    assert (r.status_code, _code(r)) == (422, code)


# --- asking -------------------------------------------------------------------


async def test_asking_changes_nothing_and_tells_the_present_address(realdb, person, outbox):
    own = await _sign_in(realdb, "a", person)
    r = await _ask(realdb, person, own, new_email=person["new"].upper())
    assert r.status_code == 202
    assert r.json()["new_email"] == person["new"]
    assert (await _account(realdb, person["user_id"])).email == person["email"]
    assert (await _login(realdb, person["email"])).status_code == 200

    notice, link = outbox
    assert (notice.to, link.to) == (person["email"], person["new"])
    # The old mailbox is not told the whole address, and never the link; a
    # mistyped new one is not told whose account it is.
    assert person["new"] not in notice.body_text
    assert "token=" not in notice.body_text
    assert "Ada" not in link.body_text and person["email"] not in link.body_text

    async with realdb.control_sessionmaker()() as s:
        row = await s.scalar(
            select(EmailChangeRequest).where(EmailChangeRequest.user_id == person["user_id"])
        )
    assert row.token_hash == email_change.hash_token(_token(outbox, person["new"]))
    # Recorded where it was asked, without the address; nowhere else.
    (said,) = await _trail(realdb, "a", email_change.REQUESTED_ACTION, person["user_id"])
    assert said["step_up"] == ["password"]
    assert person["new"] not in str(said)
    assert await _trail(realdb, "b", email_change.REQUESTED_ACTION, person["user_id"]) == []


async def test_the_answer_never_says_the_address_has_an_account(
    realdb, person, outbox, monkeypatch
):
    """Same status and body, and the lookup is not on the response path: with
    the mails held back, the answer is already out."""
    own = await _sign_in(realdb, "a", person)
    held = asyncio.Event()
    real = email_change.send_request_mails

    async def _held(**kwargs):
        await held.wait()
        await real(**kwargs)

    monkeypatch.setattr(email_change, "send_request_mails", _held)
    taken = realdb.email("b", "ap_clerk")
    answers = []
    async with _client_with(realdb, "a", own) as c:
        for address in (person["new"], taken):
            answers.append(await c.post(URL, json={"new_email": address, "step_up": STEP_UP}))
    assert outbox == []
    held.set()
    await drain_detached()
    free, held_elsewhere = answers
    assert free.status_code == held_elsewhere.status_code == 202
    assert free.json().keys() == held_elsewhere.json().keys()
    # Its holder is told, with no link and nothing of who asked.
    (told,) = [m for m in outbox if m.to == taken]
    assert "token=" not in told.body_text
    assert person["email"] not in told.body_text and "Ada" not in told.body_text


async def test_requests_are_budgeted_per_account_and_per_address(realdb, person):
    from app.api import account_email

    own = await _sign_in(realdb, "a", person)
    codes = [(await _ask(realdb, person, own)).status_code for _ in range(4)]
    assert codes == [202] * account_email.ADDRESS_RATE_LIMIT_PER_HOUR + [429]
    other = {"new_email": f"x-{person['new']}"}
    assert (await _ask(realdb, person, own, **other)).status_code == 202
    assert (await _ask(realdb, person, own, **other)).status_code == 429


# --- confirming ---------------------------------------------------------------


async def test_the_change_and_everything_that_ends_with_it(realdb, person, outbox, session_redis):
    from app.services import mfa, password_reset

    uid = person["user_id"]
    own = await _sign_in(realdb, "a", person)
    elsewhere = await _sign_in(realdb, "b", person)
    assert (await _ask(realdb, person, own)).status_code == 202
    mailed = _token(outbox, person["new"])

    reset = await password_reset.issue_reset_token(uid, organization_id=person["a"].org_id)
    otp = await mfa.issue_email_otp(uid)
    async with realdb.control_sessionmaker()() as s:
        invitation = MembershipInvitation(
            organization_id=person["b"].org_id,
            email=person["email"],
            invited_user_id=uid,
            full_name="Ada",
            token_hash=email_change.hash_token("invite-me"),
            via="admin",
            expires_at=datetime.now(UTC) + timedelta(days=1),
        )
        s.add(invitation)
        s.add(
            EmailVerification(
                token=f"t{uid.hex}",
                email=person["email"],
                company_name="C",
                slug=f"s{uid.hex[:8]}",
                admin_name="Ada",
                expires_at=datetime.now(UTC) + timedelta(days=1),
            )
        )
        await s.commit()
        invitation_id = invitation.id
    outbox.clear()

    r = await _confirm(realdb, own, mailed)
    assert r.status_code == 200, r.text
    assert r.json() == {"email": person["new"]}

    account = await _account(realdb, uid)
    assert account.email == person["new"] and account.email_changed_at is not None
    assert (await _login(realdb, person["email"])).status_code == 401
    # This session stays, the others end in every workspace.
    async with _client_with(realdb, "a", own) as c:
        assert (await c.get("/api/auth/me")).json()["email"] == person["new"]
    async with _client_with(realdb, "b", elsewhere) as c:
        assert (await c.get("/api/auth/me")).status_code == 401
    assert (await _login(realdb, person["new"])).status_code == 200

    # What the old mailbox still holds opens nothing.
    assert await password_reset.peek_reset_token(reset) is None
    assert not await mfa.verify_email_otp(uid, otp)
    async with realdb.control_sessionmaker()() as s:
        kept = await s.get(MembershipInvitation, invitation_id)
        assert kept.token_hash != email_change.hash_token("invite-me")
        # Still on the inviting workspace's roster, which is told nothing.
        assert (kept.email, kept.revoked_at) == (person["email"], None)
        assert (
            await s.scalar(
                select(func.count())
                .select_from(EmailVerification)
                .where(EmailVerification.email == person["email"])
            )
            == 0
        )
    (told,) = outbox
    assert told.to == person["email"] and person["new"] not in told.body_text

    # Single use.
    again = await _confirm(realdb, own, mailed)
    assert (again.status_code, _code(again)) == (410, "email_change_invalid")


async def test_each_workspace_is_told_of_its_own_member_only(realdb, person, outbox):
    """One whose membership has ended learns that the address changed and not
    what to; none is told of another."""
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership)
            .where(Membership.id == person["membership_b"])
            .values(is_active=False)
        )
        await s.commit()
    own = await _sign_in(realdb, "a", person)
    await _ask(realdb, person, own)
    assert (await _confirm(realdb, own, _token(outbox, person["new"]))).status_code == 200
    (in_a,) = await _trail(realdb, "a", email_change.CHANGED_ACTION, person["user_id"])
    (in_b,) = await _trail(realdb, "b", email_change.CHANGED_ACTION, person["user_id"])
    assert in_a == {
        "changed_fields": ["email"],
        "previous_email": person["email"],
        "email": person["new"],
    }
    assert in_b == {"changed_fields": ["email"]}


async def test_the_token_alone_or_the_session_alone_changes_nothing(realdb, person, outbox):
    """The mistyped address: its reader holds a live token and signs in as
    themselves."""
    await _ask(realdb, person, await _sign_in(realdb, "a", person))
    mailed = _token(outbox, person["new"])
    stranger = {"email": realdb.email("a", "ap_clerk")}
    r = await _confirm(realdb, await _sign_in(realdb, "a", stranger), mailed)
    assert (r.status_code, _code(r)) == (410, "email_change_invalid")
    async with realdb.client(key="a", role=None) as c:
        assert (await c.post(f"{URL}/confirm", json={"token": mailed})).status_code == 401
    r = await _confirm(realdb, await _sign_in(realdb, "a", person), "guess")
    assert (r.status_code, _code(r)) == (410, "email_change_invalid")
    assert (await _account(realdb, person["user_id"])).email == person["email"]


@pytest.mark.parametrize("how", ["expired", "replaced", "cancelled", "renamed"])
async def test_a_link_that_no_longer_stands(realdb, person, outbox, how):
    own = await _sign_in(realdb, "a", person)
    await _ask(realdb, person, own)
    mailed = _token(outbox, person["new"])
    if how == "replaced":
        await _ask(realdb, person, own, new_email=f"y-{person['new']}")
    elif how == "cancelled":
        async with _client_with(realdb, "a", own) as c:
            assert (await c.delete(URL)).status_code == 204
        assert len(await _trail(realdb, "a", email_change.CANCELLED_ACTION, person["user_id"])) == 1
    else:
        async with realdb.control_sessionmaker()() as s:
            if how == "expired":
                await s.execute(
                    update(EmailChangeRequest)
                    .where(EmailChangeRequest.user_id == person["user_id"])
                    .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
                )
            else:
                # An administrator renamed them meanwhile.
                await s.execute(
                    update(User)
                    .where(User.id == person["user_id"])
                    .values(email=f"z-{person['email']}")
                )
            await s.commit()
    r = await _confirm(realdb, own, mailed)
    assert (r.status_code, _code(r)) == (410, "email_change_invalid")
    assert (await _account(realdb, person["user_id"])).email != person["new"]
    if how == "renamed":
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(User).where(User.id == person["user_id"]).values(email=person["email"])
            )
            await s.commit()


async def test_an_address_taken_meanwhile_is_the_same_refusal(realdb, person, outbox):
    """The unique index decides, whatever the case it was stored in."""
    own = await _sign_in(realdb, "a", person)
    await _ask(realdb, person, own)
    async with realdb.control_sessionmaker()() as s:
        rival = User(
            id=uuid.uuid4(),
            email=person["new"].upper(),
            full_name="Rival",
            organization_id=person["b"].org_id,
        )
        s.add(rival)
        await s.commit()
        rival_id = rival.id
    try:
        mailed = _token(outbox, person["new"])
        r = await _confirm(realdb, own, mailed)
        assert (r.status_code, _code(r)) == (410, "email_change_invalid")
        assert (await _account(realdb, person["user_id"])).email == person["email"]
        assert await _trail(realdb, "a", email_change.CHANGED_ACTION, person["user_id"]) == []
        async with _client_with(realdb, "a", own) as c:
            assert (await c.get(URL)).json()["pending"] is None
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(delete(User).where(User.id == rival_id))
            await s.commit()


async def test_pressed_twice_at_once_changes_it_once(realdb, person, outbox):
    own = await _sign_in(realdb, "a", person)
    await _ask(realdb, person, own)
    mailed = _token(outbox, person["new"])
    both = await asyncio.gather(*(_confirm(realdb, own, mailed) for _ in range(2)))
    assert sorted(r.status_code for r in both) == [200, 410]
    assert len(await _trail(realdb, "a", email_change.CHANGED_ACTION, person["user_id"])) == 1


async def test_nothing_changes_when_the_old_links_cannot_be_ended(
    realdb, person, outbox, monkeypatch
):
    own = await _sign_in(realdb, "a", person)
    await _ask(realdb, person, own)

    async def _down(user_id):
        raise ConnectionError("store down")

    monkeypatch.setattr(email_change.password_reset, "revoke_outstanding", _down)
    mailed = _token(outbox, person["new"])
    r = await _confirm(realdb, own, mailed)
    assert (r.status_code, _code(r)) == (503, "email_change_unavailable")
    assert (await _account(realdb, person["user_id"])).email == person["email"]
    monkeypatch.undo()


# --- accounts whose address is not only theirs --------------------------------


@pytest.mark.parametrize("by", ["sso", "scim"])
@pytest.mark.parametrize("ended", [False, True])
async def test_an_address_a_directory_matches_on_is_refused(realdb, person, outbox, by, ended):
    """Changed here alone, that provider's next sign-in under the old address
    would open a second account, past an ended membership too. Asked again at
    confirmation, since a workspace can turn it on in between."""
    own = await _sign_in(realdb, "a", person)
    await _ask(realdb, person, own)
    mailed = _token(outbox, person["new"])
    org_id = person["b"].org_id
    async with realdb.control_sessionmaker()() as s:
        before = (await s.get(Organization, org_id)).settings
        await s.execute(
            update(Membership)
            .where(Membership.id == person["membership_b"])
            .values(is_active=not ended)
        )
        await s.commit()
    if by == "sso":
        await _set_org(realdb, org_id, settings={**(before or {}), "sso": {"enabled": True}})
    else:
        await _set_org(realdb, org_id, scim_bearer_hash=uuid.uuid4().hex)
    try:
        for r in (await _confirm(realdb, own, mailed), await _ask(realdb, person, own)):
            assert (r.status_code, _code(r)) == (409, "email_change_managed")
        async with _client_with(realdb, "a", own) as c:
            seen = (await c.get(URL)).json()
        assert (seen["can_change"], seen["reason"]) == (False, "email_change_managed")
        assert (await _account(realdb, person["user_id"])).email == person["email"]
    finally:
        await _set_org(realdb, org_id, settings=before, scim_bearer_hash=None)


async def test_the_new_address_opens_no_other_workspaces_identity(realdb, person, outbox):
    """An identity provider asserting the new address still finds only its own
    members: this account is not one of a workspace it does not belong to."""
    from app.services.identity_provisioning import EmailInOtherWorkspace, jit_provision

    async with realdb.control_sessionmaker()() as s:
        await s.execute(delete(Membership).where(Membership.id == person["membership_b"]))
        await s.commit()
    own = await _sign_in(realdb, "a", person)
    await _ask(realdb, person, own)
    assert (await _confirm(realdb, own, _token(outbox, person["new"]))).status_code == 200
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, person["b"].org_id)
        with pytest.raises(EmailInOtherWorkspace):
            await jit_provision(s, org, person["new"], "sub-1", "okta", {})


async def test_an_open_ownership_claim_or_owner_invitation_holds_the_address(
    realdb, person, outbox
):
    own = await _sign_in(realdb, "a", person)
    now = datetime.now(UTC)
    claim = OwnerClaim(
        organization_id=person["a"].org_id,
        claimant_membership_id=person["membership_a"],
        claimant_user_id=person["user_id"],
        completes_at=now + timedelta(days=7),
    )
    invitation = MembershipInvitation(
        organization_id=person["b"].org_id,
        email=person["email"],
        invited_user_id=person["user_id"],
        full_name="Ada",
        token_hash=uuid.uuid4().hex,
        via="admin",
        makes_owner=True,
        expires_at=now + timedelta(days=1),
    )
    for row, settled in ((claim, {"resolved_at": now}), (invitation, {"revoked_at": now})):
        async with realdb.control_sessionmaker()() as s:
            s.add(row)
            await s.commit()
        r = await _ask(realdb, person, own)
        assert (r.status_code, _code(r)) == (409, "email_change_ownership_open")
        async with realdb.control_sessionmaker()() as s:
            model = type(row)
            await s.execute(update(model).where(model.id == row.id).values(**settled))
            await s.commit()
    assert (await _ask(realdb, person, own)).status_code == 202


# --- what else the old mailbox held -------------------------------------------


async def test_an_approval_link_mailed_before_the_change_is_refused(realdb, person):
    from app.api.email_actions import _load_reviewer
    from app.services.email_action_token import build_action_token, verify_action_token

    changed_at = datetime.now(UTC)
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(User).where(User.id == person["user_id"]).values(email_changed_at=changed_at)
        )
        await s.commit()

    def _minted(at: float):
        token = build_action_token(
            tenant_slug="x",
            invoice_id=uuid.uuid4(),
            actor_id=person["user_id"],
            action="approve",
            facts="f",
            signing_key="k",
            ttl_hours=72,
            now=at,
        )
        return verify_action_token(token, "k")

    t = changed_at.timestamp()
    async with realdb.control_sessionmaker()() as s:
        org_id = person["a"].org_id
        assert await _load_reviewer(s, _minted(t - 60), org_id) is None
        assert await _load_reviewer(s, _minted(t + 60), org_id) is not None


async def test_a_reset_link_in_flight_is_not_mailed_to_the_old_address(realdb, person, outbox):
    """The forgot-password mail is sent off the response path, from the address
    the request read."""
    from app.api.auth import _issue_and_send_reset

    asked = dict(user_id=person["user_id"], org_id=person["a"].org_id, full_name="Ada", ip=None)
    await _issue_and_send_reset(to=person["email"], **asked)
    assert [m.to for m in outbox] == [person["email"]]
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(User).where(User.id == person["user_id"]).values(email=person["new"])
        )
        await s.commit()
    await _issue_and_send_reset(to=person["email"], **asked)
    assert len(outbox) == 1


async def test_no_address_reaches_the_logs(realdb, person, outbox, caplog, monkeypatch):
    from app.services.email_adapters.console_adapter import ConsoleAdapter

    own = await _sign_in(realdb, "a", person)
    with caplog.at_level(logging.DEBUG, logger="app"):
        await _ask(realdb, person, own)
        mailed = _token(outbox, person["new"])

        async def _refuse(self, message):
            raise RuntimeError(f"550 {message.to} unknown")

        monkeypatch.setattr(ConsoleAdapter, "send", _refuse)
        assert (await _confirm(realdb, own, mailed)).status_code == 200
    text = caplog.text
    assert "change notice" in text
    assert person["email"] not in text and person["new"] not in text and mailed not in text


async def test_expired_requests_are_purged_and_live_ones_kept(realdb, person):
    from app.services.signup_verifications import purge_expired_once

    own = await _sign_in(realdb, "a", person)
    await _ask(realdb, person, own)
    await purge_expired_once()
    async with _client_with(realdb, "a", own) as c:
        assert (await c.get(URL)).json()["pending"] is not None
    await purge_expired_once(now=datetime.now(UTC) + timedelta(days=2))
    async with realdb.control_sessionmaker()() as s:
        assert (
            await s.scalar(
                select(EmailChangeRequest.id).where(EmailChangeRequest.user_id == person["user_id"])
            )
        ) is None


# --- the address lists of each workspace --------------------------------------

STAYS = "outside@accountant.test"


async def _changed(realdb, f, outbox) -> str:
    """The change made and carried out everywhere; the session that made it."""
    own = await _sign_in(realdb, "a", f)
    await _ask(realdb, f, own)
    r = await _confirm(realdb, own, _token(outbox, f["new"]))
    assert r.status_code == 200, r.text
    await drain_post_commit()
    return own


async def _listed(realdb, key, schedule_id) -> list[str]:
    return (await _schedule_row(realdb, key, schedule_id)).recipients


async def _contact(realdb, org_id) -> str | None:
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, org_id)
        return ((org.settings or {}).get("privacy_contact") or {}).get("email")


@pytest.fixture
async def contact_in_a(realdb, person):
    org_id = person["a"].org_id
    async with realdb.control_sessionmaker()() as s:
        before = (await s.get(Organization, org_id)).settings
    await _set_org(
        realdb,
        org_id,
        settings={**(before or {}), "privacy_contact": {"email": person["email"]}},
    )
    yield org_id
    await _set_org(realdb, org_id, settings=before)


async def _set_membership(realdb, membership_id, *, active: bool) -> None:
    async with realdb.control_sessionmaker()() as s:
        (await s.get(Membership, membership_id)).is_active = active
        await s.commit()


async def _moves(realdb, uid) -> list[AuditOutbox]:
    async with realdb.control_sessionmaker()() as s:
        return list(
            (
                await s.execute(
                    select(AuditOutbox)
                    .where(
                        AuditOutbox.entity_id == uid, AuditOutbox.action == report_leavers.RENAMED
                    )
                    .order_by(AuditOutbox.created_at)
                )
            ).scalars()
        )


async def test_the_address_follows_in_reports_and_the_privacy_contact(
    realdb, person, outbox, contact_in_a
):
    old, new = person["email"], person["new"]
    listed = await _schedule(realdb, "a", [STAYS, f" {old.upper()}"])
    both = await _schedule(realdb, "a", [new, old])
    in_b = await _schedule(realdb, "b", [old])
    await _changed(realdb, person, outbox)

    assert await _listed(realdb, "a", listed) == [STAYS, new]
    assert await _listed(realdb, "a", both) == [new]
    assert await _listed(realdb, "b", in_b) == [new]
    assert await _contact(realdb, contact_in_a) == new
    (row,) = await _recipient_audits(realdb, "a", listed)
    assert row.details["reason"] == report_leavers.REASON_RENAMED
    async with realdb.sessionmaker("a")() as s:
        (moved,) = (
            await s.execute(
                select(AuditLog.details).where(
                    AuditLog.action == "organization.privacy_contact_updated",
                    AuditLog.correlation_id == row.correlation_id,
                )
            )
        ).scalars()
    for said in (str(row.details), str(moved)):
        assert old not in said and new not in said
    # Carried out, and the queue keeps no address.
    owed = await _moves(realdb, person["user_id"])
    assert len(owed) == 2 and all(o.delivered_at and o.details == {} for o in owed)


async def test_an_address_another_member_took_over_stays_the_privacy_contact(
    realdb, person, contact_in_a
):
    """The mailbox is that member's now, on the reports and as the contact."""
    old, uid = person["email"], uuid.uuid4()
    async with realdb.control_sessionmaker()() as s:
        (await s.get(User, person["user_id"])).email = person["new"]
        await s.flush()
        s.info.clear()  # the move is still owed
        await s.commit()
        other = User(
            id=uid,
            email=old,
            full_name="Next Holder",
            is_active=True,
            organization_id=contact_in_a,
        )
        s.add(other)
        await s.flush()
        await add_member(s, other)
        await s.commit()
    (row,) = [
        o for o in await _moves(realdb, person["user_id"]) if o.organization_id == contact_in_a
    ]
    await audit_outbox.deliver_now([row.id])
    assert await _contact(realdb, contact_in_a) == old


async def test_a_workspace_the_person_has_left_is_not_given_the_new_address(realdb, person, outbox):
    await _set_membership(realdb, person["membership_b"], active=False)
    await drain_post_commit()
    # Put back by an admin since: that workspace's own choice.
    in_b = await _schedule(realdb, "b", [person["email"]])
    await _changed(realdb, person, outbox)
    assert await _listed(realdb, "b", in_b) == [person["email"]]


@pytest.mark.parametrize("first", ["move", "removal"])
async def test_a_change_then_a_removal_leaves_neither_address(
    realdb, person, outbox, monkeypatch, first
):
    """Neither has been carried out when the membership ends: whichever is
    first, both addresses go."""
    old, new = person["email"], person["new"]
    schedule_id = await _schedule(realdb, "a", [old, STAYS])
    already = await _schedule(realdb, "a", [new, STAYS])

    real = audit_outbox.deliver_now

    async def _down(row_ids):
        return None

    monkeypatch.setattr(audit_outbox, "deliver_now", _down)
    await _changed(realdb, person, outbox)
    await _set_membership(realdb, person["membership_a"], active=False)
    await drain_post_commit()
    monkeypatch.setattr(audit_outbox, "deliver_now", real)
    assert await _listed(realdb, "a", schedule_id) == [old, STAYS]

    async with realdb.control_sessionmaker()() as s:
        owed = {
            action: row_id
            for row_id, action in (
                await s.execute(
                    select(AuditOutbox.id, AuditOutbox.action).where(
                        AuditOutbox.entity_id == person["user_id"],
                        AuditOutbox.organization_id == person["a"].org_id,
                        AuditOutbox.action.in_(report_leavers.JOBS),
                    )
                )
            ).all()
        }
    order = [owed[report_leavers.RENAMED], owed[report_leavers.LEFT]]
    for row_id in order if first == "move" else reversed(order):
        await audit_outbox.deliver_now([row_id])
    assert await _listed(realdb, "a", schedule_id) == [STAYS]
    assert await _listed(realdb, "a", already) == [STAYS]


async def test_a_removal_waits_for_a_move_that_found_them_in_force(
    realdb, person, outbox, monkeypatch
):
    """The move has read "in force" and not yet written when the membership
    ends and its removal is carried out."""
    schedule_id = await _schedule(realdb, "a", [person["email"], STAYS])
    reading, go_on = asyncio.Event(), asyncio.Event()
    real = report_leavers._address_in_force

    async def _held(control_db, organization_id, user_id):
        found = await real(control_db, organization_id, user_id)
        if organization_id == person["a"].org_id:
            reading.set()
            await go_on.wait()
        return found

    monkeypatch.setattr(report_leavers, "_address_in_force", _held)
    own = await _sign_in(realdb, "a", person)
    await _ask(realdb, person, own)
    confirming = asyncio.create_task(_confirm(realdb, own, _token(outbox, person["new"])))
    await asyncio.wait_for(reading.wait(), 20)
    await _set_membership(realdb, person["membership_a"], active=False)
    go_on.set()
    assert (await confirming).status_code in (200, 401)
    await drain_post_commit()
    await audit_outbox.drain_once(now=datetime.now(UTC) + timedelta(hours=2))
    assert await _listed(realdb, "a", schedule_id) == [STAYS]


async def test_two_changes_carried_out_in_the_wrong_order(realdb, person, contact_in_a):
    old, mid, new = person["email"], f"mid-{person['email']}", person["new"]
    schedule_id = await _schedule(realdb, "a", [old])
    ids = []
    for address in (mid, new):
        async with realdb.control_sessionmaker()() as s:
            user = await s.get(User, person["user_id"])
            user.email = address
            await s.flush()
            s.info.clear()  # not carried out: the process died here
            await s.commit()
        ids = [
            o.id
            for o in await _moves(realdb, person["user_id"])
            if o.organization_id == contact_in_a
        ]
    for row_id in reversed(ids):
        await audit_outbox.deliver_now([row_id])
    assert await _listed(realdb, "a", schedule_id) == [new]
    assert await _contact(realdb, contact_in_a) == new


async def test_a_repeated_move_changes_nothing_an_admin_did_since(
    realdb, person, outbox, contact_in_a
):
    old = person["email"]
    schedule_id = await _schedule(realdb, "a", [old])
    await _changed(realdb, person, outbox)
    (row,) = [
        o for o in await _moves(realdb, person["user_id"]) if o.organization_id == contact_in_a
    ]
    async with realdb.sessionmaker("a")() as s:
        schedule = await s.get(type(await _schedule_row(realdb, "a", schedule_id)), schedule_id)
        schedule.recipients = [old]
        await s.commit()
    # The crash between the tenant's commit and the stamp.
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(AuditOutbox)
            .where(AuditOutbox.id == row.id)
            .values(delivered_at=None, details={"previous": old, "contact": None})
        )
        await s.commit()
    await audit_outbox.deliver_now([row.id])
    assert await _listed(realdb, "a", schedule_id) == [old]
    assert (await _moves(realdb, person["user_id"]))[0].details == {}


async def test_an_erasure_takes_an_old_address_still_owed_a_move(
    realdb, person, outbox, monkeypatch, contact_in_a
):
    from tests.test_privacy_two_workspaces import _erase_in

    schedule_id = await _schedule(realdb, "a", [person["email"], STAYS])

    async def _down(row_ids):
        return None

    with monkeypatch.context() as m:
        m.setattr(audit_outbox, "deliver_now", _down)
        await _changed(realdb, person, outbox)
    resp = await _erase_in(realdb, "a", person["new"])
    assert resp.status_code == 200, resp.text
    assert await _listed(realdb, "a", schedule_id) == [STAYS]
    assert await _contact(realdb, contact_in_a) is None


# --- finishing the change -----------------------------------------------------


async def test_other_sessions_end_before_any_workspace_is_written_to(
    realdb, person, outbox, monkeypatch
):
    from app.api import account_email

    order = []
    real = account_email._revoke_other_sessions_after

    async def _noted(*args, **kwargs):
        order.append("sessions")
        await real(*args, **kwargs)

    monkeypatch.setattr(account_email, "_revoke_other_sessions_after", _noted)

    async def _slow(row_ids):
        # The request's own rows, one per workspace. The address moves are
        # carried out apart from the request, one row at a time.
        if len(row_ids) == 2:
            order.append("trails")

    monkeypatch.setattr(audit_outbox, "deliver_now", _slow)
    own = await _sign_in(realdb, "a", person)
    await _ask(realdb, person, own)
    assert (await _confirm(realdb, own, _token(outbox, person["new"]))).status_code == 200
    assert order == ["sessions", "trails"]


@pytest.mark.parametrize("broken", ["sessions", "links"])
async def test_a_change_that_could_not_finish_says_it_was_made(
    realdb, person, outbox, monkeypatch, broken
):
    from app.api import account_email

    async def _down(*args, **kwargs):
        raise ConnectionError("store down")

    own = await _sign_in(realdb, "a", person)
    elsewhere = await _sign_in(realdb, "b", person)
    await _ask(realdb, person, own)
    if broken == "sessions":
        monkeypatch.setattr(account_email, "_revoke_other_sessions_after", _down)
    else:
        real, calls = email_change.end_mailed_links, []

        async def _second_fails(user_id):
            calls.append(1)
            await (real if len(calls) == 1 else _down)(user_id)

        monkeypatch.setattr(email_change, "end_mailed_links", _second_fails)
    r = await _confirm(realdb, own, _token(outbox, person["new"]))
    assert (r.status_code, _code(r)) == (503, "email_changed_not_signed_out")
    assert (await _account(realdb, person["user_id"])).email == person["new"]
    # The rest was still done: the notice went and each trail has its row.
    assert outbox[-1].to == person["email"] and "was changed" in outbox[-1].subject
    for key in ("a", "b"):
        assert len(await _trail(realdb, key, email_change.CHANGED_ACTION, person["user_id"])) == 1
    async with _client_with(realdb, "b", elsewhere) as c:
        left = (await c.get("/api/auth/me")).status_code
    assert left == (200 if broken == "sessions" else 401)


async def test_a_partners_leaver_invited_under_the_old_address_is_not_left_waiting(
    realdb, person, outbox
):
    """The invitation names them by the address they had: leaving the partner
    withdraws it all the same, and re-sending cannot bring it back."""
    from tests.test_membership_invitations import _b_child_of_a

    a, b = person["a"], person["b"]
    async with realdb.control_sessionmaker()() as s:
        await s.execute(delete(Membership).where(Membership.id == person["membership_b"]))
        invitation = MembershipInvitation(
            organization_id=b.org_id,
            email=person["email"],
            invited_user_id=person["user_id"],
            full_name="Ada",
            token_hash=uuid.uuid4().hex,
            via="partner",
            partner_org_id=a.org_id,
            expires_at=datetime.now(UTC) + timedelta(days=1),
        )
        s.add(invitation)
        await s.commit()
        invitation_id = invitation.id
    async with _b_child_of_a(realdb, provisioned=True):
        await _changed(realdb, person, outbox)
        async with realdb.client(key="a", role="admin") as c:
            r = await c.patch(f"/api/admin/users/{person['user_id']}", json={"is_active": False})
            assert r.status_code == 200, r.text
            again = await c.post(f"/api/partner/invitations/{invitation_id}/resend")
        assert again.status_code == 404, again.text
    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(MembershipInvitation, invitation_id)).revoked_at is not None


# --- Re-sending an invitation that names the old address (decisions §986) ----


async def _invited_before_the_change(realdb, f, *, via: str) -> uuid.UUID:
    """``b`` invited the person under the address they still have: its own
    admin, or ``a`` as its partner."""
    a, b = f["a"], f["b"]
    async with realdb.control_sessionmaker()() as s:
        await s.execute(delete(Membership).where(Membership.id == f["membership_b"]))
        clerk = await s.scalar(
            select(Role.id).where(Role.name == "ap_clerk", Role.organization_id.is_(None))
        )
        invitation = MembershipInvitation(
            organization_id=b.org_id,
            email=f["email"],
            invited_user_id=f["user_id"],
            full_name="Ada",
            role_ids=[str(clerk)],
            token_hash=uuid.uuid4().hex,
            via=via,
            partner_org_id=a.org_id if via == "partner" else None,
            expires_at=datetime.now(UTC) + timedelta(days=1),
        )
        s.add(invitation)
        await s.commit()
        return invitation.id


async def _link_state(realdb, invitation_id) -> tuple:
    async with realdb.control_sessionmaker()() as s:
        row = await s.get(MembershipInvitation, invitation_id)
        return row.token_hash, row.expires_at, row.mail_sent_at, row.revoked_at


async def _resend_rows(realdb, key, invitation_id) -> list[str]:
    async with realdb.sessionmaker(key)() as s:
        rows = await s.execute(select(AuditLog.action).where(AuditLog.entity_id == invitation_id))
        return [a for a in rows.scalars() if "resen" in a]


@pytest.mark.parametrize("via", ["admin", "partner"])
async def test_a_resend_to_an_address_the_person_left_is_refused_without_saying_why(
    realdb, person, outbox, via
):
    """Neither the workspace nor the partner is told that the address changed,
    or what to; nothing is mailed to either address, the row stays as it was
    and no trail claims a re-send. A stranger who has since taken the old
    address changes nothing about the answer, and is mailed nothing."""
    from tests.test_membership_invitations import _b_child_of_a

    key, path = {
        "admin": ("b", "/api/admin/users/{}/reset-password"),
        "partner": ("a", "/api/partner/invitations/{}/resend"),
    }[via]
    invitation_id = await _invited_before_the_change(realdb, person, via=via)
    async with _b_child_of_a(realdb, provisioned=True):
        async with realdb.client(key=key, role="admin") as c:
            works = await c.post(path.format(invitation_id))
            assert works.status_code == 200, works.text
            assert outbox[-1].to == person["email"]

            await _changed(realdb, person, outbox)
            before = await _link_state(realdb, invitation_id)
            rows = {k: await _resend_rows(realdb, k, invitation_id) for k in ("a", "b")}
            outbox.clear()
            refused = await c.post(path.format(invitation_id))

            async with realdb.control_sessionmaker()() as s:
                s.add(
                    User(
                        email=person["email"],
                        full_name="Somebody Else",
                        organization_id=person["a"].org_id,
                    )
                )
                await s.commit()
            taken = await c.post(path.format(invitation_id))
        assert (refused.status_code, _code(refused)) == (409, "invitation_needs_replacing")
        assert person["new"] not in refused.text and person["email"] not in refused.text
        assert (taken.status_code, taken.json()) == (409, refused.json())
        assert outbox == []
        assert await _link_state(realdb, invitation_id) == before
        assert {k: await _resend_rows(realdb, k, invitation_id) for k in ("a", "b")} == rows


async def test_the_refusal_comes_after_the_authority_check(realdb, person, outbox):
    """A caller who may not manage the row, or whose workspace does not hold
    it, gets the answer they always did."""
    invitation_id = await _invited_before_the_change(realdb, person, via="admin")
    await _changed(realdb, person, outbox)
    url = f"/api/admin/users/{invitation_id}/reset-password"
    async with realdb.client(key="b", role="ap_manager") as c:
        assert (await c.post(url)).status_code == 403
    async with realdb.client(key="a", role="admin") as c:
        assert (await c.post(url)).status_code == 404
        assert (await c.post(f"/api/partner/invitations/{invitation_id}/resend")).status_code in (
            403,
            404,
        )
