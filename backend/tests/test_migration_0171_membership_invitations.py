"""Migration 0171 against a real control plane: the table, its live-invitation
partial unique index and foreign keys, a re-run, the downgrade, and a no-op on
a tenant database (#614 Phase 3, decisions §703).

The realdb harness builds its control plane with ``create_all``, so the table
exists there without the revision ever running. This drops it, runs the
upgrade twice (idempotent DDL), checks what the upgrade built, downgrades,
and upgrades again, so later tests see the current schema. Whole-schema
equality with the model is ``test_schema_build_parity.py``'s job.
"""

from __future__ import annotations

import importlib.util
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from tests.test_migration_0169_memberships import _load as _load_revision
from tests.test_migration_0169_memberships import _revisions_after

REVISION = Path(__file__).resolve().parents[1] / "alembic/versions/0171_membership_invitations.py"

pytestmark = pytest.mark.asyncio


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0171", REVISION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _run(engine, fn) -> None:
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    async with engine.begin() as conn:

        def _do(sync_conn):
            with Operations.context(MigrationContext.configure(sync_conn)):
                fn()

        await conn.run_sync(_do)


async def _exists(engine) -> bool:
    async with engine.connect() as conn:
        return (
            await conn.execute(text("SELECT to_regclass('public.membership_invitations')"))
        ).scalar() is not None


async def _owners(engine) -> dict:
    async with engine.connect() as conn:
        return dict(
            (await conn.execute(text("SELECT id, owner_membership_id FROM organizations"))).all()
        )


async def _restore_owners(engine, owners: dict) -> None:
    """The backfill gives the harness workspaces an owner; the rest of the run
    expects what they had (none), so put each value back."""
    async with engine.begin() as conn:
        for org_id, owner in owners.items():
            await conn.execute(
                text("UPDATE organizations SET owner_membership_id = :o WHERE id = :id"),
                {"o": owner, "id": org_id},
            )


async def _bring_forward(engine) -> None:
    """Run every later revision (each idempotent, and gated to its own kind of
    database): a downgrade here drops the table with the columns they added,
    which the rest of the shard, through the models, still reads."""
    for later in _revisions_after(REVISION):
        await _run(engine, _load_revision(later).upgrade)


async def test_0171_builds_the_table_its_index_and_keys_and_downgrades(realdb):
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    owners = await _owners(engine)
    try:
        await _run(engine, mig.downgrade)
        assert not await _exists(engine)
        await _run(engine, mig.upgrade)
        await _run(engine, mig.upgrade)  # idempotent
        assert await _exists(engine)

        async with engine.connect() as conn:
            index = (
                await conn.execute(
                    text(
                        "SELECT indexdef FROM pg_indexes "
                        "WHERE indexname = 'uq_membership_invitations_live'"
                    )
                )
            ).scalar_one()
            fks = dict(
                (
                    await conn.execute(
                        text(
                            "SELECT conname, confdeltype::text FROM pg_constraint "
                            "WHERE conrelid = 'membership_invitations'::regclass "
                            "AND contype = 'f'"
                        )
                    )
                ).all()
            )
        assert "UNIQUE" in index and "lower((email)::text)" in index
        assert "accepted_at IS NULL" in index and "revoked_at IS NULL" in index
        # c = cascade, n = set null.
        assert fks == {
            "membership_invitations_organization_id_fkey": "c",
            "membership_invitations_partner_org_id_fkey": "n",
            "membership_invitations_invited_by_id_fkey": "n",
            "membership_invitations_accepted_user_id_fkey": "n",
            "membership_invitations_roles_set_by_id_fkey": "n",
            "membership_invitations_invited_user_id_fkey": "c",
        }

        # The partial index: one LIVE invitation per address per workspace,
        # whatever the case; a settled one does not block a new one.
        org_id = realdb.info("a").org_id
        row = (
            "INSERT INTO membership_invitations (id, organization_id, email, full_name, "
            "token_hash, via, expires_at, revoked_at) VALUES "
            "(:id, :org, :email, 'X', :hash, 'admin', :exp, :revoked)"
        )
        exp = datetime.now(UTC) + timedelta(hours=1)
        async with engine.begin() as conn:
            await conn.execute(
                text(row),
                {
                    "id": uuid.uuid4(),
                    "org": org_id,
                    "email": "dup@example.test",
                    "hash": uuid.uuid4().hex,
                    "exp": exp,
                    "revoked": datetime.now(UTC),
                },
            )
            await conn.execute(
                text(row),
                {
                    "id": uuid.uuid4(),
                    "org": org_id,
                    "email": "dup@example.test",
                    "hash": uuid.uuid4().hex,
                    "exp": exp,
                    "revoked": None,
                },
            )
        with pytest.raises(IntegrityError):
            async with engine.begin() as conn:
                await conn.execute(
                    text(row),
                    {
                        "id": uuid.uuid4(),
                        "org": org_id,
                        "email": "DUP@example.test",
                        "hash": uuid.uuid4().hex,
                        "exp": exp,
                        "revoked": None,
                    },
                )

        await _run(engine, mig.downgrade)
        assert not await _exists(engine)
    finally:
        await _run(engine, mig.upgrade)
        await _bring_forward(engine)
        await _restore_owners(engine, owners)
        await engine.dispose()


