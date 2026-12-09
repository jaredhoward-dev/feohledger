"""Per-tenant vanity base URL (`settings.brand.tenant_url_template`) + the
platform-domain custom-domain guard.

Two halves of the same white-label problem:

  * **The override** — a tenant reachable at its own hostname needs every
    outbound link (invites, password resets, portal + approval deep links)
    built from THAT host, not `<slug>.<platform-domain>`. The value is managed
    on the existing branding endpoint (GET any authed role, admin-only mutate,
    audited PII-free) and read by `app/utils/tenant_urls.tenant_base_url` —
    resolution rules live in `tests/test_tenant_url_resolver.py`.
  * **The guard** — a "custom domain" that sits UNDER the platform's own domain
    is already routed by the `<slug>.<platform-domain>` subdomain path, so
    registering it hands two resolvers a conflicting claim on one hostname
    (and lets one tenant register a name another tenant's slug owns, or will
    own at the next signup). Refused at registration.

Isolation note: the control-plane `Organization` row persists across tests in a
session, and `settings.brand` lives on it — so every mutating test restores the
brand block in a `finally`, exactly like `test_custom_domains_admin.py` does
for `custom_domains`.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import select

from app.config import settings as app_settings
from app.models.organization import Organization
from app.models.workflow import AuditLog
from app.utils.tenant_urls import tenant_base_url

EMPTY_BRAND = {
    "product_name": "",
    "logo_url": "",
    "accent_color": "",
    "accent_strong_color": "",
    "support_url": "",
    "legal_url": "",
    "tenant_url_template": "",
}


async def _reset_brand(realdb, key: str) -> None:
    async with realdb.client(key=key, role="admin") as c:
        await c.put("/api/organization/branding", json=EMPTY_BRAND)


async def _reset_domains(realdb, key: str) -> None:
    async with realdb.client(key=key, role="admin") as c:
        await c.put("/api/organization/branding/custom-domains", json={"custom_domains": []})


# ---------------------------------------------------------------------------
# GET / PUT the override
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_branding_get_exposes_the_field_and_defaults_empty(realdb):
    """Empty means "use the platform template" — the whole-app default."""
    await _reset_brand(realdb, "a")
    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.get("/api/organization/branding")
    assert resp.status_code == 200
    assert resp.json()["tenant_url_template"] == ""


@pytest.mark.asyncio
async def test_put_tenant_url_template_is_admin_only(realdb):
    """A standing instruction about where every invite and reset link points is
    a security control, not a display preference — same gate as the rest of
    branding."""
    for role in ("ap_manager", "cfo", "ap_clerk"):
        async with realdb.client(key="a", role=role) as c:
            resp = await c.put(
                "/api/organization/branding",
                json={**EMPTY_BRAND, "tenant_url_template": "https://ap.acmecorp.test"},
            )
        assert resp.status_code == 403, role


async def _stored_brand(realdb, key: str) -> dict:
    cmk = realdb.control_sessionmaker()
    async with cmk() as s:
        org = (
            await s.execute(select(Organization).where(Organization.id == realdb.info(key).org_id))
        ).scalar_one()
        return dict((org.settings or {}).get("brand") or {})


async def _operator_sets(realdb, key: str, url: str) -> None:
    """What `scripts/set_tenant_url_template.py` stores."""
    cmk = realdb.control_sessionmaker()
    async with cmk() as s:
        org = (
            await s.execute(select(Organization).where(Organization.id == realdb.info(key).org_id))
        ).scalar_one()
        settings = dict(org.settings or {})
        settings["brand"] = {
            **(settings.get("brand") or {}),
            "tenant_url_template": url,
            "tenant_url_template_operator_set": True,
        }
        org.settings = settings
        await s.commit()


@pytest.mark.asyncio
async def test_an_admin_cannot_set_the_link_url(realdb):
    """The URL every mailed link is built on is operator-set (decisions §703):
    a branding save that sets it is a coded 422 and stores nothing."""
    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.put(
                "/api/organization/branding",
                json={**EMPTY_BRAND, "tenant_url_template": "https://ap.acmecorp.test/"},
            )
        assert resp.status_code == 422
        assert resp.json()["detail"]["code"] == "tenant_url_template_operator_only"
        brand = await _stored_brand(realdb, "a")
        assert not brand.get("tenant_url_template")
        assert "tenant_url_template_operator_set" not in brand
    finally:
        await _reset_brand(realdb, "a")


@pytest.mark.asyncio
async def test_the_settings_patch_and_the_marker_are_refused_too(realdb):
    """No second door: the generic settings PATCH refuses a new value, and
    no writer accepts the operator marker itself."""
    try:
        async with realdb.client(key="a", role="admin") as c:
            via_patch = await c.patch(
                "/api/organization",
                json={"settings": {"brand": {"tenant_url_template": "https://ap.acmecorp.test"}}},
            )
            marker = await c.patch(
                "/api/organization",
                json={"settings": {"brand": {"tenant_url_template_operator_set": True}}},
            )
        assert via_patch.status_code == 422
        assert via_patch.json()["detail"]["code"] == "tenant_url_template_operator_only"
        assert marker.status_code == 422
        assert not (await _stored_brand(realdb, "a")).get("tenant_url_template")
    finally:
        await _reset_brand(realdb, "a")


@pytest.mark.asyncio
async def test_an_operator_set_value_survives_a_branding_save_and_drives_links(realdb):
    """A branding save that sends the stored value back unchanged (the form
    does) keeps it and its marker; the resolver builds links on it."""
    try:
        await _operator_sets(realdb, "a", "https://ap.acmecorp.test/")
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.put(
                "/api/organization/branding",
                json={
                    **EMPTY_BRAND,
                    "product_name": "Acme Pay",
                    "tenant_url_template": "https://ap.acmecorp.test/",
                },
            )
        assert resp.status_code == 200, resp.text
        brand = await _stored_brand(realdb, "a")
        assert brand["tenant_url_template_operator_set"] is True
        slug = realdb.info("a").slug
        assert tenant_base_url(slug, {"brand": brand}) == "https://ap.acmecorp.test"

        # Audited PII-free — a boolean like its sibling fields, never the URL.
        tmk = realdb.sessionmaker("a")
        async with tmk() as ts:
            rows = (
                (
                    await ts.execute(
                        select(AuditLog).where(AuditLog.action == "organization.branding_updated")
                    )
                )
                .scalars()
                .all()
            )
        details = rows[-1].details or {}
        assert details.get("tenant_url_template_set") is True
        assert "acmecorp" not in str(details)

        # Changing it is still the operator's.
        async with realdb.client(key="a", role="admin") as c:
            changed = await c.put(
                "/api/organization/branding",
                json={**EMPTY_BRAND, "tenant_url_template": "https://other.acmecorp.test"},
            )
        assert changed.status_code == 422
    finally:
        await _reset_brand(realdb, "a")


@pytest.mark.asyncio
async def test_null_clears_the_override(realdb):
    """Clearing stays the admin's: `null` falls back to the platform address
    and drops the operator marker with the value."""
    try:
        await _operator_sets(realdb, "a", "https://ap.acmecorp.test")
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.put(
                "/api/organization/branding",
                json={**EMPTY_BRAND, "tenant_url_template": None},
            )
        assert resp.status_code == 200
        assert resp.json()["tenant_url_template"] == ""
        assert "tenant_url_template_operator_set" not in await _stored_brand(realdb, "a")
    finally:
        await _reset_brand(realdb, "a")


def test_the_partner_branding_writer_shares_the_rule():
    """`PUT /partner/children/{id}/branding` runs the same guard (§703)."""
    from fastapi import HTTPException

    from app.api.organization import _guard_template

    with pytest.raises(HTTPException) as exc:
        _guard_template({}, {"tenant_url_template": "https://ap.acmecorp.test"})
    assert exc.value.status_code == 422
    kept = _guard_template(
        {"tenant_url_template": "https://x.test", "tenant_url_template_operator_set": True},
        {"tenant_url_template": "https://x.test"},
    )
    assert kept["tenant_url_template_operator_set"] is True
    source = (Path(__file__).resolve().parent.parent / "app/api/partner.py").read_text()
    assert "_guard_template(prior_brand, new_brand)" in source


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad",
    [
        "javascript:alert(1)",
        "ftp://ap.acmecorp.test",
        "ap.acmecorp.test",
        "//ap.acmecorp.test",
        "https://ap.acmecorp.test/a\nb",
        "https://ap.acme corp.test",
        "https://" + "a" * 4000,
    ],
)
async def test_invalid_urls_are_rejected(realdb, bad):
    """Same http(s) shape rule the sibling brand URLs use — one helper, so a
    field can't drift onto a looser definition of "is this a URL"."""
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.put(
            "/api/organization/branding",
            json={**EMPTY_BRAND, "tenant_url_template": bad},
        )
    assert resp.status_code == 422, bad


