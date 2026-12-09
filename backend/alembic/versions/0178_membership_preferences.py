"""Notification preferences, push devices and out-of-office per membership
(control plane) — #614 Phase 5.

Why
---
``docs/decisions.md`` §NEW-B-1, §NEW-B-2, §NEW-B-4. An account can belong to
several workspaces, and these four settings were columns on ``users``, so one
value served them all: muting approvals in one client's workspace muted every
client's, a phone signed in to one workspace received another's pushes, and an
account several workspaces share could not go out of office at all (§698
refused it, because the delegation named no workspace). They move onto
``memberships``.

Shape: EXPAND ONLY. This revision adds the membership columns and copies the
account's values onto them; it does not drop the ``users`` columns. The deploy
migrates before it rolls the containers, and the release being replaced
selects those columns on every signed-in request, so dropping them here would
fail every call for the length of the roll (0170 accepted that for a change
with no compatible intermediate state; this one has one). Nothing in the new
release reads the ``users`` columns. A later revision drops them.

What the expand-only window costs: a preference, device registration or
delegation the OLD release writes between this migration and the container
roll lands in the ``users`` columns and is not seen by the new release (the
person sets it again), and rolling the APPLICATION back without this
revision's downgrade shows the old release the values as they were at
migration time. Run the downgrade with an application rollback.

Backfill, once (only on the run that adds the column, so a re-run never
overwrites what people have since changed per workspace):

* ``notification_prefs``: the account's value onto every membership it has.
  Nobody's delivery changes on deploy.
* ``device_tokens``: only for an account with exactly one membership, and only
  while that membership is active. An account several workspaces share gets
  none: the old column does not say which workspace the phone is signed in
  to, and copying it onto each would keep every workspace pushing its
  notices (invoice number, vendor, amount) to a phone signed in to another,
  with no session able to unregister the copy in a workspace the person does
  not open again. The app registers on every sign-in, so such a phone is
  registered again, for the right membership, the next time it is opened.
* ``delegate_to_id`` / ``delegate_until``: the same rule, sole and active, and
  only when the delegate is an active member of that workspace today. A
  pointer at someone whose membership had already ended was inert, and no
  later ending would ever clear it, so it is not carried over to wake when
  they are reactivated. A shared account's
  delegation routed nowhere before this revision (§698) and was cleared when
  the account left a workspace (§703); copying it onto each membership would
  have woken it in workspaces where the delegate was never chosen.

Downgrade: copies each account's membership values back onto ``users`` and
drops the membership columns. It REFUSES when the active memberships of one
account hold different values, since the account-keyed columns can hold only
one and picking one would silently discard the rest. (An ended membership is
not compared: it holds no devices and no delegation by construction.)

Revision ID: 0178_membership_preferences
Revises: 0177_backed_owner_claims
Create Date: 2026-12-09

27 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.

CONTROL PLANE ONLY: gated on ``organizations`` existing, so it no-ops on every
tenant (no tenant table holds any of these: in-app notification rows are
tenant data and are untouched). Mirrors ``models/membership.py`` so a
``create_all`` control plane matches a migrated one
(``tests/test_schema_build_parity.py``). Idempotent: ``ADD COLUMN IF NOT
EXISTS``, each backfill gated on its column having been absent.
"""

from sqlalchemy import text

from alembic import op

revision = "0178_membership_preferences"
down_revision = "0177_backed_owner_claims"
branch_labels = None
depends_on = None


def _is_control_db() -> bool:
    """The control DB is the one with the ``organizations`` table."""
    bind = op.get_bind()
    return (
        bind.execute(
            text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = 'organizations'"
            )
        ).scalar()
        is not None
    )


def _has_column(table: str, column: str) -> bool:
    bind = op.get_bind()
    return (
        bind.execute(
            text(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = :t AND column_name = :c"
            ),
            {"t": table, "c": column},
        ).scalar()
        is not None
    )


