"""``docs/decisions.md`` §858 and §885 against every order of events.

Small random chains, with out-of-office delegates, escalation targets and the
CFO gate, are walked through the app's own functions. For each chain that could
still be completed, someone is refused because a later level needs them exactly
when their signature would leave it impossible to complete, no escalation makes
it impossible, and no person's authority is on it twice. One case is left to
the conflict report and the sweep: signing a level that only an escalation to, or
through, the same person could still have cleared (``_strands_itself``)."""

from __future__ import annotations

import copy
import random
import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from app.services import approval_chain
from app.services.approval_chain import (
    APPROVAL_SEAT_NEEDED_LATER,
    advance_approval_chain,
    apply_escalation,
    chain_state_of,
    delegated_seat,
    init_chain_state,
    signed_seats,
)

PEOPLE = [str(uuid.UUID(int=n)) for n in range(1, 6)]
INVOICE = SimpleNamespace(
    id="i", organization_id="o", uploaded_by_id=None, segregation_actor_ids=None
)
CONFIG = {"approver_strategy": "chain", "require_segregation": False}
DONE = "done"


class _Delegates:
    def __init__(self, delegates: dict[str, str]) -> None:
        self._delegates = delegates

    async def delegates(self, ids, _organization_id) -> dict[str, str]:
        return {i: self._delegates[i] for i in ids if i in self._delegates}


def _finished_without_waiting(coroutine):
    try:
        coroutine.send(None)
    except StopIteration as stop:
        return stop.value
    raise AssertionError("the lookup was not the fake one")


class _World:
    def __init__(self, rng: random.Random) -> None:
        self.delegates = {
            p: rng.choice([q for q in PEOPLE if q != p]) for p in PEOPLE if rng.random() < 0.45
        }
        self.cfos = set(rng.sample(PEOPLE, rng.randint(1, 4))) if rng.random() < 0.6 else None
        self.signers = self.cfos and {
            **{p: d for p, d in self.delegates.items() if d in self.cfos},
            **{p: p for p in self.cfos},
        }
        self._finishable: dict = {}
        self.first = SimpleNamespace(state_data={})
        init_chain_state(self.first, [_level(rng, i) for i in range(rng.randint(1, 3))])

    def sign(self, state: dict, person: str, *, with_rule: bool = True):
        """What the approval does: the new state, ``DONE``, a refusal's code,
        or ``None`` for somebody its earlier gates turn away."""
        if self.cfos is not None and person not in self.cfos:
            return None
        named = _current(state)["approver_ids"]
        if person not in named and all(self.delegates.get(p) != person for p in named):
            return None
        instance = SimpleNamespace(state_data=state)
        rule = approval_chain.later_level_needing if with_rule else lambda *_a, **_k: None
        with patch.object(approval_chain, "later_level_needing", rule):
            try:
                seat = _finished_without_waiting(
                    delegated_seat(
                        None,
                        instance,
                        INVOICE,
                        person,
                        CONFIG,
                        approvers=_Delegates(self.delegates),
                        seat_signers=self.signers,
                    )
                )
                done = advance_approval_chain(
                    instance, person, on_behalf_of=seat, seat_signers=self.signers
                )
            except HTTPException as exc:
                return exc.detail["code"]
        return DONE if done else instance.state_data

    def escalate(self, state: dict) -> dict | None:
        instance = SimpleNamespace(state_data=state)
        now = datetime.now(UTC) + timedelta(days=2)
        return (
            instance.state_data
            if apply_escalation(instance, now=now, seat_signers=self.signers)
            else None
        )

    def finishable(self, state) -> bool:
        """Whether any order of signatures and escalations completes ``state``,
        leaving out the rule under test."""
        if state == DONE:
            return True
        if (key := _key(state)) not in self._finishable:
            nexts = (self.sign(state, p, with_rule=False) for p in PEOPLE)
            self._finishable[key] = any(
                self.finishable(n) for n in nexts if n == DONE or isinstance(n, dict)
            ) or bool((e := self.escalate(state)) and self.finishable(e))
        return self._finishable[key]


def _level(rng: random.Random, index: int) -> dict:
    named = rng.sample(PEOPLE, rng.randint(1, 3))
    escalates = rng.random() < 0.4
    return {
        "name": str(index),
        "approver_ids": named,
        "required_approvals": rng.randint(1, len(named)),
        "parallel_mode": rng.choice(["any", "all"]),
        "escalation_hours": 1 if escalates else None,
        "escalation_to_user_ids": rng.sample(PEOPLE, rng.randint(1, 2)) if escalates else [],
    }


def _current(state: dict) -> dict:
    chain = chain_state_of(state)
    return chain["levels"][chain["current_level"]]


def _key(state: dict) -> tuple:
    chain = chain_state_of(state)
    return (
        chain["current_level"],
        *(
            (
                tuple(level["approver_ids"]),
                frozenset((a["user_id"], a.get("on_behalf_of")) for a in level["approvals"]),
            )
            for level in chain["levels"]
        ),
    )


def _strands_itself(world: _World, state: dict, person: str) -> bool:
    """Whether the signature leaves its own level short whatever comes later:
    a level with a seat nobody can fill, whose escalation needed this person."""
    alone = copy.deepcopy(state)
    chain = chain_state_of(alone)
    chain["levels"] = chain["levels"][: chain["current_level"] + 1]
    return bool(_current(state)["escalation_to_user_ids"]) and not world.finishable(
        world.sign(alone, person)
    )


def _each_person_once(state: dict) -> bool:
    signatures = [
        {a["user_id"], a.get("on_behalf_of") or a["user_id"]}
        for level in chain_state_of(state)["levels"]
        for a in level["approvals"]
    ]
    counted = Counter(person for signature in signatures for person in signature)
    levels = chain_state_of(state)["levels"]
    assert set(counted) == {p for level in levels for p in signed_seats(level)}
    return all(n == 1 for n in counted.values())


@pytest.mark.parametrize("seed", range(4))
def test_nobody_is_refused_without_need_nor_accepted_to_a_dead_end(seed):
    rng, seen = random.Random(seed), Counter()
    for _ in range(700):
        world = _World(rng)
        state = copy.deepcopy(world.first.state_data)
        while world.finishable(state):
            nexts = []
            for person in PEOPLE:
                after = world.sign(state, person)
                case = (state, person, world.delegates, world.cfos)
                if after == APPROVAL_SEAT_NEEDED_LATER:
                    anyway = world.sign(state, person, with_rule=False)
                    assert not world.finishable(anyway), case
                    seen["refused"] += 1
                elif after == DONE or isinstance(after, dict):
                    assert world.finishable(after) or _strands_itself(world, state, person), case
                    seen["accepted"] += 1
                    nexts.append(after)
            escalated = world.escalate(state)
            if escalated:
                assert world.finishable(escalated), (state, world.delegates, world.cfos)
                seen["escalated"] += 1
                nexts.append(escalated)
            nexts = [n for n in nexts if n != DONE]
            if not nexts:
                break
            state = rng.choice(nexts)
            assert _each_person_once(state), state
    assert min(seen[k] for k in ("refused", "accepted", "escalated")) > 20, seen
