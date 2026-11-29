"""Regression tests for ``scripts/rename_databases_to_feohledger.py``.

The script is the DB half of the FeohLedger rename runbook
(``docs/feohledger-rename-migration.md`` §2): rename the control-plane and
tenant databases AND rewrite ``organizations.db_name`` so the two can't drift.

These tests drive the real ``main()`` against scratch databases on the local
Postgres (skipped when unreachable, mirroring the realdb harness) because the
bug class the script explicitly guards against — SQL LIKE treating ``_`` as a
single-character wildcard, so ``ap_%`` also matches an unrelated ``apiserver``
— lives in SQL/matching semantics a mocked connection cannot observe.

Every name is uniquified per run so concurrent pytest processes can't collide,
and none carry the real ``ap_``/``feoh_`` prefixes, so a stray dev database
can never be caught by the sweep. The script itself renames only the tenants
its own control DB records (decisions §602); the database-free tests at the
bottom pin that against a server also holding other pytest slots' databases.
"""

from __future__ import annotations

import sys
import uuid

import asyncpg
import pytest

import scripts.rename_databases_to_feohledger as rename_script
from app.services.tenant_provisioning import _parse_maintenance_dsn
from scripts.rename_databases_to_feohledger import _plan_tenant_renames, _rename_database, main


async def _connect_maintenance() -> asyncpg.Connection:
    dsn = _parse_maintenance_dsn()
    try:
        return await asyncpg.connect(**dsn)
    except (OSError, asyncpg.PostgresError) as exc:
        pytest.skip(f"requires a live Postgres (pnpm db:up): {exc}")


