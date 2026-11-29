"""One tenant per OAuth commerce store: a unique store index (control plane).

Why
---
`docs/decisions.md` §613. A commerce consent refuses a store another tenant
holds (§605) by the ERP's pattern — a Redis claim lock across tenants, then a
JSONB check under the org row lock. The ERP side also has the database refuse
it (migration 0117, §295), which catches what the lock cannot: Redis restarted
mid-connect, or the lock's TTL lapsing on a slow commit. This is the same
backstop for ``settings.commerce.oauth.(provider, external_tenant_id)``: two
tenants on one store would each push their receipts into its stock counts.

Like 0117, the index is over the OAuth block itself: the block is the one
record of the connection, and its only writers are the consent, the token
refresher and disconnect.

Revision ID: 0154_commerce_oauth_store_index
Revises: 0153_pending_object_deletions
Create Date: 2026-11-28

CONTROL PLANE ONLY: gated on the ``plans`` table, which only the control DB
has (a pre-Alembic tenant can hold an empty ``organizations`` copy). Idempotent
(``IF NOT EXISTS``). A control plane already holding two tenants on one store
refuses to upgrade, naming neither — resolve it by disconnecting one first
(0117's precedent: choosing which tenant keeps a store is an operator's call,
not a migration's).
"""

from sqlalchemy import text

from alembic import op

revision = "0154_commerce_oauth_store_index"
down_revision = "0153_pending_object_deletions"
branch_labels = None
depends_on = None

_INDEX = "uq_organizations_commerce_oauth_store"
_PROVIDER = "((settings -> 'commerce' -> 'oauth') ->> 'provider')"
_STORE = "((settings -> 'commerce' -> 'oauth') ->> 'external_tenant_id')"


def _is_control_plane() -> bool:
    return (
        op.get_bind()
        .execute(
            text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = 'plans'"
            )
        )
        .scalar()
        is not None
    )


def upgrade() -> None:
    if not _is_control_plane():
        return
    bind = op.get_bind()
    clash = bind.execute(
        text(
            f"SELECT count(*) FROM (SELECT 1 FROM organizations WHERE {_STORE} IS NOT NULL "
            f"GROUP BY {_PROVIDER}, {_STORE} HAVING count(*) > 1) AS d"
        )
    ).scalar()
    if clash:
        raise RuntimeError(
            f"{clash} commerce store(s) are connected to more than one tenant; disconnect "
            "the extra connection(s) before applying 0154 (decisions §613)."
        )
    op.execute(
        f"CREATE UNIQUE INDEX IF NOT EXISTS {_INDEX} ON organizations "
        f"({_PROVIDER}, {_STORE}) WHERE ({_STORE} IS NOT NULL)"
    )


def downgrade() -> None:
    if not _is_control_plane():
        return
    op.execute(f"DROP INDEX IF EXISTS {_INDEX}")
