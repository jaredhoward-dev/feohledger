"""An `all`-mode chain level segregation makes unclearable is surfaced, never
silently dropped (decisions §606).

DB-free: the conflict rule is pure (`approval_chain.segregation_conflicts`), and
the surfacing / refusal halves run against AsyncMock sessions with the recorder
lookups and `create_exception` patched.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from app.models.invoice import InvoiceStatus
from app.services.approval_chain import (
    APPROVAL_CHAIN_SEGREGATION_CONFLICT,
    APPROVAL_SEGREGATION,
    _level_satisfied,
    advance_approval_chain,
    apply_escalation,
    chain_levels_for,
    init_chain_state,
    segregation_conflicts,
)

UPLOADER = str(uuid.uuid4())
APPROVER_B = str(uuid.uuid4())
TARGET_C = str(uuid.uuid4())


def _invoice(**kw):
    base = dict(
        id=uuid.uuid4(),
        organization_id=uuid.uuid4(),
        entity_id=None,
        uploaded_by_id=uuid.UUID(UPLOADER),
        segregation_actor_ids=[],
        amount=None,
        currency="USD",
        status=InvoiceStatus.ready_for_review,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _level(**kw):
    base = {
        "name": "Directors",
        "parallel_mode": "all",
        "approver_ids": [UPLOADER, APPROVER_B],
        "approvals": [],
    }
    base.update(kw)
    return base


def _chain_config(**level_kw):
    level = _level(**level_kw)
    level.pop("approvals")
    return {"approver_strategy": "chain", "approval_chain": [level]}


# --- the rule ---------------------------------------------------------------


def test_an_all_level_seat_held_by_an_implicated_actor_with_no_escalation_is_reported():
    assert segregation_conflicts([_level()], {UPLOADER}) == [
        {"level": 0, "name": "Directors", "blocked_user_ids": [UPLOADER]}
    ]


def test_an_eligible_escalation_target_means_the_level_can_still_clear():
    level = _level(escalation_hours=24, escalation_to_user_ids=[TARGET_C])
    assert segregation_conflicts([level], {UPLOADER}) == []


@pytest.mark.parametrize(
    "targets, other_level_approvals",
    [
        ([UPLOADER], []),  # the only target is the implicated actor
        ([APPROVER_B], []),  # the only target already holds a seat
        ([TARGET_C], [{"user_id": TARGET_C}]),  # the target signed another level
    ],
)
def test_an_escalation_no_eligible_target_can_fill_is_still_reported(
    targets, other_level_approvals
):
    levels = [
        {"name": "Managers", "parallel_mode": "any", "approvals": other_level_approvals},
        _level(escalation_hours=24, escalation_to_user_ids=targets),
    ]
    assert [c["level"] for c in segregation_conflicts(levels, {UPLOADER})] == [1]


def test_hours_without_targets_or_targets_without_hours_cannot_escalate():
    assert segregation_conflicts([_level(escalation_to_user_ids=[TARGET_C])], {UPLOADER})
    assert segregation_conflicts([_level(escalation_hours=24)], {UPLOADER})


def test_any_mode_an_already_signed_seat_and_earlier_levels_are_not_reported():
    assert segregation_conflicts([_level(parallel_mode="any")], {UPLOADER}) == []
    signed = _level(approvals=[{"user_id": UPLOADER}])
    assert segregation_conflicts([signed], {UPLOADER}) == []
    assert segregation_conflicts([_level(), _level(name="CFO")], {UPLOADER}, start=1) == [
        {"level": 1, "name": "CFO", "blocked_user_ids": [UPLOADER]}
    ]
    assert segregation_conflicts([_level()], set()) == []


def test_an_any_level_the_refused_seat_leaves_short_of_required_is_reported():
    """`any` mode (decisions §612): two of two named approvers required, one
    refused, nobody to escalate to — the level can never reach its count."""
    level = _level(parallel_mode="any", required=2)
    assert segregation_conflicts([level], {UPLOADER}) == [
        {"level": 0, "name": "Directors", "blocked_user_ids": [UPLOADER]}
    ]
    # The eligible approver signing does not rescue it: one of two is all
    # that is left.
    signed = _level(parallel_mode="any", required=2, approvals=[{"user_id": APPROVER_B}])
    assert [c["level"] for c in segregation_conflicts([signed], {UPLOADER})] == [0]


def test_an_any_level_with_enough_eligible_approvers_is_not_reported():
    third = str(uuid.uuid4())
    level = _level(parallel_mode="any", required=2, approver_ids=[UPLOADER, APPROVER_B, third])
    assert segregation_conflicts([level], {UPLOADER}) == []


def test_an_any_level_an_eligible_escalation_target_can_fill_is_not_reported():
    level = _level(
        parallel_mode="any", required=2, escalation_hours=24, escalation_to_user_ids=[TARGET_C]
    )
    assert segregation_conflicts([level], {UPLOADER}) == []


@pytest.mark.parametrize(
    "targets, other_level_approvals",
    [
        ([UPLOADER], []),  # the only target is the implicated actor
        ([APPROVER_B], []),  # the only target already holds a seat
        ([TARGET_C], [{"user_id": TARGET_C}]),  # the target signed another level
    ],
)
def test_an_any_level_no_eligible_target_can_fill_is_still_reported(targets, other_level_approvals):
    levels = [
        {"name": "Managers", "parallel_mode": "any", "approvals": other_level_approvals},
        _level(
            parallel_mode="any", required=2, escalation_hours=24, escalation_to_user_ids=targets
        ),
    ]
    assert [c["level"] for c in segregation_conflicts(levels, {UPLOADER})] == [1]


def test_an_any_level_short_with_nobody_refused_is_not_a_segregation_conflict():
    """Three required of two named, nobody implicated: a configuration gap
    segregation did not cause, so it is not this exception's to report."""
    level = _level(parallel_mode="any", required=3)
    assert segregation_conflicts([level], {TARGET_C}) == []


