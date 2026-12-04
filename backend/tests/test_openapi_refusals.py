"""The internal OpenAPI schema and the app agree on what goes over the wire.

A schema fuzzer (Schemathesis) found two kinds of disagreement (decisions §676):

* **Response bodies the schema said could not happen.** Every operation with
  input documents a 422 as FastAPI's ``HTTPValidationError`` (an array of
  ``{loc, msg, type}``), but a handler's own refusal of a request that parsed
  is ``{"detail": text}`` or ``{"detail": coded refusal}``.
  ``app/api/openapi_refusals.py`` documents both; this file pins that it does,
  on every operation, and that the bodies the handlers really build fit it.
* **Requests the schema forbids that the app accepted.** Lax pydantic read
  ``0`` / ``"yes"`` as a boolean and ``"0"`` as a date, a brand URL override
  took ``null`` its schema did not list, and a money input took the JSON
  integer its schema did not list. Each is pinned below on the model or the
  route that owns it.

No database: the schema is built from the route table and the models are
validated in-process.
"""

from __future__ import annotations

from datetime import date

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute, iter_route_contexts
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import column

from app.api.openapi_refusals import (
    CODED_REFUSAL_SCHEMA,
    REFUSAL_SCHEMA,
    VALIDATION_SCHEMA,
    HTTPRefusal,
)
from app.api.refusals import coded_refusal
from app.api.sorting import SortParams, resolve_order_by
from app.main import app
from app.schemas.dates import IsoDate
from app.schemas.money import ExactMoneyInput, OptionalExactMoneyInput
from app.schemas.notification import NotificationPrefsUpdate
from app.schemas.organization import BrandConfig, UpdateChatNotificationsRequest

#: The operations the trial run reported as answering outside their schema.
REPORTED_RESPONSE_MISMATCHES = [
    ("get", "/api/credit-memos"),
    ("get", "/api/exceptions"),
    ("get", "/api/vendors"),
    ("post", "/api/auth/delegation"),
    ("post", "/api/auth/legal-acceptance"),
    ("post", "/api/auth/reset-password"),
    ("post", "/api/enrichment/vendors/consolidation/merge"),
    ("post", "/api/portal/auth/reset-password"),
    ("post", "/api/privacy/dsar"),
    ("post", "/api/reports"),
    ("post", "/api/reports/run"),
    ("post", "/api/workflows/import"),
    ("post", "/api/workspace-lookup"),
    ("put", "/api/organization/branding/custom-domains"),
    ("put", "/api/organization/chat-notifications"),
    ("put", "/api/organization/chat-notifications/webhook"),
    ("put", "/api/organization/data-residency"),
    ("put", "/api/organization/match-rules/commodities/{gl_account}"),
    ("put", "/api/organization/match-rules/organization"),
    ("put", "/api/organization/sso"),
    ("put", "/api/retention-policy"),
]


def _operations():
    for path, item in app.openapi()["paths"].items():
        for method, operation in item.items():
            if isinstance(operation, dict) and "responses" in operation:
                yield path, method, operation


def _refs(response: dict) -> set[str]:
    schema = response["content"]["application/json"]["schema"]
    return {arm["$ref"].rsplit("/", 1)[-1] for arm in schema.get("anyOf", [])}


# ---------- 422 bodies -------------------------------------------------------


def test_every_documented_422_names_both_bodies():
    wrong = [
        f"{method.upper()} {path}"
        for path, method, op in _operations()
        if "422" in op["responses"]
        and _refs(op["responses"]["422"]) != {VALIDATION_SCHEMA, REFUSAL_SCHEMA}
    ]
    assert not wrong, wrong


def test_the_sweep_is_not_vacuous():
    documented = [op for _, _, op in _operations() if "422" in op["responses"]]
    assert len(documented) > 500


def test_refusal_components_are_declared():
    schemas = app.openapi()["components"]["schemas"]
    assert {VALIDATION_SCHEMA, REFUSAL_SCHEMA, CODED_REFUSAL_SCHEMA} <= set(schemas)
    assert schemas[REFUSAL_SCHEMA]["required"] == ["detail"]


