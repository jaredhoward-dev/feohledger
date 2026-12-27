"""``docs/decisions.md`` §940: a level that names nobody is open to every
approver, and past the CFO limit only a CFO's signature counts. In a workspace
where nobody active holds the CFO role such a level cannot clear. It is reported
as short of a CFO on the invoice, and warned about on the workflow when it is
saved.

§971: the level is counted against the workspace's active CFOs, less those the
approval path refuses on this invoice, and each case has its own sentence.

§997: the levels are counted together, too few people holding the role is a
sentence of its own, a row whose reason has changed is replaced, and a count
that is no number never satisfies a level.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app.models.exception import Exception as APException
from app.models.invoice import Invoice
from app.models.membership import Membership
from app.models.workflow import AuditLog, WorkflowInstance
from app.services import approval_chain
from app.services.approval_chain import (
    OPEN_LEVEL_CFOS_REFUSED,
    OPEN_LEVEL_NO_CFO,
    OPEN_LEVEL_TOO_FEW_CFOS,
    _level_satisfied,
    advance_approval_chain,
    cfo_shortfalls,
    segregation_conflicts,
    workspace_active_cfos,
    workspace_has_active_cfo,
)
from app.services.approval_chain_conflict import (
    CFO_SHORTFALL,
    CONFLICT_SET_PARAM,
    OPEN_LEVEL_SENTENCES,
    SENTENCES,
    conflict_finding,
    conflict_set_key,
    sentence_of,
    surface_segregation_conflict,
)
from app.services.approval_escalation import _escalate_tenant
from app.services.workflow_signability import approval_warnings, signability_problems
from tests.test_approval_seat_needed_later import A, B, C, _instance, _lvl, _started
from tests.test_approval_seat_signers_and_stored_steps import _over_limit, _post
from tests.test_approval_wait_for_escalation import _names, _rows
from tests.test_review_actions_parity import _invoice
from tests.test_workflow_signability import _found, _level, _steps

OPEN = "workflow_level_open_without_cfo"
OVERDUE = timedelta(hours=48)


# --- the count ---------------------------------------------------------------


def test_an_open_level_is_short_only_when_the_workspace_has_no_cfo():
    levels = _started(_lvl(name="Final"))
    assert cfo_shortfalls(levels, (), {}) == []
    assert cfo_shortfalls(levels, (), {}, workspace_cfos=()) == [
        {"level": 0, "name": "Final", "blocked_user_ids": [], "open_level": OPEN_LEVEL_NO_CFO}
    ]
    # Below the limit there is no gate, and nothing to be short of.
    assert cfo_shortfalls(levels, (), None, workspace_cfos=()) == []
    # Nobody on the level is involved in the invoice: not a segregation conflict.
    assert segregation_conflicts(levels, (), seat_signers={}) == []


def test_an_open_level_already_signed_is_not_short():
    levels = _started(_lvl(name="First"), _lvl(B, name="Final"))
    levels[0]["approvals"] = [{"user_id": A}]
    assert _names(cfo_shortfalls(levels, (), {}, workspace_cfos=())) == ["Final"]


def test_a_named_level_is_counted_as_before_without_a_cfo():
    for level in (_lvl(B), _lvl(B, required=2), _lvl(A, B, mode="all")):
        levels = _started({**level, "name": "Final"})
        for cfos in ((), {A}):
            assert cfo_shortfalls(levels, (), {}, workspace_cfos=cfos) == cfo_shortfalls(
                levels, (), {}
            )


def test_only_levels_from_the_current_one_on_are_counted():
    levels = _started(_lvl(name="First"), _lvl(name="Final"))
    assert _names(cfo_shortfalls(levels, (), {}, start=1, workspace_cfos=())) == ["Final"]


# --- the count against the workspace's CFOs (§971) -----------------------------


def _open(found) -> list[tuple[str, str]]:
    return [(c["name"], c["open_level"]) for c in found]


def test_an_open_level_is_short_when_segregation_refuses_the_only_cfo():
    levels = _started(_lvl(name="Final"))
    assert cfo_shortfalls(levels, (), {}, workspace_cfos={A}) == []
    assert cfo_shortfalls(levels, {A}, {}, workspace_cfos={A}) == [
        {
            "level": 0,
            "name": "Final",
            "blocked_user_ids": [],
            "open_level": OPEN_LEVEL_CFOS_REFUSED,
        }
    ]
    # Another CFO nobody refuses can sign it.
    assert cfo_shortfalls(levels, {A}, {}, workspace_cfos={A, B}) == []
    # Refusing somebody who is not a CFO takes nothing from the level.
    assert cfo_shortfalls(levels, {C}, {}, workspace_cfos={A}) == []
    # Below the limit nothing is short, whoever is refused.
    assert cfo_shortfalls(levels, {A}, None, workspace_cfos={A}) == []


def test_a_cfo_who_signed_another_level_is_not_counted():
    levels = _started(_lvl(name="First"), _lvl(name="Final"))
    levels[0]["approvals"] = [{"user_id": A}]
    assert _open(cfo_shortfalls(levels, (), {}, start=1, workspace_cfos={A})) == [
        ("Final", OPEN_LEVEL_CFOS_REFUSED)
    ]
    assert cfo_shortfalls(levels, (), {}, start=1, workspace_cfos={A, B}) == []
    # Signed for by a delegate: the delegator's authority is used up as well.
    levels[0]["approvals"] = [{"user_id": C, "on_behalf_of": A}]
    assert _open(cfo_shortfalls(levels, (), {}, start=1, workspace_cfos={A})) == [
        ("Final", OPEN_LEVEL_CFOS_REFUSED)
    ]


def test_a_cfo_a_later_level_cannot_do_without_is_not_counted():
    """Final names the CFO and a manager, whose signature the gate does not
    take: the CFO is refused on the open level (`approval_seat_needed_later`),
    so it is open to nobody unless another CFO exists."""
    levels = _started(_lvl(name="First"), _lvl(A, B, name="Final"))
    assert _open(cfo_shortfalls(levels, (), {A: A}, workspace_cfos={A})) == [
        ("First", OPEN_LEVEL_CFOS_REFUSED)
    ]
    assert cfo_shortfalls(levels, (), {A: A}, workspace_cfos={A, C}) == []
    # A later level the CFO could not clear anyway does not hold them back.
    levels = _started(_lvl(name="First"), _lvl(B, name="Final"))
    assert _names(cfo_shortfalls(levels, (), {}, workspace_cfos={A})) == ["Final"]


def test_an_open_level_is_counted_against_the_signatures_it_still_needs():
    two = _started(_lvl(name="Final", required=2))
    assert _open(cfo_shortfalls(two, (), {}, workspace_cfos={A})) == [
        ("Final", OPEN_LEVEL_TOO_FEW_CFOS)
    ]
    assert cfo_shortfalls(two, (), {}, workspace_cfos={A, B}) == []
    assert _open(cfo_shortfalls(two, {B}, {}, workspace_cfos={A, B})) == [
        ("Final", OPEN_LEVEL_CFOS_REFUSED)
    ]
    # One signed: one more is needed, and the signer is not counted twice.
    two[0]["approvals"] = [{"user_id": A}]
    assert _open(cfo_shortfalls(two, (), {}, workspace_cfos={A})) == [
        ("Final", OPEN_LEVEL_TOO_FEW_CFOS)
    ]
    assert cfo_shortfalls(two, (), {}, workspace_cfos={A, B}) == []
    # An `all` level with nobody named waits for one signature.
    one = _started(_lvl(name="Final", mode="all"))
    assert cfo_shortfalls(one, (), {}, workspace_cfos={A}) == []
    assert _names(cfo_shortfalls(one, {A}, {}, workspace_cfos={A})) == ["Final"]


def test_a_satisfied_open_level_is_not_short_whoever_is_refused():
    levels = _started(_lvl(name="First"), _lvl(B, name="Final"))
    levels[0]["approvals"] = [{"user_id": A}]
    assert _names(cfo_shortfalls(levels, {A}, {}, workspace_cfos={A})) == ["Final"]


# --- the levels counted together, and a count that is no number (§997) ----------


def test_the_reason_is_too_few_cfos_only_when_the_role_itself_is_short():
    """Two CFOs, one refused: enough hold the role, so the refusal is why. One
    CFO for two signatures: nobody's involvement matters, refused or not."""
    two = _started(_lvl(name="Final", required=2))
    for refused, cfos, reason in (
        ((), {A}, OPEN_LEVEL_TOO_FEW_CFOS),
        ({A}, {A}, OPEN_LEVEL_TOO_FEW_CFOS),
        ({B}, {A, B}, OPEN_LEVEL_CFOS_REFUSED),
        ((), (), OPEN_LEVEL_NO_CFO),
    ):
        assert _open(cfo_shortfalls(two, refused, {}, workspace_cfos=cfos)) == [("Final", reason)]


