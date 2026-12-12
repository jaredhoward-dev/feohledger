"""The lock and statement timeouts every Alembic migration session runs under.

A deploy migrates while the previous release is serving (``deploy/README.md``
§ Migrations run under the old code). An ``ALTER TABLE`` that waits for a lock
behind one long transaction also makes every later query on that table queue
behind *it*, so an unbounded wait turns into an outage of the table; and a
runaway statement holds whatever it has locked until somebody kills it. So
``alembic/env.py`` opens every run, control plane and tenant, with

    SET lock_timeout = '<FEOH_MIGRATION_LOCK_TIMEOUT>'
    SET statement_timeout = '<FEOH_MIGRATION_STATEMENT_TIMEOUT>'

and re-issues both after every revision, so a revision that lengthened one for
itself (:func:`override_session_timeouts`) does not lengthen it for the
revisions after it in the same transaction. A timed-out statement fails the
run; the run is one transaction, so it rolls back whole and a re-run is safe
(``scripts/migrate_all_tenants.py`` still attempts every other tenant and then
fails the deploy).

They are plain ``SET`` statements, not ``set_config()``, because squawk's
``require-lock-timeout`` / ``require-statement-timeout`` rules look for exactly
that statement before a slow one, and ``scripts/check_migrations.py`` lints the
SQL the run really sends (``backend/docs/database.md`` § Migration safety
checks). The values are interpolated into the statement, so they are held to
Postgres's own duration syntax first, by the migration run itself
(:func:`configured_timeouts`, the first thing ``alembic/env.py`` does, before it
connects): a malformed value refuses the run, naming the variable, and leaves
the API and the Lambda workers, which never read it, booting as before.
Reasoning: ``docs/decisions.md`` §795.
"""

from __future__ import annotations

import re
from collections.abc import Callable

#: A Postgres duration as ``lock_timeout`` / ``statement_timeout`` accept it: a
#: whole number, optionally with one of Postgres's time units. A bare number is
#: milliseconds; ``0`` means no limit (Postgres's own meaning). Nothing else is
#: accepted, because the value is written into a ``SET`` statement.
_DURATION = re.compile(r"^(0|[1-9][0-9]*)(us|ms|s|min|h|d)?$")


def validate_duration(value: str, *, name: str) -> str:
    """``value`` stripped, or ValueError naming ``name`` if it is not a duration
    Postgres accepts in the form above."""
    text = value.strip()
    if not _DURATION.match(text):
        raise ValueError(
            f"{name}={value!r} is not a Postgres duration: a whole number with an "
            "optional unit (us, ms, s, min, h, d), e.g. '10s' or '30min'; '0' = no limit"
        )
    return text


def timeout_statements(*, lock_timeout: str | None, statement_timeout: str | None) -> list[str]:
    """The ``SET`` statements for whichever of the two timeouts is given."""
    out = []
    if lock_timeout is not None:
        out.append(f"SET lock_timeout = '{validate_duration(lock_timeout, name='lock_timeout')}'")
    if statement_timeout is not None:
        value = validate_duration(statement_timeout, name="statement_timeout")
        out.append(f"SET statement_timeout = '{value}'")
    return out


def configured_timeouts() -> tuple[str, str]:
    """``(lock_timeout, statement_timeout)`` from settings, validated; a
    ValueError naming the ``FEOH_`` variable otherwise. ``alembic/env.py`` calls
    it before connecting, so a bad value refuses the run before any SQL."""
    from app.config import settings

    return (
        validate_duration(settings.migration_lock_timeout, name="FEOH_MIGRATION_LOCK_TIMEOUT"),
        validate_duration(
            settings.migration_statement_timeout, name="FEOH_MIGRATION_STATEMENT_TIMEOUT"
        ),
    )


def default_timeout_statements() -> list[str]:
    """The session's configured defaults, as ``SET`` statements."""
    lock_timeout, statement_timeout = configured_timeouts()
    return timeout_statements(lock_timeout=lock_timeout, statement_timeout=statement_timeout)


def apply_default_timeouts(execute: Callable[[str], object]) -> None:
    """Run the configured defaults through ``execute`` (``context.execute``)."""
    for statement in default_timeout_statements():
        execute(statement)


def override_session_timeouts(
    *, lock_timeout: str | None = None, statement_timeout: str | None = None
) -> None:
    """For the rare revision that legitimately needs longer than the defaults
    (a backfill or index build sized against a big tenant): call it first in
    ``upgrade()``, with the reason in the revision's docstring.

    It lasts for this revision only: ``alembic/env.py`` restores the defaults
    once the revision has run. Pass ``'0'`` for no limit."""
    from alembic import op

    if lock_timeout is None and statement_timeout is None:
        raise ValueError("override_session_timeouts needs lock_timeout or statement_timeout")
    for statement in timeout_statements(
        lock_timeout=lock_timeout, statement_timeout=statement_timeout
    ):
        op.execute(statement)
