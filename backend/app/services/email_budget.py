"""The per-workspace budget on learning that an address has an account
elsewhere (decisions §291, §703).

One budget per workspace, shared by every path that can tell its caller an
address is taken by an account it cannot see: the admin "add user" path (an
invitation instead of a new account) and rename, SCIM's create and rename,
and SSO/SAML just-in-time provisioning. Checked BEFORE the lookup, so a
caller that has spent it learns nothing more; spent only when the answer
did depend on an account elsewhere.
"""

from __future__ import annotations

import uuid

from app.services.rate_limit import auth_identity_key, check_auth_failures, record_auth_failure

SCOPE = "admin_email_other_workspace"
LIMIT = 20
WINDOW_SECONDS = 3600


async def check(org_id: uuid.UUID, *, limit: int | None = None) -> None:
    """Raises ``RateLimitExceeded`` once this workspace has spent the budget."""
    await check_auth_failures(
        SCOPE, auth_identity_key(str(org_id)), limit=limit or LIMIT, window_seconds=WINDOW_SECONDS
    )


async def spend(org_id: uuid.UUID) -> None:
    await record_auth_failure(SCOPE, auth_identity_key(str(org_id)), window_seconds=WINDOW_SECONDS)