@pytest.mark.asyncio
async def test_branding_put_preserves_custom_domains(realdb):
    """`custom_domains` lives under `settings.brand` but is NOT a BrandConfig
    field, so a naive whole-key replace wipes a tenant's vanity hostnames. It
    survived before this field existed; it must keep surviving."""
    try:
        async with realdb.client(key="a", role="admin") as c:
            r = await c.put(
                "/api/organization/branding/custom-domains",
                json={"custom_domains": ["ap.acmecorp.test"]},
            )
            assert r.status_code == 200
            r = await c.put(
                "/api/organization/branding",
                json={**EMPTY_BRAND, "product_name": "Acme Pay"},
            )
            assert r.status_code == 200
            r = await c.get("/api/organization/branding/custom-domains")
        assert r.json()["custom_domains"] == ["ap.acmecorp.test"]
    finally:
        await _reset_domains(realdb, "a")
        await _reset_brand(realdb, "a")


@pytest.mark.asyncio
async def test_public_portal_branding_does_not_publish_the_override(realdb):
    """`GET /portal/branding` is public-by-design and returns a `BrandConfig`,
    so adding a field to that model silently widens an UNAUTHENTICATED surface.

    The vanity base URL is not a theming value and nothing on the portal login
    page consumes it — and an admin may have configured it while the DNS
    cutover is still staged — so the portal blanks it.
    """
    try:
        await _operator_sets(realdb, "a", "https://staged.acmecorp.test")
        async with realdb.client(key="a", role="admin") as c:
            r = await c.put(
                "/api/organization/branding",
                json={
                    **EMPTY_BRAND,
                    "product_name": "Acme Pay",
                    "tenant_url_template": "https://staged.acmecorp.test",
                },
            )
            assert r.status_code == 200

        async with realdb.client(key="a", role=None) as c:
            resp = await c.get("/api/portal/branding")
        assert resp.status_code == 200
        body = resp.json()
        # The theming fields still come through…
        assert body["product_name"] == "Acme Pay"
        # …but the vanity URL does not.
        assert body["tenant_url_template"] == ""
        assert "staged.acmecorp.test" not in resp.text
    finally:
        await _reset_brand(realdb, "a")


