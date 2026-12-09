"""The real DNS resolver, on dnspython's asyncio resolver (decisions §709).

``dns.asyncresolver`` sends the query on the running event loop's own
sockets, so the lookup never blocks it (the "blocking work does not run on
the event loop" invariant; ``tests/test_dns_resolver_adapters.py`` pins
this module to the async API). The system resolver configuration
(``/etc/resolv.conf``) chooses the servers.
"""

from __future__ import annotations

import logging

import dns.asyncresolver
import dns.exception
import dns.resolver

from app.services.dns_resolver_adapters.base import DnsLookupError, DnsResolverAdapter
from app.services.dns_resolver_adapters.dispatcher import register_dns_resolver

logger = logging.getLogger(__name__)


@register_dns_resolver("dnspython")
class DnspythonResolver(DnsResolverAdapter):
    provider_name = "dnspython"

    async def txt(self, name: str) -> list[str]:
        resolver = dns.asyncresolver.Resolver()
        lifetime = float(self.config.get("timeout_seconds") or 5.0)
        try:
            answer = await resolver.resolve(name, "TXT", lifetime=lifetime)
        except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
            return []
        except dns.exception.DNSException as exc:
            # The name is the claimant's own published proof name, not
            # personal data; the exception class is all that is logged.
            logger.warning("DNS TXT lookup failed: %s", type(exc).__name__)
            raise DnsLookupError(type(exc).__name__) from None
        return [
            b"".join(rdata.strings).decode("utf-8", "replace")
            for rdata in answer
            if hasattr(rdata, "strings")
        ]
