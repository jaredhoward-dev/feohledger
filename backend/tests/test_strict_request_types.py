"""A calendar date or a yes/no in a request is read exactly as the schema says.

Lax pydantic turns ``"0"`` into 1970-01-01, a midnight datetime into a date,
and ``"yes"`` / ``1`` into ``True``. §676 moved the operations a fuzzer had
named onto ``schemas/dates.IsoDate`` and ``StrictBool``; this file holds every
route to the same rule by walking the route table, so a new ``date`` parameter
or body field cannot bring the guessing back.

* Query, path, header and form dates: no exceptions.
* JSON body dates and booleans: no exceptions either. ``LOOSE_BODY_FIELDS``
  is empty and stays empty.
* Query and form booleans are text on the wire, so they are not covered.
* ``/api/v1`` is not covered: narrowing it breaks integrators (its own
  breaking-change check owns that contract).

No database.
"""

from __future__ import annotations

import typing
from datetime import date
from typing import Annotated, Any

import pytest
from fastapi.routing import APIRoute, iter_route_contexts
from pydantic import BaseModel, StrictBool, TypeAdapter, ValidationError

from app.api.tax import W9UpdateRequest
from app.main import app
from app.schemas.auth import LoginRequest, MFAVerifyRequest
from app.schemas.contract import ContractCreate
from app.schemas.dates import IsoDate
from app.schemas.payment import (
    RecordErpReportedPaymentRequest,
    RecordPaymentOutsideRequest,
    RecordRunOutsideRequest,
)

_ISO_MARKER = typing.get_args(IsoDate)[1]
_STRICT_MARKER = typing.get_args(StrictBool)[1]

#: Identity providers write these, and some send booleans as text ("True").
#: Refusing that would stop provisioning, so they stay lax on purpose.
SCIM_FIELDS = {"SCIMEmail.primary", "SCIMUserCreate.active"}

#: Still loose: nothing. A new loose body field fails the walk below; fix the
#: field, never name it here.
LOOSE_BODY_FIELDS: set[str] = set()


def _loose(annotation: Any, target: type, marker: Any, metadata: typing.Sequence = ()) -> bool:
    """Does ``annotation`` hold a ``target`` that no ``marker`` tightens?"""
    if marker in metadata:
        return False
    if isinstance(annotation, typing.TypeAliasType):
        return _loose(annotation.__value__, target, marker)
    if annotation is target:
        return True
    if typing.get_origin(annotation) is Annotated:
        inner, *extra = typing.get_args(annotation)
        return _loose(inner, target, marker, extra)
    return any(_loose(arg, target, marker) for arg in typing.get_args(annotation))


def _models(annotation: Any, seen: set[type[BaseModel]]) -> None:
    if isinstance(annotation, typing.TypeAliasType):
        _models(annotation.__value__, seen)
    elif isinstance(annotation, type) and issubclass(annotation, BaseModel):
        if annotation not in seen:
            seen.add(annotation)
            for field in annotation.model_fields.values():
                _models(field.annotation, seen)
    else:
        for arg in typing.get_args(annotation):
            _models(arg, seen)


def _dependants(dependant):
    yield dependant
    for sub in dependant.dependencies:
        yield from _dependants(sub)


def _routes():
    for ctx in iter_route_contexts(app.routes):
        if isinstance(ctx.route, APIRoute) and not ctx.path.startswith("/api/v1/"):
            yield ctx.path, ctx.route


def _params():
    """Every scalar parameter: ``(path, field)``, form fields included."""
    for path, route in _routes():
        for dep in _dependants(route.dependant):
            for field in (
                *dep.query_params,
                *dep.path_params,
                *dep.header_params,
                *dep.body_params,
            ):
                yield path, field


def _holds(annotation: Any, target: type) -> bool:
    return _loose(annotation, target, object())


def _loose_body_fields() -> set[str]:
    models: set[type[BaseModel]] = set()
    for _, route in _routes():
        for dep in _dependants(route.dependant):
            for field in dep.body_params:
                _models(field.field_info.annotation, models)
    return {
        f"{model.__name__}.{name}"
        for model in models
        for name, field in model.model_fields.items()
        if _loose(field.annotation, date, _ISO_MARKER, field.metadata)
        or _loose(field.annotation, bool, _STRICT_MARKER, field.metadata)
    }


def test_no_route_takes_a_bare_date_parameter():
    loose = sorted(
        f"{path} {field.name}"
        for path, field in _params()
        if _loose(field.field_info.annotation, date, _ISO_MARKER, field.field_info.metadata)
    )
    assert not loose, f"use IsoDate (required: Annotated[IsoDate, Query()]): {loose}"


def test_every_date_parameter_refuses_a_timestamp_and_a_datetime():
    """The same rule through FastAPI's own field, not the annotation."""
    checked = 0
    for path, field in _params():
        if not _holds(field.field_info.annotation, date):
            continue
        checked += 1
        for bad in ("0", "1700000000", "2026-01-01T00:00:00Z"):
            _, errors = field.validate(bad, {}, loc=("query", field.name))
            assert errors, f"{path} {field.name} accepted {bad!r}"
        value, errors = field.validate("2026-02-28", {}, loc=("query", field.name))
        assert not errors and value == date(2026, 2, 28), f"{path} {field.name}"
    assert checked >= 26  # the sweep is not vacuous


