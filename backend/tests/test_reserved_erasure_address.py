"""No path but the erasure writes an address on ``redacted.invalid``
(``docs/decisions.md`` §829).

Whether an account is erased is ``users.erased_at``, never its address
(``services/member_names``). This is the defence in depth beside it: every
path that writes ``users.email`` from outside the erasure refuses an address
on the erasure's reserved domain, one test per path. Signup and a partner
naming a client's owner are pinned beside their siblings in
``test_signup.py`` and ``test_partner_provision.py``.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import delete, func, select

from app.api.scim import create_user, patch_user, replace_user
from app.models.membership_invitation import MembershipInvitation
from app.models.organization import Organization
from app.models.user import User
from app.schemas.scim import SCIMPatchOp, SCIMPatchRequest, SCIMUserCreate
from app.services import membership_invitations
from app.services.identity_provisioning import UnsafeEmailAddress, extract_and_check_email
from app.utils.emails import is_reserved_erasure_address
from tests.members import add_member

_REQUEST = SimpleNamespace(base_url="http://testserver/")


def _reserved() -> str:
    return f"erased+{uuid.uuid4()}@redacted.invalid"


@pytest.mark.parametrize(
    "value",
    [
        "erased+00000000-0000-0000-0000-000000000000@redacted.invalid",
        "anyone@redacted.invalid",
        "  Someone@Redacted.INVALID ",
    ],
)
def test_an_address_on_the_reserved_domain_is_reserved(value):
    assert is_reserved_erasure_address(value)


@pytest.mark.parametrize(
    "value",
    ["", None, "jane@acme.com", "erased+x@redacted.invalid.example.com", "a@notredacted.invalid"],
)
def test_any_other_address_is_not(value):
    assert not is_reserved_erasure_address(value)


def test_sso_and_saml_refuse_an_asserted_reserved_address():
    """Both callbacks (OIDC and SAML) read the asserted address through this
    one function and answer its refusal (`test_sso_email_safety.py`)."""
    with pytest.raises(UnsafeEmailAddress):
        extract_and_check_email(_reserved(), [])
    # An allowlist that names the domain does not let it through either.
    with pytest.raises(UnsafeEmailAddress):
        extract_and_check_email(_reserved(), ["redacted.invalid"])


@pytest.mark.asyncio
async def test_the_admin_cannot_add_a_reserved_address(realdb):
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/admin/users",
            json={"email": _reserved(), "full_name": "Not A Person", "role_names": ["ap_clerk"]},
        )
    assert resp.status_code == 422, resp.text
    async with realdb.control_sessionmaker()() as s:
        assert (
            await s.execute(
                select(func.count()).select_from(User).where(User.full_name == "Not A Person")
            )
        ).scalar_one() == 0


@pytest.mark.asyncio
async def test_the_admin_cannot_rename_an_account_onto_a_reserved_address(realdb):
    uid = realdb.info("a").users["ap_clerk"]
    async with realdb.control_sessionmaker()() as s:
        before = (await s.get(User, uid)).email
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.patch(f"/api/admin/users/{uid}", json={"email": _reserved()})
    assert resp.status_code == 422, resp.text
    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(User, uid)).email == before


@pytest.mark.asyncio
async def test_an_invitation_to_a_reserved_address_is_refused(realdb):
    """The backstop under every caller (admin add, partner invites)."""
    org_id = realdb.info("a").org_id
    address = _reserved()
    async with realdb.control_sessionmaker()() as s:
        with pytest.raises(membership_invitations.ReservedAddress):
            await membership_invitations.issue(
                s,
                organization_id=org_id,
                email=address,
                full_name="Not A Person",
                roles=[],
                invited_by_id=None,
                via="admin",
            )
        await s.rollback()
        assert (
            await s.execute(
                select(func.count())
                .select_from(MembershipInvitation)
                .where(MembershipInvitation.email == address)
            )
        ).scalar_one() == 0


# --- SCIM: create, PUT and PATCH -------------------------------------------


async def _org_a(realdb) -> Organization:
    async with realdb.control_sessionmaker()() as s:
        return await s.get(Organization, realdb.info("a").org_id)


@pytest_asyncio.fixture
async def scim_member(realdb):
    """A throwaway member of tenant A, torn down after."""
    mk = realdb.control_sessionmaker()
    user_id = uuid.uuid4()
    email = f"scim-reserved-{user_id}@example.test"
    async with mk() as s:
        user = User(
            id=user_id,
            email=email,
            full_name="SCIM Reserved Probe",
            organization_id=realdb.info("a").org_id,
            is_active=True,
            must_change_password=False,
        )
        s.add(user)
        await s.flush()
        await add_member(s, user)
        await s.commit()
    yield user_id, email
    async with mk() as s:
        await s.execute(delete(User).where(User.id == user_id))
        await s.commit()


def _assert_scim_invalid(exc: HTTPException) -> None:
    assert exc.status_code == 400
    assert exc.detail["scimType"] == "invalidValue"


@pytest.mark.asyncio
@pytest.mark.plan("scale")
async def test_scim_cannot_create_a_reserved_address(realdb):
    org = await _org_a(realdb)
    address = _reserved()
    async with realdb.control_sessionmaker()() as s:
        with pytest.raises(HTTPException) as exc:
            await create_user(SCIMUserCreate(userName=address), _REQUEST, org, s)
        await s.rollback()
    _assert_scim_invalid(exc.value)
    async with realdb.control_sessionmaker()() as s:
        assert (
            await s.execute(select(func.count()).select_from(User).where(User.email == address))
        ).scalar_one() == 0


@pytest.mark.asyncio
@pytest.mark.plan("scale")
async def test_scim_put_cannot_rename_onto_a_reserved_address(realdb, scim_member):
    org = await _org_a(realdb)
    user_id, email = scim_member
    async with realdb.control_sessionmaker()() as s:
        with pytest.raises(HTTPException) as exc:
            await replace_user(user_id, SCIMUserCreate(userName=_reserved()), _REQUEST, org, s)
        await s.rollback()
    _assert_scim_invalid(exc.value)
    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(User, user_id)).email == email


@pytest.mark.asyncio
@pytest.mark.plan("scale")
@pytest.mark.parametrize("shape", ["path", "root"])
async def test_scim_patch_cannot_rename_onto_a_reserved_address(realdb, scim_member, shape):
    org = await _org_a(realdb)
    user_id, email = scim_member
    op = (
        SCIMPatchOp(op="replace", path="userName", value=_reserved())
        if shape == "path"
        else SCIMPatchOp(op="replace", path="", value={"userName": _reserved()})
    )
    async with realdb.control_sessionmaker()() as s:
        with pytest.raises(HTTPException) as exc:
            await patch_user(user_id, SCIMPatchRequest(Operations=[op]), _REQUEST, org, s)
        await s.rollback()
    _assert_scim_invalid(exc.value)
    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(User, user_id)).email == email
