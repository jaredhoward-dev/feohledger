"""Settings that weaken a payment control, listed for review when their writer
leaves (``services/control_review``, decisions §948).

* Each control's writer is recorded, by whichever door changed it, and only
  when its value changed.
* When a partner's staffer leaves, the controls a dependent person wrote are
  named in ``partner.members_ended`` and listed as flagged. They stay in force.
* The two segregation opt-outs alone read as on while flagged, and nothing but
  the confirm route ends that.
"""

from __future__ import annotations

import ast
import inspect
import textwrap
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select, update

from app.models.organization import Organization
from app.models.user import Role
from app.models.workspace_config_write import WorkspaceConfigWrite
from app.services import admin_independence, config_suspension, control_review, payment_controls
from app.services.card_adapters.dispatcher import get_default_provider
from app.services.config_suspension import KIND_CONTROL
from app.services.currency_conversion import resolve_reporting_currency
from app.services.exception_lifecycle import exception_segregation_enabled
from tests.test_admin_independence import (  # noqa: F401 — fixtures and helpers
    _as_admin,
    _staffer_in_b,
    independence,
)
from tests.test_config_suspension import (  # noqa: F401
    _mfa_off,
    _offboard,
    _restore,
    _suspended,
    _write_settings,
    _written_by,
)
from tests.test_erasure_open_records import _admin_erase, _drop, _person
from tests.test_membership_invitations import (  # noqa: F401 — fixtures
    PASSWORD,
    _b_child_of_a,
    cleanup,
    links,
    session_redis,
)
from tests.test_workspace_owner import _code, _last_audit, _set_owner, owners  # noqa: F401

APP = Path(__file__).resolve().parent.parent / "app"
SEGREGATION = control_review.EXCEPTION_SEGREGATION
RUN_SEGREGATION = control_review.RUN_SEGREGATION
STEP_UP = {"step_up": {"password": PASSWORD}}
OPTED_OUT = {"require_segregation": False}


# ---------------------------------------------------------------------------
# Pure: what each control holds
# ---------------------------------------------------------------------------


def _changed(before: dict, after: dict) -> set[str]:
    old, new = control_review.control_values(before), control_review.control_values(after)
    return {k for k in new if new[k] != old[k]}


@pytest.mark.parametrize(
    ("before", "after", "changed"),
    [
        ({}, {"payments": {"cfo_approval_above": 5000}}, {"cfo_approval_above"}),
        (
            {"payments": {"cfo_approval_above": 5000}},
            {"payments": {"cfo_approval_above": None}},
            {"cfo_approval_above"},
        ),
        (
            {"payments": {"cfo_approval_above": 5000}},
            {"payments": {"cfo_approval_above": 5000.0}},
            set(),
        ),
        ({}, {"exceptions": {"require_segregation": False}}, {SEGREGATION}),
        # Only a literal false opts out, as the reader has it.
        ({}, {"exceptions": {"require_segregation": 0}}, set()),
        ({}, {"exceptions": {"require_segregation": True}}, set()),
        ({"exceptions": OPTED_OUT}, {"exceptions": None}, {SEGREGATION}),
        ({}, {"fraud_rules": {"bank_change_enabled": False}}, {"bank_change_check"}),
        ({}, {"fraud_rules": {"round_amount_enabled": False}}, set()),
        # What the settings page sends on its first save of another field.
        ({}, {"payments": {"provider": "mock", "sandbox": True, "org_id": ""}}, set()),
        ({}, {"payments": {"provider": "increase"}}, {"payment_rail"}),
        ({}, {"payments": {"mode": "record_only"}}, {"payment_rail"}),
        ({}, {"payments": {"sandbox": False}}, {"payment_rail"}),
        ({}, {"cards": {"provider": "lithic"}}, {"payment_rail"}),
        ({}, {"cards": {"program_type": "byok"}}, {"payment_rail"}),
        ({}, {"cards": {"program_type": "platform", "enabled": False}}, set()),
        ({}, {"payments": {"require_run_segregation": False}}, {RUN_SEGREGATION}),
        ({}, {"payments": {"require_run_segregation": "no"}}, set()),
        ({}, {"payments": {"originating_account_id": "acct-1"}}, {"originating_account"}),
        ({}, {"payments": {"check_account_number": "000123"}}, {"originating_account"}),
        ({}, {"payments": {"nacha": {"company_id": "1234567890"}}}, {"originating_account"}),
        # A multi-route entry: the order of the list holds nothing.
        (
            {"payments": {"providers": [{"provider": "a"}, {"provider": "b", "account_id": "1"}]}},
            {"payments": {"providers": [{"provider": "b", "account_id": "1"}, {"provider": "a"}]}},
            set(),
        ),
        (
            {"payments": {"providers": [{"provider": "b", "account_id": "1"}]}},
            {"payments": {"providers": [{"provider": "b", "account_id": "2"}]}},
            {"originating_account"},
        ),
        # Malformed blocks hold nothing, and never raise.
        ({}, {"payments": "x", "cards": [], "exceptions": 1, "fraud_rules": None}, set()),
    ],
)
def test_only_a_change_of_value_is_a_change_of_a_control(before, after, changed):
    assert _changed(before, after) == changed