def test_open_levels_share_the_workspaces_cfos():
    """One person signs one level: one CFO cannot sign two open ones."""
    levels = _started(_lvl(name="First"), _lvl(name="Final"))
    assert _open(cfo_shortfalls(levels, (), {}, workspace_cfos={A})) == [
        ("Final", OPEN_LEVEL_CFOS_REFUSED)
    ]
    assert cfo_shortfalls(levels, (), {}, workspace_cfos={A, B}) == []
    # B is refused on the invoice, so A is alone again.
    assert _names(cfo_shortfalls(levels, {B}, {}, workspace_cfos={A, B})) == ["Final"]
    # Counted in signatures, not levels.
    levels = _started(_lvl(name="First", required=2), _lvl(name="Final"))
    assert _names(cfo_shortfalls(levels, (), {}, workspace_cfos={A, B})) == ["Final"]
    assert cfo_shortfalls(levels, (), {}, workspace_cfos={A, B, C}) == []


def test_an_open_level_shares_the_cfos_with_the_named_levels_too():
    """The named level takes the only CFO, whichever of the two comes first."""
    for levels in (
        _started(_lvl(A, name="Named"), _lvl(name="Open")),
        _started(_lvl(name="Open"), _lvl(A, name="Named")),
    ):
        assert _open(cfo_shortfalls(levels, (), {A: A}, workspace_cfos={A})) == [
            ("Open", OPEN_LEVEL_CFOS_REFUSED)
        ]
        assert cfo_shortfalls(levels, (), {A: A}, workspace_cfos={A, C}) == []
    # Either CFO can sign the named level, and only one is left for two others.
    levels = _started(_lvl(name="First"), _lvl(name="Second"), _lvl(A, B, name="Named"))
    signers = {A: A, B: B}
    assert _names(cfo_shortfalls(levels, (), signers, workspace_cfos={A, B})) == ["Second"]
    assert cfo_shortfalls(levels, (), signers, workspace_cfos={A, B, C}) == []
    # A named level no CFO can sign takes nobody from the open one.
    levels = _started(_lvl(name="First"), _lvl(B, name="Named"))
    assert _names(cfo_shortfalls(levels, (), {}, workspace_cfos={A})) == ["Named"]
    # An open level already signed asks for nobody more.
    levels = _started(_lvl(name="First"), _lvl(name="Final"))
    levels[0]["approvals"] = [{"user_id": A}]
    assert cfo_shortfalls(levels, (), {}, workspace_cfos={A, B}) == []


