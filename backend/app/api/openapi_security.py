"""Security schemes on the internal OpenAPI schema.

FastAPI only writes ``security`` onto an operation when a dependency is one of
its own ``fastapi.security`` classes. This app reads its credentials with plain
``Header(...)`` parameters (``deps.get_authenticated_user`` and friends), so
the generated schema declared no scheme at all and every operation looked
public. :func:`install_security_schemes` post-processes the schema instead of
rewriting the auth dependencies: it declares the two schemes the API accepts
and gives every operation an explicit ``security`` list, derived from which
first-class auth dependency the route's dependency tree reaches. A route that
reaches none (the health probe, sign-in, the signed webhooks, the public
reference pages) carries ``security: []``, the OpenAPI way of saying no scheme
applies, so a scanner or client generator does not guess.

The curated public contract (``api/v1_openapi.build_public_openapi``) builds
its own document and keeps its own single ``ApiKeyAuth`` scheme; this module
does not touch it.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator
from typing import Any

from fastapi import FastAPI
from fastapi.routing import APIRoute

BEARER_SCHEME = "BearerAuth"
API_KEY_SCHEME = "ApiKeyAuth"

# `{file_key:path}` in a route is `{file_key}` in the schema.
_PATH_CONVERTER = re.compile(r"\{(\w+):\w+\}")

SECURITY_SCHEMES: dict[str, dict[str, Any]] = {
    BEARER_SCHEME: {
        "type": "http",
        "scheme": "bearer",
        "bearerFormat": "JWT",
        "description": (
            "`Authorization: Bearer <token>`: an employee or supplier-portal "
            "access token from sign-in, or, on `/api/scim/v2`, the tenant's "
            "SCIM bearer token."
        ),
    },
    API_KEY_SCHEME: {
        "type": "apiKey",
        "in": "header",
        "name": "X-API-Key",
        "description": "Per-organization API key for the public `/api/v1` surface.",
    },
}


def _auth_dependencies() -> dict[Callable, str]:
    """Each first-class auth dependency, mapped to the scheme it reads.

    The same set ``tests/test_rbac.py::PRIMARY_AUTH_DEPENDENCIES`` treats as the
    auth guarantee, plus the SCIM bearer resolver. Imported lazily: this module
    is imported by ``app.main`` before the routers are.
    """
    from app.api.deps import get_api_key_principal, get_authenticated_user, get_current_user
    from app.api.portal_deps import get_authenticated_vendor_user, get_current_vendor_user
    from app.api.scim import get_scim_tenant

    return {
        get_current_user: BEARER_SCHEME,
        get_authenticated_user: BEARER_SCHEME,
        get_current_vendor_user: BEARER_SCHEME,
        get_authenticated_vendor_user: BEARER_SCHEME,
        get_scim_tenant: BEARER_SCHEME,
        get_api_key_principal: API_KEY_SCHEME,
    }


def _iter_dependants(dependant) -> Iterator:
    yield dependant
    for sub in getattr(dependant, "dependencies", None) or ():
        yield from _iter_dependants(sub)


def route_security(route: APIRoute, auth: dict[Callable, str] | None = None) -> list[dict]:
    """The OpenAPI ``security`` list for one route; ``[]`` when none applies."""
    if auth is None:
        auth = _auth_dependencies()
    schemes = {
        auth[dep.call]
        for dep in _iter_dependants(route.dependant)
        if getattr(dep, "call", None) in auth
    }
    return [{name: []} for name in sorted(schemes)]


def _iter_routes(app: FastAPI) -> Iterable[tuple[str, set[str], APIRoute]]:
    from fastapi.routing import iter_route_contexts

    for ctx in iter_route_contexts(app.routes):
        if isinstance(ctx.route, APIRoute):
            yield ctx.path, ctx.methods or set(), ctx.route


def annotate_security(app: FastAPI, schema: dict[str, Any]) -> dict[str, Any]:
    """Declare the schemes and stamp ``security`` on every operation, in place."""
    auth = _auth_dependencies()
    components = schema.setdefault("components", {})
    components["securitySchemes"] = dict(SECURITY_SCHEMES)
    paths = schema.get("paths") or {}
    for path, methods, route in _iter_routes(app):
        item = paths.get(_PATH_CONVERTER.sub(r"{\1}", path))
        if not item:
            continue
        security = route_security(route, auth)
        for method in methods:
            operation = item.get(method.lower())
            if operation is not None:
                operation["security"] = security
    return schema


def install_security_schemes(app: FastAPI) -> None:
    """Wrap ``app.openapi`` so the cached schema is annotated once."""
    generate = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            app.openapi_schema = annotate_security(app, generate())
        return app.openapi_schema

    app.openapi = openapi  # type: ignore[method-assign]