# ---------------------------------------------------------------------------
# Custom-domain platform-domain guard
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_custom_domain_under_the_platform_domain_is_refused(realdb, monkeypatch):
    """`acme.app.example.com` already resolves via the subdomain path. Claiming
    it as a custom domain shadows whichever tenant owns (or later takes) that
    slug, so it is refused at registration — the cheap place to fix it."""
    monkeypatch.setattr(app_settings, "tenant_url_template", "https://{slug}.app.example.com")
    try:
        async with realdb.client(key="a", role="admin") as c:
            for host in (
                "app.example.com",  # the platform apex itself
                "victim.app.example.com",  # another tenant's subdomain
                "AP.App.Example.Com:443",  # normalisation must not sneak it past
                "deep.sub.app.example.com",
            ):
                resp = await c.put(
                    "/api/organization/branding/custom-domains",
                    json={"custom_domains": [host]},
                )
                assert resp.status_code == 422, host
                # PII-free / value-free: never echoes the submitted host.
                assert host.split(":")[0] not in resp.json()["detail"]

            # …and nothing was persisted by the refused calls.
            resp = await c.get("/api/organization/branding/custom-domains")
        assert resp.json()["custom_domains"] == []
    finally:
        await _reset_domains(realdb, "a")


@pytest.mark.asyncio
async def test_a_legitimate_vanity_host_still_passes(realdb, monkeypatch):
    """The guard must not become a general-purpose refusal — a genuine vanity
    host, including one whose name merely ENDS with the platform domain's text
    without a label boundary, is exactly what the feature is for."""
    monkeypatch.setattr(app_settings, "tenant_url_template", "https://{slug}.app.example.com")
    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.put(
                "/api/organization/branding/custom-domains",
                json={"custom_domains": ["ap.acmecorp.test", "notapp.example.com"]},
            )
        assert resp.status_code == 200
        assert resp.json()["custom_domains"] == ["ap.acmecorp.test", "notapp.example.com"]
    finally:
        await _reset_domains(realdb, "a")