def test_an_approval_step_is_compared_by_what_it_decides():
    def steps(**config):
        return {"steps": [{"type": "approval", "name": "A", "config": config}]}

    controls = control_review.approval_controls
    assert controls(steps(auto_approve_below="2500.0")) == controls(
        steps(auto_approve_below="2500.00", required=True, approval_chain=[])
    )
    assert controls(steps(auto_approve_below="2500")) != controls(steps())
    assert controls(steps(require_segregation=False)) != controls(steps())
    renamed = steps()
    renamed["steps"][0]["name"] = "B"
    assert controls(renamed) == controls(steps())
    off = steps()
    off["steps"][0]["enabled"] = False
    assert controls(off) != controls(steps())
    # An ERP step decides no approval, and what is no step is skipped.
    assert controls({"steps": [{"type": "erp_export", "config": {}}, None]}) == []
    assert controls(None) == []


def test_a_flagged_opt_out_reads_as_on_from_the_settings_alone():
    opted_out = {"exceptions": OPTED_OUT}
    assert exception_segregation_enabled(opted_out) is False
    flagged = {**opted_out, control_review.MARKER_KEY: {SEGREGATION: True}}
    assert exception_segregation_enabled(flagged) is True
    assert exception_segregation_enabled({**opted_out, control_review.MARKER_KEY: None}) is False


def test_a_flagged_run_opt_out_reads_as_on_from_the_settings_alone():
    opted_out = {"payments": {"provider": "mock", "require_run_segregation": False}}
    gate = payment_controls.payment_gate_config
    assert payment_controls.run_segregation_enabled(gate(opted_out)) is False
    flagged = {**opted_out, control_review.MARKER_KEY: {RUN_SEGREGATION: True}}
    assert payment_controls.run_segregation_enabled(gate(flagged)) is True
    # The rest of the block is untouched, and so is the stored opt-out.
    assert gate(flagged) == {"provider": "mock"}
    assert flagged["payments"]["require_run_segregation"] is False
    # One opt-out's flag says nothing of the other.
    other = {**opted_out, control_review.MARKER_KEY: {SEGREGATION: True}}
    assert payment_controls.run_segregation_enabled(gate(other)) is False
    assert gate(None) == gate({"payments": "x"}) == {}


