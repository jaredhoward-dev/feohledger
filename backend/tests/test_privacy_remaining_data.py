# ruff: noqa: F811 -- shared fixtures imported from test_privacy_two_workspaces
"""Personal data that was in neither the export nor the erasure
(``docs/decisions.md`` §888), on the two-workspace fixture of
``test_privacy_two_workspaces.py``: one account, ``admin`` in ``a`` and
``ap_clerk`` in ``b``.

* assistant conversations: exported, and deleted by an erasure;
* a scheduled report's recipient list: the erased person's address goes, and a
  report left with nobody to send to is paused;
* ownership claims and co-signatures: in the workspace's and the own export;
* expense lines the person created that sit on no report: exported;
* after the ACCOUNT is erased: accepted invitations in other workspaces and
  signup verifications no longer name the person.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import delete, select

from app.models.assistant import AssistantUserUsage, Conversation, ConversationMessage
from app.models.data_subject_request import DataSubjectRequest
from app.models.entity import Entity
from app.models.expense import CorporateCardTransaction, Expense, ExpenseReport
from app.models.membership import Membership
from app.models.membership_invitation import MembershipInvitation
from app.models.organization import Organization
from app.models.owner_claim import OwnerClaim, OwnerClaimCosignature
from app.models.scheduled_report import ScheduledReport
from app.models.signup import EmailVerification
from app.models.user import User
from app.services.privacy_erasure import REDACTED, erase_user
from app.services.privacy_export import _tenant_holds_records_of
from tests.test_membership_sessions import (  # noqa: F401
    PASSWORD,
    _client_with,
    _sign_in,
    session_redis,
)
from tests.test_privacy_two_workspaces import (  # noqa: F401
    _audit_rows,
    _comparable,
    _erase_in,
    _own_export,
    _workspace_export,
    bookkeeper,
    sole_twin,
)

pytestmark = pytest.mark.asyncio


# ---------------------------------------------------------------------------
# Assistant conversations
# ---------------------------------------------------------------------------


async def _converse(realdb, key: str, user_id: uuid.UUID, mark: str, *, tool="list_invoices"):
    """A conversation of ``user_id`` in workspace ``key``: a question, and an
    answer built on ``tool``."""
    conv_id = uuid.uuid4()
    async with realdb.sessionmaker(key)() as s:
        s.add(
            Conversation(
                id=conv_id,
                organization_id=realdb.info(key).org_id,
                user_id=user_id,
                title=f"{mark} title",
            )
        )
        await s.flush()
        s.add_all(
            [
                ConversationMessage(
                    conversation_id=conv_id, role="user", content=f"{mark} question", tool_calls={}
                ),
                ConversationMessage(
                    conversation_id=conv_id,
                    role="assistant",
                    content=f"{mark} answer",
                    tool_calls={
                        "invocations": [
                            {"tool": tool, "args": {}, "result": {"x": f"{mark} RESULT"}}
                        ]
                    },
                ),
            ]
        )
        await s.commit()
    return conv_id


async def _conversations_left(realdb, key: str, ids) -> set[uuid.UUID]:
    async with realdb.sessionmaker(key)() as s:
        return set(
            (await s.execute(select(Conversation.id).where(Conversation.id.in_(ids)))).scalars()
        )


async def test_a_workspace_export_carries_the_persons_own_assistant_conversations(
    realdb, bookkeeper
):
    uid = bookkeeper["user_id"]
    await _converse(realdb, "a", uid, "ACME-Q")
    await _converse(realdb, "a", realdb.info("a").users["cfo"], "COLLEAGUE-Q")
    await _converse(realdb, "b", uid, "GLOBEX-Q")

    body, text = await _workspace_export(realdb, "a", bookkeeper["email"])

    assert body["record_counts"]["assistant_conversations"] == 1
    assert body["record_counts"]["assistant_messages"] == 2
    messages = body["data"]["assistant_messages"]["items"]
    assert {(m["role"], m["content"]) for m in messages} == {
        ("user", "ACME-Q question"),
        ("assistant", "ACME-Q answer"),
    }
    assert [m["tools"] for m in messages if m["role"] == "assistant"] == [["list_invoices"]]
    # Neither a colleague's, nor the other workspace's, nor the workspace's
    # own records a tool returned.
    for absent in ("COLLEAGUE-Q", "GLOBEX-Q", "RESULT"):
        assert absent not in text, absent


async def test_an_answer_the_persons_roles_no_longer_allow_stays_withheld_in_the_export(
    realdb, bookkeeper
):
    """The rule their own conversation history applies: the export is not a
    way round a role change. The question they typed is always theirs."""
    uid = bookkeeper["user_id"]
    await _converse(realdb, "b", uid, "FORECAST", tool="get_payment_forecast")  # a clerk in b
    body, text = await _workspace_export(realdb, "b", bookkeeper["email"])
    assert "FORECAST question" in text
    assert "FORECAST answer" not in text


async def test_an_erasure_deletes_this_workspaces_conversations_only(
    realdb, bookkeeper, session_redis
):
    uid = bookkeeper["user_id"]
    mine = await _converse(realdb, "a", uid, "ACME-Q")
    colleague = await _converse(realdb, "a", realdb.info("a").users["cfo"], "COLLEAGUE-Q")
    elsewhere = await _converse(realdb, "b", uid, "GLOBEX-Q")

    resp = await _erase_in(realdb, "a", bookkeeper["email"])

    assert resp.status_code == 200, resp.text
    assert resp.json()["record_counts"]["assistant_conversations_deleted"] == 1
    assert await _conversations_left(realdb, "a", [mine, colleague]) == {colleague}
    assert await _conversations_left(realdb, "b", [elsewhere]) == {elsewhere}
    async with realdb.sessionmaker("a")() as s:
        left = select(ConversationMessage.id).where(ConversationMessage.conversation_id == mine)
        assert (await s.execute(left)).first() is None

    # Asked again there is nothing left; a conversation an older erasure left
    # behind is real work.
    again = await _erase_in(realdb, "a", str(uid))
    assert again.json()["status"] == "noop"
    late = await _converse(realdb, "a", uid, "LEFT-BEHIND")
    reached = await _erase_in(realdb, "a", str(uid))
    assert reached.json()["status"] == "completed"
    assert await _conversations_left(realdb, "a", [late]) == set()


@pytest.mark.parametrize("path", ["/api/assistant/chat", "/api/assistant/chat/stream"])
async def test_an_answer_still_being_written_is_not_kept_after_an_erasure(
    realdb, bookkeeper, session_redis, monkeypatch, path
):
    """The conversation is uncommitted until the answer is done, so the
    erasure cannot see it: the turn asks again before it commits."""
    from app.services.assistant import orchestrator
    from app.services.assistant.base import AssistantReply, StreamDone

    answering, finish = asyncio.Event(), asyncio.Event()

    class Slow:
        async def respond(self, **_k):
            answering.set()
            await finish.wait()
            return AssistantReply(answer="LATE", provider="x", input_tokens=7, output_tokens=3)

        async def respond_streaming(self, **k):
            yield StreamDone(reply=await self.respond(**k))

    monkeypatch.setattr(orchestrator, "get_assistant_adapter", lambda _config: Slow())
    uid, org_id = bookkeeper["user_id"], realdb.info("a").org_id
    token = await _sign_in(realdb, "a", bookkeeper)
    async with _client_with(realdb, "a", token) as c:
        turn = asyncio.create_task(c.post(path, json={"message": "LATE question"}))
        await asyncio.wait_for(answering.wait(), 10)
        erased = await asyncio.wait_for(_erase_in(realdb, "a", bookkeeper["email"]), 20)
        assert erased.status_code == 200, erased.text
        finish.set()
        answer = await asyncio.wait_for(turn, 20)

    if path.endswith("stream"):
        assert "event: error" in answer.text and "event: done" not in answer.text
    else:
        assert answer.status_code == 409, answer.text
        assert answer.json()["detail"]["code"] == "membership_ended"
    async with realdb.sessionmaker("a")() as s:
        assert (
            await s.execute(select(Conversation.id).where(Conversation.user_id == uid))
        ).first() is None
    # Nor a row of their own token meter; the organisation still owes the tokens.
    async with realdb.control_sessionmaker()() as s:
        meter = select(AssistantUserUsage.id).where(
            AssistantUserUsage.user_id == uid, AssistantUserUsage.organization_id == org_id
        )
        assert (await s.execute(meter)).first() is None


async def test_an_erasure_waits_for_a_turn_that_is_committing(realdb, bookkeeper, session_redis):
    """The other order: the turn holds the account while it commits, so the
    erasure runs after it and deletes what it wrote."""
    from app.services.memberships import hold_member

    uid = bookkeeper["user_id"]
    async with realdb.control_sessionmaker()() as control:
        assert await hold_member(control, uid, realdb.info("a").org_id)
        erasure = asyncio.create_task(_erase_in(realdb, "a", bookkeeper["email"]))
        await asyncio.sleep(0.5)
        assert not erasure.done()
        late = await _converse(realdb, "a", uid, "COMMITTING")
        await control.commit()
    assert (await asyncio.wait_for(erasure, 20)).status_code == 200
    assert await _conversations_left(realdb, "a", [late]) == set()


async def test_a_conversation_alone_is_enough_to_reach_a_former_member(realdb, session_redis):
    """Nothing else here names the id: without this evidence both routes would
    answer 404 and the conversation could never be asked for."""
    gone = uuid.uuid4()
    async with realdb.client(key="a", role="admin") as c:
        body = {"subject_type": "user", "identifier": str(gone)}
        assert (await c.post("/api/privacy/dsar", json=body)).status_code == 404
    conversation = await _converse(realdb, "a", gone, "FORMER")
    _body, text = await _workspace_export(realdb, "a", str(gone))
    assert "FORMER question" in text
    assert (await _erase_in(realdb, "a", str(gone))).json()["status"] == "completed"
    assert await _conversations_left(realdb, "a", [conversation]) == set()


# ---------------------------------------------------------------------------
# Scheduled report recipients
# ---------------------------------------------------------------------------


async def _schedule(realdb, key: str, recipients: list[str], *, enabled: bool = True) -> uuid.UUID:
    schedule_id = uuid.uuid4()
    async with realdb.sessionmaker(key)() as s:
        s.add(
            ScheduledReport(
                id=schedule_id,
                organization_id=realdb.info(key).org_id,
                name="Weekly register",
                report_type="invoice_register",
                cadence="weekly",
                recipients=recipients,
                enabled=enabled,
                next_run_at=datetime.now(UTC) - timedelta(hours=1),
            )
        )
        await s.commit()
    return schedule_id


async def _schedule_row(realdb, key: str, schedule_id: uuid.UUID) -> ScheduledReport:
    async with realdb.sessionmaker(key)() as s:
        return await s.get(ScheduledReport, schedule_id)


async def _recipient_audits(realdb, key: str, schedule_id: uuid.UUID) -> list:
    return await _audit_rows(realdb, key, "scheduled_report.updated", entity_id=schedule_id)


async def test_an_erasure_takes_the_address_off_every_report_here_whatever_its_case(
    realdb, bookkeeper, session_redis
):
    from app.services.scheduled_reports import due_schedule_ids

    email = bookkeeper["email"]
    shared = await _schedule(realdb, "a", ["cfo@acme.test", f" {email.upper()} "])
    alone = await _schedule(realdb, "a", [email.title()])
    other = await _schedule(realdb, "a", [f"x{email}"])
    elsewhere = await _schedule(realdb, "b", [email])

    resp = await _erase_in(realdb, "a", email)
    assert resp.status_code == 200, resp.text
    assert resp.json()["record_counts"]["report_recipient_entries_removed"] == 2

    kept = await _schedule_row(realdb, "a", shared)
    assert (kept.recipients, kept.enabled) == (["cfo@acme.test"], True)
    # Nobody left to send to: paused, so it neither fails each run nor goes to
    # anyone else, and an admin finds it on the panel.
    emptied = await _schedule_row(realdb, "a", alone)
    assert (emptied.recipients, emptied.enabled) == ([], False)
    assert (await _schedule_row(realdb, "a", other)).recipients == [f"x{email}"]
    assert (await _schedule_row(realdb, "b", elsewhere)).recipients == [email]
    async with realdb.sessionmaker("a")() as s:
        due = set(await due_schedule_ids(s))
    assert shared in due and alone not in due

    # Each change is on the schedule's own trail, without the address.
    rows = [*await _recipient_audits(realdb, "a", shared)]
    assert [r.details["recipient_count"] for r in rows] == [1]
    assert rows[0].details["reason"] == "privacy_erasure"
    paused = await _recipient_audits(realdb, "a", alone)
    assert [r.details["enabled"] for r in paused] == [False]
    assert email.lower() not in str([r.details for r in rows + paused]).lower()


async def _status_of(realdb, key: str, request_type: str = "erasure") -> list[str]:
    async with realdb.sessionmaker(key)() as s:
        rows = await s.execute(
            select(DataSubjectRequest.status).where(DataSubjectRequest.request_type == request_type)
        )
        return list(rows.scalars())


@pytest.fixture
def no_wait(monkeypatch):
    from app.services import scheduled_reports

    monkeypatch.setattr(scheduled_reports, "REPORT_LOCK_WAIT_MS", 50)


async def _erased_or_member(realdb, f: dict, membership_id) -> tuple[bool, bool]:
    """(is the account still theirs, is this membership still there)"""
    async with realdb.control_sessionmaker()() as s:
        user = await s.get(User, f["user_id"])
        return user.email == f["email"], await s.get(Membership, membership_id) is not None


@pytest.mark.parametrize("who", ["shared", "sole"])
async def test_an_erasure_that_meets_a_report_being_sent_changes_nothing_and_is_asked_again(
    realdb, bookkeeper, sole_twin, session_redis, no_wait, who
):
    """A send holds the schedule's row for its whole length. The erasure holds
    the person's account and workspace rows, so it does not wait for it: it is
    refused before anything is deleted, and nothing says it was done."""
    f = bookkeeper if who == "shared" else sole_twin
    email = f["email"]
    mine = await _converse(realdb, "a", f["user_id"], "ACME-Q")
    free = await _schedule(realdb, "a", [email, "cfo@acme.test"])
    sending = await _schedule(realdb, "a", [email])
    async with realdb.sessionmaker("a")() as sender:
        await sender.get(ScheduledReport, sending, with_for_update=True)
        refused = await asyncio.wait_for(_erase_in(realdb, "a", email), 10)
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"]["code"] == "erasure_report_being_sent"
        # Its account and workspace rows are free again while the send goes on.
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                select(User.id).where(User.id == f["user_id"]).with_for_update(nowait=True)
            )
            await s.execute(
                select(Organization.id)
                .where(Organization.id == realdb.info("a").org_id)
                .with_for_update(nowait=True)
            )
        assert (await _schedule_row(realdb, "a", free)).recipients == [email, "cfo@acme.test"]
        assert await _conversations_left(realdb, "a", [mine]) == {mine}
        assert await _erased_or_member(realdb, f, f["membership_a"]) == (True, True)
        assert await _status_of(realdb, "a") == []
        assert await _recipient_audits(realdb, "a", free) == []
        await sender.rollback()

    done = await _erase_in(realdb, "a", email)
    assert (done.status_code, done.json()["status"]) == (200, "completed")
    assert (await _schedule_row(realdb, "a", sending)).recipients == []
    assert (await _schedule_row(realdb, "a", free)).recipients == ["cfo@acme.test"]


async def test_a_persons_own_deletion_meets_a_report_being_sent(
    realdb, sole_twin, session_redis, no_wait
):
    f = sole_twin
    sending = await _schedule(realdb, "a", [f["email"], "cfo@acme.test"])
    token = await _sign_in(realdb, "a", f)
    body = {"confirm": True, "step_up": {"password": PASSWORD}}
    async with _client_with(realdb, "a", token) as c:
        async with realdb.sessionmaker("a")() as sender:
            await sender.get(ScheduledReport, sending, with_for_update=True)
            refused = await asyncio.wait_for(c.post("/api/auth/account/erasure", json=body), 10)
            await sender.rollback()
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"]["code"] == "erasure_report_being_sent"
        assert (await _erased_or_member(realdb, f, f["membership_a"]))[0]
        # The session still works, so the person can ask again.
        done = await c.post("/api/auth/account/erasure", json=body)
    assert (done.status_code, done.json()["status"]) == (200, "completed"), done.text
    assert (await _schedule_row(realdb, "a", sending)).recipients == ["cfo@acme.test"]


async def test_a_hand_over_refused_late_leaves_the_report_lists_as_they_were(
    realdb, bookkeeper, session_redis, monkeypatch
):
    """The deferral is written on the same session the lists were changed on."""
    from app.services import privacy_erasure
    from app.services.segregation_holds import HeldByOpenRecords

    async def refuse(*_a, **_k):
        raise HeldByOpenRecords({"open_approvals": 1})

    monkeypatch.setattr(privacy_erasure, "hand_over_or_refuse", refuse)
    schedule_id = await _schedule(realdb, "a", [bookkeeper["email"]])
    resp = await _erase_in(realdb, "a", bookkeeper["email"])
    assert resp.json()["detail"]["code"] == "erasure_open_records", resp.text
    assert await _status_of(realdb, "a") == ["deferred"]
    kept = await _schedule_row(realdb, "a", schedule_id)
    assert (kept.recipients, kept.enabled) == ([bookkeeper["email"]], True)


async def test_a_report_with_nobody_to_send_to_cannot_be_switched_back_on(
    realdb, bookkeeper, session_redis
):
    schedule_id = await _schedule(realdb, "a", [bookkeeper["email"]])
    assert (await _erase_in(realdb, "a", bookkeeper["email"])).status_code == 200
    path = f"/api/analytics/scheduled-reports/{schedule_id}"
    async with realdb.client(key="a", role="admin") as c:
        refused = await c.patch(path, json={"enabled": True})
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"]["code"] == "scheduled_report_no_recipients"
        renamed = await c.patch(path, json={"name": "Renamed while paused"})
        assert renamed.status_code == 200, renamed.text
        back = await c.patch(path, json={"enabled": True, "recipients": ["cfo@acme.test"]})
        assert back.status_code == 200, back.text
        assert back.json()["enabled"] is True


async def test_someone_who_left_goes_off_the_reports_by_the_address_they_were_invited_at(
    realdb, bookkeeper, session_redis
):
    """The workspace no longer has their address from the account, only from
    its own invitation of them."""
    uid, email = bookkeeper["user_id"], bookkeeper["email"]
    await _invite(realdb, "a", bookkeeper, accepted=True)
    schedule_id = await _schedule(realdb, "a", [email, "cfo@acme.test"])
    token = await _sign_in(realdb, "a", bookkeeper)
    async with _client_with(realdb, "a", token) as c:
        left = await c.post("/api/auth/memberships/leave", json={"step_up": {"password": PASSWORD}})
    assert left.status_code == 204, left.text

    resp = await _erase_in(realdb, "a", str(uid))

    assert resp.status_code == 200, resp.text
    assert (await _schedule_row(realdb, "a", schedule_id)).recipients == ["cfo@acme.test"]


async def test_an_address_a_member_here_has_now_stays_on_the_reports(realdb):
    """A role mailbox handed on: erasing whoever had it before does not stop
    its present holder's report."""
    former = {"user_id": None, "email": realdb.email("a", "cfo").upper()}
    await _invite(realdb, "a", former, accepted=False, revoked_at=datetime.now(UTC))
    gone = uuid.uuid4()
    async with realdb.control_sessionmaker()() as s:
        s.add(
            User(
                id=gone,
                email=f"moved-{gone}@bookkeeping.test",
                full_name="Predecessor",
                organization_id=realdb.info("b").org_id,
                is_active=True,
            )
        )
        await s.flush()
        invitation = (
            await s.execute(
                select(MembershipInvitation).where(MembershipInvitation.email == former["email"])
            )
        ).scalar_one()
        invitation.invited_user_id = gone
        await s.commit()
    schedule_id = await _schedule(realdb, "a", [realdb.email("a", "cfo")])
    try:
        async with (
            realdb.control_sessionmaker()() as control,
            realdb.sessionmaker("a")() as tenant,
        ):
            await erase_user(
                subject_id=gone,
                organization_id=realdb.info("a").org_id,
                control_db=control,
                tenant_db=tenant,
            )
            await tenant.commit()
            await control.commit()
        row = await _schedule_row(realdb, "a", schedule_id)
        assert (row.recipients, row.enabled) == ([realdb.email("a", "cfo")], True)
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(delete(User).where(User.id == gone))
            await s.commit()


