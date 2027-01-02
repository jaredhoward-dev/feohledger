"""Base push adapter interface and shared types.

A push adapter delivers one short notice to one registered mobile device (the
Firebase Installation ID the app stored through
``POST /api/notifications/device-token``). It is a fan-out sink, never a money
path, and runs post-commit like the email and chat legs of
``services/notification_dispatch``.

The message is deliberately small: the notification's title (the same line the
in-app bell shows), no body, and a ``data`` map of opaque ids the app needs to
open the right screen on a tap, in the right workspace (the record's and the
workspace's; ``notification_dispatch.push_data``). Never a workspace's name,
bank details, tax IDs,
addresses, payment-method numbers or amounts: a push lands on a lock screen and
passes through the platform's push service.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class PushMessage:
    """One push to one device."""

    #: The device's push identity (a Firebase Installation ID). Never logged.
    device_token: str
    #: ``"ios"`` or ``"android"`` — the ``device_tokens`` key it was stored under.
    platform: str
    event_type: str
    title: str
    #: String-to-string map delivered to the app (FCM's ``data``).
    data: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class PushResult:
    """What became of one send.

    ``stale`` means the provider says the device is no longer registered: the
    stored token is dead and the caller removes it, so it is not retried on
    every later notice.
    """

    delivered: bool
    stale: bool = False


class PushAdapter:
    """Base class for push providers.

    ``send`` must **never raise** for an expected case (missing configuration,
    a provider refusal): it returns ``PushResult(delivered=False)`` and logs a
    PII-free warning. The dispatcher wraps the call in a guard as a backstop.
    """

    provider_name: str = "base"

    def __init__(self, config: dict):
        self.config = config or {}

    async def send(self, message: PushMessage) -> PushResult:
        raise NotImplementedError
