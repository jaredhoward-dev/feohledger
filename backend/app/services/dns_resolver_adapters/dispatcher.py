"""DNS resolver dispatcher — selects the platform's resolver from settings.

Platform-wide, chosen by ``FEOH_DNS_RESOLVER_PROVIDER``. ``mock`` is the
default, so a fresh clone never reaches the network (guard rail 7); a
deployment sets ``dnspython``. A NAMED provider that is not registered
raises rather than quietly becoming ``mock`` (decisions §29).
"""

from __future__ import annotations

from app.config import settings
from app.services.dns_resolver_adapters.base import DnsResolverAdapter

_ADAPTER_REGISTRY: dict[str, type[DnsResolverAdapter]] = {}


def register_dns_resolver(provider: str):
    """Decorator to register a resolver class."""

    def wrapper(cls: type[DnsResolverAdapter]):
        _ADAPTER_REGISTRY[provider] = cls
        return cls

    return wrapper


def get_dns_resolver() -> DnsResolverAdapter:
    """Build the configured resolver; an unregistered name raises."""
    provider = (settings.dns_resolver_provider or "").strip().lower() or "mock"
    if provider not in _ADAPTER_REGISTRY:
        raise ValueError(f"No DNS resolver registered for '{provider}'")
    return _ADAPTER_REGISTRY[provider](
        {
            "timeout_seconds": settings.dns_resolver_timeout_seconds,
            "mock_records_file": settings.dns_mock_records_file,
        }
    )


def list_available_providers() -> list[str]:
    return sorted(_ADAPTER_REGISTRY.keys())