def test_a_rail_is_shown_in_parts_with_its_environment():
    def rails(**settings):
        row = SimpleNamespace(kind=KIND_CONTROL, item_key="payment_rail")
        return control_review.detail_of(SimpleNamespace(settings=settings), row)["rails"]

    sandbox = {"provider": "increase", "sandbox": True}
    assert rails(payments=sandbox) == [
        {
            "rail": "payments",
            "provider": "increase",
            "environment": "sandbox",
            "mode": "processor",
        }
    ]
    live = rails(payments={**sandbox, "sandbox": False, "mode": "record_only"})
    assert (live[0]["environment"], live[0]["mode"]) == ("live", "record_only")
    # Each block's own default, and the provider the region picks.
    _, card = rails(cards={"enabled": True, "region": "GB"})
    assert card == {
        "rail": "cards",
        "provider": get_default_provider("GB"),
        "provider_auto": True,
        "environment": "live",
        "region": "GB",
        "program": "platform",
    }
    routes = rails(payments={"providers": [{"provider": "dwolla", "sandbox": False}, None]})
    assert [(r["provider"], r["environment"]) for r in routes] == [
        (None, "sandbox"),
        ("dwolla", "live"),
    ]


def test_the_marker_is_nobodys_to_save():
    stored = {control_review.MARKER_KEY: {SEGREGATION: True}}
    same = {control_review.MARKER_KEY: {SEGREGATION: True}, "company": {}}
    control_review.refuse_marker_change(same, stored)
    assert same == {"company": {}}
    for value in (None, {}, {SEGREGATION: False}):
        with pytest.raises(HTTPException) as refused:
            control_review.refuse_marker_change({control_review.MARKER_KEY: value}, stored)
        assert refused.value.status_code == 422


# ---------------------------------------------------------------------------
# Drift guards
# ---------------------------------------------------------------------------


def _strings(node: ast.AST) -> set[str]:
    return {n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and type(n.value) is str}


def _reads_block(source: str, block: str) -> bool:
    return any(
        isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr == "get"
        and n.args
        and isinstance(n.args[0], ast.Constant)
        and n.args[0].value == block
        for n in ast.walk(ast.parse(source))
    )


def test_every_reader_of_the_exceptions_block_is_known():
    """A second reader of the opt-out would miss its flag."""
    readers = {
        str(module.relative_to(APP))
        for module in APP.rglob("*.py")
        if _reads_block(module.read_text(), "exceptions")
    }
    # `invoice_warnings` reads who a flag is assigned to, not the opt-out.
    assert readers == {"services/exception_lifecycle.py", "services/invoice_warnings.py"}