def test_body_dates_and_booleans_are_strict_except_the_named_ones():
    assert _loose_body_fields() == LOOSE_BODY_FIELDS | SCIM_FIELDS


@pytest.mark.parametrize(
    ("annotation", "target", "marker", "loose"),
    [
        (date, date, _ISO_MARKER, True),
        (date | None, date, _ISO_MARKER, True),
        (list[date], date, _ISO_MARKER, True),
        (IsoDate, date, _ISO_MARKER, False),
        (IsoDate | None, date, _ISO_MARKER, False),
        (bool | None, bool, _STRICT_MARKER, True),
        (dict[str, StrictBool], bool, _STRICT_MARKER, False),
    ],
)
def test_the_walk_tells_loose_from_strict(annotation, target, marker, loose):
    assert _loose(annotation, target, marker) is loose


def test_a_scim_boolean_sent_as_text_is_still_read():
    from app.schemas.scim import SCIMUserCreate

    assert TypeAdapter(SCIMUserCreate.model_fields["active"].annotation).validate_python("True")


@pytest.mark.parametrize(
    "bad",
    [
        {"end_date": 0},
        {"end_date": "2026-01-01T00:00:00Z"},
        {"auto_renew": 1},
        {"auto_renew": "yes"},
    ],
)
def test_a_contract_refuses_a_loose_date_or_boolean(bad):
    with pytest.raises(ValidationError) as caught:
        ContractCreate.model_validate(bad)
    assert next(iter(bad)) in {error["loc"][0] for error in caught.value.errors()}


_SIGN_IN_BODIES = [
    (LoginRequest, {"email": "a@example.com", "password": "x"}),
    (MFAVerifyRequest, {"challenge_token": "t", "code": "123456", "method": "totp"}),
]


@pytest.mark.parametrize(("model", "body"), _SIGN_IN_BODIES)
@pytest.mark.parametrize("bad", [1, 0, "yes", "true", "false", None])
def test_a_sign_in_refuses_a_loose_device_session(model, body, bad):
    with pytest.raises(ValidationError) as caught:
        model.model_validate({**body, "device_session": bad})
    assert [error["loc"] for error in caught.value.errors()] == [("device_session",)]


@pytest.mark.parametrize(("model", "body"), _SIGN_IN_BODIES)
def test_a_sign_in_reads_a_json_boolean_device_session(model, body):
    assert model.model_validate({**body, "device_session": True}).device_session is True
    assert model.model_validate({**body, "device_session": False}).device_session is False
    assert model.model_validate(body).device_session is False


_INVOICE = "00000000-0000-0000-0000-000000000001"
_PAID_ON_BODIES = [
    (RecordErpReportedPaymentRequest, {"reference": "R"}),
    (RecordPaymentOutsideRequest, {"reference": "R", "invoice_id": _INVOICE, "method": "ach"}),
    (RecordRunOutsideRequest, {"reference": "R"}),
]
_LOOSE_DATES = [0, 1700000000, "0", "2026-1-5", "2026-01-05T00:00:00", "2026-01-05T00:00:00Z"]


@pytest.mark.parametrize(("model", "body"), _PAID_ON_BODIES)
@pytest.mark.parametrize("bad", _LOOSE_DATES)
def test_a_recorded_payment_refuses_a_loose_paid_on(model, body, bad):
    with pytest.raises(ValidationError) as caught:
        model.model_validate({**body, "paid_on": bad})
    assert [error["loc"] for error in caught.value.errors()] == [("paid_on",)]


@pytest.mark.parametrize(("model", "body"), _PAID_ON_BODIES)
def test_a_recorded_payment_reads_a_calendar_date(model, body):
    assert model.model_validate({**body, "paid_on": "2026-01-05"}).paid_on == date(2026, 1, 5)
    with pytest.raises(ValidationError):
        model.model_validate({**body, "paid_on": "2026-02-30"})


@pytest.mark.parametrize("bad", _LOOSE_DATES)
def test_a_w9_update_refuses_a_loose_received_date(bad):
    with pytest.raises(ValidationError) as caught:
        W9UpdateRequest.model_validate({"w9_received_date": bad})
    assert [error["loc"] for error in caught.value.errors()] == [("w9_received_date",)]


@pytest.mark.parametrize("bad", [1, 0, "yes", "true", "false"])
def test_a_w9_update_refuses_a_loose_eligibility_flag(bad):
    with pytest.raises(ValidationError) as caught:
        W9UpdateRequest.model_validate({"is_1099_eligible": bad})
    assert [error["loc"] for error in caught.value.errors()] == [("is_1099_eligible",)]


def test_a_w9_update_reads_a_calendar_date_a_json_boolean_and_null():
    body = W9UpdateRequest.model_validate(
        {"w9_received_date": "2026-02-01", "is_1099_eligible": False}
    )
    assert body.w9_received_date == date(2026, 2, 1)
    assert body.is_1099_eligible is False
    cleared = W9UpdateRequest.model_validate({"w9_received_date": None, "is_1099_eligible": None})
    assert cleared.w9_received_date is None and cleared.is_1099_eligible is None