def test_too_many_ways_to_share_the_people_out_leaves_each_level_counted_alone(monkeypatch):
    monkeypatch.setattr(approval_chain, "_MAX_CHOICES", 0)
    choice = _lvl(A, mode="all", name="Named", targets=[B])
    levels = _started(choice, _lvl(name="First"), _lvl(name="Final"))
    assert cfo_shortfalls(levels, (), {A: A, B: B}, workspace_cfos={A, B}) == []


@pytest.mark.parametrize("count", ["2", "1", "two", None, [], {}, float("nan"), float("inf")])
def test_a_count_that_is_no_number_never_satisfies_a_level_and_never_raises(count):
    level = _started(_lvl(name="Final"))[0] | {"required": count}
    for approvals in ([], [{"user_id": A}], [{"user_id": A}, {"user_id": B}, {"user_id": C}]):
        level["approvals"] = approvals
        assert _level_satisfied(level) is False
        cfo_shortfalls([level], (), {}, workspace_cfos={A})
    assert _names(cfo_shortfalls([level], (), {}, workspace_cfos=())) == ["Final"]


@pytest.mark.parametrize(
    "count, seats, satisfied",
    [(1, 1, True), (2, 1, False), (2, 2, True), (1.5, 1, False), (1.5, 2, True), (0, 0, False)],
)
def test_a_count_that_is_a_number_is_read_as_before(count, seats, satisfied):
    level = _started(_lvl(name="Final"))[0] | {"required": count}
    level["approvals"] = [{"user_id": uid} for uid in (A, B)[:seats]]
    assert _level_satisfied(level) is satisfied