def test_an_any_level_conflict_feeds_the_same_dedupe_digest():
    """Same {level, blocked ids} shape in both modes, so §606's digest
    recognises an `any`-mode strand a person already closed."""
    from app.services.approval_chain_conflict import conflict_set_key

    any_c = segregation_conflicts([_level(parallel_mode="any", required=2)], {UPLOADER})
    all_c = segregation_conflicts([_level()], {UPLOADER})
    assert conflict_set_key(any_c) == conflict_set_key(all_c)


def test_the_rule_never_drops_the_seat_from_the_requirement():
    level = _level(approvals=[{"user_id": APPROVER_B}])
    segregation_conflicts([level], {UPLOADER})
    assert level["approver_ids"] == [UPLOADER, APPROVER_B]
    assert not _level_satisfied(level)


def test_an_escalation_still_clears_a_level_the_rule_does_not_report():
    level_cfg = _level(escalation_hours=1, escalation_to_user_ids=[TARGET_C])
    level_cfg.pop("approvals")
    instance = SimpleNamespace(state_data={})
    init_chain_state(instance, [level_cfg], entered_at=datetime.now(UTC) - timedelta(hours=2))
    assert advance_approval_chain(instance, uuid.UUID(APPROVER_B)) is False
    assert apply_escalation(instance, ineligible={UPLOADER}) is True
    assert advance_approval_chain(instance, uuid.UUID(TARGET_C)) is True


def test_chain_levels_for_routes_a_chain_nobody_has_initialised():
    levels, start = chain_levels_for(None, _invoice(), _chain_config(), org_settings=None)
    assert start == 0 and levels[0]["approver_ids"] == [UPLOADER, APPROVER_B]
    assert chain_levels_for(
        None, _invoice(), {"approver_strategy": "single"}, org_settings=None
    ) == (
        [],
        0,
    )


# --- the refusal names the conflict -----------------------------------------


async def _everyone_can_approve(ids, _org):
    return set(ids)


@pytest.fixture
def several_users():
    """The refused actor's workspace has other active users, every named one
    able to approve (the sole-user hint and the approvers' standing are
    control-plane reads these mock tests must not reach)."""
    with (
        patch(
            "app.services.approval_chain.is_sole_active_user", AsyncMock(return_value=False)
        ) as sole,
        patch("app.services.approval_chain.active_approvers", _everyone_can_approve),
    ):
        yield sole


