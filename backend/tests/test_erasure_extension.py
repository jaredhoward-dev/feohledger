# ruff: noqa: F811 -- shared fixtures imported from the open-records tests
"""The time to answer a deferred erasure: what the person is told, and an
admin's extension of it (``docs/decisions.md`` §867; GDPR Art. 12(3)-(4)).

P asks for their own account to be erased while an unpaid invoice holds it.
The 409 tells P the date the workspace's answer is due, counted from the first
time P asked. The admin may extend it once the reason is written: past the
current date, at most three calendar months after receipt, and only within the
first month, because that is when P has to be told. Every surface then shows
the extended date. A workspace where the request could not be recorded gives
no date at all.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app.api import account_privacy
from app.api.refusals import erasure_extension_refusal
from app.models.data_subject_request import (
    STATUS_DEFERRED,
    STATUS_SUPERSEDED,
    DataSubjectRequest,
)
from app.models.notification import EVENT_ERASURE_DEFERRED, Notification
from app.models.user import User
from app.schemas.privacy import DataSubjectRequestSummary
from app.services.erasure_deferral_notices import (
    EXTENDED_ANSWER_MONTHS,
    AnswerTerm,
    _months_after,
    answer_due,
    answer_term,
)
from tests.test_erasure_open_records import (  # noqa: F401
    _admin_erase,
    _audit,
    _deferrals,
    _invoice,
    _own_erase,
    pat,
)
from tests.test_membership_sessions import _sign_in, session_redis  # noqa: F401

REASON = "Pat, the carrier disputes this invoice and we need its answer first."


def _ceiling(received: datetime | date) -> date:
    return _months_after(received, EXTENDED_ANSWER_MONTHS)


@pytest.mark.parametrize(
    ("received", "latest"),
    [
        (date(2026, 1, 15), date(2026, 4, 15)),
        # Counted from receipt, not from the clamped first month's end.
        (date(2026, 1, 31), date(2026, 4, 30)),
        (date(2026, 11, 30), date(2027, 2, 28)),
        (date(2027, 11, 30), date(2028, 2, 29)),
        (date(2026, 10, 1), date(2027, 1, 1)),
    ],
)
def test_the_ceiling_is_three_calendar_months_after_receipt(received, latest):
    assert _ceiling(received) == latest


def test_an_extension_can_be_recorded_through_the_last_day_of_the_first_month():
    term = AnswerTerm(due=date(2026, 2, 28), tell_by=date(2026, 2, 28), ceiling=date(2026, 4, 30))
    assert erasure_extension_refusal(term, date(2026, 2, 28)) is None
    assert erasure_extension_refusal(term, date(2026, 3, 1))["code"] == "erasure_extension_too_late"
    at_ceiling = AnswerTerm(due=term.ceiling, tell_by=term.tell_by, ceiling=term.ceiling)
    assert (
        erasure_extension_refusal(at_ceiling, date(2026, 2, 1))["code"]
        == "erasure_extension_at_limit"
    )
    # Late says so, at the ceiling or not: the month is what cannot be undone.
    assert (
        erasure_extension_refusal(at_ceiling, date(2026, 3, 1))["code"]
        == "erasure_extension_too_late"
    )


def test_an_answer_is_overdue_from_the_day_after_the_date_in_force():
    term = AnswerTerm(due=date(2026, 4, 1), tell_by=date(2026, 2, 28), ceiling=date(2026, 4, 30))
    assert not term.overdue(date(2026, 3, 1))
    assert not term.overdue(date(2026, 4, 1))
    assert term.overdue(date(2026, 4, 2))


@pytest.mark.parametrize("own", [True, False])
@pytest.mark.parametrize("erased", [True, False])
def test_the_history_row_says_what_is_overdue_and_why_it_cannot_be_extended(own, erased):
    """Long past every date. Only the person's own request is over with the
    account; the workspace's still waits, and is late."""
    subject = uuid.uuid4()
    row = DataSubjectRequest(
        id=uuid.uuid4(),
        request_type="erasure",
        subject_type="user",
        subject_id=subject,
        requested_by=subject if own else uuid.uuid4(),
        status=STATUS_DEFERRED,
        fields_redacted=0,
        created_at=datetime(2020, 1, 31, 12, tzinfo=UTC),
    )
    shown = DataSubjectRequestSummary.from_row(row, account_erased=erased)
    over = own and erased
    assert shown.answer_overdue is not over
    assert shown.extension_refusal["code"] == (
        "erasure_extension_not_deferred" if over else "erasure_extension_too_late"
    )
    assert shown.extendable_until is None

    row.status = STATUS_SUPERSEDED
    closed = DataSubjectRequestSummary.from_row(row, account_erased=erased)
    assert (closed.answer_overdue, closed.extension_refusal) == (False, None)


