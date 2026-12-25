"""Who last wrote a workspace's access-bearing settings (control plane) — #614 Phase 3.

Why
---
``docs/decisions.md`` §703. A partner's staff can administer a client
("child") workspace through a partner-path membership. When that membership
ends (the staffer is offboarded from the partner, or the partner detaches the
child), what they last configured in the child stops granting anything until
the child's owner or one of its independent admins confirms it again
(``services/config_suspension``). This table is how the end finds those items.

One row per configured item: ``kind`` names the setting family and
``item_key`` the item within it (``sso`` / ``sso``; ``credential`` / the
provider kind; ``webhook`` / the subscription id; ``custom_domain`` / the
domain; ``email_intake`` / ``email_intake``; ``control`` / the control's key,
``services/control_review``). Each item's writers upsert the
row in their own transaction (``services/config_suspension.record_write``).

Columns
-------
* ``label`` — what the item is called on screen (a provider name, a webhook
  URL's host, a domain). Never a secret.
* ``written_by_id`` — the account that last wrote it; NULL when no person did
  (the operator, a migration) or the item predates this table.
* ``written_by_independent`` — whether that writer was the owner or an
  independent admin when they wrote it (0175).
* ``suspended_at`` / ``suspended_reason`` / ``suspended_by_event`` — set when
  the writer's partner-path membership ended (the ``partner.members_ended``
  reason); while set, the item's one reader treats it as absent. On a
  ``control`` only the reason and the event are set: flagged for review, still
  in force, never suspended (``docs/decisions.md`` §948).
* ``confirmed_by_id`` / ``confirmed_at`` — the last re-confirmation, which
  clears the suspension and makes the confirmer its writer.

No foreign keys (the ``audit_outbox`` rule): the account ids are records, and
a workspace's rows are swept explicitly by ``tenant_deletion``. Mirrored by
migration 0173 so a ``create_all`` control plane and a migrated one match
(``tests/test_schema_build_parity.py``).
"""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class WorkspaceConfigWrite(Base):
    __tablename__ = "workspace_config_writes"
    __table_args__ = (
        # One row per item; its leading column serves "every item of this
        # workspace".
        UniqueConstraint(
            "organization_id", "kind", "item_key", name="uq_workspace_config_writes_item"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    kind: Mapped[str] = mapped_column(String(30), nullable=False)
    item_key: Mapped[str] = mapped_column(String(255), nullable=False)
    label: Mapped[str | None] = mapped_column(String(255))
    written_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    # Whether the writer was independent when they wrote it (§703, migration
    # 0175); NULL for no person, or a write older than the column.
    written_by_independent: Mapped[bool | None] = mapped_column(Boolean)
    written_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    suspended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    suspended_reason: Mapped[str | None] = mapped_column(String(50))
    suspended_by_event: Mapped[str | None] = mapped_column(String(100))
    confirmed_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