async def test_the_segregation_refusal_keeps_its_code_and_names_the_stranded_seat(several_users):
    from app.services.review import _identity_gates

    with pytest.raises(HTTPException) as caught:
        await _identity_gates(_invoice(), uuid.UUID(UPLOADER), _chain_config())
    assert caught.value.status_code == 403
    assert caught.value.detail["code"] == APPROVAL_SEGREGATION
    assert caught.value.detail["params"] == {
        "chain_conflict": APPROVAL_CHAIN_SEGREGATION_CONFLICT,
        "level": "Directors",
    }


async def test_the_segregation_refusal_is_unchanged_when_an_escalation_can_clear_it(several_users):
    from app.services.review import _identity_gates

    config = _chain_config(escalation_hours=24, escalation_to_user_ids=[TARGET_C])
    with pytest.raises(HTTPException) as caught:
        await _identity_gates(_invoice(), uuid.UUID(UPLOADER), config)
    assert caught.value.detail["code"] == APPROVAL_SEGREGATION
    # No conflict to name; the refusal says how many named approvers can
    # sign instead (decisions §673).
    assert caught.value.detail["params"] == {"named_others": 1}


@pytest.mark.parametrize(
    ("config", "params"),
    [
        # A `specific` step naming the refused uploader and two others.
        (
            {"approver_strategy": "specific", "approver_ids": [UPLOADER, APPROVER_B, TARGET_C]},
            {"named_others": 2},
        ),
        # Named, but only the refused uploader: nobody named is free.
        ({"approver_strategy": "specific", "approver_ids": [UPLOADER]}, {"named_others": 0}),
        # Nothing names the approvers: no count, so nothing about anyone.
        ({"approver_strategy": "manual"}, {}),
        ({"approver_strategy": "auto"}, {}),
    ],
)
async def test_a_segregation_refusal_counts_the_named_approvers_left_free(
    several_users, config, params
):
    from app.services.review import _identity_gates

    with pytest.raises(HTTPException) as caught:
        await _identity_gates(_invoice(), uuid.UUID(UPLOADER), config)
    assert caught.value.detail["code"] == APPROVAL_SEGREGATION
    assert caught.value.detail["params"] == params


async def test_named_others_counts_only_approvers_who_could_sign_today():
    """A named seat whose holder is deactivated, or no longer holds
    ``invoice.approve`` (``active_approvers`` leaves them out), is not someone
    the refused reader can hand the invoice to."""
    from app.services.review import _identity_gates

    config = {"approver_strategy": "specific", "approver_ids": [UPLOADER, APPROVER_B, TARGET_C]}
    lookup = AsyncMock(return_value={TARGET_C})
    with (
        patch("app.services.approval_chain.is_sole_active_user", AsyncMock(return_value=False)),
        patch("app.services.approval_chain.active_approvers", lookup),
        pytest.raises(HTTPException) as caught,
    ):
        await _identity_gates(_invoice(), uuid.UUID(UPLOADER), config)
    assert caught.value.detail["params"] == {"named_others": 1}
    # One batched lookup over the free seats, never the refused reader.
    assert lookup.await_count == 1
    assert set(lookup.await_args.args[0]) == {APPROVER_B, TARGET_C}


async def test_named_others_is_left_out_when_the_lookup_fails():
    """The count is a hint: a failed lookup drops it, never the refusal."""
    from app.services.review import _identity_gates

    config = {"approver_strategy": "specific", "approver_ids": [UPLOADER, APPROVER_B]}
    with (
        patch("app.services.approval_chain.is_sole_active_user", AsyncMock(return_value=False)),
        patch(
            "app.services.approval_chain.active_approvers",
            AsyncMock(side_effect=RuntimeError("control plane down")),
        ),
        pytest.raises(HTTPException) as caught,
    ):
        await _identity_gates(_invoice(), uuid.UUID(UPLOADER), config)
    assert caught.value.detail["code"] == APPROVAL_SEGREGATION
    assert "named_others" not in caught.value.detail["params"]