async def test_the_new_counts_do_not_say_whether_the_account_is_used_elsewhere(
    realdb, bookkeeper, sole_twin, session_redis
):
    answers = []
    for f in (bookkeeper, sole_twin):
        await _converse(realdb, "a", f["user_id"], "ACME-Q")
        await _schedule(realdb, "a", [f["email"]])
        await _invite(realdb, "b", f, accepted=False)
        resp = await _erase_in(realdb, "a", f["email"])
        assert resp.status_code == 200, resp.text
        answers.append(_comparable(resp.json()))
    assert answers[0] == answers[1]


# ---------------------------------------------------------------------------
# Ownership claims, loose expense lines
# ---------------------------------------------------------------------------


@pytest.fixture
async def claims(realdb, bookkeeper):
    """In a: a claim the person started, one they co-signed, one on their own
    ownership and one that has nothing to do with them. In b: one they started."""
    a, b = bookkeeper["a"].org_id, bookkeeper["b"].org_id
    uid = bookkeeper["user_id"]
    others = {k: uuid.uuid4() for k in ("user", "membership")}
    now = datetime.now(UTC)
    ids = {k: uuid.uuid4() for k in ("started", "cosigned", "owned", "unrelated", "in_b")}

    def claim(name: str, org_id: uuid.UUID, days: int, **over) -> OwnerClaim:
        return OwnerClaim(
            **{
                "id": ids[name],
                "organization_id": org_id,
                "claimant_user_id": others["user"],
                "claimant_membership_id": others["membership"],
                "started_at": now - timedelta(days=days),
                "completes_at": now - timedelta(days=days - 14),
                "resolved_at": now,
                "outcome": "cancelled",
                "domain_token": "DOMAIN-TOKEN-SECRET",
                **over,
            }
        )

    async with realdb.control_sessionmaker()() as s:
        s.add_all(
            [
                claim("started", a, 40, claimant_user_id=uid, backing="domain"),
                claim("cosigned", a, 30, backing="admins"),
                claim("owned", a, 20, owner_membership_id=bookkeeper["membership_a"]),
                claim("unrelated", a, 10),
                claim("in_b", b, 5, claimant_user_id=uid),
                OwnerClaimCosignature(
                    claim_id=ids["cosigned"],
                    organization_id=a,
                    user_id=uid,
                    membership_id=bookkeeper["membership_a"],
                ),
            ]
        )
        await s.commit()
    yield {**ids, "stranger": others["user"]}
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            delete(OwnerClaimCosignature).where(OwnerClaimCosignature.claim_id.in_(ids.values()))
        )
        await s.execute(delete(OwnerClaim).where(OwnerClaim.id.in_(ids.values())))
        await s.commit()


