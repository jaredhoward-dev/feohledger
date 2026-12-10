# ruff: noqa: F811 -- shared fixtures imported from the two-workspace privacy tests
"""Names beside a workspace's records are its own members' (#614 Phase 5,
``docs/decisions.md`` §NEW-G-1).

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

import pytest
from sqlalchemy import select

from app.models.invoice import Invoice
from app.models.membership import Membership
from app.models.user import User
from app.models.workflow import AuditLog
from app.services.member_names import MemberName, is_erased_account, member_names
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


async def test_a_removed_shared_member_reads_like_a_deleted_account(
    realdb, bookkeeper, session_redis
):
    """Removing (not erasing) a shared person deletes the membership too; the
    trail then shows what it always showed for a deleted sole account: the
    row, the id, no name."""
    f = bookkeeper
    invoice_id = await _approve_row(realdb, "a", f)
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.delete(f"/api/admin/users/{f['user_id']}")
        assert resp.status_code in (200, 204), resp.text
    after = await _surfaces(realdb, "a", invoice_id)
    for name in ("export_json", "export_csv", "invoice_trail", "audit_log", "summary"):
        assert NAME not in after[name], name
        assert f["email"] not in after[name], name
    # The whole range also holds the removal's own row, which records who was
    # removed as every removal does; no row names them as its ACTOR.
    for entry in json.loads(after["export_range"]):
        if entry["actor_id"] == str(f["user_id"]):
            assert entry["actor_name"] is None and entry["actor_email"] is None, entry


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
    """Erased means both marks (the address and the account switched off,
    §NEW-G-5). An address an admin or an IdP set does not unname someone who
    can still act."""
    f = bookkeeper
    async with realdb.control_sessionmaker()() as s:
        user = await s.get(User, f["user_id"])
        user.email = f"erased+{f['user_id']}@redacted.invalid"
        await s.flush()
        assert is_erased_account(user.email)
        found = await member_names(s, realdb.info("a").org_id, [f["user_id"]])
        await s.rollback()
    assert found[f["user_id"]].full_name == NAME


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
