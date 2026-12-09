"""The DNS resolver adapter family (decisions §709).

* ``mock`` is the default and never touches the network (guard rail 7); it
  answers from its in-memory table, then from the JSON file a developer
  points ``FEOH_DNS_MOCK_RECORDS_FILE`` at;
* a named provider that is not registered fails closed;
* the real resolver keeps the lookup off the event loop: it uses
  dnspython's asyncio resolver, never the blocking ``dns.resolver.resolve``
  (the "blocking work does not run on the event loop" invariant);
* NXDOMAIN / no answer is an empty answer; anything else is
  ``DnsLookupError`` (unknown, decide nothing).
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import dns.resolver
import pytest

from app.config import settings
from app.services.dns_resolver_adapters import (
    DnsLookupError,
    dnspython_adapter,
    get_dns_resolver,
    list_available_providers,
)
from app.services.dns_resolver_adapters import mock_adapter as dns_mock

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _clean():
    dns_mock.RECORDS.clear()
    dns_mock.FAIL[0] = False
    yield
    dns_mock.RECORDS.clear()
    dns_mock.FAIL[0] = False


async def test_mock_is_the_default_and_reads_its_tables(monkeypatch, tmp_path):
    assert settings.dns_resolver_provider == "mock"
    assert set(list_available_providers()) >= {"mock", "dnspython"}
    resolver = get_dns_resolver()
    assert resolver.provider_name == "mock"
    assert await resolver.txt("_feohledger-claim.example.com") == []
    dns_mock.RECORDS["_feohledger-claim.example.com"] = ["feohledger-claim=x"]
    assert await resolver.txt("_FEOHLEDGER-CLAIM.example.com.") == ["feohledger-claim=x"]
    records = tmp_path / "dns.json"
    records.write_text(json.dumps({"_feohledger-claim.example.org": ["feohledger-claim=y"]}))
    monkeypatch.setattr(settings, "dns_mock_records_file", str(records))
    assert await get_dns_resolver().txt("_feohledger-claim.example.org") == ["feohledger-claim=y"]
    dns_mock.FAIL[0] = True
    with pytest.raises(DnsLookupError):
        await get_dns_resolver().txt("_feohledger-claim.example.org")


async def test_an_unregistered_provider_fails_closed(monkeypatch):
    monkeypatch.setattr(settings, "dns_resolver_provider", "nope")
    with pytest.raises(ValueError):
        get_dns_resolver()


async def test_the_real_resolver_only_uses_the_asyncio_api():
    tree = ast.parse(Path(dnspython_adapter.__file__).read_text())
    calls = {
        ast.unparse(node.func)
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    assert "dns.asyncresolver.Resolver" in calls
    assert not {c for c in calls if c.startswith("dns.resolver.")}


class _Answer(list):
    pass


class _Rdata:
    def __init__(self, *parts: bytes) -> None:
        self.strings = parts


async def test_the_real_resolver_maps_answers_and_failures(monkeypatch):
    seen = {}

    class FakeResolver:
        async def resolve(self, name, rdtype, lifetime):
            seen["call"] = (name, rdtype, lifetime)
            outcome = seen.get("outcome")
            if outcome is not None:
                raise outcome
            return _Answer([_Rdata(b"feohledger-", b"claim=z"), _Rdata(b"v=spf1 -all")])

    monkeypatch.setattr(dnspython_adapter.dns.asyncresolver, "Resolver", FakeResolver)
    monkeypatch.setattr(settings, "dns_resolver_provider", "dnspython")
    resolver = get_dns_resolver()
    assert await resolver.txt("_feohledger-claim.example.com") == [
        "feohledger-claim=z",
        "v=spf1 -all",
    ]
    assert seen["call"] == (
        "_feohledger-claim.example.com",
        "TXT",
        settings.dns_resolver_timeout_seconds,
    )
    for missing in (dns.resolver.NXDOMAIN(), dns.resolver.NoAnswer()):
        seen["outcome"] = missing
        assert await resolver.txt("_feohledger-claim.example.com") == []
    seen["outcome"] = dns.resolver.LifetimeTimeout()
    with pytest.raises(DnsLookupError):
        await resolver.txt("_feohledger-claim.example.com")
