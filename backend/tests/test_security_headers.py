"""Security-header middleware tests.

Covers the SOC 2 transport-layer hardening added in
`docs/soc2-readiness.md` § Encryption:

- HSTS toggles on `FEOH_HSTS_ENABLED`.
- `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy` are always
  set — they aren't HTTPS-dependent, so gating them behind the HSTS flag
  would just give auditors something to flag in local dev.

We hit `/api/health` rather than standing up a fixture router — it's
public, has no DB dependency, and already exists for the live server's
health check.
"""

from __future__ import annotations

import httpx
import pytest

from app.config import settings
from app.main import app


@pytest.fixture
def _restore_hsts_flag():
    """Snapshot + restore FEOH_HSTS_ENABLED so tests don't leak state."""
    original = settings.hsts_enabled
    try:
        yield
    finally:
        settings.hsts_enabled = original


async def _get_headers() -> httpx.Headers:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/health")
        assert response.status_code == 200
        return response.headers


async def test_hsts_header_present_when_enabled(_restore_hsts_flag):
    settings.hsts_enabled = True
    headers = await _get_headers()
    hsts = headers.get("strict-transport-security")
    assert hsts is not None
    assert f"max-age={settings.hsts_max_age}" in hsts
    # Default config keeps both directives on — verify we render them.
    assert "includeSubDomains" in hsts
    assert "preload" in hsts


async def test_hsts_header_absent_when_disabled(_restore_hsts_flag):
    settings.hsts_enabled = False
    headers = await _get_headers()
    assert "strict-transport-security" not in headers


async def test_tablestakes_security_headers_always_set(_restore_hsts_flag):
    # The three non-HSTS headers have no HTTP/HTTPS dependency and must
    # appear regardless of the HSTS flag.
    for flag_value in (False, True):
        settings.hsts_enabled = flag_value
        headers = await _get_headers()
        assert headers.get("x-content-type-options") == "nosniff"
        assert headers.get("x-frame-options") == "DENY"
        assert headers.get("referrer-policy") == "strict-origin-when-cross-origin"


# Directives that do NOT fall back to `default-src`: a policy that leaves one
# out leaves that capability unrestricted, so each policy states every one.
_NO_FALLBACK_DIRECTIVES = ("frame-ancestors", "base-uri", "form-action")


def _directives(csp: str) -> dict[str, str]:
    out = {}
    for part in csp.split(";"):
        name, _, value = part.strip().partition(" ")
        if name:
            out[name] = value.strip()
    return out


async def test_api_csp_states_every_directive_with_no_fallback():
    headers = await _get_headers()
    directives = _directives(headers["content-security-policy"])
    assert directives["default-src"] == "'none'"
    for name in _NO_FALLBACK_DIRECTIVES:
        assert name in directives, name
    assert directives["frame-ancestors"] == "'none'"
    assert directives["base-uri"] == "'none'"
    # 'self', not 'none': the email-approval confirm page posts back here.
    assert directives["form-action"] == "'self'"


def test_route_scoped_html_policies_state_every_directive_with_no_fallback():
    from app.api.email_actions import EMAIL_ACTION_PAGE_CSP
    from app.api.v1_openapi import DOCS_CSP

    for csp in (DOCS_CSP, EMAIL_ACTION_PAGE_CSP):
        directives = _directives(csp)
        assert directives["default-src"] == "'none'"
        assert "script-src" not in directives, "no script may be permitted from any origin"
        for name in _NO_FALLBACK_DIRECTIVES:
            assert name in directives, (csp, name)
    assert _directives(DOCS_CSP)["form-action"] == "'none'"
    assert _directives(EMAIL_ACTION_PAGE_CSP)["form-action"] == "'self'"


def test_email_action_page_carries_its_own_policy():
    from app.api.email_actions import EMAIL_ACTION_PAGE_CSP, _page

    page = _page("t", "<p>x</p>")
    assert page.headers["content-security-policy"] == EMAIL_ACTION_PAGE_CSP


async def test_permissions_policy_denies_every_listed_feature():
    headers = await _get_headers()
    policy = headers["permissions-policy"]
    entries = [e.strip() for e in policy.split(",")]
    assert entries, policy
    for entry in entries:
        feature, _, allow = entry.partition("=")
        assert allow == "()", entry
    features = {e.partition("=")[0] for e in entries}
    assert {"camera", "microphone", "geolocation", "payment", "usb"} <= features


async def test_cross_origin_resource_policy_is_same_origin():
    headers = await _get_headers()
    assert headers.get("cross-origin-resource-policy") == "same-origin"


async def test_api_responses_are_never_cached_by_default():
    # Intuit's security review (QuickBooks production app): `no-cache` and
    # `no-store`, not `private`, on every response carrying sensitive data
    # (decisions §692).
    headers = await _get_headers()
    directives = {d.strip() for d in headers["cache-control"].split(",")}
    assert {"no-store", "no-cache"} <= directives
    assert "private" not in directives


async def test_a_route_stating_its_own_cache_policy_keeps_it():
    from fastapi import FastAPI
    from fastapi.responses import PlainTextResponse

    from app.main import SecurityHeadersMiddleware

    probe = FastAPI()

    @probe.get("/stream")
    async def stream():
        return PlainTextResponse("x", headers={"Cache-Control": "no-cache"})

    @probe.get("/plain")
    async def plain():
        return PlainTextResponse("x")

    probe.add_middleware(SecurityHeadersMiddleware)
    transport = httpx.ASGITransport(app=probe)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get("/stream")).headers["cache-control"] == "no-cache"
        assert (await client.get("/plain")).headers["cache-control"] == "no-store, no-cache"
