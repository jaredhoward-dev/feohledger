"""Base DNS resolver interface (decisions §709)."""

from __future__ import annotations


class DnsLookupError(Exception):
    """The lookup could not be answered (a timeout, a server failure): the
    caller cannot tell whether the record exists, so it decides nothing and
    tries again later. A name with no TXT record is NOT this: that is an
    empty answer."""


class DnsResolverAdapter:
    """Reads TXT records. ``txt`` returns every TXT string published at
    ``name`` (each record's strings joined, as RFC 7208 reads them), ``[]``
    when the name or its TXT records do not exist, and raises
    :class:`DnsLookupError` when the answer is unknown. It must never block
    the event loop."""

    provider_name: str = "base"

    def __init__(self, config: dict):
        self.config = config or {}

    async def txt(self, name: str) -> list[str]:  # pragma: no cover — interface
        raise NotImplementedError
