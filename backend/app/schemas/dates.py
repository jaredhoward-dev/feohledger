"""Request-side date types.

Pydantic's lax ``date`` reads more than the ``format: date`` the schema
advertises: ``"0"`` becomes 1970-01-01 (a Unix timestamp) and
``"2026-01-01T00:00:00Z"`` becomes 2026-01-01 (a midnight datetime). A client
sending either has made a mistake the server should name, not guess at, and
an API fuzzer counts each as a schema-violating request accepted
(decisions §676).

* ``IsoDate`` — a calendar date written exactly ``YYYY-MM-DD``.

A required query or form parameter must be written
``Annotated[IsoDate, Query()]``: FastAPI drops the validator from
``IsoDate = Query(...)`` and reads a lax date again. ``IsoDate | None =
Query(None)`` keeps it. ``tests/test_strict_request_types.py`` checks both
through FastAPI's own field.
"""

import re
from datetime import date, datetime
from typing import Annotated

from pydantic import BeforeValidator

_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _iso_date_only(value: object) -> object:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str) and _ISO_DATE.fullmatch(value):
        return value  # pydantic still checks it is a real day
    raise ValueError("must be a date written as YYYY-MM-DD")


IsoDate = Annotated[date, BeforeValidator(_iso_date_only)]

__all__ = ["IsoDate"]