def test_only_a_deferred_erasure_has_an_answer_date():
    row = DataSubjectRequest(
        request_type="erasure",
        status=STATUS_DEFERRED,
        created_at=datetime(2026, 1, 31, 12, tzinfo=UTC),
    )
    assert answer_term(row).due == date(2026, 2, 28)
    row.extended_due = date(2026, 4, 1)
    assert answer_term(row).due == date(2026, 4, 1)
    assert answer_term(row).tell_by == date(2026, 2, 28)
    row.status = STATUS_SUPERSEDED
    assert answer_term(row) is None
    row.status, row.request_type = STATUS_DEFERRED, "dsar_export"
    assert answer_term(row) is None


async def _asked(realdb, person, *, days_ago: int = 0) -> tuple[str, DataSubjectRequest]:
    """P asks, held by an unpaid invoice; the receipt is then moved back."""
    await _invoice(realdb, uploaded_by_id=person["user_id"])
    token = await _sign_in(realdb, "a", person)
    resp = await _own_erase(realdb, token, password=None)
    assert resp.status_code == 409, resp.text
    (row,) = await _deferrals(realdb, person["user_id"])
    if days_ago:
        async with realdb.sessionmaker("a")() as s:
            await s.execute(
                update(DataSubjectRequest)
                .where(DataSubjectRequest.id == row.id)
                .values(created_at=row.created_at - timedelta(days=days_ago))
            )
            await s.commit()
        (row,) = await _deferrals(realdb, person["user_id"])
    return token, row


async def _extend(realdb, request_id, due, *, reason=REASON, role="admin", key="a"):
    async with realdb.client(key=key, role=role) as c:
        return await c.post(
            f"/api/privacy/requests/{request_id}/extension",
            json={"reason": reason, "due": due.isoformat()},
        )


async def _told(realdb, token) -> list[dict]:
    resp = await _own_erase(realdb, token, password=None)
    assert resp.status_code == 409, resp.text
    return resp.json()["detail"]["params"]["deferrals"]


async def _shown(realdb, request_id) -> dict:
    async with realdb.client(key="a", role="admin") as c:
        history = (await c.get("/api/privacy/requests")).json()["requests"]
    (row,) = [r for r in history if r["id"] == str(request_id)]
    return row


@pytest.mark.asyncio
async def test_the_person_is_told_the_date_from_the_first_receipt(realdb, pat, session_redis):
    a = realdb.info("a")
    token, row = await _asked(realdb, pat, days_ago=20)

    (told,) = await _told(realdb, token)

    due = answer_due(row.created_at)
    assert due < answer_due(datetime.now(UTC))
    assert told == {
        "name": told["name"],
        "slug": a.slug,
        "recorded": True,
        "answer_due": due.isoformat(),
        "extended": False,
        "extension_reason": None,
    }
    assert told["name"]


