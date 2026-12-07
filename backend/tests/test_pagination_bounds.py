"""Every paging query parameter under /api carries an upper bound.

A `page` / `offset` / `limit` integer reaches the database as an OFFSET or
LIMIT. Without an `le=` bound, `?page=9223372036854775808` passes FastAPI's
validation and fails inside the driver (int64 overflow) as a 500. The shared
bounds live in `app/api/pagination.py` (`MAX_PAGE`, `MAX_OFFSET`,
`MAX_PAGE_SIZE`); this guard walks the live route table, so a new list
endpoint that declares its own unbounded `page` fails here before it ships.

No database: the route walk is pure introspection, and the request below is
refused by validation before any handler or session runs.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

import httpx
import pytest
from fastapi.routing import APIRoute

from app.api.pagination import MAX_OFFSET, MAX_PAGE
from app.main import app
from tests.members import fake_member
from tests.permission_gates import iter_dependants

#: Query-parameter names that size or position a page of rows.
PAGING_PARAM_NAMES = frozenset({"page", "page_size", "per_page", "offset", "limit", "skip", "size"})


def _iter_routes() -> Iterable[tuple[str, APIRoute]]:
    from fastapi.routing import iter_route_contexts

    for ctx in iter_route_contexts(app.routes):
        if isinstance(ctx.route, APIRoute):
            yield ctx.path, ctx.route


def _upper_bound(field_info) -> int | float | None:
    for meta in getattr(field_info, "metadata", None) or ():
        for attr in ("le", "lt"):
            value = getattr(meta, attr, None)
            if value is not None:
                return value
    return None


def _paging_params() -> list[tuple[str, str, object]]:
    found = []
    for path, route in _iter_routes():
        if not path.startswith("/api"):
            continue
        for dependant in iter_dependants(route.dependant):
            for param in dependant.query_params:
                name = param.alias or param.name
                if name not in PAGING_PARAM_NAMES:
                    continue
                if param.field_info.annotation not in (int, int | None):
                    continue
                found.append((path, name, param.field_info))
    return found


def test_the_walk_sees_the_paging_parameters():
    # A vacuous pass (the walk found nothing) would hide every regression.
    names = {name for _, name, _ in _paging_params()}
    assert {"page", "page_size", "offset", "limit"} <= names


def test_every_paging_query_parameter_has_an_upper_bound():
    unbounded = sorted(
        f"{path} ?{name}" for path, name, info in _paging_params() if _upper_bound(info) is None
    )
    assert not unbounded, (
        "Paging query parameters without an upper bound (add le=MAX_PAGE / "
        "le=MAX_OFFSET / le=MAX_PAGE_SIZE from app/api/pagination.py): " + ", ".join(unbounded)
    )


def test_no_paging_bound_can_reach_past_int64():
    # Every bound is inside a signed 64-bit integer, and so is the deepest
    # offset a bounded page can produce.
    int64_max = 2**63 - 1
    for path, name, info in _paging_params():
        bound = _upper_bound(info)
        assert bound is not None and bound <= int64_max, (path, name, bound)
    assert MAX_PAGE * 1000 <= int64_max
    assert MAX_OFFSET <= int64_max


@pytest.mark.asyncio
async def test_a_page_past_the_bound_is_a_422_not_a_500():
    from app.api.deps import get_current_user

    async def _admin():
        user = fake_member(
            id=uuid.UUID("00000000-0000-0000-0000-0000000000aa"),
            organization_id=uuid.UUID("00000000-0000-0000-0000-0000000000bb"),
            roles=["admin"],
        )
        user.effective_permissions = frozenset({"user.manage"})
        return user

    app.dependency_overrides[get_current_user] = _admin
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            r = await client.get("/api/admin/users", params={"page": str(2**63)})
            assert r.status_code == 422, r.text
            assert any(err["loc"] == ["query", "page"] for err in r.json()["detail"])

            r = await client.get("/api/admin/users", params={"page": str(MAX_PAGE + 1)})
            assert r.status_code == 422, r.text
    finally:
        app.dependency_overrides.pop(get_current_user, None)
