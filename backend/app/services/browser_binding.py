"""Bind a redirect flow to the browser that started it (login-CSRF).

Three flows leave our origin and come back through a public callback: the ERP /
commerce OAuth connect (``services/erp_oauth``), OIDC SSO and SAML SSO
(``services/sso``). Each one sets a random nonce in an HttpOnly cookie when it
starts, carries the nonce's SHA-256 in its single-use state, and refuses a
callback whose cookie does not hash to that value. Only the browser that made
the starting request holds the cookie, so a flow started in one browser cannot
be finished in another (decisions §666).

This module is the one implementation of that binding. The cookies themselves
(name, attributes) stay with each flow, because their lifetimes and SameSite
needs differ.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets


def new_browser_nonce() -> str:
    """A fresh value for a browser-binding cookie."""
    return secrets.token_urlsafe(32)


def browser_binding(cookie_value: str) -> str:
    """What a state carries for a browser nonce: its SHA-256, never the value.

    The state travels through the provider and the address bar; the cookie is
    HttpOnly. Only the hash crosses into the URL, so the state alone cannot be
    turned into a matching cookie.
    """
    return hashlib.sha256(cookie_value.encode()).hexdigest()


def browser_matches(cookie_value: str | None, binding: str | None) -> bool:
    """Does the callback's cookie belong to the browser that started the flow?

    Constant-time, and false for a missing cookie or a state minted without a
    binding: an absent field must never read as a match.
    """
    if not cookie_value or not binding:
        return False
    return hmac.compare_digest(browser_binding(cookie_value), binding)


_BROWSER_NONCE_SHAPE = re.compile(r"[A-Za-z0-9_-]{43}")


def verified_browser_nonce(cookie_value: str | None, binding: str | None) -> str | None:
    """The callback's cookie value when it is the nonce this state was bound to.

    Returns the value only when it has :func:`new_browser_nonce`'s shape and
    hashes to ``binding`` (:func:`browser_matches`); otherwise None. A caller
    that sets the cookie again (the ERP company pick renews it) writes this
    verified value, never the raw request cookie.
    """
    if not cookie_value or not _BROWSER_NONCE_SHAPE.fullmatch(cookie_value):
        return None
    return cookie_value if browser_matches(cookie_value, binding) else None