@pytest.mark.asyncio
async def test_a_request_that_could_not_be_recorded_gives_no_date(
    realdb, pat, session_redis, monkeypatch
):
    await _invoice(realdb, uploaded_by_id=pat["user_id"])
    token = await _sign_in(realdb, "a", pat)

    async def _down(*_args, **_kwargs):
        raise ConnectionError("tenant database unreachable")

    with monkeypatch.context() as patched:
        patched.setattr(account_privacy, "record_deferred_erasure", _down)
        (told,) = await _told(realdb, token)
    assert (told["recorded"], told["answer_due"]) == (False, None)
    assert await _deferrals(realdb, pat["user_id"]) == []

    # Recorded, but the date could not be read back: said to be recorded only.
    with monkeypatch.context() as patched:
        patched.setattr(account_privacy, "standing_own_deferral_in", _down)
        (told,) = await _told(realdb, token)
    assert (told["recorded"], told["answer_due"]) == (True, None)
    assert len(await _deferrals(realdb, pat["user_id"])) == 1


@pytest.mark.asyncio
async def test_one_workspace_that_cannot_record_does_not_silence_the_other(
    realdb, pat, monkeypatch
):
    a, b = realdb.info("a"), realdb.info("b")

    async def _down(*_args, **_kwargs):
        raise ConnectionError("tenant database unreachable")

    monkeypatch.setattr(account_privacy, "record_deferred_erasure", _down)
    async with realdb.sessionmaker("a")() as tenant_db, realdb.control_sessionmaker()() as ctrl:
        told = await account_privacy._record_deferrals(
            tenant_db,
            ctrl,
            here=(a.org_id, a.slug),
            user_id=pat["user_id"],
            blockers=[
                {"kind": "open_invoices", "count": 1, "slug": a.slug},
                {"kind": "open_expenses", "count": 1, "slug": b.slug},
            ],
        )
    assert {d["slug"]: (d["recorded"], d["answer_due"]) for d in told} == {
        a.slug: (False, None),
        b.slug: (True, answer_due(datetime.now(UTC)).isoformat()),
    }


@pytest.mark.asyncio
async def test_no_deferral_is_claimed_while_something_else_blocks(realdb, session_redis):
    """Only open records make it a request the workspaces answer."""
    from tests.test_erasure_open_records import _drop, _person

    f = await _person(realdb, also_in_b=True)
    try:
        await _invoice(realdb, uploaded_by_id=f["user_id"])
        token = await _sign_in(realdb, "a", f)
        assert await _told(realdb, token) == []
        assert await _deferrals(realdb, f["user_id"]) == []
    finally:
        await _drop(realdb, f["user_id"])


@pytest.mark.asyncio
async def test_an_extension_moves_the_date_everywhere_and_names_nobody_on_the_trail(
    realdb, pat, session_redis
):
    token, row = await _asked(realdb, pat, days_ago=10)
    first, latest = answer_due(row.created_at), _ceiling(row.created_at)
    before = await _shown(realdb, row.id)
    assert (before["answer_due"], before["extension_tell_by"], before["extendable_until"]) == (
        first.isoformat(),
        first.isoformat(),
        latest.isoformat(),
    )
    assert (before["answer_overdue"], before["extension_refusal"]) == (False, None)

    r = await _extend(realdb, row.id, latest, reason=f"  {REASON}  ")

    assert r.status_code == 200, r.text
    # The response, the history and the person's card read one date.
    shown = await _shown(realdb, row.id)
    assert r.json() == shown
    assert shown["answer_due"] == shown["extended_due"] == latest.isoformat()
    assert shown["extension_reason"] == REASON
    assert shown["extended_at"]
    # The day to have told them does not move, and the ceiling is reached.
    assert shown["extension_tell_by"] == first.isoformat()
    assert shown["extendable_until"] is None
    # The reason the page shows is the one the route answers with.
    again = await _extend(realdb, row.id, latest)
    assert again.status_code == 409, again.text
    assert again.json()["detail"] == shown["extension_refusal"]
    assert shown["extension_refusal"]["code"] == "erasure_extension_at_limit"
    assert shown["extension_refusal"]["params"] == {"latest": latest.isoformat()}
    (told,) = await _told(realdb, token)
    assert (told["answer_due"], told["extended"], told["extension_reason"]) == (
        latest.isoformat(),
        True,
        REASON,
    )

    (stored,) = await _deferrals(realdb, pat["user_id"])
    assert stored.created_at == row.created_at
    assert stored.extended_by == realdb.info("a").users["admin"]
    # The reason is written for the person ("Pat, ..."): dates only here.
    (audit,) = await _audit(realdb, "privacy.erasure.extended", entity_id=row.id)
    assert audit.actor_id == realdb.info("a").users["admin"]
    assert audit.details == {
        "subject_type": "user",
        "subject_id": str(pat["user_id"]),
        "previous_due": first.isoformat(),
        "due": latest.isoformat(),
        "tell_by": first.isoformat(),
    }
    async with realdb.sessionmaker("a")() as s:
        notices = (
            await s.execute(
                select(Notification).where(Notification.event_type == EVENT_ERASURE_DEFERRED)
            )
        ).scalars()
        assert all(REASON not in f"{n.title} {n.body}" for n in notices)


