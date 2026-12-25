"""Tests for the custom-role admin CRUD.

The endpoints live in app/api/admin.py — list_roles / create_role /
update_role / delete_role. These pin the pure-Python edges (validation,
shape) without the FastAPI dispatch layer; the org-scope round-trip is
covered in the e2e suite.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

# Mock-DB tests: role changes write an audit row through their own control-plane/tenant sessions
# (tests/conftest.py).
pytestmark = pytest.mark.usefixtures("no_auth_audit_write")


def _ctx():
    """Build the (db, user, org_id) triple every endpoint takes. The
    AsyncMock is reconfigured per-test for the specific query shape it
    needs to answer."""
    org_id = uuid.uuid4()
    user = SimpleNamespace(id=uuid.uuid4(), organization_id=org_id)
    db = AsyncMock()
    return db, user, org_id


def _execute_returning(scalar=None, scalars_all=None):
    """Helper that builds the result object .execute() should return."""
    result = MagicMock()
    result.scalar_one_or_none = MagicMock(return_value=scalar)
    result.scalar = MagicMock(return_value=scalar if scalar is not None else 0)
    scalars = MagicMock()
    scalars.all = MagicMock(return_value=scalars_all or [])
    result.scalars = MagicMock(return_value=scalars)
    return result


# ---------- create_role --------------------------------------------------


@pytest.mark.asyncio
async def test_create_role_rejects_system_role_name():
    """Reserved system role names (admin / ap_manager / ...) cannot be
    minted as custom roles — the route-level RBAC gates would treat the
    custom row as the built-in one and silently break access checks."""
    from app.api.admin import create_role
    from app.schemas.admin import CreateRoleRequest

    db, user, org_id = _ctx()
    body = CreateRoleRequest(name="admin")
    with pytest.raises(HTTPException) as exc:
        await create_role(body, db=db, user=user, org_id=org_id)
    assert exc.value.status_code == 400
    assert "system role" in exc.value.detail.lower()


@pytest.mark.asyncio
async def test_create_role_rejects_blank_name():
    from app.api.admin import create_role
    from app.schemas.admin import CreateRoleRequest

    db, user, org_id = _ctx()
    body = CreateRoleRequest(name="   ")
    with pytest.raises(HTTPException) as exc:
        await create_role(body, db=db, user=user, org_id=org_id)
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_create_role_returns_409_on_duplicate():
    from app.api.admin import create_role
    from app.models.user import Role
    from app.schemas.admin import CreateRoleRequest

    db, user, org_id = _ctx()
    existing = Role(id=uuid.uuid4(), name="Approver", organization_id=org_id)
    db.execute = AsyncMock(return_value=_execute_returning(scalar=existing))

    body = CreateRoleRequest(name="Approver")
    with pytest.raises(HTTPException) as exc:
        await create_role(body, db=db, user=user, org_id=org_id)
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_create_role_persists_with_org_id():
    """Happy path: name is unique, the role is added with this org's id
    and committed."""
    from app.api.admin import create_role
    from app.schemas.admin import CreateRoleRequest

    db, user, org_id = _ctx()
    db.execute = AsyncMock(return_value=_execute_returning(scalar=None))
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()

    body = CreateRoleRequest(name="Approver", description="Mid-level approver")
    resp = await create_role(body, db=db, user=user, org_id=org_id)

    persisted = db.add.call_args.args[0]
    assert persisted.name == "Approver"
    assert persisted.organization_id == org_id
    assert resp.is_system is False


@pytest.mark.asyncio
async def test_create_role_stores_sanitized_permissions():
    """A custom role can now be minted WITH granular permissions — the teeth.
    Unknown entries are dropped; known ones are stored on the row."""
    from app.api.admin import create_role
    from app.api.permissions import PERM_INVOICE_APPROVE
    from app.schemas.admin import CreateRoleRequest

    db, user, org_id = _ctx()
    db.execute = AsyncMock(return_value=_execute_returning(scalar=None))
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()

    body = CreateRoleRequest(name="Approver", permissions=[PERM_INVOICE_APPROVE, "bogus.perm"])
    resp = await create_role(body, db=db, user=user, org_id=org_id)

    persisted = db.add.call_args.args[0]
    assert persisted.permissions == [PERM_INVOICE_APPROVE]  # bogus dropped
    assert resp.permissions == [PERM_INVOICE_APPROVE]
    assert resp.is_system is False


@pytest.mark.asyncio
async def test_create_role_defaults_to_no_permissions():
    """Omitting permissions keeps the inert pre-feature default (empty list)."""
    from app.api.admin import create_role
    from app.schemas.admin import CreateRoleRequest

    db, user, org_id = _ctx()
    db.execute = AsyncMock(return_value=_execute_returning(scalar=None))
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()

    resp = await create_role(CreateRoleRequest(name="Label"), db=db, user=user, org_id=org_id)
    assert db.add.call_args.args[0].permissions == []
    assert resp.permissions == []


# ---------- update_role --------------------------------------------------


@pytest.mark.asyncio
async def test_update_role_blocks_system_role_edit():
    from app.api.admin import update_role
    from app.models.user import Role
    from app.schemas.admin import UpdateRoleRequest

    db, user, org_id = _ctx()
    system_role = Role(id=uuid.uuid4(), name="admin", organization_id=None)
    db.execute = AsyncMock(return_value=_execute_returning(scalar=system_role))

    with pytest.raises(HTTPException) as exc:
        await update_role(
            system_role.id, UpdateRoleRequest(description="x"), db=db, user=user, org_id=org_id
        )
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_update_role_404_for_other_orgs_role():
    """An admin must not be able to peek at or edit another org's
    custom role — the cross-tenant boundary surfaces as 404 (not 403),
    so a probe can't infer that the id exists."""
    from app.api.admin import update_role
    from app.models.user import Role
    from app.schemas.admin import UpdateRoleRequest

    db, user, org_id = _ctx()
    other_org_role = Role(id=uuid.uuid4(), name="X", organization_id=uuid.uuid4())
    db.execute = AsyncMock(return_value=_execute_returning(scalar=other_org_role))

    with pytest.raises(HTTPException) as exc:
        await update_role(
            other_org_role.id,
            UpdateRoleRequest(description="x"),
            db=db,
            user=user,
            org_id=org_id,
        )
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_update_role_replaces_permissions():
    """A provided permission list (even empty) replaces the role's grants."""
    from app.api.admin import update_role
    from app.api.permissions import PERM_VENDOR_MANAGE
    from app.models.user import Role
    from app.schemas.admin import UpdateRoleRequest

    db, user, org_id = _ctx()
    role = Role(
        id=uuid.uuid4(), name="Approver", organization_id=org_id, permissions=["invoice.approve"]
    )
    db.execute = AsyncMock(return_value=_execute_returning(scalar=role))
    db.commit = AsyncMock()
    db.refresh = AsyncMock()

    resp = await update_role(
        role.id,
        UpdateRoleRequest(permissions=[PERM_VENDOR_MANAGE]),
        db=db,
        user=user,
        org_id=org_id,
    )
    assert role.permissions == [PERM_VENDOR_MANAGE]
    assert resp.permissions == [PERM_VENDOR_MANAGE]


