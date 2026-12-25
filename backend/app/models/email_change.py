"""A person's request to change their own account's address (control plane;
``docs/decisions.md`` §952).

One row per account at most (``user_id`` is unique): asking again replaces it,
so only the newest mailed link works. The row is deleted when it is confirmed
or cancelled, and purged once it has expired (``services/email_change``); what
happened is in the audit trails.

* ``previous_email``: the account's address when it asked. Confirmation needs
  the account to still have it, so a rename by an admin or a directory in
  between ends the request.
* ``new_email``: unproved until the mailed link is confirmed, and never shown
  to anyone but the person.
* ``token_hash``: SHA-256 of the 32-byte random token in the mailed link. The
  token itself is never stored.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class EmailChangeRequest(Base):
    __tablename__ = "email_change_requests"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    previous_email: Mapped[str] = mapped_column(String(320), nullable=False)
    new_email: Mapped[str] = mapped_column(String(320), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
