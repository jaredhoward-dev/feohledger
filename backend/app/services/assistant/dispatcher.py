"""Assistant adapter registry + selector.

Mirrors ``services/extraction_adapters/dispatcher.py``. Local-first guarantee:
if ``claude`` is selected but FeohLedger has no Claude of its own configured
(``claude_client.platform_claude_configured()``: neither a Claude Platform on
AWS workspace nor a local key), auto-downgrade to ``mock`` so a fresh clone
runs with no credential.
"""

from __future__ import annotations

from app.services import claude_client
from app.services.assistant.base import AssistantAdapter

_ADAPTER_REGISTRY: dict[str, type[AssistantAdapter]] = {}


def register_assistant_adapter(provider: str):
    """Decorator to register an assistant adapter class."""

    def wrapper(cls: type[AssistantAdapter]):
        _ADAPTER_REGISTRY[provider] = cls
        return cls

    return wrapper


def get_assistant_adapter(config: dict) -> AssistantAdapter:
    """Build the adapter for ``config['provider']``.

    Config shape::

        {"provider": "mock"|"claude"|"ollama", "model": str,
         "ollama_model": str, "ollama_base_url": str}

    No credential travels in it: the ``claude`` adapter opens its client
    through ``claude_client``. Auto-downgrade ``claude`` → ``mock`` when no
    platform Claude is configured — the local-first rail. The ``ollama``
    adapter can't be probed synchronously here, so it fails soft to ``mock`` at
    call time instead (see ``ollama_adapter``).
    """
    provider = config.get("provider") or "mock"
    if provider == "claude" and not claude_client.platform_claude_configured():
        provider = "mock"
    cls = _ADAPTER_REGISTRY.get(provider) or _ADAPTER_REGISTRY["mock"]
    return cls(config)


def list_available_providers() -> list[str]:
    return sorted(_ADAPTER_REGISTRY.keys())


# Register adapters on import (decorators run on module load).
from app.services.assistant import (  # noqa: E402,F401
    claude_adapter,
    mock_adapter,
    ollama_adapter,
)