def test_no_payment_gate_is_given_the_raw_payments_block():
    """A gate handed ``settings.payments`` itself would honour a run
    segregation opt-out that is flagged. The one door is
    ``payment_controls.payment_gate_config``."""
    gates = {
        name
        for name, fn in vars(payment_controls).items()
        if inspect.isfunction(fn) and "payment_config" in inspect.signature(fn).parameters
    }
    assert {"check_run_segregation", "run_execute_refusal", "run_segregation_enabled"} <= gates
    callers = set()
    for module in APP.rglob("*.py"):
        if module.name == "payment_controls.py":
            continue
        source = module.read_text()
        for fn in ast.walk(ast.parse(source)):
            if not isinstance(fn, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            called = {
                n.func.id
                for n in ast.walk(fn)
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
            }
            if called & gates:
                callers.add(fn.name)
                body = ast.get_source_segment(source, fn) or ""
                assert not _reads_block(textwrap.dedent(body), "payments"), fn.name
    assert {"execute_payment_run", "_run_policy", "segregation_refusal"} <= callers


def test_every_settings_writer_that_names_a_controls_block_records_it():
    """The generic save is the one writer of these blocks. A new one has to
    call ``record_settings_changes`` too."""
    blocks = {"payments", "cards", "exceptions", "fraud_rules"}
    found = set()
    for module in APP.rglob("*.py"):
        source = module.read_text()
        for fn in ast.walk(ast.parse(source)):
            if not isinstance(fn, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            writes = any(
                isinstance(t, ast.Attribute) and t.attr == "settings"
                for n in ast.walk(fn)
                if isinstance(n, ast.Assign)
                for t in n.targets
            )
            if writes and blocks & _strings(fn):
                found.add(fn.name)
                assert "record_settings_changes(" in (ast.get_source_segment(source, fn) or "")
    assert found == {"update_organization"}


def test_every_door_that_stores_approval_steps_records_them():
    stores = (
        "defn.steps_config = ",
        "= WorkflowDefinition(",
        "= WorkflowExperiment(",
        "setattr(exp, ",
        'exp.status = "running"',
    )
    records = ("_record_controls(", "record_approval_steps(")
    missing = []
    for name in ("workflow_definitions", "adaptive_workflows", "workflow_experiments"):
        source = (APP / "api" / f"{name}.py").read_text()
        for fn in ast.walk(ast.parse(source)):
            if not isinstance(fn, ast.AsyncFunctionDef):
                continue
            body = ast.get_source_segment(source, fn) or ""
            if any(s in body for s in stores) and not any(r in body for r in records):
                missing.append(fn.name)
    # `_apply_update` leaves it to its caller and `create_workflow` to
    # `_add_workflow`; the list route's default is the platform's own.
    assert sorted(missing) == ["_apply_update", "create_workflow", "list_workflows"]


# ---------------------------------------------------------------------------
# Who wrote it, through the real doors
# ---------------------------------------------------------------------------


async def _rows(realdb, org_id) -> dict[str, WorkspaceConfigWrite]:
    async with realdb.control_sessionmaker()() as s:
        rows = await s.execute(
            select(WorkspaceConfigWrite).where(
                WorkspaceConfigWrite.organization_id == org_id,
                WorkspaceConfigWrite.kind == KIND_CONTROL,
            )
        )
        return {r.item_key: r for r in rows.scalars()}


def _runs_segregated(settings: dict) -> bool:
    return payment_controls.run_segregation_enabled(payment_controls.payment_gate_config(settings))


async def _settings(realdb, org_id) -> dict:
    async with realdb.control_sessionmaker()() as s:
        return (
            await s.execute(select(Organization.settings).where(Organization.id == org_id))
        ).scalar_one() or {}


@pytest.fixture
async def b_settings(realdb):
    """`b`'s settings, put back after the test."""
    org_id = realdb.info("b").org_id
    before = await _settings(realdb, org_id)
    yield org_id
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Organization).where(Organization.id == org_id).values(settings=before)
        )
        await s.commit()


@pytest.mark.asyncio
@pytest.mark.usefixtures("cleanup", "independence", "owners", "session_redis")
async def test_the_generic_save_records_the_controls_it_changed_and_no_others(realdb, b_settings):
    writer = realdb.info("b").users["admin"]
    async with realdb.client(key="b", role="admin") as c:

        async def save(**settings):
            r = await c.patch("/api/organization", json={"settings": settings})
            assert r.status_code == 200, r.text

        await save(payments={"cfo_approval_above": 5000}, exceptions=OPTED_OUT)
        rows = await _rows(realdb, b_settings)
        assert set(rows) == {"cfo_approval_above", SEGREGATION}
        assert {r.written_by_id for r in rows.values()} == {writer}
        first = rows["cfo_approval_above"].written_at

        # The same values again, with a rail beside them.
        await save(payments={"cfo_approval_above": 5000, "mode": "record_only"})
        rows = await _rows(realdb, b_settings)
        assert set(rows) == {"cfo_approval_above", SEGREGATION, "payment_rail"}
        assert rows["cfo_approval_above"].written_at == first

        r = await c.patch(
            "/api/organization", json={"settings": {control_review.MARKER_KEY: {SEGREGATION: True}}}
        )
        assert r.status_code == 422, r.text


