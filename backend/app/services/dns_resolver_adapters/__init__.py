"""DNS TXT resolver adapters (decisions §709).

An ownership claim is backed by proof of the owner's company email domain:
the claimant publishes a claim-specific TXT record under that domain, read
when the backing is added and again when the claim settles
(``services/owner_claims``). The lookup goes through this family, like every
other outside call (guard rail 7): a decorator registry, a settings-driven
factory (``get_dns_resolver``) and a local-first ``mock`` default that never
touches the network. ``dnspython`` is the real resolver; its asyncio resolver
keeps the lookup off the event loop.
"""

from app.services.dns_resolver_adapters import dnspython_adapter as _dnspython  # noqa: F401
from app.services.dns_resolver_adapters import mock_adapter as _mock  # noqa: F401
from app.services.dns_resolver_adapters.base import DnsLookupError, DnsResolverAdapter
from app.services.dns_resolver_adapters.dispatcher import (
    get_dns_resolver,
    list_available_providers,
    register_dns_resolver,
)

__all__ = [
    "DnsLookupError",
    "DnsResolverAdapter",
    "get_dns_resolver",
    "list_available_providers",
    "register_dns_resolver",
]