async def test_an_approver_lookup_resolves_each_id_once_per_request():
    """``ApproverLookup`` memoizes both control-plane reads, so a page of
    verdicts naming the same approvers asks about each of them once."""
    from app.services.approval_chain import ApproverLookup

    delegates = AsyncMock(return_value={APPROVER_B: TARGET_C})
    able = AsyncMock(return_value={APPROVER_B})
    org = uuid.uuid4()
    with (
        patch("app.services.approval_chain.active_delegates", delegates),
        patch("app.services.approval_chain.active_approvers", able),
    ):
        lookup = ApproverLookup()
        await lookup.prefetch_delegates([APPROVER_B, UPLOADER], org)
        assert await lookup.delegates([APPROVER_B], org) == {APPROVER_B: TARGET_C}
        assert await lookup.delegates([UPLOADER, APPROVER_B], org) == {APPROVER_B: TARGET_C}
        assert await lookup.approvers([APPROVER_B, UPLOADER], org) == {APPROVER_B}
        assert await lookup.approvers([UPLOADER], org) == set()
    assert delegates.await_count == 1
    assert able.await_count == 1
    # Both reads are asked in the workspace the lookup was given.
    assert delegates.await_args.args[1] == org
    assert able.await_args.args[1] == org


async def test_a_sole_user_segregation_refusal_says_so_beside_the_conflict():
    """In a one-person workspace the refusal also carries ``sole_user``, so the
    client offers the way out; the chain conflict marker is kept beside it."""
    from app.services.review import _identity_gates

    with (
        patch("app.services.approval_chain.is_sole_active_user", AsyncMock(return_value=True)),
        pytest.raises(HTTPException) as caught,
    ):
        await _identity_gates(_invoice(), uuid.UUID(UPLOADER), _chain_config())
    assert caught.value.detail["code"] == APPROVAL_SEGREGATION
    assert caught.value.detail["params"] == {
        "sole_user": True,
        "chain_conflict": APPROVAL_CHAIN_SEGREGATION_CONFLICT,
        "level": "Directors",
    }


async def test_an_eligible_approver_still_passes_the_identity_gates():
    from app.services.review import _identity_gates

    await _identity_gates(_invoice(), uuid.UUID(APPROVER_B), _chain_config())


# --- the queue is told ------------------------------------------------------


def _db(live_id=None):
    db = AsyncMock()
    db.scalar = AsyncMock(return_value=live_id)
    return db


def _patched():
    return (
        patch(
            "app.services.approval_chain.receipt_recorders",
            AsyncMock(return_value=frozenset()),
        ),
        patch(
            "app.services.approval_chain.inspection_recorders",
            AsyncMock(return_value=frozenset()),
        ),
        patch("app.services.exception_service.create_exception", AsyncMock(return_value="row")),
    )


async def test_a_stranded_chain_opens_one_non_blocking_conflict_exception():
    from app.services.approval_chain_conflict import (
        APPROVAL_CHAIN_CONFLICT_EXCEPTION_TYPE,
        surface_segregation_conflict,
    )
    from app.services.payment_gates import PAYMENT_BLOCKING_EXCEPTION_TYPES

    invoice = _invoice()
    receipts, inspections, create = _patched()
    with receipts, inspections, create as created:
        row = await surface_segregation_conflict(
            _db(), invoice, SimpleNamespace(state_data={}), approval_config=_chain_config()
        )
    assert row == "row"
    kwargs = created.await_args.kwargs
    assert kwargs["exception_type"] == APPROVAL_CHAIN_CONFLICT_EXCEPTION_TYPE
    assert kwargs["raised_by_user_id"] is None
    assert "“Directors”" in kwargs["description"]
    assert UPLOADER not in kwargs["description"]
    assert APPROVAL_CHAIN_CONFLICT_EXCEPTION_TYPE not in PAYMENT_BLOCKING_EXCEPTION_TYPES


@pytest.mark.parametrize(
    "case",
    ["live_row", "escalation_available", "not_in_review", "not_a_chain", "segregation_off"],
)
async def test_no_conflict_exception_when_nothing_is_stranded_or_one_is_live(case):
    from app.services.approval_chain_conflict import surface_segregation_conflict

    invoice = _invoice()
    config = _chain_config()
    db = _db()
    if case == "live_row":
        db = _db(live_id=uuid.uuid4())
    elif case == "escalation_available":
        config = _chain_config(escalation_hours=24, escalation_to_user_ids=[TARGET_C])
    elif case == "not_in_review":
        invoice = _invoice(status=InvoiceStatus.approved)
    elif case == "not_a_chain":
        config = {"approver_strategy": "single"}
    else:
        config = {**config, "require_segregation": False}
    receipts, inspections, create = _patched()
    with receipts, inspections, create as created:
        row = await surface_segregation_conflict(
            db, invoice, SimpleNamespace(state_data={}), approval_config=config
        )
    assert row is None
    created.assert_not_awaited()