@pytest.mark.asyncio
@pytest.mark.usefixtures("cleanup", "independence", "owners", "session_redis")
async def test_a_workflow_an_experiment_and_a_role_record_their_writer(realdb, b_settings):
    writer = realdb.info("b").users["admin"]

    def steps(**config):
        return [
            {"number": 1, "type": "approval", "name": "A", "enabled": True, "config": config},
            {"number": 2, "type": "done", "name": "Done", "enabled": True, "config": {}},
        ]

    async with realdb.client(key="b", role="admin") as c:
        r = await c.post(
            "/api/workflows", json={"name": "Raised", "steps": steps(auto_approve_below="10")}
        )
        assert r.status_code == 201, r.text
        workflow_id = r.json()["id"]
        key = f"workflow:{workflow_id}"
        created = (await _rows(realdb, b_settings))[key]
        assert (created.written_by_id, created.label) == (writer, "Raised")

        url = f"/api/workflows/{workflow_id}"
        # The same steps, then a rename: nobody changed a control.
        for body in ({"steps": steps(auto_approve_below="10.00")}, {"name": "Renamed"}):
            assert (await c.patch(url, json=body)).status_code == 200
        assert (await _rows(realdb, b_settings))[key].written_at == created.written_at
        r = await c.patch(url, json={"steps": steps(auto_approve_below="9000")})
        assert r.status_code == 200, r.text
        assert (await _rows(realdb, b_settings))[key].written_at > created.written_at

        arms = {"config_a": {"steps": steps()}, "config_b": {"steps": steps(required=False)}}
        r = await c.post(
            "/api/experiments",
            json={"name": "Split", "workflow_definition_id": workflow_id, **arms},
        )
        assert r.status_code == 201, r.text
        experiment_id = r.json()["id"]
        assert f"experiment:{experiment_id}" in await _rows(realdb, b_settings)
        assert (await c.delete(f"/api/experiments/{experiment_id}")).status_code == 204
        assert (await c.delete(url)).status_code == 204
        assert await _rows(realdb, b_settings) == {}

        role = {"name": f"Bank {uuid.uuid4().hex[:6]}", "permissions": ["vendor.manage"]}
        r = await c.post("/api/admin/roles", json={**role, **STEP_UP})
        assert r.status_code == 201, r.text
        role_id = r.json()["id"]
        try:
            assert await _rows(realdb, b_settings) == {}
            r = await c.patch(
                f"/api/admin/roles/{role_id}",
                json={"permissions": ["vendor.manage", "vendor.bank_change.approve"], **STEP_UP},
            )
            assert r.status_code == 200, r.text
            row = (await _rows(realdb, b_settings))[f"bank_change_role:{role_id}"]
            assert (row.written_by_id, row.label) == (writer, role["name"])
        finally:
            assert (await c.delete(f"/api/admin/roles/{role_id}")).status_code == 204
        assert await _rows(realdb, b_settings) == {}