def test_a_signature_on_a_level_with_a_text_count_does_not_clear_it():
    instance = _instance(_lvl(name="Final"))
    instance.state_data["approval_levels"]["levels"][0]["required"] = "1"
    assert advance_approval_chain(instance, uuid.UUID(A)) is False
    assert instance.state_data["approval_levels"]["current_level"] == 0


# --- the sentence (§971) --------------------------------------------------------


def _conflict(reason=None, *, cfo=True) -> dict:
    found = {"level": 0, "name": "Final", "blocked_user_ids": []}
    if cfo:
        found[CFO_SHORTFALL] = True
    if reason:
        found["open_level"] = reason
    return found


@pytest.mark.parametrize(
    "conflict, code",
    [
        (_conflict(cfo=False), "approval_chain_conflict"),
        (_conflict(), "approval_chain_cfo_shortfall"),
        (_conflict(OPEN_LEVEL_NO_CFO), "approval_chain_open_level_no_cfo"),
        (_conflict(OPEN_LEVEL_CFOS_REFUSED), "approval_chain_open_level_cfos_refused"),
        (_conflict(OPEN_LEVEL_TOO_FEW_CFOS), "approval_chain_open_level_too_few_cfos"),
        # A reason nobody wrote a sentence for still gets the CFO one.
        (_conflict("something_else"), "approval_chain_cfo_shortfall"),
    ],
)
def test_each_kind_of_conflict_has_its_sentence(conflict, code):
    assert sentence_of(conflict) == code
    assert code in SENTENCES
    finding = conflict_finding([conflict])
    assert finding["code"] == f"exception.{code}"
    assert finding["params"] == {"levels": ["Final"]}
    assert "“Final”" in finding["message"]


def test_the_open_level_sentences_offer_the_cfo_role_and_no_delegate():
    for reason in (OPEN_LEVEL_NO_CFO, OPEN_LEVEL_CFOS_REFUSED, OPEN_LEVEL_TOO_FEW_CFOS):
        message = conflict_finding([_conflict(reason)])["message"]
        assert "CFO role" in message
        assert "delegate" not in message
        assert "entered again" not in message


def _key_before_997(conflicts: list[dict]) -> str:
    """The digest as rows written before §997 carry it, spelled out here so the
    reader of old rows is held to what is stored, not to itself."""
    canonical = sorted(
        (
            c["level"],
            sorted(c["blocked_user_ids"]),
            *(["cfo_shortfall"] if c.get(CFO_SHORTFALL) else []),
            *(["cfos_refused"] if c.get("open_level") == OPEN_LEVEL_CFOS_REFUSED else []),
        )
        for c in conflicts
    )
    return hashlib.sha256(json.dumps(canonical).encode()).hexdigest()


def test_the_dedupe_key_says_which_kind_of_row_it_is():
    """§997: a named level and an open one at the same place, stranding nobody
    in particular, are different news."""
    kinds = [
        _conflict(),
        _conflict(cfo=False),
        *(_conflict(reason) for reason in OPEN_LEVEL_SENTENCES),
    ]
    assert len({conflict_set_key([c]) for c in kinds}) == len(kinds) == 5


# --- the workflow's warning ----------------------------------------------------


@pytest.mark.parametrize(
    "chain, config, warned",
    [
        ([{}], {"require_cfo_above": "1000"}, [1]),
        ([_level()], {"require_cfo_above": "1000"}, [1]),
        # Somebody is named: the invoice's own report speaks for such a level.
        ([_level(str(A))], {"require_cfo_above": "1000"}, []),
        # No CFO limit on the step.
        ([{}], {}, []),
        # The level stops at or below the limit, so the two never meet.
        ([{"max_amount": "1000"}], {"require_cfo_above": "1000"}, []),
        ([{"max_amount": "500"}], {"require_cfo_above": "1000"}, []),
        ([{"max_amount": "1000.01"}], {"require_cfo_above": "1000"}, [1]),
        ([{"min_amount": "5000"}], {"require_cfo_above": "1000"}, [1]),
        # Each open level is named by itself.
        ([{}, _level(str(A)), {}], {"require_cfo_above": "0"}, [1, 3]),
    ],
)
def test_which_open_levels_are_warned_about(chain, config, warned):
    steps = _steps(*chain, **config)
    found = [f for f in approval_warnings(steps, has_cfo=False) if f["code"] == OPEN]
    assert _found(found) == [(OPEN, level) for level in warned]
    assert all(f["params"]["step"] == 2 and f["message"] for f in found)
    # With a CFO in the workspace, and for whoever does not ask, nothing changes.
    assert [f for f in approval_warnings(steps) if f["code"] == OPEN] == []
    assert [f for f in approval_warnings(steps, has_cfo=True) if f["code"] == OPEN] == []
    # A warning, never a refusal: a CFO may join tomorrow.
    assert signability_problems(steps) == []


