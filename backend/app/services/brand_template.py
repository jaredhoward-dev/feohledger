"""Who may set the URL every mailed link of a workspace is built on
(``settings.brand.tenant_url_template``) — #614 Phase 3, decisions §703.

The override decides the host of every link the platform mails for the
workspace: set-password and reset links, invitations, notifications. So it is
operator-set: the resolver (`utils/tenant_urls._org_template`) honours it only
when ``brand.tenant_url_template_operator_set`` is true, which no API writes;
`scripts/set_tenant_url_template.py` does, after the operator has confirmed the
host is the customer's. The branding writers keep a stored value as it is,
allow clearing it, and refuse any new one with a coded 422.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

TEMPLATE_KEY = "tenant_url_template"
MARKER = "tenant_url_template_operator_set"
TENANT_URL_TEMPLATE_OPERATOR_ONLY = "tenant_url_template_operator_only"


class TemplateOperatorOnly(ValueError):
    """A branding write tried to set or change the link URL override."""


def _value(brand: Mapping[str, Any] | None) -> str:
    if not isinstance(brand, Mapping):
        return ""
    raw = brand.get(TEMPLATE_KEY)
    return raw.strip() if isinstance(raw, str) else ""


def guard_brand_write(prior_brand: Mapping[str, Any] | None, new_brand: Mapping[str, Any]) -> dict:
    """``new_brand`` as it may be stored: the operator marker carried over
    only while the stored value is kept unchanged, dropped when it is
    cleared. Raises :class:`TemplateOperatorOnly` for a new or changed value,
    or for a write that names the marker itself."""
    if MARKER in new_brand:
        raise TemplateOperatorOnly()
    new_value, old_value = _value(new_brand), _value(prior_brand)
    if new_value and new_value != old_value:
        raise TemplateOperatorOnly()
    out = dict(new_brand)
    if new_value and isinstance(prior_brand, Mapping) and prior_brand.get(MARKER) is True:
        out[MARKER] = True
    return out


class OperatorTemplateRefused(ValueError):
    """The operator script's input is not a host links may be built on."""


def check_operator_url(url: str) -> str:
    """``url`` as the operator may set it: https, a real host, and not one
    under the platform's own domain (that host already routes by slug, and
    may be another workspace's)."""
    from urllib.parse import urlsplit

    from app.schemas.organization import looks_like_http_url
    from app.utils.tenant_urls import is_under_platform_domain

    candidate = url.strip()
    parts = urlsplit(candidate)
    if not looks_like_http_url(candidate) or parts.scheme != "https" or not parts.hostname:
        raise OperatorTemplateRefused("Not an https URL.")
    if is_under_platform_domain(parts.hostname.replace("{slug}", "slug")):
        raise OperatorTemplateRefused("That host is under the platform's own domain.")
    return candidate


async def set_operator_template(db, org, url: str | None) -> None:
    """Set (or, with None, clear) ``org``'s confirmed link URL, recorded first
    in the workspace's own trail (`organization.branding_updated`, source
    operator); the caller commits. Raises :class:`OperatorTemplateRefused`."""
    from sqlalchemy.orm.attributes import flag_modified

    from app.services.audit_dispatch import record_auth_audit_or_raise
    from app.tenant import lock_organization

    checked = check_operator_url(url) if url is not None else None
    org = await lock_organization(db, org)
    await record_auth_audit_or_raise(
        organization_id=org.id,
        actor_id=None,
        action="organization.branding_updated",
        entity_type="organization",
        entity_id=org.id,
        details={"source": "operator", "tenant_url_template_set": checked is not None},
    )
    settings = dict(org.settings or {})
    brand = dict(settings.get("brand") or {})
    if checked is None:
        brand.pop(TEMPLATE_KEY, None)
        brand.pop(MARKER, None)
    else:
        brand[TEMPLATE_KEY] = checked
        brand[MARKER] = True
    settings["brand"] = brand
    org.settings = settings
    flag_modified(org, "settings")