# ---------------------------------------------------------------------------
# The writer leaves
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.usefixtures("cleanup", "independence", "owners", "links", "session_redis")
async def test_a_leavers_controls_stay_in_force_flagged_and_the_opt_out_reads_on(
    realdb, b_settings
):
    a, b = realdb.info("a"), realdb.info("b")
    staffer, owner, client = a.users["ap_clerk"], b.users["cfo"], b.users["ap_manager"]
    configured = {
        "payments": {
            "cfo_approval_above": 5000,
            "check_account_number": "000123456",
            "require_run_segregation": False,
        },
        "exceptions": OPTED_OUT,
    }
    confirm = "/api/organization/suspended-config/{}/confirm"
    async with _b_child_of_a(realdb, provisioned=True):
        await _staffer_in_b(realdb, staffer)
        await _set_owner(realdb, b.org_id, owner)
        await _write_settings(realdb, b.org_id, **configured)
        await _written_by(realdb, b.org_id, KIND_CONTROL, "cfo_approval_above", staffer)
        await _written_by(realdb, b.org_id, KIND_CONTROL, SEGREGATION, staffer)
        await _written_by(realdb, b.org_id, KIND_CONTROL, RUN_SEGREGATION, staffer)
        # Another dependent person's, and an independent one's.
        await _written_by(
            realdb, b.org_id, KIND_CONTROL, "originating_account", client, independent=False
        )
        await _written_by(realdb, b.org_id, KIND_CONTROL, "payment_rail", owner, independent=True)
        hook = (config_suspension.KIND_WEBHOOK, str(uuid.uuid4()))
        await _written_by(realdb, b.org_id, *hook, staffer)
        try:
            await _offboard(realdb, staffer)
            row = await _last_audit(realdb, "b", "partner.members_ended")
            assert [i["item_key"] for i in row.details["controls_to_review"]] == [
                "cfo_approval_above",
                SEGREGATION,
                "originating_account",
                RUN_SEGREGATION,
            ]
            # No account number in the trail, and suspension is as it was.
            assert "123456" not in str(row.details)
            assert [i["kind"] for i in row.details["suspended"]] == ["webhook"]

            stored = await _settings(realdb, b.org_id)
            assert stored["payments"] == configured["payments"]
            assert stored["exceptions"] == OPTED_OUT
            assert exception_segregation_enabled(stored) is True
            assert _runs_segregated(stored) is True
            for key in ("cfo_approval_above", SEGREGATION, "originating_account"):
                assert not await _suspended(realdb, b.org_id, KIND_CONTROL, key)

            async with realdb.client(key="b", role="admin") as c:
                me = (await c.get("/api/auth/me")).json()
                assert (me["suspended_config_count"], me["config_review_count"]) == (1, 4)
                # Saving the opt-out again, or dropping its block, is no review.
                for exceptions in (OPTED_OUT, {"sla_hours_by_type": {}}, OPTED_OUT):
                    r = await c.patch(
                        "/api/organization", json={"settings": {"exceptions": exceptions}}
                    )
                    assert r.status_code == 200, r.text
                    assert exception_segregation_enabled(await _settings(realdb, b.org_id))
                r = await c.patch(
                    "/api/organization", json={"settings": {"payments": configured["payments"]}}
                )
                assert r.status_code == 200, r.text
                assert _runs_segregated(await _settings(realdb, b.org_id))

            # A dependent admin cannot confirm; nobody discards a control.
            async with _as_admin(
                realdb,
                client,
                b.org_id,
                granted_by=staffer,
                via=admin_independence.GRANT_VIA_MEMBER,
            ):
                async with realdb.client(key="b", role="ap_manager") as c:
                    listing = (await c.get("/api/organization/suspended-config")).json()
                    items = {i["item_key"]: i for i in listing["items"] if i["flagged"]}
                    r = await c.post(confirm.format(items[SEGREGATION]["id"]), json=STEP_UP)
                    assert r.status_code == 403, r.text
                    assert _code(r) == config_suspension.RECONFIRM_REQUIRES_INDEPENDENT
            assert {k: (i["kind"], i["target"], i["suspended"]) for k, i in items.items()} == {
                "cfo_approval_above": ("control", None, False),
                SEGREGATION: ("control", "off", False),
                RUN_SEGREGATION: ("control", "off", False),
                "originating_account": ("control", "****3456", False),
            }
            threshold = items["cfo_approval_above"]
            currency = resolve_reporting_currency(await _settings(realdb, b.org_id))
            assert (threshold["amount"], threshold["currency"]) == ("5000", currency)
            async with realdb.client(key="b", role="cfo") as c:
                r = await c.post(
                    f"/api/organization/suspended-config/{items[SEGREGATION]['id']}/discard",
                    json=STEP_UP,
                )
                assert r.status_code == 404, r.text
                for item in items.values():
                    r = await c.post(confirm.format(item["id"]), json=STEP_UP)
                    assert r.status_code == 200, r.text
                assert [i["kind"] for i in r.json()["items"]] == ["webhook"]
            audit = await _last_audit(realdb, "b", "config.reconfirmed")
            assert audit.details["was_flagged"] is True
            stored = await _settings(realdb, b.org_id)
            assert control_review.MARKER_KEY not in stored
            assert exception_segregation_enabled(stored) is False
            assert _runs_segregated(stored) is False
            rows = await _rows(realdb, b.org_id)
            assert rows[SEGREGATION].written_by_id == owner
            assert rows[SEGREGATION].suspended_by_event is None
        finally:
            await _restore(realdb, staffer)