async def test_both_exports_carry_the_ownership_claims_the_person_took_part_in(
    realdb, bookkeeper, claims, session_redis
):
    body, text = await _workspace_export(realdb, "a", bookkeeper["email"])
    mine = body["data"]["ownership_claims"]
    assert [(c["id"], c["role"]) for c in mine] == [
        (str(claims["started"]), "claimant"),
        (str(claims["cosigned"]), "co_signer"),
        (str(claims["owned"]), "owner"),
    ]
    assert body["record_counts"]["ownership_claims"] == 3
    assert mine[1]["co_signed_at"] and mine[0]["co_signed_at"] is None

    token = await _sign_in(realdb, "a", bookkeeper)
    own = await _own_export(realdb, "a", token)
    assert own.status_code == 200, own.text
    assert {(c["id"], c["workspace"]) for c in own.json()["data"]["ownership_claims"]} == {
        (str(claims["started"]), bookkeeper["a"].slug),
        (str(claims["cosigned"]), bookkeeper["a"].slug),
        (str(claims["owned"]), bookkeeper["a"].slug),
        (str(claims["in_b"]), bookkeeper["b"].slug),
    }
    assert own.json()["record_counts"]["ownership_claims"] == 4

    # Not the proof value, nor who else took part.
    for absent in ("DOMAIN-TOKEN-SECRET", str(claims["stranger"]), str(claims["unrelated"])):
        assert absent not in text and absent not in own.text, absent
    assert str(claims["in_b"]) not in text


