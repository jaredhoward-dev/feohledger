"""Mock DNS resolver — the local-first default (decisions §709).

No network. Answers from :data:`RECORDS` (a process-wide map tests fill),
then from the JSON file ``FEOH_DNS_MOCK_RECORDS_FILE`` names, if any, so a
developer can rehearse a domain-backed claim locally: an object mapping a
lowercase name to a list of TXT strings, for example
``{"_feohledger-claim.example.com": ["feohledger-claim=..."]}``. A name in
neither has no TXT record. :data:`FAIL` makes every lookup raise
:class:`DnsLookupError`, for tests of an unanswerable lookup.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from app.services.dns_resolver_adapters.base import DnsLookupError, DnsResolverAdapter
from app.services.dns_resolver_adapters.dispatcher import register_dns_resolver

logger = logging.getLogger(__name__)

#: name (lowercase, no trailing dot) -> TXT strings. Tests set and clear it.
RECORDS: dict[str, list[str]] = {}
#: When True every lookup raises DnsLookupError. Tests set and clear it.
FAIL: list[bool] = [False]


def _file_records(path: str) -> dict[str, list[str]]:
    if not path:
        return {}
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError) as exc:
        logger.warning("DNS mock records file unreadable: %s", type(exc).__name__)
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        str(k).lower().rstrip("."): [str(v) for v in values]
        for k, values in data.items()
        if isinstance(values, list)
    }


@register_dns_resolver("mock")
class MockDnsResolver(DnsResolverAdapter):
    provider_name = "mock"

    async def txt(self, name: str) -> list[str]:
        if FAIL[0]:
            raise DnsLookupError("mock resolver set to fail")
        key = name.lower().rstrip(".")
        if key in RECORDS:
            return list(RECORDS[key])
        return _file_records(self.config.get("mock_records_file") or "").get(key, [])
