# ruff: noqa: F811 -- shared fixtures imported from the two-workspace privacy tests
"""Names beside a workspace's records are its own members' (#614 Phase 5,
``docs/decisions.md`` §734).

``services/member_names.member_names`` is the one place a tenant-facing
response turns an account id into a name. It answers only for an account
holding a membership in the asking workspace. What that closes: workspace
``a`` erases a person ``b`` also uses, the membership in ``a`` goes, the
account lives on for ``b``, and ``a``'s audit trail must stop printing the
person's live name and address beside its old rows.

Every assertion reads rendered output for the person's name and address, in
each surface that names an actor: the auditor export (JSON and CSV), the
per-invoice trail, the operational audit log, and the cached audit summary.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from app.models.invoice import Invoice
from app.models.membership import Membership
from app.models.user import User
from app.models.workflow import AuditLog
from app.services.member_names import (
    MemberName,
    former_member_addresses,
    is_erased_account,
    member_names,
)
from tests.test_membership_sessions import session_redis  # noqa: F401
from tests.test_privacy_two_workspaces import (  # noqa: F401
    _erase_in,
    bookkeeper,
    sole_twin,
)

pytestmark = pytest.mark.asyncio

NAME = "Bea Bookkeeper"


async def _approve_row(realdb, key: str, f: dict) -> uuid.UUID:
    """An ``invoice.approved`` row by the person on the invoice's own trail,
    so the per-invoice surfaces and the summary name them. Returns the
    invoice id."""
    invoice_id = f[f"rows_{key}"]["invoice"]
    async with realdb.sessionmaker(key)() as s:
        invoice = await s.get(Invoice, invoice_id)
        s.add(
            AuditLog(
                correlation_id=invoice.correlation_id,
                organization_id=realdb.info(key).org_id,
                actor_id=f["user_id"],
                action="invoice.approved",
                entity_type="invoice",
                entity_id=invoice_id,
                details={"to_status": "approved"},
            )
        )
        await s.commit()
    return invoice_id


async def _surfaces(realdb, key: str, invoice_id: uuid.UUID) -> dict[str, str]:
    """Every tenant-facing rendering that names an audit actor, as text."""
    out: dict[str, str] = {}
    async with realdb.client(key=key, role="admin") as c:
        for name, path in (
            ("export_json", f"/api/audit/export?invoice_id={invoice_id}&format=json"),
            ("export_csv", f"/api/audit/export?invoice_id={invoice_id}&format=csv"),
            ("export_range", "/api/audit/export?start=2000-01-01&end=2100-01-01&format=json"),
            ("invoice_trail", f"/api/audit/invoice/{invoice_id}"),
            ("audit_log", f"/api/invoices/{invoice_id}/audit-log"),
            ("summary", f"/api/invoices/{invoice_id}/summary"),
        ):
            resp = await c.get(path)
            assert resp.status_code == 200, (name, resp.text)
            out[name] = resp.text
    return out


async def test_the_resolver_answers_only_for_members_of_the_asking_workspace(realdb, bookkeeper):
    f = bookkeeper
    a, b = realdb.info("a"), realdb.info("b")
    only_b = b.users["ap_manager"]
    async with realdb.control_sessionmaker()() as s:
        in_a = await member_names(s, a.org_id, [f["user_id"], only_b, None, uuid.uuid4()])
        in_b = await member_names(s, b.org_id, [f["user_id"], only_b])
        # An ended membership still resolves: the member did what the rows say.
        membership = await s.get(Membership, f["membership_a"])
        membership.is_active = False
        await s.flush()
        ended = await member_names(s, a.org_id, [f["user_id"]])
        await s.rollback()
    assert in_a == {f["user_id"]: MemberName(full_name=NAME, email=f["email"])}
    assert set(in_b) == {f["user_id"], only_b}
    assert ended == in_a


async def test_a_shared_person_erased_from_one_workspace_is_no_longer_named_there(
    realdb, bookkeeper, session_redis
):
    f = bookkeeper
    invoice_a = await _approve_row(realdb, "a", f)
    invoice_b = await _approve_row(realdb, "b", f)

    before = await _surfaces(realdb, "a", invoice_a)
    for name, text in before.items():
        assert NAME in text, name
    for name in ("export_json", "export_csv", "export_range", "invoice_trail"):
        assert f["email"] in before[name], name

    resp = await _erase_in(realdb, "a", f["email"])
    assert resp.status_code == 200, resp.text

    # a: the rows are all still there, by id, with no name and no address.
    after = await _surfaces(realdb, "a", invoice_a)
    for name, text in after.items():
        assert NAME not in text, name
        assert f["email"] not in text, name
    assert str(f["user_id"]) in after["invoice_trail"]
    assert "approved" in after["summary"]

    # b: untouched, the person is still its member and still named.
    in_b = await _surfaces(realdb, "b", invoice_b)
    for name in ("export_json", "export_csv", "invoice_trail", "audit_log", "summary"):
        assert NAME in in_b[name], name


async def test_the_cached_summary_does_not_outlive_the_name(realdb, bookkeeper, session_redis):
    """The summary text is cached on the invoice and names the approver. No
    audit row of the invoice's trail changes when the person is erased, so
    the cache is also keyed on the names it would print."""
    f = bookkeeper
    invoice_id = await _approve_row(realdb, "a", f)
    async with realdb.client(key="a", role="admin") as c:
        first = (await c.get(f"/api/invoices/{invoice_id}/summary")).json()
        again = (await c.get(f"/api/invoices/{invoice_id}/summary")).json()
    assert NAME in first["text"]
    assert again["generated_at"] == first["generated_at"]

    assert (await _erase_in(realdb, "a", f["email"])).status_code == 200

    async with realdb.client(key="a", role="admin") as c:
        third = (await c.get(f"/api/invoices/{invoice_id}/summary")).json()
    assert third["generated_at"] != first["generated_at"]
    assert NAME not in third["text"]
    async with realdb.sessionmaker("a")() as s:
        cached = (await s.get(Invoice, invoice_id)).meta["audit_summary"]
    assert NAME not in cached["text"]
    assert set(cached["source_fingerprint"]) == {"count", "last_at", "actors"}


async def _pdf_text(realdb, key: str, invoice_id: uuid.UUID) -> str:
    import pymupdf

    async with realdb.client(key=key, role="admin") as c:
        resp = await c.get(f"/api/audit/export?invoice_id={invoice_id}&format=pdf")
        assert resp.status_code == 200, resp.text
    with pymupdf.open(stream=resp.content, filetype="pdf") as doc:
        # The table wraps a long address across lines.
        return "".join(page.get_text() for page in doc).replace("\n", "")


async def _remove(realdb, key: str, user_id: uuid.UUID) -> None:
    async with realdb.client(key=key, role="admin") as c:
        resp = await c.delete(f"/api/admin/users/{user_id}")
        assert resp.status_code in (200, 204), resp.text


async def test_a_removed_member_keeps_the_address_the_workspace_recorded(
    realdb, bookkeeper, session_redis
):
    """Removing (not erasing) a person deletes the membership, so the account
    no longer answers for them here. The auditor export (JSON, CSV, PDF) and
    the per-invoice trail then show the address this workspace's own removal
    row holds (decisions §763): "who approved this" keeps an answer.
    The name is in no row of the workspace's, so it is gone, and the
    operational log and the summary, which print names only, show neither."""
    f = bookkeeper
    invoice_id = await _approve_row(realdb, "a", f)
    await _remove(realdb, "a", f["user_id"])
    after = await _surfaces(realdb, "a", invoice_id)
    for name, text in after.items():
        assert NAME not in text, name
    for name in ("export_json", "export_csv", "invoice_trail"):
        assert f["email"] in after[name], name
    for name in ("audit_log", "summary"):
        assert f["email"] not in after[name], name
    pdf = await _pdf_text(realdb, "a", invoice_id)
    assert f["email"] in pdf
    assert NAME not in pdf
    acted = [
        entry
        for entry in json.loads(after["export_range"])
        if entry["actor_id"] == str(f["user_id"])
    ]
    assert acted
    for entry in acted:
        assert entry["actor_name"] is None and entry["actor_email"] == f["email"], entry
    for entry in json.loads(after["invoice_trail"]):
        if entry["actor_id"] == str(f["user_id"]):
            assert entry["actor_name"] is None and entry["actor_email"] == f["email"], entry


async def test_the_recorded_address_is_the_workspaces_own_not_the_accounts(
    realdb, bookkeeper, session_redis
):
    """What a former member's rows show is read from this workspace's removal
    row alone: a later change to the account, made where the person still
    works, reaches nothing here."""
    f = bookkeeper
    invoice_id = await _approve_row(realdb, "a", f)
    await _remove(realdb, "a", f["user_id"])
    async with realdb.control_sessionmaker()() as s:
        user = await s.get(User, f["user_id"])
        user.email = f"moved-{uuid.uuid4().hex[:8]}@elsewhere.example"
        user.full_name = "Renamed Elsewhere"
        moved = user.email
        await s.commit()
    try:
        after = await _surfaces(realdb, "a", invoice_id)
    finally:
        async with realdb.control_sessionmaker()() as s:
            user = await s.get(User, f["user_id"])
            user.email = f["email"]
            user.full_name = NAME
            await s.commit()
    for name, text in after.items():
        assert moved not in text, name
        assert "Renamed Elsewhere" not in text, name
    assert f["email"] in after["export_json"]


async def test_a_former_member_the_workspace_then_erases_is_unnamed_again(
    realdb, bookkeeper, session_redis
):
    """An erased person is named beside no record (§734), the removal row's
    address included: erasing a former member by account id takes the
    address back off every rendering."""
    f = bookkeeper
    invoice_id = await _approve_row(realdb, "a", f)
    await _remove(realdb, "a", f["user_id"])
    assert f["email"] in (await _surfaces(realdb, "a", invoice_id))["export_json"]
    assert (await _erase_in(realdb, "a", str(f["user_id"]))).status_code == 200
    after = await _surfaces(realdb, "a", invoice_id)
    for name in ("export_json", "export_csv", "invoice_trail", "audit_log", "summary"):
        assert NAME not in after[name], name
        assert f["email"] not in after[name], name
    assert f["email"] not in await _pdf_text(realdb, "a", invoice_id)
    assert await _former(realdb, "a", f) == {}


async def _removal_row(realdb, key: str, f: dict, action: str = "user.deleted") -> None:
    """A removal row for the person as an earlier removal or leave wrote it."""
    async with realdb.sessionmaker(key)() as s:
        s.add(
            AuditLog(
                correlation_id=uuid.uuid4(),
                organization_id=realdb.info(key).org_id,
                actor_id=f["user_id"],
                action=action,
                entity_type="auth",
                entity_id=f["user_id"],
                details={"email": "old-" + f["email"], "role_names": []},
            )
        )
        await s.commit()


async def _former(realdb, key: str, f: dict) -> dict:
    async with realdb.sessionmaker(key)() as s, realdb.control_sessionmaker()() as control:
        return await former_member_addresses(
            s, control, realdb.info(key).org_id, [f["user_id"], None]
        )


async def test_a_current_member_is_never_answered_from_an_old_removal_row(
    realdb, bookkeeper, session_redis
):
    """Someone removed once and added again is a member: their rows show the
    account's name and address, not what the old removal row recorded."""
    f = bookkeeper
    invoice_id = await _approve_row(realdb, "a", f)
    assert await _former(realdb, "a", f) == {}
    await _removal_row(realdb, "a", f)
    after = await _surfaces(realdb, "a", invoice_id)
    for name in ("export_json", "export_csv", "invoice_trail"):
        assert f'"actor_email":"old-{f["email"]}"' not in after[name].replace(" ", ""), name
    acted = [
        entry
        for entry in json.loads(after["export_json"])
        if entry["actor_id"] == str(f["user_id"]) and entry["action"] == "invoice.approved"
    ]
    assert acted and all(
        entry["actor_name"] == NAME and entry["actor_email"] == f["email"] for entry in acted
    )


