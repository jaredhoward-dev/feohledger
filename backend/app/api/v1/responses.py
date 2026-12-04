"""The error responses every ``/api/v1`` route can return, for the published spec.

FastAPI documents only a route's 200 and its validation 422 on its own, so
before this the published contract (``api/v1_openapi``) was silent on the
refusals the API-key dependencies raise on EVERY route: an integrator's
generated client had no type for a 401, 402, 403 or 429, nor any mention of
``Retry-After``. They are declared once here and applied on the ``/v1`` router
itself, so a new ``/v1`` route inherits them; a route adds only what it raises
of its own (``NOT_FOUND``).

The bodies are the ones FastAPI serialises from the ``HTTPException`` each
dependency raises (``app/api/deps.py``), not a new envelope:

* 401 ``get_api_key_principal`` — ``{"detail": "Invalid API key"}`` and
  ``WWW-Authenticate: ApiKey``, one opaque answer for every key failure;
* 402 ``require_api_entitlement`` — the coded ``plan_feature_required`` refusal;
* 403 ``require_api_scope`` — a plain-string ``detail``;
* 429 the per-key limiter — the coded ``rate_limited`` refusal and
  ``Retry-After`` (``services/rate_limit.RateLimitExceeded``).
"""

from __future__ import annotations

from typing import Any

from app.schemas.public_v1 import V1CodedError, V1Error

#: Applied to the whole ``/v1`` router (``api/v1/invoices.py``).
API_KEY_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {
        "model": V1Error,
        "description": (
            "Missing, unknown or revoked API key. The same body for every cause, "
            "so it does not say which keys exist."
        ),
        "headers": {
            "WWW-Authenticate": {
                "description": "Always `ApiKey`.",
                "schema": {"type": "string"},
            }
        },
    },
    402: {
        "model": V1CodedError,
        "description": (
            "The organization's plan does not include the public API. "
            "`detail.code` is `plan_feature_required`; `detail.params.feature` "
            "names the missing feature."
        ),
    },
    403: {"model": V1Error, "description": "The API key lacks the scope this operation needs."},
    429: {
        "model": V1CodedError,
        "description": (
            "This API key is over its per-minute request cap. `detail.code` is "
            "`rate_limited`. Retry after the `Retry-After` header's seconds."
        ),
        "headers": {
            "Retry-After": {
                "description": "Seconds until the key may call again.",
                "schema": {"type": "integer"},
            }
        },
    },
}

#: For a route that looks a single resource up by id.
NOT_FOUND: dict[int | str, dict[str, Any]] = {
    404: {
        "model": V1Error,
        "description": "No such resource in this API key's organization.",
    },
}