def upgrade() -> None:
    if not _is_control_db():
        return

    if not _has_column("memberships", "notification_prefs"):
        op.execute(
            "ALTER TABLE memberships ADD COLUMN IF NOT EXISTS notification_prefs jsonb "
            "NOT NULL DEFAULT '{}'"
        )
        if _has_column("users", "notification_prefs"):
            op.execute(
                """
                UPDATE memberships m SET notification_prefs = u.notification_prefs
                FROM users u
                WHERE u.id = m.user_id AND u.notification_prefs <> '{}'::jsonb
                """
            )

    if not _has_column("memberships", "device_tokens"):
        op.execute(
            "ALTER TABLE memberships ADD COLUMN IF NOT EXISTS device_tokens jsonb "
            "NOT NULL DEFAULT '{}'"
        )
        if _has_column("users", "device_tokens"):
            op.execute(
                """
                UPDATE memberships m SET device_tokens = u.device_tokens
                FROM users u
                WHERE u.id = m.user_id AND m.is_active
                  AND u.device_tokens <> '{}'::jsonb
                  AND (SELECT count(*) FROM memberships x WHERE x.user_id = u.id) = 1
                """
            )

    if not _has_column("memberships", "delegate_to_id"):
        op.execute("ALTER TABLE memberships ADD COLUMN IF NOT EXISTS delegate_to_id uuid")
        op.execute("ALTER TABLE memberships ADD COLUMN IF NOT EXISTS delegate_until timestamptz")
        if _has_column("users", "delegate_to_id"):
            # Sole, active membership only: see the module docstring.
            op.execute(
                """
                UPDATE memberships m
                SET delegate_to_id = u.delegate_to_id, delegate_until = u.delegate_until
                FROM users u
                WHERE u.id = m.user_id AND m.is_active
                  AND u.delegate_to_id IS NOT NULL
                  AND (SELECT count(*) FROM memberships x WHERE x.user_id = u.id) = 1
                  AND EXISTS (
                      SELECT 1 FROM memberships d
                      WHERE d.user_id = u.delegate_to_id
                        AND d.organization_id = m.organization_id
                        AND d.is_active
                  )
                """
            )
    # A database left between the two delegation columns by an interrupted run.
    op.execute("ALTER TABLE memberships ADD COLUMN IF NOT EXISTS delegate_until timestamptz")


def downgrade() -> None:
    if not _is_control_db():
        return
    if not _has_column("memberships", "notification_prefs"):
        return
    bind = op.get_bind()
    differing = bind.execute(
        text(
            """
            SELECT count(*) FROM (
                SELECT user_id FROM memberships
                WHERE is_active
                GROUP BY user_id
                HAVING count(DISTINCT notification_prefs) > 1
                    OR count(DISTINCT device_tokens) > 1
                    OR count(DISTINCT (
                        coalesce(delegate_to_id::text, '') || '|' ||
                        coalesce(delegate_until::text, '')
                    )) > 1
            ) d
            """
        )
    ).scalar()
    if differing:
        raise RuntimeError(
            f"{differing} account(s) hold different notification preferences, push "
            "devices or out-of-office delegations in different workspaces; the "
            "account-keyed columns can hold only one value each. List them with: "
            "SELECT user_id FROM memberships WHERE is_active GROUP BY user_id HAVING "
            "count(DISTINCT notification_prefs) > 1 OR count(DISTINCT device_tokens) > 1 "
            "OR count(DISTINCT (delegate_to_id, delegate_until)) > 1; then make each "
            "account's active memberships agree before downgrading (push devices "
            "register again at the next sign-in, so emptying device_tokens for those "
            "accounts loses nothing that does not come back)."
        )
    # Every ACTIVE membership of an account agrees, so any one of them is the
    # value; an account with none takes its oldest (nothing reads the
    # settings of someone who can act nowhere).
    op.execute(
        """
        UPDATE users u
        SET notification_prefs = m.notification_prefs,
            device_tokens = m.device_tokens,
            delegate_to_id = m.delegate_to_id,
            delegate_until = m.delegate_until
        FROM (
            SELECT DISTINCT ON (user_id) *
            FROM memberships
            ORDER BY user_id, is_active DESC, created_at, id
        ) m
        WHERE m.user_id = u.id
        """
    )
    op.execute("ALTER TABLE memberships DROP COLUMN IF EXISTS delegate_until")
    op.execute("ALTER TABLE memberships DROP COLUMN IF EXISTS delegate_to_id")
    op.execute("ALTER TABLE memberships DROP COLUMN IF EXISTS device_tokens")
    op.execute("ALTER TABLE memberships DROP COLUMN IF EXISTS notification_prefs")