async def test_a_receipt_recorder_holding_a_seat_is_a_conflict_too():
    from app.services.approval_chain_conflict import find_conflicts

    invoice = _invoice(uploaded_by_id=None)
    with (
        patch(
            "app.services.approval_chain.receipt_recorders",
            AsyncMock(return_value=frozenset({APPROVER_B})),
        ),
        patch(
            "app.services.approval_chain.inspection_recorders",
            AsyncMock(return_value=frozenset()),
        ),
    ):
        conflicts = await find_conflicts(
            _db(), invoice, None, approval_config=_chain_config(), org_settings=None
        )
    assert conflicts[0]["blocked_user_ids"] == [APPROVER_B]


# --- a closed row is not re-opened for the same strand (decisions §606) ------


def test_the_conflict_set_key_is_stable_and_changes_with_the_set():
    from app.services.approval_chain_conflict import conflict_set_key

    a = {"level": 0, "name": "Directors", "blocked_user_ids": [UPLOADER, APPROVER_B]}
    b = {"level": 1, "name": "Board", "blocked_user_ids": [UPLOADER]}
    reordered = {**a, "blocked_user_ids": [APPROVER_B, UPLOADER]}
    assert conflict_set_key([a, b]) == conflict_set_key([b, reordered])
    # The level's NAME is not part of it: a rename strands nobody new.
    assert conflict_set_key([a]) == conflict_set_key([{**a, "name": "Renamed"}])
    assert conflict_set_key([a]) != conflict_set_key([a, b])
    assert conflict_set_key([a]) != conflict_set_key([{**a, "blocked_user_ids": [UPLOADER]}])
    assert UPLOADER not in conflict_set_key([a])


async def test_the_row_carries_its_catalogue_code_and_the_conflict_set():
    from app.services.approval_chain_conflict import (
        CONFLICT_SET_PARAM,
        conflict_set_key,
        find_conflicts,
        surface_segregation_conflict,
    )

    invoice = _invoice()
    receipts, inspections, create = _patched()
    with receipts, inspections, create as created:
        conflicts = await find_conflicts(
            _db(), invoice, None, approval_config=_chain_config(), org_settings=None
        )
        await surface_segregation_conflict(
            _db(), invoice, SimpleNamespace(state_data={}), approval_config=_chain_config()
        )
    kwargs = created.await_args.kwargs
    assert kwargs["description_code"] == "exception.approval_chain_conflict"
    assert kwargs["description_params"]["levels"] == ["Directors"]
    assert "at “Directors”:" in kwargs["description"]
    assert kwargs["description_params"][CONFLICT_SET_PARAM] == conflict_set_key(conflicts)
    # The remedy is one an admin can act on: the chain's escalation targets are
    # frozen per invoice, so it never says to escalate the level.
    assert "escalate the level" not in kwargs["description"]
    assert "Reject it" in kwargs["description"]


async def test_a_closed_row_for_the_same_conflict_set_is_not_reopened():
    """The dedupe reads rows of ANY status carrying this conflict set, beside
    any live row: a person who resolved or dismissed it has seen it, and the
    sweep would otherwise re-open it (an audit row and a webhook) every tick."""
    from sqlalchemy.dialects import postgresql

    from app.services.approval_chain_conflict import (
        conflict_set_key,
        find_conflicts,
        surface_segregation_conflict,
    )

    invoice = _invoice()
    db = _db(live_id=uuid.uuid4())
    receipts, inspections, create = _patched()
    with receipts, inspections, create as created:
        conflicts = await find_conflicts(
            _db(), invoice, None, approval_config=_chain_config(), org_settings=None
        )
        row = await surface_segregation_conflict(
            db, invoice, SimpleNamespace(state_data={}), approval_config=_chain_config()
        )
    assert row is None
    created.assert_not_awaited()
    stmt = db.scalar.await_args.args[0]
    compiled = stmt.compile(dialect=postgresql.dialect())
    sql = str(compiled)
    assert "description_params" in sql
    assert " OR " in sql
    assert conflict_set_key(conflicts) in compiled.params.values()


