"""Outbound mobile push adapters.

A pluggable family mirroring ``email_adapters/``: a decorator registry, a
settings-driven factory (``get_push_adapter``) and a local-first ``mock``
default. ``fcm`` sends through Firebase Cloud Messaging's HTTP v1 API and
fails closed (sends nothing, logs a warning) until a project id and a
service-account credentials file are configured. Wired into
``services/notification_dispatch.notify_event`` as a best-effort post-commit
leg. See backend/docs/notifications.md § Mobile push.
"""

from app.services.push_adapters import fcm_adapter as _fcm  # noqa: F401
from app.services.push_adapters import mock_adapter as _mock  # noqa: F401
from app.services.push_adapters.base import PushAdapter, PushMessage, PushResult
from app.services.push_adapters.dispatcher import (
    get_push_adapter,
    list_available_providers,
    register_push_adapter,
)

__all__ = [
    "PushAdapter",
    "PushMessage",
    "PushResult",
    "get_push_adapter",
    "list_available_providers",
    "register_push_adapter",
]