async def test_the_own_export_names_a_workspace_the_person_has_left(
    realdb, bookkeeper, claims, session_redis
):
    """A claim against them as owner is found by their membership, which goes
    when they leave, unless they ended it themselves."""
    a = bookkeeper["a"]
    ended = uuid.uuid4()
    async with realdb.control_sessionmaker()() as s:
        s.add(
            OwnerClaim(
                id=ended,
                organization_id=a.org_id,
                claimant_user_id=uuid.uuid4(),
                claimant_membership_id=uuid.uuid4(),
                owner_membership_id=bookkeeper["membership_a"],
                started_at=datetime.now(UTC) - timedelta(days=50),
                completes_at=datetime.now(UTC) - timedelta(days=36),
                resolved_at=datetime.now(UTC),
                resolved_by_id=bookkeeper["user_id"],
                outcome="cancelled",
                resolution_reason="owner_cancelled",
            )
        )
        s.add(
            AssistantUserUsage(
                organization_id=a.org_id,
                user_id=bookkeeper["user_id"],
                period="2026-01",
                input_tokens=1,
                output_tokens=1,
                request_count=1,
            )
        )
        await s.commit()
    try:
        token = await _sign_in(realdb, "a", bookkeeper)
        async with _client_with(realdb, "a", token) as c:
            left = await c.post(
                "/api/auth/memberships/leave", json={"step_up": {"password": PASSWORD}}
            )
        assert left.status_code == 204, left.text

        token = await _sign_in(realdb, "b", bookkeeper)
        own = await _own_export(realdb, "b", token)
        assert own.status_code == 200, own.text
        data = own.json()["data"]
        assert {(c["id"], c["role"], c["workspace"]) for c in data["ownership_claims"]} == {
            (str(claims["started"]), "claimant", a.slug),
            (str(claims["cosigned"]), "co_signer", a.slug),
            (str(ended), "owner", a.slug),
            (str(claims["in_b"]), "claimant", bookkeeper["b"].slug),
        }
        assert {u["workspace"] for u in data["assistant_usage"] if u["period"] == "2026-01"} == {
            a.slug
        }
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(delete(OwnerClaim).where(OwnerClaim.id == ended))
            await s.execute(
                delete(AssistantUserUsage).where(
                    AssistantUserUsage.user_id == bookkeeper["user_id"]
                )
            )
            await s.commit()