async def test_someone_who_left_is_answered_from_the_leave_row(realdb, bookkeeper, session_redis):
    """Leaving writes ``user.left_workspace`` with the address, as a removal
    writes ``user.deleted``; the latest of either is the one read."""
    f = bookkeeper
    await _removal_row(realdb, "a", f, "user.left_workspace")
    assert await _former(realdb, "a", f) == {f["user_id"]: "old-" + f["email"]}


async def test_only_an_erasure_carried_out_unnames_a_former_member(
    realdb, bookkeeper, session_redis
):
    """A request still waiting on open records erased nothing, so the address
    stays; a completed one, or the row the workspace is sent when the person
    deletes their own account, takes it off."""
    from app.models.data_subject_request import (
        REQUEST_ERASURE,
        STATUS_COMPLETED,
        STATUS_DEFERRED,
        SUBJECT_USER,
        DataSubjectRequest,
    )

    f = bookkeeper
    org_id = realdb.info("a").org_id
    await _removal_row(realdb, "a", f)

    async def request(status: str) -> uuid.UUID:
        async with realdb.sessionmaker("a")() as s:
            row = DataSubjectRequest(
                id=uuid.uuid4(),
                organization_id=org_id,
                request_type=REQUEST_ERASURE,
                subject_type=SUBJECT_USER,
                subject_id=f["user_id"],
                status=status,
                fields_redacted=0,
            )
            s.add(row)
            await s.commit()
            return row.id

    async def drop(model, row_id) -> None:
        async with realdb.sessionmaker("a")() as s:
            await s.delete(await s.get(model, row_id))
            await s.commit()

    deferred = await request(STATUS_DEFERRED)
    assert await _former(realdb, "a", f) == {f["user_id"]: "old-" + f["email"]}
    completed = await request(STATUS_COMPLETED)
    assert await _former(realdb, "a", f) == {}
    await drop(DataSubjectRequest, completed)
    await drop(DataSubjectRequest, deferred)
    assert await _former(realdb, "a", f) != {}

    async with realdb.sessionmaker("a")() as s:
        marker = AuditLog(
            correlation_id=uuid.uuid4(),
            organization_id=org_id,
            actor_id=f["user_id"],
            action="auth.account.erased",
            entity_type="auth",
            entity_id=f["user_id"],
            details={"requested_by_subject": True},
        )
        s.add(marker)
        await s.commit()
    assert await _former(realdb, "a", f) == {}


