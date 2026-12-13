# ruff: noqa: F811 -- shared fixtures imported from the membership session tests
"""Access reviews, the last-admin guard and the segregation-of-duties sets
are keyed per workspace (#614 Phase 5, ``docs/decisions.md`` §736).

One account holding roles in two workspaces must not combine them:

* the access review and the roster of a workspace show the roles held THERE;
* a workspace's last admin is counted by membership there: being an admin of
  another workspace neither keeps this one administered nor lets its last
  admin be taken away;
* the segregation-of-duties sets (``uploaded_by_id``,
  ``segregation_actor_ids``) are rows of ONE workspace's database compared
  with the acting account's id. Having uploaded in another workspace neither
  refuses nor permits an approval here, and leaving and re-joining a
  workspace does not shed what the account did in it: the id is the
  account's, not the membership's.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from decimal import Decimal

import pytest
from sqlalchemy import delete, select, update

from app.api.deps import create_access_token
from app.models.entity import Entity
from app.models.exception import Exception as APException
from app.models.invoice import Invoice, InvoiceStatus
from app.models.membership import Membership
from app.models.procurement import GR_SOURCE_MANUAL, GoodsReceipt, PurchaseOrder
from app.models.quality_inspection import INSPECTION_SOURCE_MANUAL, QualityInspection
from app.models.user import Role, UserRole
from app.services.admin_lockout import (
    LastAdminLockout,
    guard_against_last_admin_lockout,
    org_has_active_admin_outside,
    role_names_for,
)
from app.services.approval_chain import (
    APPROVAL_SEGREGATION,
    APPROVAL_SEGREGATION_INSPECTOR,
    APPROVAL_SEGREGATION_RECEIVER,
)
from app.services.exception_lifecycle import REFUSAL_APPROVER, REFUSAL_RAISER
from app.utils.dates import utc_today
from tests._two_workspace import two_workspace_account
from tests.test_membership_sessions import (  # noqa: F401
    _client_with,
    session_redis,
    two_workspace_clerk,
)

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def account(realdb):
    """``a``'s admin, also an ``ap_clerk`` in ``b``."""
    async with two_workspace_account(realdb) as acct:
        yield acct


async def _role_id(session, name: str) -> uuid.UUID:
    return (
        await session.execute(
            select(Role.id).where(Role.name == name, Role.organization_id.is_(None))
        )
    ).scalar_one()


@asynccontextmanager
async def _roles_in(realdb, membership_id: uuid.UUID, names: list[str]):
    """Give one membership exactly ``names`` for the block, then its own back."""
    async with realdb.control_sessionmaker()() as s:
        before = (
            (
                await s.execute(
                    select(UserRole.role_id).where(UserRole.membership_id == membership_id)
                )
            )
            .scalars()
            .all()
        )
        await s.execute(delete(UserRole).where(UserRole.membership_id == membership_id))
        for name in names:
            s.add(UserRole(membership_id=membership_id, role_id=await _role_id(s, name)))
        await s.commit()
    try:
        yield
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(delete(UserRole).where(UserRole.membership_id == membership_id))
            for role_id in before:
                s.add(UserRole(membership_id=membership_id, role_id=role_id))
            await s.commit()


async def _membership_id(realdb, key: str, role: str) -> uuid.UUID:
    info = realdb.info(key)
    async with realdb.control_sessionmaker()() as s:
        return (
            await s.execute(
                select(Membership.id).where(
                    Membership.user_id == info.users[role],
                    Membership.organization_id == info.org_id,
                )
            )
        ).scalar_one()


# ---------------------------------------------------------------------------
# Access review and roster
# ---------------------------------------------------------------------------