async def test_a_line_made_from_a_card_transaction_is_not_its_makers_data(realdb):
    """A card transaction names no cardholder, so whoever makes a line from it
    is stamped as the creator of what may be a colleague's spending. It is out
    of the section, its total and the evidence that finds a former member,
    unmatched or not. A line they typed stays theirs once it is matched."""
    org_id, clerk = realdb.info("a").org_id, realdb.info("a").users["ap_clerk"]
    minted_txn, typed_txn = uuid.uuid4(), uuid.uuid4()
    async with realdb.sessionmaker("a")() as s:
        entity_id = (
            await s.execute(select(Entity.id).where(Entity.is_default.is_(True)))
        ).scalar_one()
        for txn_id, merchant in ((minted_txn, "MINTED-HOTEL"), (typed_txn, "TYPED-TAXI")):
            s.add(
                CorporateCardTransaction(
                    id=txn_id,
                    organization_id=org_id,
                    entity_id=entity_id,
                    txn_date=date(2026, 3, 1),
                    merchant=merchant,
                    amount=Decimal("5.00"),
                    currency="USD",
                )
            )
        await s.commit()
    cards = "/api/corporate-card-transactions"
    async with realdb.client(key="a", role="ap_clerk") as c:
        minted = await c.post(f"{cards}/{minted_txn}/create-expense")
        assert minted.status_code < 300, minted.text
        typed = await c.post(
            "/api/expenses",
            json={
                "expense_date": "2026-03-01",
                "merchant": "TYPED-TAXI",
                "amount": "5.00",
                "currency": "USD",
            },
        )
        assert typed.status_code == 201, typed.text
    async with realdb.client(key="a", role="admin") as c:
        matched = await c.post(
            f"{cards}/{typed_txn}/match", json={"expense_id": typed.json()["id"]}
        )
        assert matched.status_code < 300, matched.text

    for _ in range(2):
        body, text = await _workspace_export(realdb, "a", realdb.email("a", "ap_clerk"))
        assert [e["merchant"] for e in body["data"]["expenses"]["items"]] == ["TYPED-TAXI"]
        assert body["record_counts"]["expenses"] == 1
        assert "MINTED-HOTEL" not in text
        async with realdb.client(key="a", role="admin") as c:
            await c.post(f"{cards}/{minted_txn}/unmatch")
    async with realdb.sessionmaker("a")() as s:
        assert (await s.get(CorporateCardTransaction, minted_txn)).matched_expense_id is None

    gone = uuid.uuid4()
    async with realdb.sessionmaker("a")() as s:
        line = (
            await s.execute(select(Expense).where(Expense.merchant == "MINTED-HOTEL"))
        ).scalar_one()
        assert line.created_by_user_id == clerk
        line.created_by_user_id = gone
        await s.commit()
        assert not await _tenant_holds_records_of(s, gone, org_id)
        typed_line = await s.get(Expense, uuid.UUID(typed.json()["id"]))
        typed_line.created_by_user_id = gone
        await s.commit()
        assert await _tenant_holds_records_of(s, gone, org_id)