# --- `any` mode reads who may sign the way the approval gates do (§612) -------

DELEGATE_D = str(uuid.uuid4())


def test_an_any_level_a_named_approvers_delegate_can_fill_is_not_reported():
    """`check_level_approver` lets an active delegate sign in a named
    approver's place, so the delegate counts toward `required`."""
    level = _level(parallel_mode="any", required=2)
    assert segregation_conflicts([level], {UPLOADER}, delegates={APPROVER_B: DELEGATE_D}) == []
    # A refused named approver's delegate may sign too (the gate checks the
    # delegate, not whom they stand in for).
    assert segregation_conflicts([level], {UPLOADER}, delegates={UPLOADER: DELEGATE_D}) == []


@pytest.mark.parametrize("delegate_refused", [True, False])
def test_an_any_level_delegate_the_gates_refuse_does_not_count(delegate_refused):
    """A delegate who is implicated, or who signed another level of the chain
    (`approval_level_reuse`), cannot make up the count."""
    other = [{"user_id": DELEGATE_D}] if not delegate_refused else []
    levels = [
        {"name": "Managers", "parallel_mode": "any", "approvals": other},
        _level(parallel_mode="any", required=2),
    ]
    refused = {UPLOADER, DELEGATE_D} if delegate_refused else {UPLOADER}
    conflicts = segregation_conflicts(levels, refused, delegates={APPROVER_B: DELEGATE_D})
    assert [c["level"] for c in conflicts] == [1]


def test_an_any_level_named_approver_who_signed_another_level_does_not_count():
    """`advance_approval_chain` refuses a named approver who already approved
    another level, so a level they alone could complete is stranded."""
    third = str(uuid.uuid4())
    levels = [
        {"name": "Managers", "parallel_mode": "any", "approvals": [{"user_id": third}]},
        _level(parallel_mode="any", required=2, approver_ids=[UPLOADER, APPROVER_B, third]),
    ]
    assert [c["level"] for c in segregation_conflicts(levels, {UPLOADER})] == [1]


async def test_delegates_are_looked_up_only_for_an_any_level_a_refusal_reaches():
    from app.services.approval_chain import chain_conflict_delegates

    lookup = AsyncMock(return_value={APPROVER_B: DELEGATE_D})
    org = uuid.uuid4()
    with patch("app.services.approval_chain.active_delegates", lookup):
        # `all` mode: a delegate fills only a seat its delegator could sign, so a
        # refused seat stays refused and nothing is looked up (decisions §858).
        assert await chain_conflict_delegates([_level()], {UPLOADER}, organization_id=org) == {}
        # Nobody refused on the level: nothing a delegate could change.
        assert (
            await chain_conflict_delegates(
                [_level(parallel_mode="any")], {TARGET_C}, organization_id=org
            )
            == {}
        )
        lookup.assert_not_awaited()
        got = await chain_conflict_delegates(
            [_level(parallel_mode="any", required=2)], {UPLOADER}, organization_id=org
        )
    assert got == {APPROVER_B: DELEGATE_D}
    assert lookup.await_args.args == ([UPLOADER, APPROVER_B], org)


async def test_find_conflicts_counts_an_active_delegate():
    from app.services.approval_chain_conflict import find_conflicts

    config = _chain_config(parallel_mode="any", required=2)
    receipts, inspections, _ = _patched()
    lookup = AsyncMock(return_value={APPROVER_B: DELEGATE_D})
    with receipts, inspections, patch("app.services.approval_chain.active_delegates", lookup):
        assert (
            await find_conflicts(_db(), _invoice(), None, approval_config=config, org_settings=None)
            == []
        )
    with (
        receipts,
        inspections,
        patch("app.services.approval_chain.active_delegates", AsyncMock(return_value={})),
    ):
        conflicts = await find_conflicts(
            _db(), _invoice(), None, approval_config=config, org_settings=None
        )
    assert [c["level"] for c in conflicts] == [0]


# --- two callers at once open one row (decisions §806) ----------------------