def test_a_step_that_does_not_use_its_chain_is_not_warned_about():
    steps = _steps({}, require_cfo_above="1000")
    steps[0]["config"]["approver_strategy"] = "manual"
    assert approval_warnings(steps, has_cfo=False) == []


# --- against the database -------------------------------------------------------


@asynccontextmanager
async def _cfo_switched_off(realdb):
    """The workspace's one CFO, with the membership ended for the block."""
    info = realdb.info("a")

    async def _set(active: bool) -> None:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Membership)
                .where(
                    Membership.user_id == info.users["cfo"],
                    Membership.organization_id == info.org_id,
                )
                .values(is_active=active)
            )
            await s.commit()

    await _set(False)
    try:
        yield
    finally:
        await _set(True)


@pytest.mark.asyncio
async def test_a_deactivated_cfo_counts_as_none(realdb):
    org_id = realdb.info("a").org_id
    cfo = str(realdb.info("a").users["cfo"])
    assert await workspace_has_active_cfo(org_id) is True
    assert cfo in await workspace_active_cfos(org_id)
    async with _cfo_switched_off(realdb):
        assert await workspace_has_active_cfo(org_id) is False
        assert await workspace_active_cfos(org_id) == set()
    assert await workspace_has_active_cfo(org_id) is True


@pytest.mark.asyncio
async def test_the_sweep_reports_an_open_level_over_the_limit_without_a_cfo(realdb):
    info = realdb.info("a")
    over = await _invoice(realdb, **_over_limit(_lvl(name="Final")))
    below = await _invoice(realdb, **{**_over_limit(_lvl(name="Final")), "amount": "900.00"})

    # With an active CFO the level is open to somebody.
    await _escalate_tenant(info.db_name, datetime.now(UTC) + OVERDUE, org_id=info.org_id)
    assert await _rows(realdb, over) == []

    async with _cfo_switched_off(realdb):
        for _ in range(2):
            await _escalate_tenant(info.db_name, datetime.now(UTC) + OVERDUE, org_id=info.org_id)
            (opened,) = await _rows(realdb, over)
        assert opened.description_code == "exception.approval_chain_open_level_no_cfo"
        assert opened.description_params["levels"] == ["Final"]
        assert await _rows(realdb, below) == []
        # The manager is refused for the limit, as before.
        resp = await _post(realdb, "ap_manager", over)
        assert resp.status_code == 403, resp.text


@pytest.mark.asyncio
async def test_the_sweep_reports_an_open_level_whose_only_cfo_entered_the_invoice(realdb):
    """§971. The seeded workspace has one CFO (as `_cfo_switched_off` relies
    on); with a second, the level would be open to that one."""
    info = realdb.info("a")
    cfo = info.users["cfo"]
    assert await workspace_active_cfos(info.org_id) == {str(cfo)}
    mine = await _invoice(realdb, uploaded_by=cfo, **_over_limit(_lvl(name="Final")))
    other = await _invoice(realdb, **_over_limit(_lvl(name="Final")))
    below = await _invoice(
        realdb, uploaded_by=cfo, **{**_over_limit(_lvl(name="Final")), "amount": "900.00"}
    )

    for _ in range(2):
        await _escalate_tenant(info.db_name, datetime.now(UTC) + OVERDUE, org_id=info.org_id)
        (opened,) = await _rows(realdb, mine)
    assert opened.description_code == "exception.approval_chain_open_level_cfos_refused"
    assert opened.description_params["levels"] == ["Final"]
    # Somebody else's invoice is open to the CFO; below the limit, to a manager.
    assert await _rows(realdb, other) == []
    assert await _rows(realdb, below) == []
    # Who may approve is unchanged: the CFO who entered it is still refused,
    # and so is the manager, for the limit.
    for role in ("cfo", "ap_manager"):
        resp = await _post(realdb, role, mine)
        assert resp.status_code == 403, resp.text


