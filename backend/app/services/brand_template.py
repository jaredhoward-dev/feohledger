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
