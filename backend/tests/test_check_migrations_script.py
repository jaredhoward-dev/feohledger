"""The DB-free parts of ``scripts/check_migrations.py`` (CI's migration safety
step, backend/docs/database.md § Migration safety checks).

The end-to-end run needs Postgres and the squawk binary and is CI's own step;
what is pinned here is what decides its verdict without them: which captured
statements reach squawk, which revision the capture starts above, which
autogenerate findings are dropped as noise, and the squawk config's shape.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

from sqlalchemy import Column, Index, MetaData, String, Table, func

from scripts import check_migrations as cm

BACKEND = Path(__file__).resolve().parents[1]


# ── lintable ────────────────────────────────────────────────────────────────


def test_ddl_and_backfills_reach_squawk():
    assert cm.lintable("ALTER TABLE t ADD COLUMN IF NOT EXISTS c text;") == (
        "ALTER TABLE t ADD COLUMN IF NOT EXISTS c text"
    )
    assert cm.lintable("  update invoices set x = 1 ") == "update invoices set x = 1"
    assert cm.lintable("CREATE INDEX IF NOT EXISTS ix ON t (c)") is not None


def test_gate_probes_and_dialect_queries_do_not():
    probe = (
        "SELECT 1 FROM information_schema.tables "
        "WHERE table_schema = 'public' AND table_name = 'organizations'"
    )
    assert cm.lintable(probe) is None
    assert cm.lintable("select pg_catalog.version()") is None
    assert cm.lintable("SHOW standard_conforming_strings") is None


def test_alembic_bookkeeping_does_not():
    assert cm.lintable("UPDATE alembic_version SET version_num='0168_x'") is None
    assert cm.lintable("INSERT INTO alembic_version (version_num) VALUES ('0001')") is None


def test_a_squawk_ignore_line_is_kept_and_does_not_hide_the_statement():
    sql = "-- squawk-ignore changing-column-type\nALTER TABLE t ALTER COLUMN c TYPE text"
    assert cm.lintable(sql) == sql


# ── revision_below ──────────────────────────────────────────────────────────


def _rev_path(revision: str) -> Path:
    rev = cm._script().get_revision(revision)
    return Path(rev.path)


def test_no_changed_revision_means_nothing_to_lint():
    assert cm.revision_below([]) is None
    assert cm.revision_below([BACKEND / "app" / "main.py"]) is None


def test_the_capture_starts_below_the_oldest_changed_revision():
    script = cm._script()
    head = script.get_current_head()
    head_rev = script.get_revision(head)
    below_head = head_rev.down_revision
    assert cm.revision_below([_rev_path(head)]) == below_head
    # Two changed revisions, given newest first: still below the older one.
    older = script.get_revision(below_head)
    assert cm.revision_below([_rev_path(head), _rev_path(below_head)]) == older.down_revision


# ── expression-index noise ──────────────────────────────────────────────────


def _tables():
    md = MetaData()
    t = Table("users", md, Column("email", String))
    expr = Index("uq_users_email_lower", func.lower(t.c.email), unique=True)
    plain = Index("ix_users_email", t.c.email)
    return expr, plain


def test_an_expression_index_reported_removed_and_re_added_is_dropped():
    expr, _ = _tables()
    assert cm._drop_expression_index_pairs([("remove_index", expr), ("add_index", expr)]) == []


def test_a_one_sided_expression_index_change_is_kept():
    expr, _ = _tables()
    assert cm._drop_expression_index_pairs([("add_index", expr)]) == [("add_index", expr)]


def test_a_plain_index_pair_is_kept():
    _, plain = _tables()
    diffs = [("remove_index", plain), ("add_index", plain)]
    assert cm._drop_expression_index_pairs(diffs) == diffs


def test_a_column_drift_is_kept():
    diffs = [("add_column", None, "vendors", Column("drift", String))]
    assert cm._drop_expression_index_pairs(diffs) == diffs


# ── squawk config ───────────────────────────────────────────────────────────


def test_squawk_config_parses_and_keeps_the_lock_rules_on():
    config = tomllib.loads(cm.SQUAWK_CONFIG.read_text())
    assert config["assume_in_transaction"] is True
    assert config["pg_version"].startswith("16")
    excluded = set(config["excluded_rules"])
    # The rules this check exists for must stay on.
    for rule in (
        "adding-not-nullable-field",
        "adding-required-field",
        "changing-column-type",
        "constraint-missing-not-valid",
        "adding-foreign-key-constraint",
        "ban-drop-column",
        "renaming-column",
        "renaming-table",
        # On since alembic/env.py sets both for every run (decisions §795).
        "require-lock-timeout",
        "require-statement-timeout",
    ):
        assert rule not in excluded, rule


def test_every_excluded_squawk_rule_has_a_reason_comment():
    """An exclusion silences a rule for every future revision, so each one
    sits under a comment saying why."""
    lines = cm.SQUAWK_CONFIG.read_text().splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith("excluded_rules"))
    commented = False
    for ln in lines[start + 1 :]:
        s = ln.strip()
        if s == "]":
            break
        if s.startswith("#"):
            commented = True
        elif s:
            assert commented, f"{s} has no reason comment above it"
        else:
            commented = False