async def _seed_stranded_chain(realdb):
    """An invoice in review whose one `all` level seats its own uploader, with
    no escalation: a chain segregation has made unclearable. Returns
    ``(invoice_id, instance_id)``."""
    from decimal import Decimal

    from app.models.invoice import Invoice
    from app.models.workflow import WorkflowDefinition, WorkflowInstance

    info = realdb.info("a")
    uploader = info.users["ap_clerk"]
    other = info.users["ap_manager"]
    snapshot = {
        "steps": [
            {
                "type": "approval",
                "enabled": True,
                "config": {
                    "approver_strategy": "chain",
                    "approval_chain": [
                        {
                            "name": "Directors",
                            "parallel_mode": "all",
                            "approver_ids": [str(uploader), str(other)],
                        }
                    ],
                },
            }
        ]
    }
    mk = realdb.sessionmaker("a")
    async with mk() as s:
        inv = Invoice(
            organization_id=info.org_id,
            invoice_number=f"INV-CC-{uuid.uuid4().hex[:8]}",
            vendor_name="Acme",
            amount=Decimal("100.00"),
            currency="USD",
            status=InvoiceStatus.ready_for_review,
            uploaded_by_id=uploader,
        )
        defn = WorkflowDefinition(organization_id=info.org_id, name="chain", steps_config=snapshot)
        s.add_all([inv, defn])
        await s.flush()
        inst = WorkflowInstance(
            definition_id=defn.id,
            invoice_id=inv.id,
            state="active",
            state_data=None,
            steps_config_snapshot=snapshot,
        )
        s.add(inst)
        await s.commit()
        return inv.id, inst.id


async def test_two_concurrent_callers_open_one_conflict_row(realdb):
    """The dedupe is a check-then-insert, and the escalation sweep calls it with
    no row lock held: two replicas (or the sweep beside an approval) both read
    "no live row" and both inserted, each with its own audit row and
    `exception.raised` webhook. The check now runs under the invoice row lock,
    so the second caller waits for the first to commit and then sees its row.

    Deterministic, not timing-based: the first session holds its transaction
    open until the second is observed WAITING on a lock (or has finished,
    which is the bug)."""
    import asyncio

    from sqlalchemy import func, select, text

    from app.models.exception import Exception as APException
    from app.models.invoice import Invoice
    from app.models.workflow import AuditLog, WorkflowInstance
    from app.services.approval_chain_conflict import (
        APPROVAL_CHAIN_CONFLICT_EXCEPTION_TYPE,
        surface_segregation_conflict,
    )
    from app.services.webhooks import emit_exception_raised

    mk = realdb.sessionmaker("a")
    invoice_id, instance_id = await _seed_stranded_chain(realdb)

    emits = AsyncMock(side_effect=emit_exception_raised)

    async def surface(session):
        invoice = await session.get(Invoice, invoice_id)
        instance = await session.get(WorkflowInstance, instance_id)
        return await surface_segregation_conflict(session, invoice, instance)

    async def second_caller():
        async with mk() as s:
            row = await surface(s)
            await s.commit()
            return row

    async def second_is_waiting_on_a_lock(probe) -> bool:
        waiting = await probe.scalar(
            text(
                "SELECT count(*) FROM pg_stat_activity "
                "WHERE datname = current_database() AND wait_event_type = 'Lock'"
            )
        )
        return bool(waiting)

    with patch("app.services.webhooks.emit_exception_raised", emits):
        async with mk() as first, mk() as probe:
            assert await surface(first) is not None  # opened; transaction still open
            second = asyncio.create_task(second_caller())
            deadline = asyncio.get_running_loop().time() + 30
            while not second.done() and not await second_is_waiting_on_a_lock(probe):
                assert asyncio.get_running_loop().time() < deadline, "second caller never ran"
                await asyncio.sleep(0.05)
            assert not second.done(), "the second caller did not wait for the first"
            await first.commit()
            assert await second is None

    async with mk() as s:
        rows = await s.scalar(
            select(func.count())
            .select_from(APException)
            .where(
                APException.invoice_id == invoice_id,
                APException.exception_type == APPROVAL_CHAIN_CONFLICT_EXCEPTION_TYPE,
            )
        )
        raised = await s.scalar(
            select(func.count()).select_from(AuditLog).where(AuditLog.action == "exception.raised")
        )
    assert rows == 1
    assert raised == 1
    assert emits.await_count == 1


