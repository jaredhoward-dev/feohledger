"""A workspace's policy for the phone's device session (`docs/decisions.md` §818).

The device session (§796) lasts `FEOH_DEVICE_SESSION_IDLE_DAYS` between uses and
`FEOH_DEVICE_SESSION_ABSOLUTE_DAYS` in all, platform-wide. A workspace may turn
it off for its members, or shorten either limit, in
`settings.security.device_sessions`; it may never lengthen one. The block is
written only through the audited `PATCH /api/organization`, which validates it
here (`validate_policy`), and read here (`device_session_policy`) by the sign-in
that would issue one (`api/auth._start_session`) and by every trade and renewal
of one (`api/auth._device_policy_refusal`), so an open session is judged by the
policy in force at its next use, not the one it was issued under.

Fail closed: a stored block this module cannot read (not an object, a
non-boolean switch, a limit that is not a positive whole number) is read as
"off". A limit above the platform's (the operator lowered it after the save) is
read as the platform's.
"""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import ValidationError

from app.config import settings
from app.schemas.organization import DeviceSessionPolicy

#: Where the block lives under `Organization.settings`.
SECURITY_KEY = "security"
DEVICE_SESSIONS_KEY = "device_sessions"

_DAY = 86400


@dataclass(frozen=True)
class DevicePolicy:
    """The limits a device session in one workspace is held to, in seconds."""

    enabled: bool
    idle_seconds: int
    absolute_seconds: int


def _platform_policy() -> DevicePolicy:
    return DevicePolicy(
        enabled=True,
        idle_seconds=int(settings.device_session_idle_days * _DAY),
        absolute_seconds=int(settings.device_session_absolute_days * _DAY),
    )


def policy_off() -> DevicePolicy:
    """A policy with device sessions off: what an unreadable block reads as."""
    platform = _platform_policy()
    return DevicePolicy(False, platform.idle_seconds, platform.absolute_seconds)


def device_session_policy(org_settings: object) -> DevicePolicy:
    """The policy ``org_settings`` (an `Organization.settings`) sets, or the
    platform's when it sets none. ``None`` settings (no workspace resolved) is
    the platform's too; the callers have refused that case already."""
    platform = _platform_policy()
    if not isinstance(org_settings, dict):
        return platform
    security = org_settings.get(SECURITY_KEY)
    if security is None:
        return platform
    if not isinstance(security, dict):
        return policy_off()
    raw = security.get(DEVICE_SESSIONS_KEY)
    if raw is None:
        return platform
    try:
        policy = DeviceSessionPolicy.model_validate(raw)
    except ValidationError:
        return policy_off()
    if not policy.enabled:
        return policy_off()
    idle = platform.idle_seconds
    if policy.idle_days is not None:
        idle = min(idle, policy.idle_days * _DAY)
    absolute = platform.absolute_seconds
    if policy.absolute_days is not None:
        absolute = min(absolute, policy.absolute_days * _DAY)
    return DevicePolicy(True, idle, absolute)


def _stored_limits(stored: object) -> dict:
    """The limits a stored block sets, ``{}`` when it is absent or unreadable."""
    try:
        policy = DeviceSessionPolicy.model_validate(stored)
    except ValidationError:
        return {}
    return policy.model_dump()


class DeviceSessionPolicyInvalid(ValueError):
    """A `security.device_sessions` block the PATCH refuses. ``field`` is the
    limit at fault (`idle_days` / `absolute_days`), or `device_sessions` for a
    block of the wrong shape; ``max_days`` is the platform's ceiling for a
    limit. Carries no value the caller sent, so the route can answer with a
    coded refusal rather than this text (decisions §818)."""

    def __init__(self, message: str, *, field: str, max_days: int | None = None) -> None:
        super().__init__(message)
        self.field = field
        self.max_days = max_days


def validate_policy(raw: object, stored: object = None) -> dict:
    """The stored form of a `security.device_sessions` block a PATCH sends, or
    `ValueError` naming what is wrong. Each limit is a whole number of days
    from 1 to the platform's own, so a workspace can shorten and never
    lengthen.

    ``stored`` is the block already saved. A limit the PATCH sends back
    unchanged that is now above the platform's (the operator lowered
    `FEOH_DEVICE_SESSION_*_DAYS` after the save) is not a lengthening: it is
    accepted and stored as the platform's, which is how it was already read
    (`device_session_policy`). Without this, every Security save that resends
    the block, an MFA toggle included, would be refused (decisions §818)."""
    try:
        policy = DeviceSessionPolicy.model_validate(raw)
    except ValidationError as exc:
        fields = sorted({".".join(str(p) for p in err["loc"]) or "value" for err in exc.errors()})
        limit = next((f for f in fields if f in ("idle_days", "absolute_days")), None)
        ceilings = {
            "idle_days": settings.device_session_idle_days,
            "absolute_days": settings.device_session_absolute_days,
        }
        raise DeviceSessionPolicyInvalid(
            "security.device_sessions has invalid fields: " + ", ".join(fields) + ".",
            field=limit or "device_sessions",
            max_days=int(ceilings[limit]) if limit else None,
        ) from None
    previous = _stored_limits(stored)
    out = policy.model_dump()
    for name, ceiling in (
        ("idle_days", settings.device_session_idle_days),
        ("absolute_days", settings.device_session_absolute_days),
    ):
        value = out[name]
        if value is None or value <= ceiling:
            continue
        if previous.get(name) == value:
            out[name] = int(ceiling)
            continue
        raise DeviceSessionPolicyInvalid(
            f"security.device_sessions.{name} must be between 1 and {ceiling}: a "
            "workspace can shorten the platform's limit, not lengthen it.",
            field=name,
            max_days=int(ceiling),
        )
    return out


def clamped_block(stored: object) -> object:
    """``stored`` as the admin read shows it: a readable block's limits capped
    at the platform's, so the Security panel shows (and resends) the limits in
    force. An unreadable block is returned as it is."""
    try:
        policy = DeviceSessionPolicy.model_validate(stored)
    except ValidationError:
        return stored
    out = policy.model_dump()
    for name, ceiling in (
        ("idle_days", settings.device_session_idle_days),
        ("absolute_days", settings.device_session_absolute_days),
    ):
        if out[name] is not None and out[name] > ceiling:
            out[name] = int(ceiling)
    return out