@pytest.mark.asyncio
@pytest.mark.usefixtures("cleanup", "independence", "owners", "session_redis")
async def test_the_workspace_ending_a_dependent_writers_membership_flags_too(realdb, b_settings):
    b = realdb.info("b")
    writer, keeper = b.users["ap_manager"], b.users["cfo"]
    await _write_settings(realdb, b.org_id, exceptions=OPTED_OUT)
    await _written_by(realdb, b.org_id, KIND_CONTROL, SEGREGATION, writer, independent=False)
    await _written_by(
        realdb, b.org_id, KIND_CONTROL, "cfo_approval_above", writer, independent=True
    )
    await _written_by(realdb, b.org_id, KIND_CONTROL, "payment_rail", keeper, independent=False)
    try:
        async with realdb.client(key="b", role="admin") as c:
            r = await c.patch(f"/api/admin/users/{writer}", json={"is_active": False})
            assert r.status_code == 200, r.text
        row = await _last_audit(realdb, "b", "config.review_flagged")
        assert row.details["user_ids"] == [str(writer)]
        assert [i["item_key"] for i in row.details["controls_to_review"]] == [SEGREGATION]
        assert exception_segregation_enabled(await _settings(realdb, b.org_id)) is True
    finally:
        await _restore(realdb, writer)


@pytest.mark.asyncio
@pytest.mark.usefixtures("cleanup", "independence", "owners", "session_redis")
async def test_an_opt_out_not_in_use_is_not_flagged_and_a_rollback_flags_nothing(
    realdb, b_settings
):
    """The marker and the flag are one transaction's: neither lands alone."""
    b = realdb.info("b")
    writer = b.users["ap_manager"]
    await _written_by(realdb, b.org_id, KIND_CONTROL, SEGREGATION, writer, independent=False)

    async def flag(s):
        return await control_review.flag_for_review(
            s,
            org_id=b.org_id,
            leaver_ids=[writer],
            dependents_too=True,
            reason="partner_detached",
            event="partner.members_ended",
        )

    async with realdb.control_sessionmaker()() as s:
        assert await flag(s) == []
        await s.commit()
    assert control_review.MARKER_KEY not in await _settings(realdb, b.org_id)

    await _write_settings(realdb, b.org_id, exceptions=OPTED_OUT)
    async with realdb.control_sessionmaker()() as s:
        assert [i["item_key"] for i in await flag(s)] == [SEGREGATION]
        # Flagged once: a second leaver finds nothing new to list.
        assert await flag(s) == []
        await s.rollback()
    assert exception_segregation_enabled(await _settings(realdb, b.org_id)) is False
    assert (await _rows(realdb, b.org_id))[SEGREGATION].suspended_by_event is None


@pytest.mark.asyncio
@pytest.mark.usefixtures("cleanup", "independence", "owners")
async def test_a_roles_target_says_whether_it_still_approves_bank_changes(realdb):
    org = SimpleNamespace(id=realdb.info("b").org_id, settings={})
    async with realdb.control_sessionmaker()() as s:
        role = Role(
            name=f"r-{uuid.uuid4().hex[:6]}",
            organization_id=org.id,
            permissions=["vendor.bank_change.approve"],
        )
        s.add(role)
        await s.flush()
        row = SimpleNamespace(kind=KIND_CONTROL, item_key=f"bank_change_role:{role.id}")
        assert await config_suspension.target_of(s, org, row) == "on"
        role.permissions = []
        await s.flush()
        assert await config_suspension.target_of(s, org, row) == "off"
        await s.rollback()


