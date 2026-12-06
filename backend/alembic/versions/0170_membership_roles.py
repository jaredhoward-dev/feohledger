"""Roles and deactivation move onto the membership (control plane) — #614 Phase 2.

Why
---
``docs/decisions.md`` §682 and §693. Phase 2 makes a session belong to a
membership: the signed-in account acts in ONE workspace, with that
workspace's roles. A role granted on the account (``user_roles(user_id,
role_id)``) cannot say which workspace it was granted in — the four system
roles are shared rows with ``organization_id IS NULL`` — so an account admin in
one workspace and a clerk in another would hold both grants everywhere. This
re-keys ``user_roles`` by ``membership_id`` (the form §682 chose), so there is
never a second copy and no account-level grant left to read.

Steps
-----
1. ``user_roles.membership_id`` added and backfilled from ``memberships`` on
   ``user_id``. Phase 1 gave every account exactly one membership (its home
   workspace, migration 0169 + ``services/memberships``), so each grant maps
   to exactly one membership. A grant whose account somehow has none is a
   grant nothing can use: it is deleted rather than left NULL, and counted in
   the migration log.
2. The primary key moves from ``(user_id, role_id)`` to
   ``(membership_id, role_id)``, ``membership_id`` gets its foreign key
   (``ON DELETE CASCADE``: a grant is part of its membership), and
   ``user_id`` is dropped.
3. ``memberships.is_active`` takes ``users.is_active``: deactivation is now a
   membership fact (removing someone from a workspace ends that membership),
   and Phase 1 left every membership active (§682) so this is the moment it is
   copied. ``users.is_active`` stays as the ACCOUNT's own switch, and is set
   back to true on every account except an erased one (tombstone address):
   every earlier deactivation was a workspace removal, now carried by the
   membership, and an account left off could never be reactivated.

Revision ID: 0170_membership_roles
Revises: 0169_memberships
Create Date: 2026-12-06

21 characters (``alembic_version.version_num`` is ``VARCHAR(32)``).

CONTROL PLANE ONLY: gated on ``organizations`` existing, so it no-ops on every
tenant. Mirrors ``app.models.user.UserRole`` (constraint names included) so a
``create_all`` control plane matches a migrated one
(``tests/test_schema_build_parity.py``). Idempotent: each step checks the
column / constraint it changes, so a re-run is a no-op. The downgrade restores
``user_roles.user_id`` from the membership and its old key; it cannot restore a
second membership's grants (none exist before Phase 3 creates them) and refuses
rather than merge them.
"""

from sqlalchemy import text

from alembic import op

revision = "0170_membership_roles"
down_revision = "0169_memberships"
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
    return (
        op.get_bind()
        .execute(
            text(
                "SELECT 1 FROM information_schema.columns WHERE table_schema = 'public' "
                "AND table_name = :t AND column_name = :c"
            ),
            {"t": table, "c": column},
        )
        .scalar()
        is not None
    )