async def test_a_workspace_export_carries_the_expense_lines_on_no_report(realdb, bookkeeper):
    uid, org_id = bookkeeper["user_id"], bookkeeper["a"].org_id
    colleague = realdb.info("a").users["cfo"]
    async with realdb.sessionmaker("a")() as s:
        theirs, foreign = (
            ExpenseReport(
                id=uuid.uuid4(),
                organization_id=org_id,
                report_number=f"ER-{uuid.uuid4().hex[:8]}",
                employee_user_id=who,
                title="Trip",
            )
            for who in (uid, colleague)
        )
        s.add_all([theirs, foreign])
        await s.flush()
        for merchant, creator, report_id in (
            ("LOOSE-MINE", uid, None),
            ("REPORTED-MINE", uid, theirs.id),
            ("LOOSE-COLLEAGUE", colleague, None),
            ("REPORTED-COLLEAGUE", uid, foreign.id),
        ):
            s.add(
                Expense(
                    id=uuid.uuid4(),
                    organization_id=org_id,
                    report_id=report_id,
                    created_by_user_id=creator,
                    expense_date=date(2026, 3, 1),
                    merchant=merchant,
                    amount=Decimal("5.00"),
                    currency="USD",
                )
            )
        await s.commit()

    body, text = await _workspace_export(realdb, "a", bookkeeper["email"])

    merchants = {e["merchant"] for e in body["data"]["expenses"]["items"]}
    assert {"LOOSE-MINE", "REPORTED-MINE"} <= merchants
    # A line on a colleague's report is the colleague's.
    assert "LOOSE-COLLEAGUE" not in text and "REPORTED-COLLEAGUE" not in text


