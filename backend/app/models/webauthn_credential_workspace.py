"""What one workspace knows of one of an account's passkeys (control plane).

Why
---
``docs/decisions.md`` §951. A passkey belongs to the ACCOUNT, and every
workspace on a platform subdomain shares one relying party, so one passkey can
be presented in several workspaces. ``WebAuthnCredential.last_used_at`` and
``name`` are the account's: shown to a session one workspace's identity
provider established, a last use that matches no sign-in there says the person
signs in somewhere else.

One row per (credential, membership):

* ``last_used_at`` — the last time this passkey was accepted IN THIS
  WORKSPACE, at sign-in or at a step-up. NULL: not since this table existed.
* ``registered_here`` — the passkey was registered from a session in this
  workspace, so its label was typed here and may be shown here.

No backfill: nothing in the control plane says which workspace an earlier use
or registration was in.

Both foreign keys cascade: the row describes a pair and means nothing without
either half, so removing the passkey, leaving or being removed from the
workspace, and erasing the account all take it. Written only by
``services/passkey_workspaces``. Mirrored by migration 0205.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class WebAuthnCredentialWorkspace(Base):
    __tablename__ = "webauthn_credential_workspaces"

    credential_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("webauthn_credentials.id", ondelete="CASCADE"),
        primary_key=True,
    )
    # Indexed for the cascade from `memberships`: the primary key leads with
    # the credential.
    membership_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("memberships.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    registered_here: Mapped[bool] = mapped_column(
        nullable=False, default=False, server_default=text("false")
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