async def test_an_erased_sole_member_is_not_named_either(realdb, sole_twin, session_redis):
    """The other branch: the account itself is tombstoned and keeps its
    membership. The resolver leaves it out, so the trail renders no name and
    no tombstone label, exactly as it does for a shared person erased out of
    this workspace."""
    f = sole_twin
    invoice_id = await _approve_row(realdb, "a", f)
    assert (await _erase_in(realdb, "a", f["email"])).status_code == 200
    async with realdb.control_sessionmaker()() as s:
        # The membership the resolver would otherwise answer from is there.
        held = (
            await s.execute(
                select(Membership.id).where(
                    Membership.user_id == f["user_id"],
                    Membership.organization_id == realdb.info("a").org_id,
                )
            )
        ).all()
        found = await member_names(s, realdb.info("a").org_id, [f["user_id"]])
    assert len(held) == 1
    assert found == {}
    after = await _surfaces(realdb, "a", invoice_id)
    for name, text in after.items():
        assert NAME not in text, name
        assert f["email"] not in text, name
        assert "[redacted]" not in text, name
        assert "redacted.invalid" not in text, name


async def test_erased_sole_and_erased_shared_actors_render_the_same(
    realdb, bookkeeper, sole_twin, session_redis
):
    """An admin reading the trail cannot tell which erased person also works
    elsewhere: both actors' rows carry the id and the same empty name and
    address, in every rendering that names an actor."""
    invoices = {}
    for label, f in (("shared", bookkeeper), ("sole", sole_twin)):
        invoices[label] = await _approve_row(realdb, "a", f)
        assert (await _erase_in(realdb, "a", f["email"])).status_code == 200

    actor_fields = {}
    for label, f in (("shared", bookkeeper), ("sole", sole_twin)):
        after = await _surfaces(realdb, "a", invoices[label])
        rows = [
            entry
            for entry in json.loads(after["export_json"])
            if entry["actor_id"] == str(f["user_id"])
        ]
        assert rows, label
        actor_fields[label] = {(entry["actor_name"], entry["actor_email"]) for entry in rows}
        for name, text in after.items():
            assert "[redacted]" not in text, (label, name)
    assert actor_fields["shared"] == actor_fields["sole"] == {(None, None)}