async def _surface(realdb, invoice_id) -> APException | None:
    async with realdb.sessionmaker("a")() as s:
        invoice = await s.get(Invoice, invoice_id)
        row = await surface_segregation_conflict(s, invoice)
        await s.commit()
        return row


async def _stored_row(realdb, invoice_id, code, *, key, status="dismissed") -> uuid.UUID:
    """A row of the queue as an earlier release, or a person, left it."""
    async with realdb.sessionmaker("a")() as s:
        row = APException(
            organization_id=realdb.info("a").org_id,
            invoice_id=invoice_id,
            exception_type="approval_chain_conflict",
            severity="error",
            status=status,
            description="stored",
            description_code=code,
            description_params={"levels": ["Final"], CONFLICT_SET_PARAM: key},
        )
        s.add(row)
        await s.commit()
        return row.id


NAMED = "exception.approval_chain_cfo_shortfall"
NO_CFO = "exception.approval_chain_open_level_no_cfo"
REFUSED = "exception.approval_chain_open_level_cfos_refused"
TOO_FEW = "exception.approval_chain_open_level_too_few_cfos"


@pytest.mark.asyncio
async def test_a_dismissed_row_for_a_named_level_does_not_hide_the_open_one(realdb):
    """The level named people and was short of a CFO; a person dismissed the
    row; the level is open to everyone now and still nobody can sign it."""
    invoice_id = await _invoice(realdb, **_over_limit(_lvl(name="Final")))
    await _stored_row(realdb, invoice_id, NAMED, key=conflict_set_key([_conflict()]))
    async with _cfo_switched_off(realdb):
        opened = await _surface(realdb, invoice_id)
        assert opened is not None and opened.description_code == NO_CFO
        assert await _surface(realdb, invoice_id) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "code, reason, opens",
    [
        (NO_CFO, None, False),  # written since §971
        (NAMED, None, False),  # an open level's row under §940
        (None, None, False),  # before descriptions had codes
        (REFUSED, OPEN_LEVEL_CFOS_REFUSED, True),  # another strand: as before
        (REFUSED, None, True),  # the digest of one kind under another's sentence
    ],
)
async def test_a_row_closed_before_the_kind_was_in_the_key_is_still_recognised(
    realdb, code, reason, opens
):
    invoice_id = await _invoice(realdb, **_over_limit(_lvl(name="Final")))
    key = _key_before_997([_conflict(reason)])
    await _stored_row(realdb, invoice_id, code, key=key)
    async with _cfo_switched_off(realdb):
        assert (await _surface(realdb, invoice_id) is not None) is opens


@pytest.mark.asyncio
async def test_a_closed_refused_row_is_not_reopened_with_the_too_few_sentence(realdb):
    """§971 gave this strand the refused-CFOs sentence; a person closed it."""
    level = _lvl(name="Final", required=2)
    closed = await _invoice(realdb, **_over_limit(level))
    key = _key_before_997([_conflict(OPEN_LEVEL_CFOS_REFUSED)])
    await _stored_row(realdb, closed, REFUSED, key=key)
    assert await _surface(realdb, closed) is None
    # Never told: told now, and in the sentence that is true.
    fresh = await _invoice(realdb, **_over_limit(level))
    opened = await _surface(realdb, fresh)
    assert opened is not None and opened.description_code == TOO_FEW


async def _audit(realdb, exception_id) -> list[AuditLog]:
    async with realdb.sessionmaker("a")() as s:
        return list(
            await s.scalars(
                select(AuditLog)
                .where(AuditLog.entity_id == exception_id)
                .order_by(AuditLog.created_at)
            )
        )


