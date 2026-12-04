"""The internal OpenAPI schema declares how each operation authenticates.

`app/api/openapi_security.py` declares `BearerAuth` (employee / portal JWT, SCIM
token) and `ApiKeyAuth` (`/api/v1`), and stamps `security` on every operation
from the auth dependency its route reaches; a route that reaches none carries
`security: []`. No database: the schema is built from the route table.
"""

from __future__ import annotations

from app.api.openapi_security import (
    API_KEY_SCHEME,
    BEARER_SCHEME,
    _auth_dependencies,
)
from app.main import app
from tests.test_rbac import ALTERNATE_AUTH, PRIMARY_AUTH_DEPENDENCIES, PUBLIC_BY_DESIGN_KEYS


def _operations():
    for path, item in app.openapi()["paths"].items():
        for method, operation in item.items():
            if isinstance(operation, dict) and "responses" in operation:
                yield path, method, operation


def test_both_schemes_are_declared():
    schemes = app.openapi()["components"]["securitySchemes"]
    assert schemes[BEARER_SCHEME]["type"] == "http"
    assert schemes[BEARER_SCHEME]["scheme"] == "bearer"
    assert schemes[API_KEY_SCHEME] == {
        "type": "apiKey",
        "in": "header",
        "name": "X-API-Key",
        "description": schemes[API_KEY_SCHEME]["description"],
    }


def test_every_operation_states_its_security():
    missing = [f"{m.upper()} {p}" for p, m, op in _operations() if "security" not in op]
    assert not missing, missing


def test_the_scheme_map_covers_every_primary_auth_dependency():
    # A new first-class auth dependency added to the RBAC guard but not here
    # would leave its routes looking public in the schema.
    assert set(PRIMARY_AUTH_DEPENDENCIES) <= set(_auth_dependencies())


def test_known_routes_carry_the_expected_scheme():
    paths = app.openapi()["paths"]
    assert paths["/api/admin/users"]["get"]["security"] == [{BEARER_SCHEME: []}]
    assert paths["/api/portal/invoices"]["get"]["security"] == [{BEARER_SCHEME: []}]
    assert paths["/api/scim/v2/Users"]["get"]["security"] == [{BEARER_SCHEME: []}]
    assert paths["/api/v1/invoices"]["get"]["security"] == [{API_KEY_SCHEME: []}]
    # Public by design: no scheme applies.
    assert paths["/api/health"]["get"]["security"] == []
    assert paths["/api/auth/login"]["post"]["security"] == []
    # A `{name:path}` route is matched to its schema path too.
    assert paths["/api/invoices/file/{file_key}"]["get"]["security"] == [{BEARER_SCHEME: []}]


def test_every_operation_with_no_scheme_is_one_the_rbac_guard_admits():
    # `security: []` must mean "public by design or gated by its own
    # credential" (tests/test_rbac.py's two allowlists), never "the schema
    # missed this route's auth".
    allowed = {(m, p) for m, p in PUBLIC_BY_DESIGN_KEYS | set(ALTERNATE_AUTH)}
    unexplained = sorted(
        f"{m.upper()} {p}"
        for p, m, op in _operations()
        if op["security"] == []
        and p.startswith("/api")
        and (m.upper(), p[len("/api") :]) not in allowed
    )
    assert not unexplained, unexplained