# ---------------------------------------------------------------------------
# After the account is erased
# ---------------------------------------------------------------------------


async def _invite(realdb, key: str, f: dict, *, accepted: bool, **over) -> uuid.UUID:
    now = datetime.now(UTC)
    invitation = MembershipInvitation(
        **{
            "id": uuid.uuid4(),
            "organization_id": realdb.info(key).org_id,
            "email": f["email"],
            "invited_user_id": f["user_id"],
            "full_name": "Bea as typed",
            "token_hash": uuid.uuid4().hex,
            "via": "admin",
            "expires_at": now + timedelta(days=1),
            "accepted_at": now if accepted else None,
            "accepted_user_id": f["user_id"] if accepted else None,
            **over,
        }
    )
    async with realdb.control_sessionmaker()() as s:
        s.add(invitation)
        await s.commit()
    return invitation.id


async def _erase_account(realdb, f: dict) -> None:
    async with realdb.control_sessionmaker()() as control, realdb.sessionmaker("a")() as tenant:
        await erase_user(
            subject_id=f["user_id"],
            organization_id=f["a"].org_id,
            control_db=control,
            tenant_db=tenant,
            actor_id=f["user_id"],
            account_request=True,
        )
        await tenant.commit()
        await control.commit()


async def test_an_erased_account_is_no_longer_named_on_another_workspaces_invitation(
    realdb, sole_twin, session_redis
):
    """The row stays: the partner rules and the independent-admin count read
    it by account id. What names the person on it goes."""
    f = sole_twin
    accepted = await _invite(realdb, "b", f, accepted=True, via="partner")
    waiting = await _invite(realdb, "b", f, accepted=False)
    stranger = await _invite(
        realdb,
        "b",
        {"email": "someone.else@example.test", "user_id": None},
        accepted=False,
        full_name="Someone Else",
    )
    try:
        await _erase_account(realdb, f)
        async with realdb.control_sessionmaker()() as s:
            row = await s.get(MembershipInvitation, accepted)
            assert f["email"] not in row.email and row.full_name == REDACTED
            assert row.accepted_user_id == f["user_id"]
            assert row.via == "partner" and row.accepted_at is not None
            assert await s.get(MembershipInvitation, waiting) is None
            other = await s.get(MembershipInvitation, stranger)
            assert (other.email, other.full_name) == ("someone.else@example.test", "Someone Else")
            # The rows an erasure before this rule left behind are reached by
            # asking again.
            row.email, row.full_name = f["email"], "Bea as typed"
            await s.commit()
        await _erase_account(realdb, f)
        async with realdb.control_sessionmaker()() as s:
            assert (await s.get(MembershipInvitation, accepted)).full_name == REDACTED
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(delete(MembershipInvitation).where(MembershipInvitation.id == stranger))
            await s.commit()