@pytest.mark.asyncio
async def test_a_second_extension_only_moves_it_later(realdb, pat, session_redis):
    _token, row = await _asked(realdb, pat)
    first = answer_due(row.created_at)
    once, twice = first + timedelta(days=10), first + timedelta(days=20)
    assert (await _extend(realdb, row.id, once)).status_code == 200

    for not_later in (once, first, first + timedelta(days=5)):
        r = await _extend(realdb, row.id, not_later)
        assert r.status_code == 422, r.text
        assert r.json()["detail"]["code"] == "erasure_extension_date_out_of_range"
        assert r.json()["detail"]["params"]["after"] == once.isoformat()

    assert (await _extend(realdb, row.id, twice)).status_code == 200
    trail = await _audit(realdb, "privacy.erasure.extended", entity_id=row.id)
    assert sorted((t.details["previous_due"], t.details["due"]) for t in trail) == [
        (first.isoformat(), once.isoformat()),
        (once.isoformat(), twice.isoformat()),
    ]


@pytest.mark.asyncio
async def test_a_date_outside_the_window_is_refused(realdb, pat, session_redis):
    _token, row = await _asked(realdb, pat)
    first, latest = answer_due(row.created_at), _ceiling(row.created_at)
    for due in (first, first - timedelta(days=1), latest + timedelta(days=1)):
        r = await _extend(realdb, row.id, due)
        assert r.status_code == 422, r.text
        assert r.json()["detail"]["code"] == "erasure_extension_date_out_of_range"
        assert r.json()["detail"]["params"] == {
            "after": first.isoformat(),
            "latest": latest.isoformat(),
        }
    assert (await _shown(realdb, row.id))["answer_due"] == first.isoformat()
    assert await _audit(realdb, "privacy.erasure.extended", entity_id=row.id) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("extended_first", [False, True])
async def test_nothing_is_extended_once_the_first_month_is_over(
    realdb, pat, session_redis, extended_first
):
    """The person had to be told within it (Art. 12(3)), a further extension
    of one recorded in time included."""
    _token, row = await _asked(realdb, pat)
    if extended_first:
        due = answer_due(row.created_at) + timedelta(days=5)
        assert (await _extend(realdb, row.id, due)).status_code == 200
    async with realdb.sessionmaker("a")() as s:
        received = row.created_at - timedelta(days=33)
        await s.execute(
            update(DataSubjectRequest)
            .where(DataSubjectRequest.id == row.id)
            .values(created_at=received)
        )
        await s.commit()

    shown = await _shown(realdb, row.id)
    assert shown["extendable_until"] is None
    r = await _extend(realdb, row.id, _ceiling(received))

    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "erasure_extension_too_late"
    assert r.json()["detail"]["params"] == {"tell_by": answer_due(received).isoformat()}
    assert r.json()["detail"] == shown["extension_refusal"]
    # Received 33 days ago: past the month, unless it was extended by five days.
    assert shown["answer_overdue"] is (not extended_first)
    assert (await _shown(realdb, row.id))["answer_due"] == shown["answer_due"]


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["", " " * 40, "  too short  ", "x" * 501])
async def test_a_reason_is_required(realdb, pat, session_redis, reason):
    _token, row = await _asked(realdb, pat)
    r = await _extend(realdb, row.id, _ceiling(row.created_at), reason=reason)
    assert r.status_code == 422, r.text
    assert (await _shown(realdb, row.id))["extended_due"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["ap_manager", "ap_clerk", "cfo"])
