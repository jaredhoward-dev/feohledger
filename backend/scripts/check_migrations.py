"""Migration safety for a change: squawk over the SQL its revisions run, then
model ↔ migration drift (what ``alembic check`` reports) on both database kinds.

    python scripts/check_migrations.py --base origin/main      # what CI runs
    python scripts/check_migrations.py --base origin/main --squawk /path/to/squawk

Needs the backend venv and a reachable Postgres (``FEOH_DATABASE_URL``'s
server, user with CREATEDB). It builds two throwaway databases, named per run
and dropped afterwards, and touches nothing else. Docs:
``backend/docs/database.md`` § Migration safety checks.

Why the SQL is captured online, not with ``alembic upgrade A:B --sql``
--------------------------------------------------------------------
Every revision here gates at RUN time on a table that only its target holds
(``organizations`` for the control plane, ``vendors`` / ``invoices`` for a
tenant) and no-ops on the other kind (database.md § Existing migrations).
Offline mode has no connection, so the first gate raises (``op.get_bind()``
is a mock whose ``execute`` returns None) and no SQL comes out. So the
databases are real: each is loaded with the pre-Alembic schema
(``tests/fixtures/pre_0001_schema/``, the oldest database the chain carries
forward), upgraded silently to the revision below the change, then upgraded to
head with every statement SQLAlchemy sends recorded. That is exactly what a
deploy runs on each kind of database, gates and all, and what squawk lints.

Why drift is checked per scope, not with a bare ``alembic check``
----------------------------------------------------------------
``alembic check`` compares the WHOLE ``Base.metadata`` against one database.
A control plane holds only ``CONTROL_TABLES`` and a tenant only the rest, so
a bare run against either reports every table of the other kind as missing.
This runs the same comparison (``alembic.autogenerate.compare_metadata``) with
the tables limited to the database's own kind: the control tables on the
control plane, everything else on the tenant. Both matter: a new tenant is
built by ``create_all`` and a new control plane by ``create_all`` + a stamp
(decisions §274), so a model change with no revision leaves every EXISTING
database short of what a new one gets.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(1, str(BACKEND))

VERSIONS = BACKEND / "alembic" / "versions"
FIXTURES = BACKEND / "tests" / "fixtures" / "pre_0001_schema"
SQUAWK_CONFIG = BACKEND / ".squawk.toml"

#: Leading keywords of a statement squawk should see. Everything else the
#: upgrade sends is a read: the revisions' gate probes (``SELECT … FROM
#: information_schema``), the dialect's own start-up queries (``SHOW …``,
#: ``select pg_catalog.version()``).
_WRITE_KEYWORDS = (
    "ALTER",
    "COMMENT",
    "CREATE",
    "DELETE",
    "DO",
    "DROP",
    "GRANT",
    "INSERT",
    "REINDEX",
    "REVOKE",
    "TRUNCATE",
    "UPDATE",
    "WITH",
)

#: ``SET`` statements squawk should see too: the session timeouts
#: ``alembic/env.py`` opens every run with (and a revision's own override). Its
#: ``require-lock-timeout`` / ``require-statement-timeout`` rules look for them
#: before a slow statement in the same file (``app/migration_timeouts.py``).
_TIMEOUT_SETTINGS = ("LOCK_TIMEOUT", "STATEMENT_TIMEOUT")


# ── Which revisions the change touches ──────────────────────────────────────


def _script():
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    return ScriptDirectory.from_config(Config(str(BACKEND / "alembic.ini")))


def changed_revision_files(base: str) -> list[Path]:
    """Revision files added or modified since the merge base with ``base``,
    working tree included (so a local run sees uncommitted edits too)."""
    merge_base = subprocess.run(
        ["git", "merge-base", base, "HEAD"],
        cwd=BACKEND,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    out = subprocess.run(
        ["git", "diff", "--name-only", "--diff-filter=AMR", merge_base, "--", "alembic/versions"],
        cwd=BACKEND,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    root = Path(
        subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=BACKEND,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    )
    return [root / line for line in out.split() if line.endswith(".py")]


def revision_below(changed: list[Path]) -> str | None:
    """The revision to build up to silently: the one below the OLDEST changed
    revision on the chain, so the capture covers every changed revision (and
    any unchanged one between them). ``None``: no revision changed."""
    script = _script()
    by_path = {Path(rev.path).resolve(): rev for rev in script.walk_revisions()}
    revs = {by_path[p.resolve()].revision for p in changed if p.resolve() in by_path}
    if not revs:
        return None
    oldest = None
    for rev in script.walk_revisions():  # head first, down the chain
        if rev.revision in revs:
            oldest = rev
    down = oldest.down_revision
    if isinstance(down, tuple):
        raise SystemExit(f"{oldest.revision} merges branches; this check expects one chain")
    return down or "base"


# ── Scratch databases ───────────────────────────────────────────────────────


async def _create(name: str, which: str) -> None:
    from app.config import settings
    from app.db_engine import connect_raw

    maint = await connect_raw(settings.database_url, database="postgres")
    try:
        await maint.execute(f'CREATE DATABASE "{name}"')
    finally:
        await maint.close()
    conn = await connect_raw(settings.database_url, database=name)
    try:
        await conn.execute((FIXTURES / f"{which}.sql").read_text())
    finally:
        await conn.close()


async def _drop(names: list[str]) -> None:
    from app.config import settings
    from app.db_engine import connect_raw

    maint = await connect_raw(settings.database_url, database="postgres")
    try:
        for name in names:
            await maint.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    finally:
        await maint.close()


def _env(control_db: str, tenant_db: str | None) -> dict[str, str]:
    from app.config import settings
    from app.tenant_url import make_tenant_url

    env = {**os.environ, "FEOH_DATABASE_URL": make_tenant_url(settings.database_url, control_db)}
    env.pop("FEOH_MIGRATE_TENANT", None)
    if tenant_db:
        env["FEOH_MIGRATE_TENANT"] = tenant_db
    return env


def _alembic(env: dict[str, str], *args: str) -> None:
    result = subprocess.run(
        [sys.executable, *args], cwd=BACKEND, env=env, capture_output=True, text=True
    )
    if result.returncode != 0:
        sys.stderr.write(result.stdout[-4000:] + result.stderr[-8000:])
        raise SystemExit(f"alembic failed: {' '.join(args)}")


def lintable(statement: str) -> str | None:
    """The statement as squawk should see it, or None when it is a read (a
    gate probe, the dialect's start-up queries), Alembic's own bookkeeping, or
    a ``SET`` of anything but the two session timeouts (which are kept, so
    squawk's timeout rules see what the run really sets).
    A leading ``-- squawk-ignore <rule>`` line is kept, so a revision can opt
    one statement out of one rule; the statement is classified by its first
    line of SQL."""
    text = statement.strip().rstrip(";").strip()
    code = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("--")]
    words = code[0].split() if code else []
    head = words[0].upper() if words else ""
    if head == "SET":
        rest = [w.upper() for w in words[1:]]
        if rest[:1] in (["LOCAL"], ["SESSION"]):
            rest = rest[1:]
        return text if rest and rest[0].split("=")[0] in _TIMEOUT_SETTINGS else None
    if head not in _WRITE_KEYWORDS or "alembic_version" in text:
        return None
    return text


# ── Capture (runs in a child, so env.py reads the scratch database's URL) ───


def _capture(out: Path) -> int:
    from alembic.config import main as alembic_main
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    statements: list[str] = []

    @event.listens_for(Engine, "before_cursor_execute")
    def record(conn, cursor, statement, parameters, context, executemany):  # noqa: ARG001
        if (kept := lintable(statement)) is not None:
            statements.append(kept)

    alembic_main(argv=["upgrade", "head"])
    out.write_text("".join(f"{s};\n\n" for s in statements))
    return 0


# ── Drift ───────────────────────────────────────────────────────────────────


def _is_expression_index(index) -> bool:
    from sqlalchemy import Column

    return any(not isinstance(e, Column) for e in index.expressions)


def _drop_expression_index_pairs(diffs: list) -> list:
    """Autogenerate cannot compare an expression index (``lower(email)``,
    ``(settings->'erp'->>…)``): it reports every one as removed and re-added
    under the same name, though the two are identical. Those pairs are dropped
    here. Their definitions ARE compared, by ``pg_get_indexdef`` on both
    builds, in tests/test_schema_build_parity.py and
    tests/test_migration_model_index_parity.py; a one-sided add or remove of an
    expression index is still reported."""

    def key(d):
        return (d[1].table.name, d[1].name)

    def expr_index(d, op):
        return isinstance(d, tuple) and d[0] == op and _is_expression_index(d[1])

    removed = {key(d) for d in diffs if expr_index(d, "remove_index")}
    added = {key(d) for d in diffs if expr_index(d, "add_index")}
    paired = removed & added
    return [
        d
        for d in diffs
        if not ((expr_index(d, "remove_index") or expr_index(d, "add_index")) and key(d) in paired)
    ]


async def _drift(control_db: str, tenant_db: str) -> list[str]:
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from sqlalchemy import pool

    from app.config import settings
    from app.db_engine import create_async_engine
    from app.models import Base
    from app.services.tenant_provisioning import CONTROL_TABLES
    from app.tenant_url import make_tenant_url

    problems: list[str] = []
    for kind, db, own in (
        ("control plane", control_db, lambda name: name in CONTROL_TABLES),
        ("tenant", tenant_db, lambda name: name not in CONTROL_TABLES),
    ):

        def include_object(obj, name, type_, reflected, compare_to, own=own):  # noqa: ARG001
            table = obj if type_ == "table" else getattr(obj, "table", None)
            table_name = name if type_ == "table" else getattr(table, "name", None)
            if table_name == "alembic_version":
                return False
            return table_name is None or own(table_name)

        def compare(sync_conn, include_object=include_object):
            ctx = MigrationContext.configure(
                sync_conn,
                opts={"include_object": include_object, "compare_type": True},
            )
            return compare_metadata(ctx, Base.metadata)

        engine = create_async_engine(
            make_tenant_url(settings.database_url, db), poolclass=pool.NullPool
        )
        try:
            async with engine.connect() as conn:
                diffs = await conn.run_sync(compare)
        finally:
            await engine.dispose()
        problems += [f"{kind}: {d!r}" for d in _drop_expression_index_pairs(diffs)]
    return problems


# ── Main ────────────────────────────────────────────────────────────────────


def _squawk(squawk: str, files: list[Path]) -> int:
    cmd = [squawk, "--config", str(SQUAWK_CONFIG), *map(str, files)]
    return subprocess.run(cmd, cwd=BACKEND).returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base", help="git ref the change is measured against (origin/main)")
    parser.add_argument("--squawk", default="squawk", help="the squawk binary (default: PATH)")
    parser.add_argument("--keep-sql", type=Path, help="write the captured SQL into this dir")
    parser.add_argument("--capture", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if args.capture:
        return _capture(args.capture)
    if not args.base:
        parser.error("--base is required")

    changed = changed_revision_files(args.base)
    below = revision_below(changed)
    run = uuid.uuid4().hex[:10]
    control_db, tenant_db = f"feoh_migcheck_{run}_control", f"feoh_migcheck_{run}_tenant"
    sql_dir = args.keep_sql or Path(tempfile.gettempdir()) / f"migcheck_{run}"
    sql_dir.mkdir(parents=True, exist_ok=True)
    me = str(Path(__file__).resolve())

    asyncio.run(_create(control_db, "control"))
    try:
        asyncio.run(_create(tenant_db, "tenant"))
        status = 0
        for kind, env in (
            ("control", _env(control_db, None)),
            ("tenant", _env(control_db, tenant_db)),
        ):
            if below is None:
                _alembic(env, "-m", "alembic", "upgrade", "head")
                continue
            _alembic(env, "-m", "alembic", "upgrade", below)
            _alembic(env, me, "--capture", str(sql_dir / f"{kind}.sql"))

        if below is None:
            print("squawk: no Alembic revision changed; nothing to lint.")
        else:
            names = ", ".join(sorted(p.stem for p in changed))
            print(f"squawk: the SQL {names} runs above {below}, per database kind:")
            files = [sql_dir / "control.sql", sql_dir / "tenant.sql"]
            for f in files:
                print(f"  {f.name}: {f.read_text().count(';' + chr(10))} statement(s)", flush=True)
            if _squawk(args.squawk, files) != 0:
                status = 1

        problems = asyncio.run(_drift(control_db, tenant_db))
        if problems:
            print("Models and migrations disagree (add a revision, or fix the model):")
            for p in problems:
                print(f"  {p}")
            status = 1
        else:
            print("alembic check: models match the migrated control plane and tenant.")
        return status
    finally:
        asyncio.run(_drop([control_db, tenant_db]))


if __name__ == "__main__":
    sys.exit(main())