async def test_each_workspaces_review_and_roster_show_the_roles_held_there(realdb, account):
    uid = str(account.user_id)
    async with _client_with(realdb, "a", account.token_a) as c:
        review_a = (await c.get("/api/access-reviews")).json()
        roster_a = (await c.get("/api/admin/users", params={"limit": 200})).json()
    async with _client_with(realdb, "b", account.token_b_admin) as c:
        review_b = (await c.get("/api/access-reviews")).json()
        roster_b = (await c.get("/api/admin/users", params={"limit": 200})).json()

    def _review_row(body):
        return next((r for r in body["users"] if r["user_id"] == uid), None)

    def _roster_row(body):
        return next(r for r in body["items"] if r["id"] == uid)

    # a: an elevated member, reviewed as an admin.
    assert _review_row(review_a)["roles"] == ["admin"]
    assert [r["name"] for r in _roster_row(roster_a)["roles"]] == ["admin"]
    # b: a clerk. Not elevated there, so not in b's review at all; b's
    # roster lists the clerk role only.
    assert _review_row(review_b) is None
    assert [r["name"] for r in _roster_row(roster_b)["roles"]] == ["ap_clerk"]

    # Promoted in b to a reviewed role: b reviews what b granted, a still
    # what a granted.
    async with _roles_in(realdb, account.membership_b, ["ap_manager"]):
        async with _client_with(realdb, "b", account.token_b_admin) as c:
            assert _review_row((await c.get("/api/access-reviews")).json())["roles"] == [
                "ap_manager"
            ]
        async with _client_with(realdb, "a", account.token_a) as c:
            assert _review_row((await c.get("/api/access-reviews")).json())["roles"] == ["admin"]


# ---------------------------------------------------------------------------
# The last-admin guard
# ---------------------------------------------------------------------------


async def test_an_admin_of_another_workspace_does_not_keep_this_one_administered(realdb, account):
    """The shared account is an admin in a and a clerk in b. b's only admin
    cannot be demoted or switched off: the clerk's admin grant in a is not an
    admin of b."""
    b = realdb.info("b")
    b_admin = b.users["admin"]
    async with realdb.control_sessionmaker()() as s:
        assert not await org_has_active_admin_outside(s, b.org_id, excluded_user_ids=[b_admin])
        assert await role_names_for(s, account.user_id, b.org_id) == ["ap_clerk"]
        assert await role_names_for(s, account.user_id, realdb.info("a").org_id) == ["admin"]
    async with _client_with(realdb, "b", account.token_b_admin) as c:
        demote = await c.patch(f"/api/admin/users/{b_admin}", json={"role_names": ["ap_clerk"]})
        switch_off = await c.patch(f"/api/admin/users/{b_admin}", json={"is_active": False})
    for resp in (demote, switch_off):
        assert resp.status_code == 409, resp.text
        assert "last active admin" in resp.text
    async with realdb.control_sessionmaker()() as s:
        assert await role_names_for(s, b_admin, b.org_id) == ["admin"]


async def test_the_last_admin_of_one_workspace_stays_though_they_administer_another(
    realdb, account, session_redis
):
    """The shared account made b's ONLY admin (b's own admin demoted): taking
    its admin role in b away, by any path that can, is refused about b alone,
    though the same account still administers a."""
    a, b = realdb.info("a"), realdb.info("b")
    b_admin_membership = await _membership_id(realdb, "b", "admin")
    async with (
        _roles_in(realdb, account.membership_b, ["admin"]),
        _roles_in(realdb, b_admin_membership, ["ap_clerk"]),
    ):
        async with realdb.control_sessionmaker()() as s:
            # b counts its own admins: with the shared account excluded, none.
            assert not await org_has_active_admin_outside(
                s, b.org_id, excluded_user_ids=[account.user_id]
            )
            # Every removal path asks this one guard with the workspace it
            # acts in (role change, deactivation, delete, leave, SCIM,
            # erasure): each of those shapes is refused for b.
            for new_active, new_roles in ((True, ["ap_clerk"]), (False, ["admin"]), (False, [])):
                with pytest.raises(LastAdminLockout):
                    await guard_against_last_admin_lockout(
                        s,
                        org_id=b.org_id,
                        target_id=account.user_id,
                        was_active=True,
                        previous_role_names=["admin"],
                        new_is_active=new_active,
                        new_role_names=new_roles,
                    )
                await s.rollback()
            # The same question of a, where it is also the only admin, is a's
            # own: answered from a's memberships.
            assert not await org_has_active_admin_outside(
                s, a.org_id, excluded_user_ids=[account.user_id]
            )

        # Over HTTP, acting in b as b's (now only) admin.
        token_b = create_access_token(account.user_id, b.org_id, account.membership_b)
        async with _client_with(realdb, "b", token_b) as c:
            demote = await c.patch(
                f"/api/admin/users/{account.user_id}", json={"role_names": ["ap_clerk"]}
            )
            assert demote.status_code == 409, demote.text
            assert "last active admin" in demote.text
            erase = await c.post(
                "/api/privacy/erasure",
                json={"subject_type": "user", "identifier": account.email, "confirm": True},
            )
            assert erase.status_code == 409, erase.text
            assert erase.json()["detail"]["code"] == "erasure_last_admin"
        async with realdb.control_sessionmaker()() as s:
            assert await role_names_for(s, account.user_id, b.org_id) == ["admin"]
            assert await role_names_for(s, account.user_id, a.org_id) == ["admin"]


