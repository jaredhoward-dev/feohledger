"""Whether a second factor is required of an ACCOUNT (#614, ``docs/decisions.md``
§768).

A workspace switches on "require a second factor" for its members
(``settings.mfa.required``, :func:`app.services.mfa.org_requires_mfa`). The
password, the authenticator seed and the passkeys it is asking about belong to
the account, and one account can be a member of several workspaces. So the
requirement binds the account wherever it signs in: a second factor is
required of an account when ANY workspace it holds a membership in force in
requires one.

This is the one statement of that rule. Password sign-in, session renewal,
the account's own-proof test, first-factor enrolment, turning a factor off
and the wrong-workspace picker all read it, so none of them can answer for
the page's workspace alone.

What a caller may SAY about the answer is the caller's business. It is an
account fact: only someone who has proved the account's password (or holds
one of its factors) is answered differently because of another workspace,
and no workspace's audit trail records that the requirement came from
somewhere else.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.membership import Membership
from app.models.organization import Organization
from app.services import mfa


async def account_requires_second_factor(db: AsyncSession, user_id: uuid.UUID) -> bool:
    """True when any workspace the account is an active member of requires a
    second factor.

    A membership a workspace has ended does not count (that workspace no
    longer has the person), and neither does a pending invitation (the
    account has not joined). With the platform switch off
    (``FEOH_MFA_ENABLED=false``) nothing is required anywhere, as
    ``org_requires_mfa`` already answers.
    """
    if not settings.mfa_enabled:
        return False
    rows = await db.execute(
        select(Organization.settings).where(
            Organization.id.in_(
                select(Membership.organization_id).where(
                    Membership.user_id == user_id, Membership.is_active.is_(True)
                )
            )
        )
    )
    return any(mfa.org_requires_mfa(org_settings) for org_settings in rows.scalars())