async def test_only_an_admin_extends(realdb, pat, session_redis, role):
    _token, row = await _asked(realdb, pat)
    r = await _extend(realdb, row.id, _ceiling(row.created_at), role=role)
    assert r.status_code == 403, r.text
    assert (await _shown(realdb, row.id))["extended_due"] is None


@pytest.mark.asyncio
async def test_only_a_standing_deferral_of_this_workspace_is_extended(realdb, pat, session_redis):
    _token, row = await _asked(realdb, pat)
    latest = _ceiling(row.created_at)
    assert (await _extend(realdb, uuid.uuid4(), latest)).status_code == 404
    assert (await _extend(realdb, row.id, latest, key="b")).status_code == 404

    # Answered meanwhile: nothing is due, so nothing is extended.
    async with realdb.sessionmaker("a")() as s:
        await s.execute(
            update(DataSubjectRequest)
            .where(DataSubjectRequest.id == row.id)
            .values(status=STATUS_SUPERSEDED)
        )
        await s.commit()
    r = await _extend(realdb, row.id, latest)
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "erasure_extension_not_deferred"
    assert await _audit(realdb, "privacy.erasure.extended", entity_id=row.id) == []


@pytest.mark.asyncio
async def test_only_the_person_s_own_request_ends_with_their_account(realdb, pat, session_redis):
    """Erased from another workspace, the rows here not closed yet: P's own
    request has been carried out, so there is no answer to put off. This
    workspace's request is for its own records, still to be erased (§869)."""
    _token, row = await _asked(realdb, pat)
    assert (await _admin_erase(realdb, pat["email"])).status_code == 409
    (theirs,) = [d for d in await _deferrals(realdb, pat["user_id"]) if d.id != row.id]
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(User).where(User.id == pat["user_id"]).values(erased_at=datetime.now(UTC))
        )
        await s.commit()

    shown = await _shown(realdb, row.id)
    assert shown["extendable_until"] is None
    r = await _extend(realdb, row.id, _ceiling(row.created_at))
    assert r.json()["detail"] == shown["extension_refusal"]

    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "erasure_extension_not_deferred"
    assert (await _shown(realdb, row.id))["extended_due"] is None
    assert await _audit(realdb, "privacy.erasure.extended", entity_id=row.id) == []

    shown = await _shown(realdb, theirs.id)
    assert shown["extension_refusal"] is None
    assert shown["extendable_until"] == _ceiling(theirs.created_at).isoformat()
    r = await _extend(realdb, theirs.id, _ceiling(theirs.created_at))
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_two_extensions_at_once_are_judged_one_after_the_other(realdb, pat, session_redis):
    """Both ask for the same date: the second waits for the first's lock, then
    finds that date is no longer later than the one in force."""
    _token, row = await _asked(realdb, pat)
    due = answer_due(row.created_at) + timedelta(days=14)
    results = await asyncio.gather(*(_extend(realdb, row.id, due) for _ in range(2)))
    assert sorted(r.status_code for r in results) == [200, 422]
    assert len(await _audit(realdb, "privacy.erasure.extended", entity_id=row.id)) == 1


@pytest.mark.asyncio
async def test_the_workspace_s_own_deferral_never_dates_the_person_s_card(
    realdb, pat, session_redis
):
    """The admin's erasure of P is another request with a receipt of its own;
    P's card reads P's."""
    token, row = await _asked(realdb, pat, days_ago=15)
    assert (await _admin_erase(realdb, pat["email"])).status_code == 409
    (theirs,) = [d for d in await _deferrals(realdb, pat["user_id"]) if d.id != row.id]
    assert (await _extend(realdb, theirs.id, _ceiling(theirs.created_at))).status_code == 200

    (told,) = await _told(realdb, token)
    assert (told["answer_due"], told["extended"]) == (answer_due(row.created_at).isoformat(), False)
