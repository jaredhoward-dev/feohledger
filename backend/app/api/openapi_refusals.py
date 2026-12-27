"""The 422 body the internal OpenAPI schema documents, as the app sends it.

FastAPI documents every operation that takes input with one 422 shape,
``HTTPValidationError``: ``{"detail": [{"loc", "msg", "type"}, ...]}``. That is
the body of a request that failed *model* validation. But a 422 is also the
status the handlers use for a refusal of a request's *content* once it has
parsed: an unknown ``sort`` key (``api/sorting.resolve_order_by``), a weak
password, an unaccepted Terms version, an invalid report spec, a malformed
custom domain. Those raise ``HTTPException(422, detail=...)``, whose body is
``{"detail": <text>}`` or ``{"detail": <coded refusal>}``
(``api/refusals.coded_refusal``: ``{"code", "message", "params"}``), and a
handful of older routes send another object (``{"message", "errors"}`` from a
workflow import). Against the documented array, every one of those was a body
the schema said could not happen, so a client generator typed the 422 wrong and
a schema fuzzer reported it on every operation that can refuse.

Moving each refusal to a different status would break every client that reads
them, so the schema states what is sent instead: each operation's 422 is
``HTTPValidationError`` or ``HTTPRefusal``. Applied to every operation that
already documents a 422, which is every one with any input to refuse.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel

from app.schemas.action_verdict import CodedRefusal

REFUSAL_SCHEMA = "HTTPRefusal"
CODED_REFUSAL_SCHEMA = "CodedRefusal"
VALIDATION_SCHEMA = "HTTPValidationError"

_REF = "#/components/schemas/{model}"


class HTTPRefusal(BaseModel):
    """A handler's refusal of a request that parsed: text, a coded refusal, or
    (older routes) another object."""

    detail: str | CodedRefusal | dict[str, Any]


def _refusal_components() -> dict[str, Any]:
    # `CodedRefusal` is the action-verdict model, already a component when a
    # list row carries a verdict; it is the same `{code, message, params}`.
    schema = HTTPRefusal.model_json_schema(ref_template=_REF)
    defs = schema.pop("$defs", {})
    return {**defs, REFUSAL_SCHEMA: schema}


def annotate_refusals(schema: dict[str, Any]) -> dict[str, Any]:
    """Document both 422 bodies on every operation that documents one, in place."""
    components = schema.setdefault("components", {}).setdefault("schemas", {})
    components.update(_refusal_components())
    body = {
        "anyOf": [
            {"$ref": _REF.format(model=VALIDATION_SCHEMA)},
            {"$ref": _REF.format(model=REFUSAL_SCHEMA)},
        ]
    }
    for item in (schema.get("paths") or {}).values():
        for operation in item.values():
            if not isinstance(operation, dict):
                continue
            response = (operation.get("responses") or {}).get("422")
            if response is None:
                continue
            response["description"] = "Validation error, or a refusal of the request's content"
            response["content"] = {"application/json": {"schema": dict(body)}}
    return schema


def install_refusal_responses(app: FastAPI) -> None:
    """Wrap ``app.openapi`` so the cached schema documents both 422 bodies once."""
    generate = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            app.openapi_schema = annotate_refusals(generate())
        return app.openapi_schema

    app.openapi = openapi  # type: ignore[method-assign]


def refusal_responses(described: dict[int, str]) -> dict[int | str, dict[str, Any]]:
    """``responses=`` entries for the 400 / 404 / 409 a route refuses with.

    FastAPI does not document a status the code raises, so each route lists its
    own, a same-module helper's included; ``tests/test_refusal_declarations.py``
    fails when one is missing (decisions §960, §993). The body is ``HTTPRefusal``:
    the text or coded refusal the ``HTTPException`` carries.
    """
    return {code: {"model": HTTPRefusal, "description": text} for code, text in described.items()}