async def test_a_workspaces_erasure_of_a_shared_person_leaves_the_other_invitation_alone(
    realdb, bookkeeper, session_redis
):
    accepted = await _invite(realdb, "b", bookkeeper, accepted=True)
    assert (await _erase_in(realdb, "a", bookkeeper["email"])).status_code == 200
    async with realdb.control_sessionmaker()() as s:
        row = await s.get(MembershipInvitation, accepted)
        assert (row.email, row.full_name) == (bookkeeper["email"], "Bea as typed")


async def _verification(realdb, email: str, *, expires_in: timedelta, consumed: bool) -> str:
    token = f"tok-{uuid.uuid4().hex}"
    async with realdb.control_sessionmaker()() as s:
        s.add(
            EmailVerification(
                token=token,
                email=email,
                company_name="Bea Books",
                slug=f"bea-{uuid.uuid4().hex[:8]}",
                admin_name="Bea Bookkeeper",
                meta={"ip": "203.0.113.9"},
                expires_at=datetime.now(UTC) + expires_in,
                consumed_at=datetime.now(UTC) if consumed else None,
            )
        )
        await s.commit()
    return token


async def _verifications_left(realdb, tokens: list[str]) -> set[str]:
    async with realdb.control_sessionmaker()() as s:
        stmt = select(EmailVerification.token).where(EmailVerification.token.in_(tokens))
        return set((await s.execute(stmt)).scalars())


async def _forget_tokens(realdb, tokens: list[str]) -> None:
    async with realdb.control_sessionmaker()() as s:
        await s.execute(delete(EmailVerification).where(EmailVerification.token.in_(tokens)))
        await s.commit()


async def test_erasing_the_account_deletes_its_signups_and_a_spent_link_stays_spent(
    realdb, sole_twin, session_redis
):
    day = timedelta(hours=20)
    spent = await _verification(realdb, sole_twin["email"].upper(), expires_in=day, consumed=True)
    unspent = await _verification(realdb, sole_twin["email"], expires_in=day, consumed=False)
    other = await _verification(realdb, "else@example.test", expires_in=day, consumed=False)
    tokens = [spent, unspent, other]
    try:
        await _erase_account(realdb, sole_twin)
        assert await _verifications_left(realdb, tokens) == {other}
        async with realdb.client(key="a", role=None) as c:
            replay = await c.post("/api/signup/complete", json={"token": spent})
        assert replay.status_code == 410, replay.text
        assert replay.json()["detail"]["code"] == "signup_link_invalid"
    finally:
        await _forget_tokens(realdb, tokens)


async def test_a_signup_in_flight_never_makes_the_erasure_wait(realdb, sole_twin, session_redis):
    """`/signup/continue` holds the verification while another session of its
    own waits for the account this erasure has locked: waiting for the row
    would hang both, and Postgres would see no cycle. It is left to the purge."""
    import asyncio

    token = await _verification(
        realdb, sole_twin["email"], expires_in=timedelta(hours=1), consumed=False
    )
    try:
        async with realdb.control_sessionmaker()() as holder:
            await holder.execute(
                select(EmailVerification).where(EmailVerification.token == token).with_for_update()
            )
            await asyncio.wait_for(_erase_account(realdb, sole_twin), timeout=20)
            await holder.rollback()
        assert await _verifications_left(realdb, [token]) == {token}
        async with realdb.control_sessionmaker()() as s:
            assert (await s.get(User, sole_twin["user_id"])).erased_at is not None
    finally:
        await _forget_tokens(realdb, [token])


async def test_the_purge_takes_verifications_a_day_past_their_expiry_spent_or_not(realdb):
    from app.services import signup_verifications

    old, recent = -timedelta(hours=25), -timedelta(hours=1)
    gone = [
        await _verification(realdb, "p1@example.test", expires_in=old, consumed=True),
        await _verification(realdb, "p2@example.test", expires_in=old, consumed=False),
    ]
    kept = [
        await _verification(realdb, "p3@example.test", expires_in=recent, consumed=True),
        await _verification(
            realdb, "p4@example.test", expires_in=timedelta(hours=1), consumed=False
        ),
    ]
    try:
        assert (await signup_verifications.purge_expired_once()).purged >= 2
        assert await _verifications_left(realdb, gone + kept) == set(kept)
        # Its link answers what an expired one answers.
        async with realdb.client(key="a", role=None) as c:
            answers = [
                await c.post("/api/signup/complete", json={"token": t}) for t in (gone[0], kept[0])
            ]
        assert answers[0].status_code == answers[1].status_code == 410
        assert answers[0].json() == answers[1].json()
        assert (await signup_verifications.purge_expired_once()).purged == 0
    finally:
        await _forget_tokens(realdb, gone + kept)


async def test_the_purge_is_registered_and_on_by_default():
    from app.config import Settings
    from app.services import sweep_health

    flag = sweep_health.SWEEP_ENABLED_FLAGS[sweep_health.SWEEP_SIGNUP_VERIFICATIONS]
    assert Settings.model_fields[flag].default is True