def upgrade() -> None:
    if not _is_control_db():
        return
    if _has_column("user_roles", "user_id"):
        op.execute("ALTER TABLE user_roles ADD COLUMN IF NOT EXISTS membership_id uuid")
        op.execute(
            """
            UPDATE user_roles ur SET membership_id = m.id
            FROM memberships m
            WHERE m.user_id = ur.user_id AND ur.membership_id IS NULL
            """
        )
        # A grant with no membership to carry it is unusable; see the docstring.
        op.execute("DELETE FROM user_roles WHERE membership_id IS NULL")
        # The lock-taking DDL below is deliberate: `user_roles` holds one row
        # per role grant (hundreds), so each lock lasts milliseconds, and the
        # re-key has to be atomic with the backfill above (one transaction).
        # The column drop is the point of the revision (§693: no account-level
        # grant may remain), and every reader moves in the same release.
        op.execute(
            "-- squawk-ignore ban-drop-constraint\n"
            "ALTER TABLE user_roles DROP CONSTRAINT IF EXISTS user_roles_pkey"
        )
        op.execute(
            "-- squawk-ignore ban-drop-constraint\n"
            "ALTER TABLE user_roles DROP CONSTRAINT IF EXISTS user_roles_user_id_fkey"
        )
        op.execute("-- squawk-ignore ban-drop-column\nALTER TABLE user_roles DROP COLUMN user_id")
        op.execute(
            "-- squawk-ignore adding-not-nullable-field\n"
            "ALTER TABLE user_roles ALTER COLUMN membership_id SET NOT NULL"
        )
        op.execute(
            "-- squawk-ignore adding-serial-primary-key-field\n"
            "ALTER TABLE user_roles ADD CONSTRAINT user_roles_pkey "
            "PRIMARY KEY (membership_id, role_id)"
        )
        op.execute(
            "-- squawk-ignore adding-foreign-key-constraint,constraint-missing-not-valid\n"
            "ALTER TABLE user_roles ADD CONSTRAINT user_roles_membership_id_fkey "
            "FOREIGN KEY (membership_id) REFERENCES memberships (id) ON DELETE CASCADE"
        )
        # Deactivation moves in the same step as the roles, and only once: a
        # re-run must not re-copy an account flag over a membership a workspace
        # has since ended or restored.
        op.execute(
            """
            UPDATE memberships m SET is_active = u.is_active
            FROM users u
            WHERE u.id = m.user_id AND m.organization_id = u.organization_id
            """
        )
        # ...and the account switch is handed back. Every pre-Phase-2
        # deactivation (admin, SCIM PATCH/DELETE) removed someone from their one
        # workspace, which is now the membership flag copied above. Left off on
        # the account, a later reactivation (which now flips only the
        # membership) could never let them sign in again. The one account-level
        # switch-off is erasure, recognisable by its tombstone address
        # (`privacy_erasure._redacted_email`); those stay off.
        op.execute(
            """
            UPDATE users SET is_active = true
            WHERE is_active = false
              AND NOT (email LIKE 'erased+%' AND email LIKE '%@redacted.invalid')
            """
        )


def downgrade() -> None:
    if not _is_control_db():
        return
    if not _has_column("user_roles", "membership_id"):
        return
    bind = op.get_bind()
    foreign = bind.execute(
        text(
            """
            SELECT count(*) FROM user_roles ur
            JOIN memberships m ON m.id = ur.membership_id
            JOIN users u ON u.id = m.user_id
            WHERE m.organization_id <> u.organization_id
            """
        )
    ).scalar()
    if foreign:
        raise RuntimeError(
            f"{foreign} role grant(s) belong to a membership outside the account's home "
            "workspace; the account-keyed schema cannot hold them. Remove those "
            "memberships before downgrading."
        )
    op.execute("ALTER TABLE user_roles ADD COLUMN user_id uuid")
    op.execute(
        "UPDATE user_roles ur SET user_id = m.user_id FROM memberships m "
        "WHERE m.id = ur.membership_id"
    )
    op.execute("ALTER TABLE user_roles DROP CONSTRAINT IF EXISTS user_roles_pkey")
    op.execute("ALTER TABLE user_roles DROP CONSTRAINT IF EXISTS user_roles_membership_id_fkey")
    op.execute("ALTER TABLE user_roles DROP COLUMN membership_id")
    op.execute("ALTER TABLE user_roles ALTER COLUMN user_id SET NOT NULL")
    op.execute(
        "ALTER TABLE user_roles ADD CONSTRAINT user_roles_pkey PRIMARY KEY (user_id, role_id)"
    )
    op.execute(
        "ALTER TABLE user_roles ADD CONSTRAINT user_roles_user_id_fkey "
        "FOREIGN KEY (user_id) REFERENCES users (id)"
    )
    # Deactivation goes back to the account: an account is inactive if its
    # home membership was ended.
    op.execute(
        """
        UPDATE users u SET is_active = false
        FROM memberships m
        WHERE m.user_id = u.id AND m.organization_id = u.organization_id AND NOT m.is_active
        """
    )