async def _db_exists(conn: asyncpg.Connection, name: str) -> bool:
    return bool(await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", name))


async def _drop_dbs(conn: asyncpg.Connection, *names: str) -> None:
    for name in names:
        await conn.execute(f'DROP DATABASE IF EXISTS "{name}"')


async def _create_control_db(
    maint: asyncpg.Connection, dsn: dict, name: str, db_name_rows: list[str]
) -> None:
    """Create a scratch control DB holding a minimal ``organizations`` table."""
    await maint.execute(f'CREATE DATABASE "{name}"')
    conn = await asyncpg.connect(**{**dsn, "database": name})
    try:
        await conn.execute("CREATE TABLE organizations (db_name text NOT NULL)")
        for row in db_name_rows:
            await conn.execute("INSERT INTO organizations (db_name) VALUES ($1)", row)
    finally:
        await conn.close()


async def _org_db_names(dsn: dict, control_db: str) -> set[str]:
    conn = await asyncpg.connect(**{**dsn, "database": control_db})
    try:
        return {r["db_name"] for r in await conn.fetch("SELECT db_name FROM organizations")}
    finally:
        await conn.close()


async def _run_script(*argv: str) -> int:
    """Invoke the script's real ``main()`` with a substituted argv."""
    old_argv = sys.argv
    sys.argv = ["rename_databases_to_feohledger.py", *argv]
    try:
        return await main()
    finally:
        sys.argv = old_argv


class _Names:
    """Per-run unique database names; none share the real ap_/feoh_ prefixes."""

    def __init__(self):
        sfx = uuid.uuid4().hex[:8]
        self.old_prefix = f"rnt{sfx}_"
        self.new_prefix = f"fnt{sfx}_"
        self.tenant_old = f"rnt{sfx}_acme"
        self.tenant_new = f"fnt{sfx}_acme"
        # The LIKE-wildcard trap: under LIKE, 'rnt<sfx>_%' matches this name
        # (the `_` consumes the `x`); under startswith/left() it must not.
        self.trap = f"rnt{sfx}xacme"
        # A slug that itself contains the old prefix — only the LEADING prefix
        # may be swapped, the rest of the name stays verbatim.
        self.nested_row = f"rnt{sfx}_rnt{sfx}_x"
        self.nested_row_renamed = f"fnt{sfx}_rnt{sfx}_x"
        self.ctl_old = f"rnt{sfx}ctl"
        self.ctl_new = f"rnt{sfx}newctl"

    def script_args(self) -> list[str]:
        return [
            "--old-control-db",
            self.ctl_old,
            "--new-control-db",
            self.ctl_new,
            "--old-tenant-prefix",
            self.old_prefix,
            "--new-tenant-prefix",
            self.new_prefix,
        ]


async def test_apply_renames_tenants_control_and_rows_but_not_lookalikes():
    maint = await _connect_maintenance()
    dsn = _parse_maintenance_dsn()
    n = _Names()
    try:
        await maint.execute(f'CREATE DATABASE "{n.tenant_old}"')
        await maint.execute(f'CREATE DATABASE "{n.trap}"')
        await _create_control_db(maint, dsn, n.ctl_old, [n.tenant_old, n.trap, n.nested_row])

        assert await _run_script("--apply", *n.script_args()) == 0

        # Tenant DB renamed; the LIKE-wildcard lookalike untouched.
        assert await _db_exists(maint, n.tenant_new)
        assert not await _db_exists(maint, n.tenant_old)
        assert await _db_exists(maint, n.trap)
        # Control plane renamed.
        assert await _db_exists(maint, n.ctl_new)
        assert not await _db_exists(maint, n.ctl_old)
        # organizations.db_name rewritten in lockstep: prefixed rows swap only
        # their LEADING prefix, the lookalike row stays verbatim.
        assert await _org_db_names(dsn, n.ctl_new) == {
            n.tenant_new,
            n.trap,
            n.nested_row_renamed,
        }

        # Idempotent: a re-run after completion is all skips, still exit 0.
        assert await _run_script("--apply", *n.script_args()) == 0
        assert await _db_exists(maint, n.tenant_new)
        assert await _db_exists(maint, n.trap)
    finally:
        await _drop_dbs(maint, n.tenant_old, n.tenant_new, n.trap, n.ctl_old, n.ctl_new)
        await maint.close()


async def test_apply_leaves_an_unrecorded_prefix_match_alone():
    """A database sharing the old prefix that this control plane does not
    record (another deployment's, another pytest slot's) is not renamed."""
    maint = await _connect_maintenance()
    dsn = _parse_maintenance_dsn()
    n = _Names()
    stranger = f"{n.old_prefix}othertenant"
    stranger_renamed = f"{n.new_prefix}othertenant"
    try:
        await maint.execute(f'CREATE DATABASE "{n.tenant_old}"')
        await maint.execute(f'CREATE DATABASE "{stranger}"')
        await _create_control_db(maint, dsn, n.ctl_old, [n.tenant_old])

        assert await _run_script("--apply", "--force", *n.script_args()) == 0

        assert await _db_exists(maint, n.tenant_new)
        assert await _db_exists(maint, stranger)
        assert not await _db_exists(maint, stranger_renamed)
    finally:
        await _drop_dbs(
            maint, n.tenant_old, n.tenant_new, stranger, stranger_renamed, n.ctl_old, n.ctl_new
        )
        await maint.close()


async def test_dry_run_changes_nothing():
    maint = await _connect_maintenance()
    dsn = _parse_maintenance_dsn()
    n = _Names()
    try:
        await maint.execute(f'CREATE DATABASE "{n.tenant_old}"')
        await _create_control_db(maint, dsn, n.ctl_old, [n.tenant_old])

        assert await _run_script(*n.script_args()) == 0  # no --apply

        assert await _db_exists(maint, n.tenant_old)
        assert not await _db_exists(maint, n.tenant_new)
        assert await _db_exists(maint, n.ctl_old)
        assert not await _db_exists(maint, n.ctl_new)
        assert await _org_db_names(dsn, n.ctl_old) == {n.tenant_old}
    finally:
        await _drop_dbs(maint, n.tenant_old, n.tenant_new, n.ctl_old, n.ctl_new)
        await maint.close()


async def test_conflict_when_both_names_exist_exits_nonzero_and_renames_nothing():
    maint = await _connect_maintenance()
    dsn = _parse_maintenance_dsn()
    n = _Names()
    try:
        await maint.execute(f'CREATE DATABASE "{n.tenant_old}"')
        await maint.execute(f'CREATE DATABASE "{n.tenant_new}"')
        await _create_control_db(maint, dsn, n.ctl_old, [n.tenant_old])

        assert await _run_script("--apply", *n.script_args()) == 1

        # Neither side of the conflicted pair was touched.
        assert await _db_exists(maint, n.tenant_old)
        assert await _db_exists(maint, n.tenant_new)
    finally:
        await _drop_dbs(maint, n.tenant_old, n.tenant_new, n.ctl_old, n.ctl_new)
        await maint.close()


async def test_unsafe_db_name_rejected_before_any_ddl():
    # The guard fires before the connection is used at all, so no DB needed.
    with pytest.raises(ValueError, match="unsafe"):
        await _rename_database(None, 'bad";drop', "fine_name", apply=True, force=False)
    with pytest.raises(ValueError, match="unsafe"):
        await _rename_database(None, "fine_name", "Bad-Upper", apply=True, force=False)


# --------------------------------------------------------------------------- #
# Database-free: the script's targets are its own control plane's tenants
# --------------------------------------------------------------------------- #

# What a shared dev server holds while several pytest slots run: slot 0's and
# slot 1's tenant pairs and control DBs, another deployment's tenant, and the
# templates. None of it is recorded by the control plane under rename.
_OTHER_SLOTS = [
    "feoh_pytesta",
    "feoh_pytestb",
    "feoh_pytesta1",
    "feoh_pytestb1",
    "feohledger_pytest0",
    "feohledger_pytest1",
    "feoh_otherdeploy",
    "postgres",
    "template0",
    "template1",
]


def test_plan_targets_only_recorded_tenants():
    plan, unrecorded = _plan_tenant_renames(
        recorded=["feoh_acme", "feoh_globex"],
        present=["feoh_acme", "feoh_globex", *_OTHER_SLOTS],
        old_prefix="feoh_",
        new_prefix="ap_",
    )
    assert plan == [("feoh_acme", "ap_acme"), ("feoh_globex", "ap_globex")]
    # Surfaced to the operator, never renamed.
    assert unrecorded == [
        "feoh_otherdeploy",
        "feoh_pytesta",
        "feoh_pytesta1",
        "feoh_pytestb",
        "feoh_pytestb1",
    ]


def test_plan_ignores_a_recorded_row_without_the_prefix():
    # The LIKE-wildcard lookalike may be recorded; it is still not a target.
    plan, _ = _plan_tenant_renames(
        recorded=["apxacme"], present=["apxacme"], old_prefix="ap_", new_prefix="feoh_"
    )
    assert plan == []


class _FakeServer:
    """Just enough of Postgres for ``main()``: databases by name, one control
    DB's ``organizations.db_name`` rows, and a log of every statement with the
    database it ran in."""

    def __init__(self, databases: list[str], control_db: str, rows: list[str]):
        self.databases = set(databases)
        self.control_db = control_db
        self.rows = list(rows)
        self.log: list[tuple[str, str, tuple]] = []

    async def connect(self, _url: str, *, database: str | None = None):
        if database not in self.databases:
            raise asyncpg.InvalidCatalogNameError(f"database {database!r} does not exist")
        return _FakeConn(self, database)


class _FakeConn:
    def __init__(self, server: _FakeServer, database: str):
        self.server = server
        self.database = database

    def _log(self, sql: str, args: tuple) -> None:
        self.server.log.append((self.database, sql, args))

    async def fetchval(self, sql: str, *args):
        self._log(sql, args)
        if "FROM pg_database WHERE datname" in sql:
            return 1 if args[0] in self.server.databases else None
        if "count(*) FROM organizations" in sql:
            return sum(row.startswith(args[1]) for row in self.server.rows)
        raise AssertionError(f"unexpected fetchval: {sql}")

    async def fetch(self, sql: str, *args):
        self._log(sql, args)
        if "SELECT datname FROM pg_database" in sql:
            return [{"datname": d} for d in sorted(self.server.databases)]
        if "SELECT db_name FROM organizations" in sql:
            prefixes = tuple(a for a in args if isinstance(a, str))
            return [{"db_name": r} for r in self.server.rows if r.startswith(prefixes)]
        if "pg_terminate_backend" in sql:
            return []
        raise AssertionError(f"unexpected fetch: {sql}")

    async def execute(self, sql: str, *args):
        self._log(sql, args)
        if sql.startswith("ALTER DATABASE"):
            old, new = sql.split('"')[1], sql.split('"')[3]
            self.server.databases.remove(old)
            self.server.databases.add(new)
            if old == self.server.control_db:
                self.server.control_db = new
            return "ALTER DATABASE"
        if sql.startswith("UPDATE organizations"):
            new_prefix, start, n, old_prefix = args
            self.server.rows = [
                new_prefix + r[start - 1 :] if r[:n] == old_prefix else r for r in self.server.rows
            ]
            return "UPDATE"
        raise AssertionError(f"unexpected execute: {sql}")

    async def close(self) -> None:
        pass


async def test_apply_force_never_touches_another_slots_databases(monkeypatch):
    """The reverse rename (``feoh_`` -> ``ap_``, the documented undo) on a
    server that also holds other pytest slots' ``feoh_pytest*`` databases:
    with --apply --force, no statement renames, terminates sessions on, or
    otherwise names any database the control plane under rename does not
    record."""
    server = _FakeServer(
        databases=["feohledger", "feoh_acme", *_OTHER_SLOTS],
        control_db="feohledger",
        rows=["feoh_acme"],
    )
    monkeypatch.setattr(rename_script, "connect_raw", server.connect)

    assert (
        await _run_script(
            "--apply",
            "--force",
            "--old-control-db",
            "feohledger",
            "--new-control-db",
            "account_payables",
            "--old-tenant-prefix",
            "feoh_",
            "--new-tenant-prefix",
            "ap_",
        )
        == 0
    )

    assert server.databases == {"account_payables", "ap_acme", *_OTHER_SLOTS}
    assert server.rows == ["ap_acme"]
    others = set(_OTHER_SLOTS)
    for database, sql, args in server.log:
        if "pg_terminate_backend" in sql or sql.startswith("ALTER DATABASE"):
            named = set(args) | {part for part in sql.split('"')[1::2]}
            assert not named & others, (database, sql, args)
        # Statements only ever run in the maintenance DB or the control DB.
        assert database in {"postgres", "feohledger", "account_payables"}, database
    # --force did terminate sessions on the two databases it renamed.
    terminated = {args[0] for _, sql, args in server.log if "pg_terminate_backend" in sql}
    assert terminated == {"feoh_acme", "feohledger"}


@pytest.mark.parametrize(
    "flags",
    [
        ["--old-tenant-prefix", ""],
        ["--new-tenant-prefix", ""],
        ["--old-tenant-prefix", "ap_", "--new-tenant-prefix", "ap_"],
    ],
)
async def test_an_empty_or_unchanged_prefix_is_refused_before_connecting(monkeypatch, flags):
    """An empty old prefix would match every database on the server."""

    async def _no_connect(*_a, **_k):
        raise AssertionError("connected before validating the prefixes")

    monkeypatch.setattr(rename_script, "connect_raw", _no_connect)
    with pytest.raises(SystemExit) as exc:
        await _run_script(*flags)
    assert exc.value.code == 2


_FORWARD = [
    "--apply",
    "--old-control-db",
    "account_payables",
    "--new-control-db",
    "feohledger",
    "--old-tenant-prefix",
    "ap_",
    "--new-tenant-prefix",
    "feoh_",
]


async def test_a_rerun_after_a_conflict_finishes_the_job(monkeypatch):
    """A conflict holds back the row rewrite, so once the operator removes
    the stray database a re-run renames the tenant and repoints its row."""
    server = _FakeServer(
        databases=["postgres", "account_payables", "ap_acme", "feoh_acme", "ap_globex"],
        control_db="account_payables",
        rows=["ap_acme", "ap_globex"],
    )
    monkeypatch.setattr(rename_script, "connect_raw", server.connect)

    assert await _run_script(*_FORWARD) == 1
    # The conflicted tenant's row still names the database that holds it.
    assert server.rows == ["ap_acme", "ap_globex"]
    assert {"ap_acme", "feoh_acme", "feoh_globex"} <= server.databases

    server.databases.remove("feoh_acme")  # the operator resolves the conflict
    assert await _run_script(*_FORWARD) == 0
    assert server.rows == ["feoh_acme", "feoh_globex"]
    assert server.databases == {"postgres", "feohledger", "feoh_acme", "feoh_globex"}


async def test_a_row_already_repointed_still_gets_its_database_renamed(monkeypatch):
    """Rows rewritten while a database was not renamed (what step 3 did on a
    conflict before it was held back) are still targets on a re-run."""
    server = _FakeServer(
        databases=["postgres", "feohledger", "ap_acme", "feoh_globex"],
        control_db="feohledger",
        rows=["feoh_acme", "feoh_globex"],
    )
    monkeypatch.setattr(rename_script, "connect_raw", server.connect)

    assert await _run_script(*_FORWARD) == 0
    assert server.databases == {"postgres", "feohledger", "feoh_acme", "feoh_globex"}
    assert server.rows == ["feoh_acme", "feoh_globex"]
