"""Migration 0178 against a real control plane: notification preferences,
push devices and the out-of-office delegation are copied from the account
onto its membership(s) once, a re-run changes nothing, the downgrade refuses
to pick between workspaces that disagree, and a tenant database is untouched
(#614 Phase 5, decisions §NEW-B-1, §NEW-B-2, §NEW-B-4).

The harness builds its control plane with ``create_all`` (the 0178 shape), so
the test first steps back with the downgrade, plants the cases that matter in
the 0177 shape (the values on ``users``), and runs the upgrade forward.
"""

from __future__ import annotations

import importlib.util
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

REVISION = Path(__file__).resolve().parents[1] / "alembic/versions/0178_membership_preferences.py"

MOVED = {"notification_prefs", "device_tokens", "delegate_to_id", "delegate_until"}
PREFS = {"invoice_approved": {"email": False, "in_app": True}}
TOKENS = {"ios": {"token": "fid-0178", "updated_at": "2026-12-01T00:00:00+00:00"}}


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0178", REVISION)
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


async def _columns(engine, table: str) -> set[str]:
    async with engine.connect() as conn:
        return set(
            (
                await conn.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = :t"
                    ),
                    {"t": table},
                )
            )
            .scalars()
            .all()
        )


async def _plant_account(conn, org_ids, *, active=True, delegate=None, until=None) -> uuid.UUID:
    """An account in the 0177 shape (settings on ``users``) with a membership
    in each of ``org_ids``."""
    user_id = uuid.uuid4()
    await conn.execute(
        text(
            "INSERT INTO users (id, email, full_name, is_active, must_change_password, "
            "organization_id, notification_prefs, device_tokens, delegate_to_id, "
            "delegate_until, mfa_enabled, created_at, updated_at) VALUES (:id, :email, "
            "'Mig 0178', true, false, :org, CAST(:prefs AS jsonb), CAST(:tokens AS jsonb), "
            ":delegate, :until, false, now(), now())"
        ),
        {
            "id": user_id,
            "email": f"mig0178-{user_id.hex[:12]}@example.test",
            "org": org_ids[0],
            "prefs": json.dumps(PREFS),
            "tokens": json.dumps(TOKENS),
            "delegate": delegate,
            "until": until,
        },
    )
    for org_id in org_ids:
        await conn.execute(
            text(
                "INSERT INTO memberships (id, user_id, organization_id, is_active, accepted_at) "
                "VALUES (gen_random_uuid(), :id, :org, :active, now())"
            ),
            {"id": user_id, "org": org_id, "active": active},
        )
    return user_id


async def _memberships(conn, user_id) -> list:
    return (
        await conn.execute(
            text(
                "SELECT notification_prefs, device_tokens, delegate_to_id, delegate_until "
                "FROM memberships WHERE user_id = :id ORDER BY organization_id"
            ),
            {"id": user_id},
        )
    ).all()