@pytest.mark.parametrize(("method", "path"), REPORTED_RESPONSE_MISMATCHES)
def test_each_reported_operation_documents_the_refusal(method, path):
    operation = app.openapi()["paths"][path][method]
    assert REFUSAL_SCHEMA in _refs(operation["responses"]["422"])


@pytest.mark.parametrize(
    "detail",
    [
        # Plain text: retention policy, reports, chat settings, privacy DSAR.
        "Unknown record class: foo",
        # A coded refusal: passwords, legal acceptance, workspace lookup, merge.
        coded_refusal("password_too_short", "Too short.", min_length=12),
        # The workflow import's older object.
        {"message": "Invalid workflow", "errors": ["step 1: missing type"]},
    ],
)
def test_the_bodies_handlers_build_fit_the_refusal_schema(detail):
    HTTPRefusal.model_validate({"detail": detail})


def test_the_shared_sort_refusal_fits_the_refusal_schema():
    """The list endpoints' 422 (`GET /api/vendors?sort=bogus` and every sibling)."""
    with pytest.raises(HTTPException) as caught:
        resolve_order_by(
            SortParams(field="bogus", order="asc"),
            {"name": column("name")},
            id_column=column("id"),
            default=[],
        )
    assert caught.value.status_code == 422
    HTTPRefusal.model_validate({"detail": caught.value.detail})


# ---------- requests the schema forbids --------------------------------------


@pytest.mark.parametrize("bad", ["0", "1700000000", "2026-01-01T00:00:00Z", "20260101"])
def test_iso_date_refuses_what_format_date_forbids(bad):
    with pytest.raises(ValidationError):
        TypeAdapter(IsoDate).validate_python(bad)


def test_iso_date_reads_a_calendar_date():
    assert TypeAdapter(IsoDate).validate_python("2026-02-28") == date(2026, 2, 28)
    with pytest.raises(ValidationError):
        TypeAdapter(IsoDate).validate_python("2026-02-30")


def test_verify_signatures_reads_its_range_as_iso_dates():
    route = next(
        ctx.route
        for ctx in iter_route_contexts(app.routes)
        if isinstance(ctx.route, APIRoute) and ctx.path == "/api/audit/verify-signatures"
    )
    params = {p.name: p for p in route.dependant.query_params}
    for name in ("start", "end"):
        with pytest.raises(ValidationError):
            TypeAdapter(params[name].field_info.annotation).validate_python("0")


@pytest.mark.parametrize("bad", [0, 1, "yes", "true", "off", 1.0])
def test_notification_channels_take_only_json_booleans(bad):
    with pytest.raises(ValidationError):
        NotificationPrefsUpdate.model_validate({"invoice_paid": {"email": bad}})
    NotificationPrefsUpdate.model_validate({"invoice_paid": {"email": False, "in_app": True}})


@pytest.mark.parametrize(
    "body", [{"enabled": 0}, {"enabled": "yes"}, {"events": {"invoice_paid": "true"}}]
)
def test_chat_settings_take_only_json_booleans(body):
    with pytest.raises(ValidationError):
        UpdateChatNotificationsRequest.model_validate(body)


@pytest.mark.parametrize("field", ["tenant_url_template", "sso_callback_base_url"])
def test_brand_url_overrides_document_the_null_they_accept(field):
    request = BrandConfig.model_json_schema(mode="validation")["properties"][field]
    assert {"type": "null"} in request["anyOf"]
    assert BrandConfig.model_validate({field: None}).model_dump()[field] == ""
    # The stored / returned value is never null.
    assert BrandConfig.model_json_schema(mode="serialization")["properties"][field]["type"] == (
        "string"
    )


@pytest.mark.parametrize("money_type", [ExactMoneyInput, OptionalExactMoneyInput])
def test_money_input_documents_the_integer_it_accepts(money_type):
    adapter = TypeAdapter(money_type)
    assert str(adapter.validate_python(250000)) == "250000"
    with pytest.raises(ValidationError):
        adapter.validate_python(1.5)
    types = {arm.get("type") for arm in adapter.json_schema()["anyOf"]}
    assert {"string", "integer"} <= types
    assert "number" not in types
