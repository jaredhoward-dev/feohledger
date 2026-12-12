"""Every Alembic migration session runs under a lock and a statement timeout
(``app/migration_timeouts.py``, docs/decisions.md §795).

No database: ``alembic/env.py`` is driven in offline (``--sql``) mode, which
writes the statements a run sends instead of sending them, so the test reads
the session's real opening ``SET``s, a revision's override, and the restore
that ends it. A throwaway script directory holds a copy of the real ``env.py``
and one revision, so nothing in the real chain (whose revisions gate on a live
connection) has to run.
"""

from __future__ import annotations

import io
import shutil
from pathlib import Path

import pytest
from alembic.config import Config

from alembic import command
from app.config import Settings, settings
from app.migration_timeouts import (
    default_timeout_statements,
    timeout_statements,
    validate_duration,
)
from scripts import check_migrations as cm

BACKEND = Path(__file__).resolve().parents[1]

REVISION = """
from app.migration_timeouts import override_session_timeouts

revision = "t1_long_backfill"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    override_session_timeouts(statement_timeout="2h")
    from alembic import op

    op.execute("UPDATE big SET x = 1")


def downgrade():
    pass
"""


def _offline_sql(tmp_path: Path, target: str, *, revision: str | None = None) -> list[str]:
    scripts = tmp_path / "alembic"
    (scripts / "versions").mkdir(parents=True)
    shutil.copy(BACKEND / "alembic" / "env.py", scripts / "env.py")
    shutil.copy(BACKEND / "alembic" / "script.py.mako", scripts / "script.py.mako")
    if revision:
        (scripts / "versions" / "t1_long_backfill.py").write_text(revision)
    out = io.StringIO()
    cfg = Config(str(BACKEND / "alembic.ini"), output_buffer=out)
    cfg.set_main_option("script_location", str(scripts))
    command.upgrade(cfg, target, sql=True)
    statements = []
    for chunk in out.getvalue().split(";"):
        # Offline mode writes "-- Running upgrade ..." above a revision's SQL.
        code = "\n".join(ln for ln in chunk.splitlines() if not ln.startswith("--")).strip()
        if code:
            statements.append(code)
    return statements


def test_a_run_opens_with_both_timeouts_inside_its_transaction(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "migration_lock_timeout", "7s")
    monkeypatch.setattr(settings, "migration_statement_timeout", "45min")
    sql = _offline_sql(tmp_path, "head")
    assert sql[:3] == [
        "BEGIN",
        "SET lock_timeout = '7s'",
        "SET statement_timeout = '45min'",
    ]
    assert sql[-1] == "COMMIT"


def test_a_revisions_override_lasts_for_that_revision_only(tmp_path):
    sql = _offline_sql(tmp_path, "head", revision=REVISION)
    sets = [s for s in sql if s.startswith("SET ")]
    defaults = default_timeout_statements()
    # Opening defaults, the revision's own longer limit, then the defaults again
    # once it has run (before any later revision in the same transaction).
    assert sets == [*defaults, "SET statement_timeout = '2h'", *defaults]
    override = sql.index("SET statement_timeout = '2h'")
    assert sql[override + 1] == "UPDATE big SET x = 1"
    assert sql[-1] == "COMMIT"


def test_the_defaults_are_set_and_sized_for_a_deploy():
    fresh = Settings()
    assert fresh.migration_lock_timeout == "10s"
    assert fresh.migration_statement_timeout == "30min"
    assert default_timeout_statements() == [
        f"SET lock_timeout = '{settings.migration_lock_timeout}'",
        f"SET statement_timeout = '{settings.migration_statement_timeout}'",
    ]


@pytest.mark.parametrize("value", ["0", "500", "250ms", "10s", "30min", "2h", "1d", " 5s "])
def test_postgres_durations_are_accepted(value):
    assert validate_duration(value, name="x") == value.strip()


@pytest.mark.parametrize(
    "value", ["", "10 s", "-1s", "1.5s", "10sec", "05s", "10s'; DROP TABLE invoices; --", "s"]
)
def test_anything_else_is_refused_before_it_reaches_a_set(value):
    with pytest.raises(ValueError, match="not a Postgres duration"):
        validate_duration(value, name="x")
    with pytest.raises(ValueError):
        timeout_statements(lock_timeout=value, statement_timeout=None)


@pytest.mark.parametrize(
    ("variable", "attribute"),
    [
        ("FEOH_MIGRATION_LOCK_TIMEOUT", "migration_lock_timeout"),
        ("FEOH_MIGRATION_STATEMENT_TIMEOUT", "migration_statement_timeout"),
    ],
)
def test_a_bad_setting_refuses_the_migration_run_not_the_apps_boot(
    tmp_path, monkeypatch, variable, attribute
):
    """Validating these in ``Settings`` failed the boot of every API and Lambda
    process over a variable only a migration reads. The app still loads; the
    migration run refuses, naming the variable, before it sends any SQL."""
    bad = "10s'; DROP TABLE x; --"
    monkeypatch.setenv(variable, bad)
    assert getattr(Settings(), attribute) == bad

    monkeypatch.setattr(settings, attribute, bad)
    scripts = tmp_path / "alembic"
    (scripts / "versions").mkdir(parents=True)
    shutil.copy(BACKEND / "alembic" / "env.py", scripts / "env.py")
    shutil.copy(BACKEND / "alembic" / "script.py.mako", scripts / "script.py.mako")
    (scripts / "versions" / "t1_long_backfill.py").write_text(REVISION)
    out = io.StringIO()
    cfg = Config(str(BACKEND / "alembic.ini"), output_buffer=out)
    cfg.set_main_option("script_location", str(scripts))
    with pytest.raises(ValueError, match=variable):
        command.upgrade(cfg, "head", sql=True)
    assert out.getvalue() == ""


def test_the_squawk_capture_keeps_the_timeout_sets_and_no_other():
    """squawk's timeout rules are on (``.squawk.toml``) because the capture
    hands it the run's own SETs."""
    assert cm.lintable("SET lock_timeout = '10s'") == "SET lock_timeout = '10s'"
    assert cm.lintable("set statement_timeout='30min';") == "set statement_timeout='30min'"
    assert cm.lintable("SET LOCAL lock_timeout = '1s'") is not None
    assert cm.lintable("SET search_path = public") is None
    assert cm.lintable("SET TIME ZONE 'UTC'") is None