@pytest.mark.asyncio
async def test_the_branding_answer_says_whether_the_link_url_is_confirmed(realdb):
    """A value an admin saved before the lock-down is shown, flagged as not
    confirmed, so the panel never claims emails use it (admin re-review 1)."""
    try:
        cmk = realdb.control_sessionmaker()
        async with cmk() as s:
            org = await s.get(Organization, realdb.info("a").org_id)
            settings = dict(org.settings or {})
            settings["brand"] = {
                **(settings.get("brand") or {}),
                "tenant_url_template": "https://old.acmecorp.test",
            }
            org.settings = settings
            await s.commit()
        async with realdb.client(key="a", role="admin") as c:
            body = (await c.get("/api/organization/branding")).json()
        assert body["tenant_url_template"] == "https://old.acmecorp.test"
        assert body["tenant_url_template_confirmed"] is False
        await _operator_sets(realdb, "a", "https://ap.acmecorp.test")
        async with realdb.client(key="a", role="admin") as c:
            body = (await c.get("/api/organization/branding")).json()
        assert body["tenant_url_template_confirmed"] is True
    finally:
        await _reset_brand(realdb, "a")


@pytest.mark.asyncio
async def test_the_operator_setter_records_first_and_refuses_bad_hosts(realdb, monkeypatch):
    """`scripts/set_tenant_url_template.py`'s work: https only, never a host
    under the platform's own domain, and a row in the workspace's trail
    (security re-review N5)."""
    from app.services.brand_template import OperatorTemplateRefused, set_operator_template

    monkeypatch.setattr(app_settings, "tenant_url_template", "https://{slug}.app.example.com")
    cmk = realdb.control_sessionmaker()
    try:
        for bad in (
            "http://ap.acmecorp.test",
            "ap.acmecorp.test",
            "https://other.app.example.com",
            "https://app.example.com",
        ):
            async with cmk() as s:
                org = await s.get(Organization, realdb.info("a").org_id)
                with pytest.raises(OperatorTemplateRefused):
                    await set_operator_template(s, org, bad)
        async with cmk() as s:
            org = await s.get(Organization, realdb.info("a").org_id)
            await set_operator_template(s, org, "https://ap.acmecorp.test")
            await s.commit()
        brand = await _stored_brand(realdb, "a")
        assert brand["tenant_url_template"] == "https://ap.acmecorp.test"
        assert brand["tenant_url_template_operator_set"] is True
        async with realdb.sessionmaker("a")() as ts:
            row = (
                await ts.execute(
                    select(AuditLog)
                    .where(AuditLog.action == "organization.branding_updated")
                    .order_by(AuditLog.created_at.desc())
                    .limit(1)
                )
            ).scalar_one()
        assert row.details == {"source": "operator", "tenant_url_template_set": True}
    finally:
        await _reset_brand(realdb, "a")


@pytest.mark.parametrize(
    ("url", "refused"),
    [
        ("https://ap.acmecorp.test/", False),
        ("https://{slug}.acmecorp.test", False),
        ("http://ap.acmecorp.test/", True),
        ("https://acme.app.feohledger.test", True),
        # A slug-shaped template on the platform's own domain is refused too:
        # the host check reads the template through the resolver's own
        # `template_hostname`, so `{slug}` parses as a label.
        ("https://{slug}.app.feohledger.test", True),
        ("https://app.feohledger.test", True),
    ],
)
def test_operator_url_check(monkeypatch, url, refused):
    from app.services.brand_template import OperatorTemplateRefused, check_operator_url

    monkeypatch.setattr(
        app_settings, "tenant_url_template", "https://{slug}.app.feohledger.test", raising=True
    )
    if refused:
        with pytest.raises(OperatorTemplateRefused):
            check_operator_url(url)
    else:
        assert check_operator_url(url) == url