@pytest.mark.asyncio
async def test_the_no_cfo_row_closes_when_the_cfo_appointed_is_refused(realdb):
    users = realdb.info("a").users
    invoice_id = await _invoice(realdb, uploaded_by=users["cfo"], **_over_limit(_lvl(name="Final")))
    async with _cfo_switched_off(realdb):
        first = await _surface(realdb, invoice_id)
    assert first.description_code == NO_CFO
    # Somebody took it on and passed it up meanwhile.
    async with realdb.sessionmaker("a")() as s:
        row = await s.get(APException, first.id)
        row.status, row.resolution = "escalated", "ask the board"
        row.assigned_to_user_id = users["admin"]
        await s.commit()

    second = await _surface(realdb, invoice_id)

    assert second.description_code == REFUSED
    assert (second.status, second.resolution) == ("escalated", "ask the board")
    assert second.assigned_to_user_id == users["admin"]
    rows = {r.id: r for r in await _rows(realdb, invoice_id)}
    assert set(rows) == {first.id, second.id}
    old = rows[first.id]
    assert old.status == "resolved" and old.resolved_at is not None
    assert old.decided_by_user_id is None
    assert CONFLICT_SET_PARAM not in old.description_params
    raised, closed = await _audit(realdb, first.id)
    assert (raised.action, closed.action) == ("exception.raised", "exception.resolved")
    assert closed.actor_id is None
    assert closed.details["old_status"] == "escalated"
    assert closed.details["via"] == "approval_chain_conflict"
    # What people did with the first carries over, and is on the second's trail.
    handed = {a.action: a for a in await _audit(realdb, second.id)}
    assert set(handed) == {"exception.raised", "exception.escalated", "exception.assigned"}
    assert handed["exception.escalated"].actor_id is None
    assert handed["exception.assigned"].details["assigned_to_user_id"] == str(users["admin"])
    # Nothing more on the next tick.
    assert await _surface(realdb, invoice_id) is None

    # The CFO leaves again. Nobody ever judged the first row, so it does not
    # count as one a person has seen.
    async with _cfo_switched_off(realdb):
        third = await _surface(realdb, invoice_id)
    assert third is not None and third.description_code == NO_CFO
    live = [r.id for r in await _rows(realdb, invoice_id) if r.status in ("open", "escalated")]
    assert live == [third.id]
    # Who may approve is unchanged.
    for role in ("cfo", "ap_manager"):
        resp = await _post(realdb, role, invoice_id)
        assert resp.status_code == 403, resp.text


async def _tick(realdb) -> None:
    info = realdb.info("a")
    swept = await _escalate_tenant(info.db_name, datetime.now(UTC) + OVERDUE, org_id=info.org_id)
    assert swept == (0, 0)


async def _by_code(realdb, invoice_id) -> dict[str, APException]:
    rows = await _rows(realdb, invoice_id)
    found = {r.description_code: r for r in rows}
    assert len(found) == len(rows)
    return found


@pytest.mark.asyncio
async def test_the_no_cfo_row_closes_beside_a_present_reason_a_person_dismissed(realdb):
    """Dismissed, CFO off, CFO back on: no row opens, since a person has seen
    this reason, and the one saying nobody is a CFO is untrue. Through the
    sweep, which commits only when told that something changed."""
    invoice_id = await _invoice(
        realdb, uploaded_by=realdb.info("a").users["cfo"], **_over_limit(_lvl(name="Final"))
    )
    await _tick(realdb)
    refused = (await _by_code(realdb, invoice_id))[REFUSED]
    async with realdb.sessionmaker("a")() as s:
        (await s.get(APException, refused.id)).status = "dismissed"
        await s.commit()
    async with _cfo_switched_off(realdb):
        await _tick(realdb)
    assert (await _by_code(realdb, invoice_id))[NO_CFO].status == "open"

    for _ in range(2):
        await _tick(realdb)
        rows = await _by_code(realdb, invoice_id)
        assert {code: r.status for code, r in rows.items()} == {
            REFUSED: "dismissed",
            NO_CFO: "resolved",
        }
        # Closed once: the second tick writes nothing.
        trail = [a.action for a in await _audit(realdb, rows[NO_CFO].id)]
        assert trail == ["exception.raised", "exception.resolved"]
    assert [a.action for a in await _audit(realdb, refused.id)] == ["exception.raised"]