# ---------------------------------------------------------------------------
# Segregation of duties
# ---------------------------------------------------------------------------


async def _invoice(realdb, key: str, *, invoice_id: uuid.UUID, uploaded_by, actors=None) -> None:
    async with realdb.sessionmaker(key)() as s:
        entity_id = (await s.execute(select(Entity.id).where(Entity.is_default))).scalar_one()
        s.add(
            Invoice(
                id=invoice_id,
                invoice_number=f"SOD614-{uuid.uuid4().hex[:8]}",
                vendor_name="Two Workspace Supplies",
                amount=Decimal("614.00"),
                currency="USD",
                status=InvoiceStatus.ready_for_review,
                uploaded_by_id=uploaded_by,
                segregation_actor_ids=actors,
                organization_id=realdb.info(key).org_id,
                entity_id=entity_id,
            )
        )
        await s.commit()


async def _approve(realdb, key: str, token: str, invoice_id: uuid.UUID):
    async with _client_with(realdb, key, token) as c:
        return await c.post(f"/api/invoices/{invoice_id}/approve", json={})


async def _status(realdb, key: str, invoice_id: uuid.UUID) -> InvoiceStatus:
    async with realdb.sessionmaker(key)() as s:
        return (await s.get(Invoice, invoice_id)).status


async def test_what_an_account_did_in_one_workspace_decides_nothing_in_the_other(
    realdb, two_workspace_clerk
):
    """The account is a clerk in a and an admin (an approver) in b. The same
    invoice id exists in both databases, the adversarial case."""
    f = two_workspace_clerk
    uid = f["user_id"]
    token_b = create_access_token(uid, f["b"].org_id, f["membership_b"])
    stranger = uuid.uuid4()

    # Uploaded by the account in a, by someone else in b: b's approval is
    # b's row's business, and is allowed.
    free = uuid.uuid4()
    await _invoice(realdb, "a", invoice_id=free, uploaded_by=uid, actors=[str(uid)])
    await _invoice(realdb, "b", invoice_id=free, uploaded_by=stranger)
    resp = await _approve(realdb, "b", token_b, free)
    assert resp.status_code == 200, resp.text
    assert await _status(realdb, "b", free) != InvoiceStatus.ready_for_review
    # a's row was not approved by b's act.
    assert await _status(realdb, "a", free) == InvoiceStatus.ready_for_review

    # The other way: uploaded by the account in b, by someone else in a. a's
    # clean row absolves nothing in b.
    for kind in ("uploader", "implicated"):
        held = uuid.uuid4()
        await _invoice(realdb, "a", invoice_id=held, uploaded_by=stranger)
        await _invoice(
            realdb,
            "b",
            invoice_id=held,
            uploaded_by=uid if kind == "uploader" else stranger,
            actors=[str(uid)] if kind == "implicated" else None,
        )
        resp = await _approve(realdb, "b", token_b, held)
        assert resp.status_code == 403, (kind, resp.text)
        assert resp.json()["detail"]["code"] == APPROVAL_SEGREGATION, kind
        assert await _status(realdb, "b", held) == InvoiceStatus.ready_for_review


async def test_leaving_and_rejoining_does_not_shed_what_the_account_did_here(
    realdb, two_workspace_clerk
):
    """Removed from b and added again: a NEW membership, the SAME account id,
    so the invoice it uploaded in b still refuses it as approver."""
    f = two_workspace_clerk
    uid = f["user_id"]
    b_org = f["b"].org_id
    own = uuid.uuid4()
    await _invoice(realdb, "b", invoice_id=own, uploaded_by=uid)

    rejoined = uuid.uuid4()
    async with realdb.control_sessionmaker()() as s:
        await s.execute(delete(UserRole).where(UserRole.membership_id == f["membership_b"]))
        await s.execute(delete(Membership).where(Membership.id == f["membership_b"]))
        await s.commit()
        s.add(Membership(id=rejoined, user_id=uid, organization_id=b_org))
        await s.flush()
        s.add(UserRole(membership_id=rejoined, role_id=await _role_id(s, "admin")))
        await s.commit()
    try:
        assert rejoined != f["membership_b"]
        # The old membership's session is dead; the new one acts.
        stale = await _approve(realdb, "b", create_access_token(uid, b_org, f["membership_b"]), own)
        assert stale.status_code == 401, stale.text
        resp = await _approve(realdb, "b", create_access_token(uid, b_org, rejoined), own)
        assert resp.status_code == 403, resp.text
        assert resp.json()["detail"]["code"] == APPROVAL_SEGREGATION
        assert await _status(realdb, "b", own) == InvoiceStatus.ready_for_review
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(delete(UserRole).where(UserRole.membership_id == rejoined))
            await s.execute(delete(Membership).where(Membership.id == rejoined))
            await s.execute(
                update(Membership).where(Membership.user_id == uid).values(is_active=True)
            )
            await s.commit()