@pytest.mark.asyncio
async def test_update_role_omitting_permissions_leaves_them_untouched():
    from app.api.admin import update_role
    from app.models.user import Role
    from app.schemas.admin import UpdateRoleRequest

    db, user, org_id = _ctx()
    role = Role(
        id=uuid.uuid4(), name="Approver", organization_id=org_id, permissions=["invoice.approve"]
    )
    db.execute = AsyncMock(return_value=_execute_returning(scalar=role))
    db.commit = AsyncMock()
    db.refresh = AsyncMock()

    await update_role(
        role.id, UpdateRoleRequest(description="new desc"), db=db, user=user, org_id=org_id
    )
    assert role.permissions == ["invoice.approve"]  # untouched


# ---------- delete_role --------------------------------------------------


@pytest.mark.asyncio
async def test_delete_role_blocks_system_role():
    from app.api.admin import delete_role
    from app.models.user import Role

    db, user, org_id = _ctx()
    system_role = Role(id=uuid.uuid4(), name="admin", organization_id=None)
    db.execute = AsyncMock(return_value=_execute_returning(scalar=system_role))

    with pytest.raises(HTTPException) as exc:
        await delete_role(system_role.id, db=db, user=user, org_id=org_id)
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_delete_role_409_when_assigned_to_users():
    """Refuses with a count so the operator knows how many users to
    detach. Leaving orphaned UserRole rows would 500 the next role
    listing."""
    from app.api.admin import delete_role
    from app.models.user import Role

    db, user, org_id = _ctx()
    custom_role = Role(id=uuid.uuid4(), name="Approver", organization_id=org_id)

    # First execute() returns the role, second returns the user-count.
    role_result = _execute_returning(scalar=custom_role)
    count_result = _execute_returning(scalar=3)
    db.execute = AsyncMock(side_effect=[role_result, count_result])

    with pytest.raises(HTTPException) as exc:
        await delete_role(custom_role.id, db=db, user=user, org_id=org_id)
    assert exc.value.status_code == 409
    assert exc.value.detail["code"] == "role_in_use"
    assert exc.value.detail["params"] == {"count": 3}
    assert "3" in exc.value.detail["message"]


