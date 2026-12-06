"""Per-source unseal budget for a public webhook that opens a tenant's sealed key
before it can check the signature (decisions §525, §662).

Opening a sealed credential block costs a KMS ``Decrypt`` unless the in-process
DEK cache holds its data key, so a caller cycling well-formed signatures across
tenants could otherwise buy one per request. The budget is the number of
DISTINCT tenants a source address has failed against in a window: only an
opening that then verified nothing counts (a wrong signature, or a key that
could not be opened), so a genuine sender never spends it, and a provider's
shared address serving one misconfigured tenant never spends it for the rest.
There is deliberately no per-tenant budget: anyone who knows a slug could spend
it and drop that tenant's genuine deliveries.

Redis unreachable FAILS OPEN: the budget guards KMS cost, not correctness.

Each route family keeps its own ``scope`` and limits: the ERP routes
(``api/erp_webhook``, generic + Merge.dev) and the payment webhook
(``api/payments``) both call this module, so there is one implementation.
"""

from __future__ import annotations

import logging

from fastapi import Request

from app.services.rate_limit import (
    RateLimitExceeded,
    auth_identity_key,
    check_auth_failures,
    record_auth_failure,
    resolve_client_ip,
)

logger = logging.getLogger(__name__)


def _source_key(request: Request) -> str:
    """The caller's address, digested so it is never a Redis key in the clear."""
    return auth_identity_key(str(resolve_client_ip(request) or "unknown"))


async def unseal_budget_open(
    request: Request, *, scope: str, limit: int, window_seconds: int
) -> bool:
    """Has this delivery's source budget left? Read-only: nothing is counted
    here, only by :func:`record_unverified_unseal`."""
    try:
        await check_auth_failures(
            scope, _source_key(request), limit=limit, window_seconds=window_seconds
        )
    except RateLimitExceeded:
        return False
    except Exception as exc:  # noqa: BLE001 — Redis unreachable: fail open
        logger.warning("%s: unseal budget unavailable (%s)", scope, exc.__class__.__name__)
    return True


async def record_unverified_unseal(
    request: Request, org, *, scope: str, window_seconds: int
) -> None:
    """Count one opening of ``org``'s key that verified nothing. The TENANT is
    the member, so the count is distinct tenants. Best effort: Redis down
    records nothing."""
    try:
        await record_auth_failure(
            scope,
            _source_key(request),
            window_seconds=window_seconds,
            member=auth_identity_key(str(org.id)),  # digested like the source
        )
    except Exception as exc:  # noqa: BLE001 — Redis unreachable: fail open
        logger.warning("%s: unseal budget unavailable (%s)", scope, exc.__class__.__name__)
