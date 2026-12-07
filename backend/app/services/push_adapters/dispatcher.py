"""Push adapter dispatcher — selects the platform's push provider from settings.

Push is platform-wide (one mobile app, one push project), so the provider is
chosen by ``FEOH_PUSH_PROVIDER``, not per organization. ``mock`` is the default
when nothing is set, so a fresh clone never needs a push credential (guard
rail 7). A NAMED provider that is not registered raises rather than quietly
becoming ``mock`` (decisions §29): a typo would otherwise switch push off with
nothing but a log line from the mock to show for it. The dispatcher's caller
(``notification_dispatch._send_push_best_effort``) catches and logs it.
"""

from __future__ import annotations

from app.config import settings
from app.services.push_adapters.base import PushAdapter

_ADAPTER_REGISTRY: dict[str, type[PushAdapter]] = {}


def register_push_adapter(provider: str):
    """Decorator to register a push adapter class."""

    def wrapper(cls: type[PushAdapter]):
        _ADAPTER_REGISTRY[provider] = cls
        return cls

    return wrapper


def get_push_adapter() -> PushAdapter:
    """Build the configured push adapter; an unregistered name raises."""
    provider = (settings.push_provider or "").strip().lower() or "mock"
    if provider not in _ADAPTER_REGISTRY:
        raise ValueError(f"No push adapter registered for '{provider}'")
    adapter_cls = _ADAPTER_REGISTRY[provider]
    return adapter_cls(
        {
            "fcm_project_id": settings.push_fcm_project_id,
            "fcm_credentials_file": settings.push_fcm_credentials_file,
        }
    )


def list_available_providers() -> list[str]:
    return sorted(_ADAPTER_REGISTRY.keys())