@pytest.mark.asyncio
async def test_delete_role_succeeds_when_unassigned():
    from app.api.admin import delete_role
    from app.models.user import Role

    db, user, org_id = _ctx()
    custom_role = Role(id=uuid.uuid4(), name="Approver", organization_id=org_id)
    db.execute = AsyncMock(
        side_effect=[
            _execute_returning(scalar=custom_role),  # the role lookup
            _execute_returning(scalar=0),  # zero users hold it
            _execute_returning(),  # an erased account's leftover grant goes with it
            _execute_returning(),  # and the record of who gave it bank changes (§948)
        ]
    )
    db.delete = AsyncMock()
    db.commit = AsyncMock()

    result = await delete_role(custom_role.id, db=db, user=user, org_id=org_id)
    assert result is None
    db.delete.assert_awaited_once_with(custom_role)


def test_role_response_marks_admin_only_system_roles():
    """`admin_only` mirrors the grant guard's set, so the user picker never
    offers a non-admin a role the server refuses. A custom role that merely
    copies a system role's name is never admin-only."""
    import uuid

    from app.api.admin import _role_to_response
    from app.api.permissions import ADMIN_ONLY_SYSTEM_ROLES, ALL_ROLES
    from app.models.user import Role

    for name in ALL_ROLES:
        system = Role(id=uuid.uuid4(), name=name, description=None, organization_id=None)
        assert _role_to_response(system).admin_only is (name in ADMIN_ONLY_SYSTEM_ROLES)

    copycat = Role(id=uuid.uuid4(), name="cfo", description=None, organization_id=uuid.uuid4())
    assert _role_to_response(copycat).admin_only is False


# ---------- second-factor step-up (decisions §678) ------------------------


def _step_up_spy(monkeypatch, *, refuse: bool):
    """Replace the step-up with a recorder; `refuse` answers like a request
    that carried no proof (403), otherwise like a verified code."""
    from app.api import admin as admin_api

    seen: list[str] = []

    async def _spy(caller, step_up, *, db, operation, host):
        seen.append(operation)
        if refuse:
            raise HTTPException(status_code=403, detail={"code": "sensitive_step_up_required"})
        return "totp"

    monkeypatch.setattr(admin_api, "require_sensitive_step_up", _spy)
    return seen


@pytest.mark.asyncio
async def test_create_role_with_permissions_needs_a_second_factor(monkeypatch):
    """A role born with catalog permissions gives them to everyone it is later
    assigned to: refused without a proof, and nothing is written."""
    from app.api.admin import create_role
    from app.api.permissions import PERM_PAYMENT_EXECUTE
    from app.schemas.admin import CreateRoleRequest

    seen = _step_up_spy(monkeypatch, refuse=True)
    db, user, org_id = _ctx()
    db.execute = AsyncMock(return_value=_execute_returning(scalar=None))
    db.add = MagicMock()
    db.commit = AsyncMock()

    with pytest.raises(HTTPException) as exc:
        await create_role(
            CreateRoleRequest(name="Payments", permissions=[PERM_PAYMENT_EXECUTE]),
            db=db,
            user=user,
            org_id=org_id,
        )
    assert exc.value.status_code == 403
    assert seen == ["role_permissions_update"]
    db.add.assert_not_called()
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_create_role_with_permissions_records_the_proof(monkeypatch):
    from app.api import admin as admin_api
    from app.api.admin import create_role
    from app.api.permissions import PERM_PAYMENT_EXECUTE
    from app.schemas.admin import CreateRoleRequest

    seen = _step_up_spy(monkeypatch, refuse=False)
    audit = AsyncMock()
    monkeypatch.setattr(admin_api, "dispatch_auth_audit", audit)
    db, user, org_id = _ctx()
    db.execute = AsyncMock(return_value=_execute_returning(scalar=None))
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()

    await create_role(
        CreateRoleRequest(name="Payments", permissions=[PERM_PAYMENT_EXECUTE]),
        db=db,
        user=user,
        org_id=org_id,
    )
    assert seen == ["role_permissions_update"]
    assert audit.await_args.kwargs["details"]["step_up"] == "totp"