async def test_a_live_member_with_a_tombstone_shaped_address_is_still_named(realdb, bookkeeper):
    """Erased means ``users.erased_at`` (§829). An address an admin or an
    IdP set does not unname someone who can still act."""
    f = bookkeeper
    async with realdb.control_sessionmaker()() as s:
        user = await s.get(User, f["user_id"])
        user.email = f"erased+{f['user_id']}@redacted.invalid"
        await s.flush()
        assert is_erased_account(user.email)
        found = await member_names(s, realdb.info("a").org_id, [f["user_id"]])
        await s.rollback()
    assert found[f["user_id"]].full_name == NAME


async def test_a_switched_off_member_with_a_tombstone_shaped_address_is_still_named(
    realdb, bookkeeper
):
    """The old rule's two marks without an erasure: before §829 the resolver
    took this for an erased account and dropped the name. Only
    ``erased_at`` does now, and setting it is what drops it."""
    f = bookkeeper
    org_id = realdb.info("a").org_id
    async with realdb.control_sessionmaker()() as s:
        user = await s.get(User, f["user_id"])
        user.email = f"erased+{f['user_id']}@redacted.invalid"
        user.is_active = False
        await s.flush()
        named = await member_names(s, org_id, [f["user_id"]])
        user.erased_at = datetime.now(UTC)
        await s.flush()
        unnamed = await member_names(s, org_id, [f["user_id"]])
        await s.rollback()
    assert named[f["user_id"]].full_name == NAME
    assert unnamed == {}


async def test_the_audit_row_set_is_unchanged_by_either_erasure(
    realdb, bookkeeper, sole_twin, session_redis
):
    """Neither branch removes or rewrites an audit row of the person."""
    for f in (bookkeeper, sole_twin):
        async with realdb.sessionmaker("a")() as s:
            before = set(
                (await s.execute(select(AuditLog.id).where(AuditLog.actor_id == f["user_id"])))
                .scalars()
                .all()
            )
        assert (await _erase_in(realdb, "a", f["email"])).status_code == 200
        async with realdb.sessionmaker("a")() as s:
            after = set(
                (await s.execute(select(AuditLog.id).where(AuditLog.actor_id == f["user_id"])))
                .scalars()
                .all()
            )
        assert before <= after