# ---------------------------------------------------------------------------
# The receiver, inspector, approver and exception-raiser sets (§736)
# ---------------------------------------------------------------------------


async def _po_with(realdb, key: str, *, po_id: uuid.UUID, po_number: str, receiver, inspector):
    """In workspace ``key``: a PO (the SAME id and number in both databases)
    with a hand-entered receipt recorded by ``receiver`` and a hand-entered
    PO-level inspection recorded by ``inspector``."""
    async with realdb.sessionmaker(key)() as s:
        org_id = realdb.info(key).org_id
        entity_id = (await s.execute(select(Entity.id).where(Entity.is_default))).scalar_one()
        s.add(
            PurchaseOrder(
                id=po_id,
                po_number=po_number,
                total=Decimal("614.00"),
                currency="USD",
                status="open",
                organization_id=org_id,
                entity_id=entity_id,
            )
        )
        await s.flush()
        s.add(
            GoodsReceipt(
                gr_number=f"GR-{uuid.uuid4().hex[:8]}",
                po_id=po_id,
                received_date=utc_today(),
                source=GR_SOURCE_MANUAL,
                recorded_by_user_id=receiver,
                organization_id=org_id,
                entity_id=entity_id,
            )
        )
        s.add(
            QualityInspection(
                inspection_number=f"QI-{uuid.uuid4().hex[:8]}",
                po_id=po_id,
                result="pass",
                inspected_date=utc_today(),
                source=INSPECTION_SOURCE_MANUAL,
                recorded_by_user_id=inspector,
                organization_id=org_id,
                entity_id=entity_id,
            )
        )
        await s.commit()


async def _po_invoice(realdb, key: str, *, invoice_id: uuid.UUID, po_number: str) -> None:
    async with realdb.sessionmaker(key)() as s:
        entity_id = (await s.execute(select(Entity.id).where(Entity.is_default))).scalar_one()
        s.add(
            Invoice(
                id=invoice_id,
                invoice_number=f"SOD736-{uuid.uuid4().hex[:8]}",
                vendor_name="Two Workspace Supplies",
                amount=Decimal("614.00"),
                currency="USD",
                po_number=po_number,
                status=InvoiceStatus.ready_for_review,
                uploaded_by_id=uuid.uuid4(),
                organization_id=realdb.info(key).org_id,
                entity_id=entity_id,
            )
        )
        await s.commit()


@pytest.mark.parametrize(
    ("duty", "code"),
    [("receiver", APPROVAL_SEGREGATION_RECEIVER), ("inspector", APPROVAL_SEGREGATION_INSPECTOR)],
)
async def test_receiving_or_inspecting_in_one_workspace_decides_nothing_in_the_other(
    realdb, two_workspace_clerk, duty, code
):
    """The receiver and inspector sets are account ids on the workspace's own
    receipt and inspection rows. The same PO id, PO number and invoice id in
    both databases, the adversarial case."""
    f = two_workspace_clerk
    uid = f["user_id"]
    token_b = create_access_token(uid, f["b"].org_id, f["membership_b"])
    stranger = uuid.uuid4()

    def recorders(who):
        return {
            "receiver": who if duty == "receiver" else stranger,
            "inspector": who if duty == "inspector" else stranger,
        }

    # Recorded by the account in a, by someone else in b: b approves.
    po_id, number, free = uuid.uuid4(), f"PO-736-{uuid.uuid4().hex[:6]}", uuid.uuid4()
    await _po_with(realdb, "a", po_id=po_id, po_number=number, **recorders(uid))
    await _po_with(realdb, "b", po_id=po_id, po_number=number, **recorders(stranger))
    for key in ("a", "b"):
        await _po_invoice(realdb, key, invoice_id=free, po_number=number)
    resp = await _approve(realdb, "b", token_b, free)
    assert resp.status_code == 200, resp.text
    assert await _status(realdb, "a", free) == InvoiceStatus.ready_for_review

    # Recorded by the account in b, by someone else in a: a's clean rows
    # absolve nothing in b.
    po_id, number, held = uuid.uuid4(), f"PO-736-{uuid.uuid4().hex[:6]}", uuid.uuid4()
    await _po_with(realdb, "a", po_id=po_id, po_number=number, **recorders(stranger))
    await _po_with(realdb, "b", po_id=po_id, po_number=number, **recorders(uid))
    for key in ("a", "b"):
        await _po_invoice(realdb, key, invoice_id=held, po_number=number)
    resp = await _approve(realdb, "b", token_b, held)
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"]["code"] == code
    assert await _status(realdb, "b", held) == InvoiceStatus.ready_for_review