@pytest.mark.asyncio
async def test_two_rows_left_side_by_side_become_the_one_that_is_true(realdb):
    """As §971 left them: both live, the untrue one taken on by somebody."""
    users = realdb.info("a").users
    invoice_id = await _invoice(realdb, uploaded_by=users["cfo"], **_over_limit(_lvl(name="Final")))
    await _stored_row(
        realdb,
        invoice_id,
        REFUSED,
        key=_key_before_997([_conflict(OPEN_LEVEL_CFOS_REFUSED)]),
        status="open",
    )
    stale = await _stored_row(
        realdb, invoice_id, NO_CFO, key=_key_before_997([_conflict()]), status="escalated"
    )
    due = datetime.now(UTC) + timedelta(days=2)
    async with realdb.sessionmaker("a")() as s:
        row = await s.get(APException, stale)
        row.resolution, row.assigned_to_user_id, row.due_at = "ask the board", users["admin"], due
        await s.commit()

    for _ in range(2):
        await _tick(realdb)
        rows = await _by_code(realdb, invoice_id)
        assert (rows[NO_CFO].status, rows[REFUSED].status) == ("resolved", "escalated")
        heir = rows[REFUSED]
        assert (heir.resolution, heir.assigned_to_user_id) == ("ask the board", users["admin"])
        assert heir.due_at == due
        assert {a.action for a in await _audit(realdb, heir.id)} == {
            "exception.escalated",
            "exception.assigned",
        }
        assert [a.action for a in await _audit(realdb, stale)] == ["exception.resolved"]


@pytest.mark.asyncio
async def test_a_live_row_of_another_kind_that_still_holds_is_left_open(realdb):
    """The named level is short of a CFO before and after; only the open one's
    reason changed. A row a person closed is not touched either."""
    users = realdb.info("a").users
    invoice_id = await _invoice(
        realdb,
        uploaded_by=users["cfo"],
        **_over_limit(_lvl(name="Open"), _lvl(str(users["ap_manager"]), name="Named")),
    )
    async with _cfo_switched_off(realdb):
        await _surface(realdb, invoice_id)
    assert {r.description_code for r in await _rows(realdb, invoice_id)} == {NAMED, NO_CFO}
    await _surface(realdb, invoice_id)
    assert {r.description_code: r.status for r in await _rows(realdb, invoice_id)} == {
        NAMED: "open",
        NO_CFO: "resolved",
        REFUSED: "open",
    }


@pytest.mark.asyncio
async def test_the_sweep_does_not_fail_on_a_text_count_with_a_seat_filled(realdb):
    """§997: the frozen level counts to "2", and one seat is filled."""
    info = realdb.info("a")
    invoice_id = await _invoice(realdb, **_over_limit(_lvl(name="Final", required=2)))
    async with realdb.sessionmaker("a")() as s:
        instance = await s.scalar(
            select(WorkflowInstance).where(WorkflowInstance.invoice_id == invoice_id)
        )
        (level,) = _started(_lvl(name="Final"))
        level |= {"required": "2", "approvals": [{"user_id": str(info.users["admin"])}]}
        instance.state_data = {"approval_levels": {"levels": [level], "current_level": 0}}
        await s.commit()
    swept = await _escalate_tenant(info.db_name, datetime.now(UTC) + OVERDUE, org_id=info.org_id)
    assert swept == (0, 0)
    # And nobody's signature clears it: the CFO is refused, with no 500.
    resp = await _post(realdb, "cfo", invoice_id)
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "workflow_approval_invalid"


@pytest.mark.asyncio
async def test_saving_a_workflow_warns_while_the_workspace_has_no_cfo(realdb):
    steps = _steps({}, require_cfo_above="1000")
    at_the_limit = _steps({"max_amount": "1000"}, require_cfo_above="1000")
    async with realdb.client(key="a", role="admin") as c:
        made = await c.post("/api/workflows", json={"name": "w", "steps": steps})
        assert made.status_code == 201, made.text
        assert made.json()["approval_warnings"] == []
        url = f"/api/workflows/{made.json()['id']}"
        async with _cfo_switched_off(realdb):
            saved = await c.patch(url, json={"steps": steps})
            for resp in (saved, await c.get(url)):
                assert resp.status_code == 200, resp.text
                (warning,) = resp.json()["approval_warnings"]
                assert (warning["code"], warning["params"]) == (OPEN, {"step": 2, "level": 1})
            capped = await c.patch(url, json={"steps": at_the_limit})
            assert capped.json()["approval_warnings"] == []
        assert (await c.get(url)).json()["approval_warnings"] == []