@pytest.mark.asyncio
@pytest.mark.usefixtures("cleanup", "independence", "owners", "session_redis")
async def test_erasing_a_dependent_writers_only_account_suspends_and_flags_too(realdb):
    """The account's own branch of ``erase_user``: no membership row goes, so
    nothing of the ordinary removal ran."""
    a = realdb.info("a")
    before = await _settings(realdb, a.org_id)
    person = await _person(realdb)
    hook = (config_suspension.KIND_WEBHOOK, str(uuid.uuid4()))
    try:
        await _write_settings(realdb, a.org_id, exceptions=OPTED_OUT)
        await _written_by(
            realdb, a.org_id, KIND_CONTROL, SEGREGATION, person["user_id"], independent=False
        )
        await _written_by(realdb, a.org_id, *hook, person["user_id"], independent=False)
        r = await _admin_erase(realdb, person["email"])
        assert r.status_code == 200, r.text
        assert await _suspended(realdb, a.org_id, *hook)
        row = (await _rows(realdb, a.org_id))[SEGREGATION]
        assert row.suspended_by_event == "config.review_flagged"
        assert exception_segregation_enabled(await _settings(realdb, a.org_id)) is True
        for action in ("config.suspended", "config.review_flagged"):
            audit = await _last_audit(realdb, "a", action)
            assert audit.details["user_ids"] == [str(person["user_id"])]
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Organization).where(Organization.id == a.org_id).values(settings=before)
            )
            await s.commit()
        await _drop(realdb, person["user_id"])


@pytest.mark.asyncio
@pytest.mark.usefixtures("cleanup", "independence", "owners", "session_redis")
async def test_a_deletion_stands_when_its_record_cannot_be_removed(realdb, b_settings, monkeypatch):
    """The tenant commit landed: the answer is 204, not a 500 whose retry is a
    404. The record left behind is not listed, and goes once it is old enough
    not to be a workflow still being saved."""
    b = realdb.info("b")
    dependent = b.users["ap_manager"]

    async def refuse(*_a, **_k):
        raise RuntimeError("control plane down")

    steps = [
        {"number": 1, "type": "approval", "name": "A", "enabled": True, "config": {}},
        {"number": 2, "type": "done", "name": "Done", "enabled": True, "config": {}},
    ]
    listing = "/api/organization/suspended-config"

    async def make(c) -> str:
        r = await c.post("/api/workflows", json={"name": "Gone", "steps": steps})
        assert r.status_code == 201, r.text
        key = f"workflow:{r.json()['id']}"
        await _written_by(realdb, b.org_id, KIND_CONTROL, key, dependent, independent=False)
        return key

    async with realdb.client(key="b", role="admin") as c:
        kept, one, many = await make(c), await make(c), await make(c)
        listed = {i["item_key"] for i in (await c.get(listing)).json()["items"]}
        assert {kept, one, many} <= listed

        with monkeypatch.context() as patched:
            patched.setattr(config_suspension, "record_removed", refuse)
            r = await c.delete(f"/api/workflows/{one.split(':')[1]}")
            assert r.status_code == 204, r.text
            r = await c.post(
                "/api/workflows/bulk-delete", json={"workflow_ids": [many.split(":")[1]]}
            )
            assert r.status_code == 200, r.text
            assert r.json()["deleted"] == [many.split(":")[1]]
        assert {one, many} <= set(await _rows(realdb, b.org_id))

        listed = {i["item_key"] for i in (await c.get(listing)).json()["items"]}
        assert kept in listed and not {one, many} & listed
        # Just written: hidden, not deleted.
        assert {one, many} <= set(await _rows(realdb, b.org_id))
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(WorkspaceConfigWrite)
                .where(WorkspaceConfigWrite.item_key.in_([kept, one, many]))
                .values(written_at=datetime.now(UTC) - timedelta(hours=2))
            )
            await s.commit()
        await c.get(listing)
        rows = set(await _rows(realdb, b.org_id))
        assert kept in rows and not {one, many} & rows

        # A tenant database that cannot be read hides nothing.
        async def unread(*_a):
            return None

        monkeypatch.setattr(control_review, "_governing", unread)
        listed = {i["item_key"] for i in (await c.get(listing)).json()["items"]}
        assert kept in listed
        assert (await c.delete(f"/api/workflows/{kept.split(':')[1]}")).status_code == 204