@pytest.mark.asyncio
@pytest.mark.parametrize("permissions", [[], ["bogus.perm"]], ids=["empty", "not-in-catalog"])
async def test_create_role_without_catalog_permissions_needs_no_step_up(monkeypatch, permissions):
    from app.api.admin import create_role
    from app.schemas.admin import CreateRoleRequest

    seen = _step_up_spy(monkeypatch, refuse=True)
    db, user, org_id = _ctx()
    db.execute = AsyncMock(return_value=_execute_returning(scalar=None))
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()

    await create_role(
        CreateRoleRequest(name="Label", permissions=permissions), db=db, user=user, org_id=org_id
    )
    assert seen == []


@pytest.mark.asyncio
async def test_create_role_duplicate_is_refused_before_the_step_up(monkeypatch):
    """The 409 is a cheap refusal: it answers without asking for (and
    spending) a second factor."""
    from app.api.admin import create_role
    from app.api.permissions import PERM_PAYMENT_EXECUTE
    from app.models.user import Role
    from app.schemas.admin import CreateRoleRequest

    seen = _step_up_spy(monkeypatch, refuse=True)
    db, user, org_id = _ctx()
    existing = Role(id=uuid.uuid4(), name="Payments", organization_id=org_id)
    db.execute = AsyncMock(return_value=_execute_returning(scalar=existing))

    with pytest.raises(HTTPException) as exc:
        await create_role(
            CreateRoleRequest(name="Payments", permissions=[PERM_PAYMENT_EXECUTE]),
            db=db,
            user=user,
            org_id=org_id,
        )
    assert exc.value.status_code == 409
    assert seen == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "stored,submitted,asks",
    [
        pytest.param(["invoice.approve"], ["invoice.approve", "user.manage"], True, id="adds"),
        pytest.param(["invoice.approve"], ["user.manage"], True, id="swaps"),
        pytest.param(["invoice.approve", "user.manage"], ["invoice.approve"], False, id="removes"),
        pytest.param(["invoice.approve"], ["invoice.approve"], False, id="resaves"),
        pytest.param(["invoice.approve"], None, False, id="description-only"),
        pytest.param(["invoice.approve"], ["bogus.perm"], False, id="not-in-catalog"),
    ],
)
async def test_update_role_asks_only_when_it_adds_a_permission(
    monkeypatch, stored, submitted, asks
):
    """Adding a catalog permission widens every current holder of the role, so
    it is proved with a second factor before anything is applied; removing,
    re-saving or a description edit asks for nothing."""
    from app.api.admin import update_role
    from app.models.user import Role
    from app.schemas.admin import UpdateRoleRequest

    seen = _step_up_spy(monkeypatch, refuse=True)
    db, user, org_id = _ctx()
    role = Role(id=uuid.uuid4(), name="Approver", organization_id=org_id, permissions=stored)
    db.execute = AsyncMock(return_value=_execute_returning(scalar=role))
    db.commit = AsyncMock()
    db.refresh = AsyncMock()

    body = UpdateRoleRequest(description="edited", permissions=submitted)
    if asks:
        with pytest.raises(HTTPException) as exc:
            await update_role(role.id, body, db=db, user=user, org_id=org_id)
        assert exc.value.status_code == 403
        assert seen == ["role_permissions_update"]
        # Refused before anything was applied, the description in the same body too.
        assert role.permissions == stored
        assert role.description is None
        db.commit.assert_not_awaited()
    else:
        await update_role(role.id, body, db=db, user=user, org_id=org_id)
        assert seen == []
