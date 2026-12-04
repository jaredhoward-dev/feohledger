"""FastAPI's internal schema and reference pages stay off in a deployed environment.

`/openapi.json`, `/docs` and `/redoc` map every internal route. They are served
outside a deployed environment (local dev, CI, this suite) and unmounted in a
deployed one unless FEOH_INTERNAL_OPENAPI_ENABLED says otherwise. The curated
public contract at `/api/v1/openapi.json` is unaffected either way.
"""

from __future__ import annotations

import httpx
import pytest
from fastapi import FastAPI

from app.config import settings
from app.main import _internal_docs_kwargs, app


@pytest.mark.parametrize(
    ("environment", "flag", "expected"),
    [
        ("development", None, True),
        ("test", None, True),
        ("ci", None, True),
        ("production", None, False),
        ("staging", None, False),
        ("production", True, True),
        ("development", False, False),
    ],
)
def test_serve_internal_openapi_follows_the_environment_unless_set(environment, flag, expected):
    s = settings.model_copy(update={"environment": environment, "internal_openapi_enabled": flag})
    assert s.serve_internal_openapi is expected


def test_hidden_kwargs_unmount_all_three_routes():
    hidden = FastAPI(**_internal_docs_kwargs(False))
    paths = {getattr(r, "path", None) for r in hidden.routes}
    assert not paths & {"/openapi.json", "/docs", "/redoc"}

    shown = FastAPI(**_internal_docs_kwargs(True))
    paths = {getattr(r, "path", None) for r in shown.routes}
    assert {"/openapi.json", "/docs", "/redoc"} <= paths


async def test_hidden_app_answers_404_and_still_builds_its_schema_in_process():
    hidden = FastAPI(**_internal_docs_kwargs(False))

    @hidden.get("/api/thing")
    async def _thing() -> dict:
        return {}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=hidden), base_url="http://test"
    ) as client:
        for path in ("/openapi.json", "/docs", "/redoc"):
            assert (await client.get(path)).status_code == 404, path
    # The test suite and the public /api/v1 builder read the schema in-process.
    assert "/api/thing" in hidden.openapi()["paths"]


async def test_the_test_environment_serves_the_internal_schema():
    assert not settings.is_deployed
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        r = await client.get("/openapi.json")
        assert r.status_code == 200
        assert "/api/health" in r.json()["paths"]