async def test_the_sweep_opens_the_conflict_once_under_the_invoice_lock(realdb):
    """The sweep cannot escalate a chain whose only level seats the uploader,
    so it opens the conflict, reading the invoice under its row lock after the
    instance lock is released; the next tick finds the row and opens nothing."""
    from datetime import UTC, datetime

    from sqlalchemy import func, select

    from app.models.exception import Exception as APException
    from app.services.approval_chain_conflict import APPROVAL_CHAIN_CONFLICT_EXCEPTION_TYPE
    from app.services.approval_escalation import _escalate_tenant

    info = realdb.info("a")
    invoice_id, _ = await _seed_stranded_chain(realdb)

    for _tick in range(2):
        escalated, failed = await _escalate_tenant(
            info.db_name, datetime.now(UTC), org_id=info.org_id
        )
        assert (escalated, failed) == (0, 0)

    async with realdb.sessionmaker("a")() as s:
        rows = await s.scalar(
            select(func.count())
            .select_from(APException)
            .where(
                APException.invoice_id == invoice_id,
                APException.exception_type == APPROVAL_CHAIN_CONFLICT_EXCEPTION_TYPE,
            )
        )
    assert rows == 1


async def test_a_dedupe_hit_releases_the_invoice_lock_before_the_next_instance(realdb):
    """The conflict check locks the invoice. When it finds the row already open
    (the steady state of a stuck chain) the sweep must end that transaction
    before the next instance, or it holds invoice A while it waits for
    instance B's lock, blocking every approval, payment and ERP push on A.

    Two stranded chains, both already reported by a first pass. The test holds
    the later instance's row lock, so the second pass stops on it; while it
    waits, the earlier invoice must not be locked by the sweep."""
    import asyncio
    from datetime import UTC, datetime

    from sqlalchemy import select, text

    from app.models.workflow import WorkflowInstance
    from app.services.approval_escalation import _escalate_tenant

    info = realdb.info("a")
    mk = realdb.sessionmaker("a")
    first, second = sorted(
        [await _seed_stranded_chain(realdb), await _seed_stranded_chain(realdb)],
        key=lambda pair: pair[1],  # the sweep walks instances in id order
    )
    assert await _escalate_tenant(info.db_name, datetime.now(UTC), org_id=info.org_id) == (0, 0)

    async def sweep_waiting_pid(probe):
        return await probe.scalar(
            text(
                "SELECT pid FROM pg_stat_activity WHERE datname = current_database() "
                "AND pid <> pg_backend_pid() AND wait_event_type = 'Lock' LIMIT 1"
            )
        )

    async with mk() as holder, mk() as probe:
        await holder.execute(
            select(WorkflowInstance.id).where(WorkflowInstance.id == second[1]).with_for_update()
        )
        sweep = asyncio.create_task(
            _escalate_tenant(info.db_name, datetime.now(UTC), org_id=info.org_id)
        )
        deadline = asyncio.get_running_loop().time() + 30
        pid = None
        while pid is None:
            assert not sweep.done(), "the sweep never reached the held instance"
            assert asyncio.get_running_loop().time() < deadline, "the sweep never waited"
            pid = await sweep_waiting_pid(probe)
            if pid is None:
                await asyncio.sleep(0.05)
        # The waiting sweep holds no lock on the invoices table at all, so the
        # earlier invoice is free...
        held = await probe.scalar(
            text(
                "SELECT count(*) FROM pg_locks l JOIN pg_class c ON c.oid = l.relation "
                "WHERE l.pid = :pid AND c.relname = 'invoices'"
            ),
            {"pid": pid},
        )
        assert held == 0
        # ...and another transaction can take it without waiting.
        await probe.execute(text("SET LOCAL lock_timeout = '2s'"))
        await probe.execute(
            text("SELECT id FROM invoices WHERE id = :id FOR UPDATE"), {"id": first[0]}
        )
        await probe.rollback()
        await holder.rollback()
    assert await asyncio.wait_for(sweep, timeout=30) == (0, 0)