@pytest.mark.asyncio
async def test_0178_copies_account_settings_onto_memberships_once_and_refuses_a_lossy_downgrade(
    realdb,
):
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    org_a, org_b = realdb.info("a").org_id, realdb.info("b").org_id
    delegate = realdb.info("a").users["ap_manager"]
    until = datetime.now(UTC) + timedelta(days=3)
    planted: list[uuid.UUID] = []
    try:
        await _run(engine, mig.downgrade)
        await _run(engine, mig.downgrade)  # idempotent
        assert not MOVED & await _columns(engine, "memberships")
        # Expand-only: the account columns were never dropped.
        assert MOVED <= await _columns(engine, "users")

        async with engine.begin() as conn:
            sole = await _plant_account(conn, [org_a], delegate=delegate, until=until)
            shared = await _plant_account(conn, [org_a, org_b], delegate=delegate, until=until)
            ended = await _plant_account(
                conn, [org_a], active=False, delegate=delegate, until=until
            )
            # One active membership and one ended: still two memberships, so
            # the conservative rule applies (no phone, no delegation copied).
            mixed = await _plant_account(conn, [org_a, org_b], delegate=delegate, until=until)
            await conn.execute(
                text(
                    "UPDATE memberships SET is_active = false "
                    "WHERE user_id = :id AND organization_id = :org"
                ),
                {"id": mixed, "org": org_b},
            )
            # A sole account whose delegate is no longer a member here: the
            # pointer was inert and is not carried over.
            orphan = await _plant_account(conn, [org_a], delegate=uuid.uuid4(), until=until)
            planted += [sole, shared, ended, mixed, orphan]

        await _run(engine, mig.upgrade)
        assert MOVED <= await _columns(engine, "memberships")
        assert MOVED <= await _columns(engine, "users")

        async with engine.connect() as conn:
            # One membership: everything the account had, unchanged.
            assert await _memberships(conn, sole) == [(PREFS, TOKENS, delegate, until)]
            # Two memberships: preferences on BOTH (what the person muted
            # stays muted everywhere). The phone on NEITHER: the account
            # column never said which workspace it is signed in to, and it
            # registers again at its next sign-in. The delegation on NEITHER:
            # a shared account's routed nowhere before (§698) and copying it
            # would wake it where the delegate was never chosen.
            assert await _memberships(conn, shared) == [(PREFS, {}, None, None)] * 2
            # An ended membership keeps its preferences for a reactivation,
            # and holds no device and no delegation.
            assert await _memberships(conn, ended) == [(PREFS, {}, None, None)]
            assert await _memberships(conn, mixed) == [(PREFS, {}, None, None)] * 2
            assert await _memberships(conn, orphan) == [(PREFS, TOKENS, None, None)]

        # A re-run copies nothing: what a person has since changed in one
        # workspace is not overwritten from the stale account column.
        changed = {"invoice_paid": {"email": False, "in_app": False}}
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE memberships SET notification_prefs = CAST(:p AS jsonb), "
                    "device_tokens = CAST(:t AS jsonb) "
                    "WHERE user_id = :id AND organization_id = :org"
                ),
                {"p": json.dumps(changed), "t": json.dumps(TOKENS), "id": shared, "org": org_b},
            )
        await _run(engine, mig.upgrade)
        async with engine.connect() as conn:
            rows = (
                await conn.execute(
                    text(
                        "SELECT organization_id, notification_prefs, device_tokens "
                        "FROM memberships WHERE user_id = :id"
                    ),
                    {"id": shared},
                )
            ).all()
        assert {r[0]: (r[1], r[2]) for r in rows} == {
            org_a: (PREFS, {}),
            org_b: (changed, TOKENS),
        }

        # The two workspaces now disagree, and `users` can hold one value:
        # the downgrade refuses rather than pick, and changes nothing.
        with pytest.raises(RuntimeError, match="different notification preferences"):
            await _run(engine, mig.downgrade)
        assert MOVED <= await _columns(engine, "memberships")

        # Once they agree again it goes back, carrying the membership values
        # to the account.
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE memberships SET notification_prefs = CAST(:p AS jsonb), "
                    "device_tokens = '{}' WHERE user_id = :id"
                ),
                {"p": json.dumps(changed), "id": shared},
            )
        await _run(engine, mig.downgrade)
        assert not MOVED & await _columns(engine, "memberships")
        async with engine.connect() as conn:
            assert (
                await conn.execute(
                    text("SELECT notification_prefs, device_tokens FROM users WHERE id = :id"),
                    {"id": shared},
                )
            ).one() == (changed, {})
            assert (
                await conn.execute(
                    text("SELECT delegate_to_id, delegate_until FROM users WHERE id = :id"),
                    {"id": sole},
                )
            ).one() == (delegate, until)
    finally:
        # Leave the control plane in the head shape for the rest of the run.
        await _run(engine, mig.upgrade)
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM users WHERE id = ANY(:ids)"), {"ids": planted})
        await engine.dispose()


@pytest.mark.asyncio
async def test_0178_is_a_no_op_on_a_tenant_database(realdb):
    """Control plane only: a tenant database has no ``organizations`` table, so
    neither direction touches it."""
    from app.database import _make_tenant_url

    mig = _load()
    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        async with engine.connect() as conn:
            before = (
                await conn.execute(
                    text(
                        "SELECT table_name, column_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' ORDER BY 1, 2"
                    )
                )
            ).all()
        await _run(engine, mig.upgrade)
        await _run(engine, mig.downgrade)
        async with engine.connect() as conn:
            after = (
                await conn.execute(
                    text(
                        "SELECT table_name, column_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' ORDER BY 1, 2"
                    )
                )
            ).all()
        assert before == after
    finally:
        await engine.dispose()