async def test_0171_backfills_each_workspace_owner_to_its_earliest_active_admin(realdb):
    """The owner model (§703): each workspace's owner is the membership of
    its earliest-created active admin (active membership, active account,
    the system admin role); a workspace with none stays NULL; a re-run keeps
    what is set."""
    mig = _load()
    a, b = realdb.info("a"), realdb.info("b")
    engine = create_async_engine(realdb.control_db_url())
    owners = await _owners(engine)

    async def _membership_of(conn, user_id, org_id):
        return (
            await conn.execute(
                text("SELECT id FROM memberships WHERE user_id = :u AND organization_id = :o"),
                {"u": user_id, "o": org_id},
            )
        ).scalar_one()

    second_admin = uuid.uuid4()
    second_membership = uuid.uuid4()
    try:
        async with engine.begin() as conn:
            a_admin = await _membership_of(conn, a.users["admin"], a.org_id)
            b_admin = await _membership_of(conn, b.users["admin"], b.org_id)
            admin_role = (
                await conn.execute(
                    text("SELECT id FROM roles WHERE name = 'admin' AND organization_id IS NULL")
                )
            ).scalar_one()
            # b's only admin deactivated: b has no active admin, so no owner.
            await conn.execute(
                text("UPDATE memberships SET is_active = false WHERE id = :m"), {"m": b_admin}
            )
        # A second, LATER admin of a: not the owner.
        from app.models.membership import Membership
        from app.models.user import User, UserRole

        async with realdb.control_sessionmaker()() as s:
            s.add(
                User(
                    id=second_admin,
                    email=f"later-{second_admin.hex[:8]}@example.test",
                    full_name="Later",
                    is_active=True,
                    organization_id=a.org_id,
                )
            )
            await s.flush()
            s.add(
                Membership(
                    id=second_membership,
                    user_id=second_admin,
                    organization_id=a.org_id,
                    created_at=datetime.now(UTC) + timedelta(days=1),
                    accepted_at=datetime.now(UTC),
                )
            )
            await s.flush()
            s.add(UserRole(membership_id=second_membership, role_id=admin_role))
            await s.commit()
        await _run(engine, mig.downgrade)
        await _run(engine, mig.upgrade)
        after = await _owners(engine)
        assert after[a.org_id] == a_admin
        assert after[b.org_id] is None
        # Idempotent, and a set owner is kept.
        async with engine.begin() as conn:
            await conn.execute(
                text("UPDATE organizations SET owner_membership_id = :m WHERE id = :o"),
                {"m": second_membership, "o": a.org_id},
            )
        await _run(engine, mig.upgrade)
        assert (await _owners(engine))[a.org_id] == second_membership
    finally:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE memberships SET is_active = true "
                    "WHERE user_id = :u AND organization_id = :o"
                ),
                {"u": b.users["admin"], "o": b.org_id},
            )
            await conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": second_admin})
        await _bring_forward(engine)
        await _restore_owners(engine, owners)
        await engine.dispose()


async def test_0171_leaves_a_partner_created_workspace_without_an_owner(realdb):
    """A workspace a partner created (``provisioned_by_org_id`` set) gets no
    owner from the backfill: its first admin is whoever the partner chose,
    so the operator reviews it (§703, owner backfill). A workspace nobody
    provisioned beside it still gets its earliest admin."""
    mig = _load()
    a, b = realdb.info("a"), realdb.info("b")
    engine = create_async_engine(realdb.control_db_url())
    owners = await _owners(engine)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text("UPDATE organizations SET provisioned_by_org_id = :p WHERE id = :o"),
                {"p": a.org_id, "o": b.org_id},
            )
            a_admin = (
                await conn.execute(
                    text("SELECT id FROM memberships WHERE user_id = :u AND organization_id = :o"),
                    {"u": a.users["admin"], "o": a.org_id},
                )
            ).scalar_one()
        await _run(engine, mig.downgrade)
        await _run(engine, mig.upgrade)
        after = await _owners(engine)
        assert after[b.org_id] is None
        assert after[a.org_id] == a_admin
    finally:
        async with engine.begin() as conn:
            await conn.execute(
                text("UPDATE organizations SET provisioned_by_org_id = NULL WHERE id = :o"),
                {"o": b.org_id},
            )
        await _bring_forward(engine)
        await _restore_owners(engine, owners)
        await engine.dispose()


async def test_0171_is_a_no_op_on_a_tenant(realdb):
    from app.database import _make_tenant_url

    mig = _load()
    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        await _run(engine, mig.upgrade)
        assert not await _exists(engine)
        await _run(engine, mig.downgrade)
    finally:
        await engine.dispose()