async def _flagged(
    realdb, key: str, *, invoice_id, exception_id, exception_type, approved_by, raised_by
) -> None:
    """An approved invoice and a payment-blocking exception on it, the SAME
    ids in both databases."""
    async with realdb.sessionmaker(key)() as s:
        org_id = realdb.info(key).org_id
        entity_id = (await s.execute(select(Entity.id).where(Entity.is_default))).scalar_one()
        s.add(
            Invoice(
                id=invoice_id,
                invoice_number=f"SOD736-{uuid.uuid4().hex[:8]}",
                vendor_name="Two Workspace Supplies",
                amount=Decimal("614.00"),
                currency="USD",
                status=InvoiceStatus.approved,
                uploaded_by_id=uuid.uuid4(),
                approved_by_user_id=approved_by,
                organization_id=org_id,
                entity_id=entity_id,
            )
        )
        await s.flush()
        s.add(
            APException(
                id=exception_id,
                invoice_id=invoice_id,
                exception_type=exception_type,
                status="open",
                raised_by_user_id=raised_by,
                organization_id=org_id,
                entity_id=entity_id,
            )
        )
        await s.commit()


async def _exception_status(realdb, key: str, exception_id) -> str:
    async with realdb.sessionmaker(key)() as s:
        return (await s.get(APException, exception_id)).status


@pytest.mark.parametrize(
    ("duty", "exception_type", "code"),
    [
        ("approver", "po_mismatch", REFUSAL_APPROVER),
        ("raiser", "fraud_flag", REFUSAL_RAISER),
    ],
)
async def test_approving_or_raising_in_one_workspace_decides_nothing_in_the_others_queue(
    realdb, two_workspace_clerk, duty, exception_type, code
):
    """Clearing a payment-blocking exception refuses its raiser and, on a
    ``po_mismatch``, the invoice's approver: account ids on the workspace's
    own rows, never another workspace's row with the same id."""
    f = two_workspace_clerk
    uid = f["user_id"]
    token_b = create_access_token(uid, f["b"].org_id, f["membership_b"])
    stranger = uuid.uuid4()

    def actors(who):
        return {
            "approved_by": who if duty == "approver" else stranger,
            "raised_by": who if duty == "raiser" else stranger,
        }

    async def resolve(exception_id):
        async with _client_with(realdb, "b", token_b) as c:
            return await c.post(
                f"/api/exceptions/{exception_id}/resolve",
                json={"resolution": "Checked with the supplier.", "action": "resolve"},
            )

    # The account's act is a's row: b's queue lets it clear b's.
    invoice_id, exception_id = uuid.uuid4(), uuid.uuid4()
    common = {"invoice_id": invoice_id, "exception_id": exception_id}
    await _flagged(realdb, "a", exception_type=exception_type, **common, **actors(uid))
    await _flagged(realdb, "b", exception_type=exception_type, **common, **actors(stranger))
    resp = await resolve(exception_id)
    assert resp.status_code == 200, resp.text
    assert await _exception_status(realdb, "b", exception_id) == "resolved"
    assert await _exception_status(realdb, "a", exception_id) == "open"

    # The account's act is b's row: a's clean row absolves nothing.
    invoice_id, exception_id = uuid.uuid4(), uuid.uuid4()
    common = {"invoice_id": invoice_id, "exception_id": exception_id}
    await _flagged(realdb, "a", exception_type=exception_type, **common, **actors(stranger))
    await _flagged(realdb, "b", exception_type=exception_type, **common, **actors(uid))
    resp = await resolve(exception_id)
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"]["code"] == code
    assert await _exception_status(realdb, "b", exception_id) == "open"
