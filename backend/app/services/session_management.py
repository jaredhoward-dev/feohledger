"""Session management — the concurrent-session limit, forced logout on role
change, and the user-facing "where you're signed in" list.

Separates the "how" (Redis bookkeeping) from the "when" (login / logout /
admin mutations). Callers stay focused on their primary job and the SOC 2
requirements live in one place.

The descriptive layer (`SessionInfo`, `describe_user_agent`) exists because a
bare JTI is not something a human can act on: to answer "is that other session
mine?" a user needs the network it signed in from, the kind of device, and when.
The metadata is written once at sign-in and lives only as long as the session
does — see `app/redis.py` § SESSION_META_PREFIX.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum

from app.config import settings
from app.redis import (
    block_token,
    claim_lock,
    claim_token_block,
    drop_sessions,
    get_active_sessions_with_scores,
    get_session_issued_at,
    get_session_meta,
    is_token_blocked,
    refresh_session,
    release_lock,
    revoke_all_sessions,
    revoke_session,
    track_session,
    untrack_session,
)

logger = logging.getLogger(__name__)

# Upper bound on anything we echo back from a request into Redis. The IP comes
# from a trusted proxy header on deployed stacks, but "trusted" is not the same
# as "bounded" — a malformed forwarded-for must not be able to grow a session
# record without limit.
_MAX_STORED_LEN = 64


class SessionScope(Enum):
    """What a session acts in when it is not an employee's workspace session."""

    SUPPLIER_PORTAL = "supplier_portal"


#: `register_session`'s explicit opt-out from naming a workspace, for the
#: supplier portal alone: a supplier login lives in one tenant's own database
#: and its sessions are kept under its own id, so there is no second workspace
#: to tell apart (``docs/decisions.md`` §890).
SUPPLIER_PORTAL = SessionScope.SUPPLIER_PORTAL


def _access_token_ttl_seconds() -> int:
    return max(int(settings.access_token_expire_minutes * 60), 1)


#: Sign-in methods recorded for an SSO session (`sso:<provider>` for OIDC,
#: `saml:<provider>`). Their sessions take the shorter SSO absolute limit and
#: are re-checked against the org's SSO configuration on every renewal.
SSO_METHOD_PREFIXES = ("sso:", "saml:")


def is_sso_method(method: str | None) -> bool:
    return bool(method) and method.startswith(SSO_METHOD_PREFIXES)


def is_own_proof_method(method: str | None) -> bool:
    """Whether a session recorded with ``method`` was established by the
    ACCOUNT's own proof: its password, with or without a second factor
    (`password`, `password+mfa:<factor>`).

    Everything else is not: a session a workspace's identity provider
    established (`SSO_METHOD_PREFIXES`) proves only what that workspace's IdP
    asserted, and an unrecorded method proves nothing, so both read as not the
    account's own (the fail-closed direction, #614 Security items 1 and 4,
    ``docs/decisions.md`` §717).
    """
    # Exactly the two shapes password sign-in records, not a prefix test: a
    # method added later must opt in here rather than match by its name.
    return method == "password" or bool(method and method.startswith("password+mfa:"))


def is_password_only_method(method: str | None) -> bool:
    """Whether a session recorded with ``method`` passed NO second factor and
    is one a requirement of one holds to it: a bare password sign-in
    (`password`), or a session whose method was never recorded, read as the
    most restricted case so a lost record cannot slip past.

    The one statement of "this session did not pass a second factor that a
    second-factor requirement reaches", read by the renewal rule
    (`api/auth._renewal_refusal`) and by the workspace that turns the
    requirement on (`revoke_password_only_membership_sessions`, decisions
    §961). A `password+mfa:<factor>` session passed one; an identity
    provider's session (`SSO_METHOD_PREFIXES`) is not held to it, since the
    IdP is the authority on its second factor.
    """
    return (method or "password") == "password"


def absolute_session_seconds(method: str | None = None, *, device: bool = False) -> int:
    """The absolute limit on one sign-in, never shorter than one token
    lifetime: an absolute limit below the idle timeout would only mean the
    first token could not be renewed at all, which is what the idle timeout
    alone already says (`docs/decisions.md` §681).

    An SSO sign-in (``method`` from `SSO_METHOD_PREFIXES`) takes
    `FEOH_SSO_SESSION_ABSOLUTE_MAX_MINUTES` (480), capped at the general limit:
    the identity provider is where such an account is disabled, and without
    SCIM deprovisioning nothing here hears about it, so its session must come
    back to the IdP sooner. Everything else takes
    `FEOH_SESSION_ABSOLUTE_MAX_MINUTES` (720).

    A phone's device session (``device``, `docs/decisions.md` §796) takes
    `FEOH_DEVICE_SESSION_ABSOLUTE_DAYS` (90) instead, unless it signed in
    through SSO, which keeps the SSO limit: the device session is only ever
    granted to a password sign-in, and this is the belt to that brace.
    """
    if device and not is_sso_method(method):
        return max(int(settings.device_session_absolute_days * 86400), _access_token_ttl_seconds())
    minutes = settings.session_absolute_max_minutes
    if is_sso_method(method):
        minutes = min(settings.sso_session_absolute_max_minutes, minutes)
    return max(int(minutes * 60), _access_token_ttl_seconds())


def _client_digest_key() -> bytes:
    """The digest key, derived from `FEOH_SECRET_KEY` for this one purpose:
    HMAC-SHA256(secret, "session-ua"), so the secret itself never keys
    anything but its own derivations."""
    return hmac.new(str(settings.secret_key).encode(), b"session-ua", hashlib.sha256).digest()


def user_agent_digest(user_agent: str | None) -> str:
    """A keyed digest of the CLIENT CLASS a request's User-Agent names.

    Recorded at sign-in and compared at every renewal, so a token replayed from
    another kind of client (another browser, another OS or device class, a
    script) cannot be renewed there (`docs/decisions.md` §681). What is
    digested is `describe_user_agent`'s coarse label ("Chrome on macOS"), not
    the raw string: a browser updating itself mid-session changes its version,
    not its label, so it keeps renewing. The trade-off is that a replay from the
    same browser family on the same OS passes; the check stops blind replay,
    not an attacker who can read or copy the victim's User-Agent.

    Keyed (`_client_digest_key`) so a stored value cannot be matched against a
    table of labels. Neither the raw UA nor the label is stored here. A request
    whose UA names nothing recognisable digests the empty label, so a client
    that sends none matches itself.
    """
    label = describe_user_agent(user_agent) or ""
    return hmac.new(_client_digest_key(), label.encode(), hashlib.sha256).hexdigest()[:32]


# ---------------------------------------------------------------------------
# The phone's device session (`docs/decisions.md` §796)
#
# A password sign-in from the phone app that asks for one gets, beside its
# ordinary 30-minute access token, a DEVICE CREDENTIAL: an opaque string the app
# keeps in the platform's secure storage (Keychain / Keystore) and trades at
# `POST /api/auth/session/device` for a fresh access token once the idle window
# has passed. It names its session (user + JTI) and carries a random secret; the
# server keeps only a keyed digest of the secret in the session's record, and
# every trade rotates it. A secret that was already rotated away is the mark of
# a copy and ends the session, except the one the latest trade replaced, which
# is a phone retrying an answer it never received (`redeem_device_secret`).
#
# The session itself is an ordinary tracked session — same JTI, same list
# entry, same revocations — that lives up to `device_idle_seconds` between uses
# and `absolute_session_seconds(device=True)` in all.
# ---------------------------------------------------------------------------

#: Version prefix of a device credential, so a future format can be told apart.
DEVICE_TOKEN_PREFIX = "fdv1"
#: How many superseded secret digests a session's record remembers (`dhx`).
#: One of them presented again can only be a copy, and ends the session.
DEVICE_SECRET_HISTORY = 8
#: The record value marking a device session.
_DEVICE_FLAG = "1"


def device_idle_seconds(limit: int | None = None) -> int:
    """How long a device session lasts between uses, never shorter than one
    token lifetime. ``limit`` is a workspace's shorter limit in seconds
    (`services/device_session_policy`, decisions §818); it never lengthens."""
    platform = int(settings.device_session_idle_days * 86400)
    if limit is not None:
        platform = min(platform, limit)
    return max(platform, _access_token_ttl_seconds())


def device_policy_deadline(
    issued_at: float, last_used_at: float, policy: object | None
) -> int | None:
    """When a device session ends under a workspace's policy in force NOW
    (`services/device_session_policy.DevicePolicy`, decisions §818): the
    earlier of sign-in + its absolute limit and the last use + its idle
    limit, or 0 when the workspace has turned device sessions off. ``None``
    with no policy given. Each limit is never shorter than one token
    lifetime, as the platform's are. Judged at each use, so a policy that
    shortens or ends device sessions reaches the ones already open at their
    next trade or renewal."""
    if policy is None:
        return None
    if not getattr(policy, "enabled", False):
        return 0
    floor = _access_token_ttl_seconds()
    absolute = max(int(policy.absolute_seconds), floor)
    idle = max(int(policy.idle_seconds), floor)
    return min(int(issued_at) + absolute, int(last_used_at) + idle)


def _last_used_at(detail: dict[str, str], issued_at: float) -> float:
    """The session's latest use: its last renewal or trade (`rnw`), else its
    sign-in."""
    renewed = _int_field(detail, "rnw")
    return float(max(issued_at, renewed)) if renewed is not None else float(issued_at)


def _device_digest_key() -> bytes:
    """HMAC(`FEOH_SECRET_KEY`, "device-session"): the key the stored digest of
    a device secret is made with, derived for this one purpose."""
    return hmac.new(str(settings.secret_key).encode(), b"device-session", hashlib.sha256).digest()


def device_secret_digest(secret: str) -> str:
    """The keyed digest of a device secret, which is all the server stores."""
    return hmac.new(_device_digest_key(), secret.encode(), hashlib.sha256).hexdigest()


def new_device_secret() -> tuple[str, str]:
    """A fresh device secret and its digest: 256 random bits, URL-safe."""
    secret = secrets.token_urlsafe(32)
    return secret, device_secret_digest(secret)


def device_token(user_id: uuid.UUID, jti: str, secret: str) -> str:
    """The device credential handed to the phone."""
    return f"{DEVICE_TOKEN_PREFIX}.{user_id}.{jti}.{secret}"


def parse_device_token(token: str | None) -> tuple[uuid.UUID, str, str] | None:
    """``(user_id, jti, secret)`` of a device credential, or ``None`` when it
    is not one. Bounded before it is split, so an oversized value costs nothing."""
    if not token or len(token) > 256:
        return None
    parts = token.split(".")
    if len(parts) != 4 or parts[0] != DEVICE_TOKEN_PREFIX:
        return None
    try:
        user_id = uuid.UUID(parts[1])
    except ValueError:
        return None
    jti, secret = parts[2], parts[3]
    if not jti or not secret or len(jti) > _MAX_STORED_LEN:
        return None
    return user_id, jti, secret


def logout_blocklist_ttl(payload: dict) -> int:
    """How long a logged-out JTI must stay blocklisted.

    Not just the presented token's own `exp`: a renewal re-mints the same JTI
    (`docs/decisions.md` §681, §780 for the portal), so another tab — or a
    renewal racing this logout — can hold a token of this session that outlives
    the one presented. Every token of a session expires by its absolute
    deadline (`sxp`), so the entry lasts until then; a token minted before the
    claim existed is covered for one full absolute limit, which is at least as
    long as any renewal of it could reach. Over-blocking costs one Redis key.
    """
    now = time.time()
    exp = payload.get("exp", 0)
    exp_left = int(exp - now) if isinstance(exp, int | float) else 0
    deadline = payload.get("sxp")
    if isinstance(deadline, int) and not isinstance(deadline, bool):
        horizon = int(deadline - now)
    else:
        horizon = absolute_session_seconds()
    return max(exp_left, horizon, 1)


def session_deadline(issued_at: float) -> int:
    """The absolute deadline of a session signed in at ``issued_at`` under the
    current setting — for a session whose token predates the `sxp` claim."""
    return int(issued_at) + absolute_session_seconds()


@dataclass(frozen=True)
class SessionInfo:
    """One tracked sign-in, as shown back to the account holder."""

    jti: str
    created_at: datetime
    expires_at: datetime
    ip: str | None
    device: str | None
    method: str | None
    # The latest renewal, if any: when, and from which network and device.
    # A stolen token renewed elsewhere shows up here (`docs/decisions.md` §681).
    last_renewed_at: datetime | None = None
    last_ip: str | None = None
    last_device: str | None = None
    # The phone's long-lived device session (`docs/decisions.md` §796);
    # `expires_at` is then its idle deadline, not one token's expiry.
    device_session: bool = False


# ---------------------------------------------------------------------------
# User-agent → short device label (pure)
# ---------------------------------------------------------------------------

# Ordered browser probes. `Edg` and `OPR` must be tested before `Chrome`, and
# `Chrome` before `Safari`, because Chromium browsers carry every earlier
# token in their UA string for historical compatibility.
_BROWSERS: tuple[tuple[str, str], ...] = (
    ("Edg", "Edge"),
    ("OPR", "Opera"),
    ("Chrome", "Chrome"),
    ("Firefox", "Firefox"),
    ("Safari", "Safari"),
)

# Ordered OS probes. Mobile tokens come first: an Android UA also contains
# "Linux", and iPadOS reports "Mac OS X" alongside "iPad".
_PLATFORMS: tuple[tuple[str, str], ...] = (
    ("iPhone", "iPhone"),
    ("iPad", "iPad"),
    ("Android", "Android"),
    ("CrOS", "ChromeOS"),
    ("Windows", "Windows"),
    ("Mac OS X", "macOS"),
    ("Macintosh", "macOS"),
    ("Linux", "Linux"),
)


def describe_user_agent(user_agent: str | None) -> str | None:
    """Reduce a User-Agent string to a short "Chrome on macOS" style label.

    Deliberately coarse. The label exists so a user can recognise their own
    devices in the session list, not to fingerprint them — so the raw UA (a
    high-entropy tracking vector) is never stored, only this derived summary.
    Returns ``None`` when nothing recognisable is present, which the API then
    renders as an unknown device rather than inventing a label.
    """
    if not user_agent:
        return None
    ua = user_agent[:400]
    browser = next((label for token, label in _BROWSERS if token in ua), None)
    platform = next((label for token, label in _PLATFORMS if token in ua), None)
    if browser and platform:
        return f"{browser} on {platform}"
    return browser or platform


def _clip(value: str | None) -> str | None:
    if not value:
        return None
    return value[:_MAX_STORED_LEN]


def _encode_meta(
    *,
    ip: str | None,
    device: str | None,
    method: str | None,
    ttl_seconds: int,
    expires_at: int,
    session_expires_at: int,
    ua_digest: str,
    organization_id: uuid.UUID | SessionScope,
    device_record: dict[str, str] | None = None,
) -> str:
    payload = {k: v for k, v in (("ip", ip), ("device", device), ("method", method)) if v}
    # The workspace the session acts in (#614 Phase 2). Only a supplier's
    # session has none; an employee's without one is ended wherever it is met
    # (`_end_sessions_with_no_workspace`).
    if organization_id is not SUPPLIER_PORTAL:
        payload["org"] = str(organization_id)
    # The token lifetime IN FORCE AT SIGN-IN, recorded per session. Deriving a
    # session's expiry from the *current* setting instead would mean that
    # shortening `FEOH_ACCESS_TOKEN_EXPIRE_MINUTES` makes every session minted
    # under the old value look already-expired — so `list_sessions` would prune
    # them while their tokens keep authenticating, leaving a live session the
    # user can neither see nor revoke. That is precisely the failure this
    # feature exists to prevent.
    payload["ttl"] = str(ttl_seconds)
    # When the session's CURRENT token expires (`exp`, moved by every renewal)
    # and when the session itself must end however active it is (`sxp`, fixed
    # at sign-in). `exp` is what the session list shows and prunes on; `sxp` is
    # how long a revocation must blocklist the JTI, since a renewal re-mints
    # the same JTI up to that deadline (`docs/decisions.md` §681).
    payload["exp"] = str(expires_at)
    payload["sxp"] = str(session_expires_at)
    # The client this session signed in from (`user_agent_digest`); a renewal
    # from any other is refused.
    payload["uah"] = ua_digest
    # A device session's own fields (`register_session`): the flag, the digest
    # of the current secret, the membership, and the idle deadline.
    if device_record:
        payload.update(device_record)
    return json.dumps(payload, separators=(",", ":"))


def _int_field(detail: dict[str, str], name: str) -> int | None:
    """A positive integer field of a session record, or ``None``."""
    raw = detail.get(name)
    if raw is None:
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def is_device_session(detail: dict[str, str]) -> bool:
    return detail.get("dev") == _DEVICE_FLAG


def _expires_at(detail: dict[str, str], issued_at: float, fallback_ttl: int) -> float:
    """When the session ends unless used again: for a device session its idle
    deadline (`dlx`, which outlives any one access token, since the device
    credential mints the next), otherwise the current token's recorded `exp`
    (moved by each renewal), else sign-in + the lifetime recorded at sign-in."""
    if is_device_session(detail):
        idle_deadline = _int_field(detail, "dlx")
        if idle_deadline is not None:
            return float(idle_deadline)
    recorded = _int_field(detail, "exp")
    if recorded is not None:
        return float(recorded)
    return issued_at + _session_ttl(detail, fallback_ttl)


def _deadline(detail: dict[str, str], issued_at: float) -> int:
    """The session's absolute deadline: recorded at sign-in, else derived."""
    recorded = _int_field(detail, "sxp")
    return recorded if recorded is not None else session_deadline(issued_at)


def _deadline_in_force(detail: dict[str, str], issued_at: float) -> int:
    """The EARLIER of the deadline recorded at sign-in and sign-in + the limit
    in force NOW for this kind of session, so an operator lowering a limit
    shortens live sessions at their next renewal; raising it moves none."""
    limit = absolute_session_seconds(detail.get("method"), device=is_device_session(detail))
    return min(_deadline(detail, issued_at), int(issued_at) + limit)


def _session_ttl(detail: dict[str, str], fallback: int) -> int:
    """The lifetime recorded for this session, or the current default.

    The fallback covers a session tracked before the `ttl` field existed, and
    any value that didn't survive the round trip intact.
    """
    raw = detail.get("ttl")
    if raw is None:
        return fallback
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return fallback
    return value if value > 0 else fallback


def _decode_meta(raw: str | None) -> dict[str, str]:
    """Parse a stored metadata blob, tolerating anything unexpected.

    A malformed blob must degrade to "no detail known" — never break the
    session list, which is the very screen a user reaches for when they suspect
    something is wrong with their account.
    """
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    if not isinstance(parsed, dict):
        return {}
    return {k: v for k, v in parsed.items() if isinstance(k, str) and isinstance(v, str)}


async def register_session(
    user_id: uuid.UUID,
    jti: str,
    *,
    ip: str | None = None,
    user_agent: str | None = None,
    method: str | None = None,
    organization_id: uuid.UUID | SessionScope,
    membership_id: uuid.UUID | None = None,
    device_secret: str | None = None,
    device_session_expires_at: int | None = None,
    device_idle_limit: int | None = None,
) -> list[str]:
    """Track a newly-minted JTI for the user and enforce the concurrent cap.

    `organization_id` is the workspace (membership) the session acts in
    (#614 Phase 2), so a workspace that ends a membership revokes only its own
    sessions (`revoke_membership_sessions`). The cap counts per MEMBERSHIP
    (``docs/decisions.md`` §721): only sessions recorded for the same
    workspace as this one compete for its slots, so signing in to one
    workspace never evicts a session in another. It is required, and anything
    but a workspace id or `SUPPLIER_PORTAL` is a `TypeError`, so no caller can
    record an employee session that names no workspace (decisions §890). With
    `SUPPLIER_PORTAL` the cap counts all of that supplier login's sessions.

    Evicted JTIs are added to the blocklist so the evicted sessions stop
    authenticating on the next request. Returns the evicted JTIs (empty
    list when under the cap or when the cap is disabled).

    `ip` / `user_agent` / `method` are recorded alongside so the account holder
    can later tell their own sessions apart. All three are optional — a caller
    that has no request context simply records a bare session.

    ``device_secret`` makes it the phone's device session (`docs/decisions.md`
    §796): its digest, the membership (``membership_id``, which the device
    trade re-mints tokens for) and the idle deadline are recorded, the
    absolute deadline is the device limit, and the record is kept for the idle
    window rather than one token lifetime. The caller must have minted the
    token with the same deadline (`create_access_token_with_jti(device=True)`).
    A workspace that shortens device sessions (decisions §818) passes the
    shorter absolute deadline it minted the token with
    (``device_session_expires_at``) and its idle limit (``device_idle_limit``).
    """
    # Drop the records of sessions that ended on their own. The account's
    # keys live as long as its longest session, a device session's weeks, so
    # without this an expired web session's IP and device label would stay
    # stored that long too. For an employee this also ends any session that
    # recorded no workspace.
    if organization_id is SUPPLIER_PORTAL:
        await list_sessions(user_id)
    elif isinstance(organization_id, uuid.UUID):
        await list_sessions(user_id, organization_id)
    else:
        raise TypeError("register_session needs the session's workspace id, or SUPPLIER_PORTAL")
    ttl = _access_token_ttl_seconds()
    now = int(time.time())
    is_device = device_secret is not None
    session_expires_at = now + absolute_session_seconds(method, device=is_device)
    if is_device and device_session_expires_at is not None:
        session_expires_at = min(session_expires_at, device_session_expires_at)
    device_fields = None
    tracked_for = ttl
    if is_device:
        idle_deadline = min(now + device_idle_seconds(device_idle_limit), session_expires_at)
        device_fields = {
            "dev": _DEVICE_FLAG,
            "dsh": device_secret_digest(device_secret),
            "dlx": str(idle_deadline),
        }
        if membership_id is not None:
            device_fields["mid"] = str(membership_id)
        tracked_for = max(ttl, idle_deadline - now)
    await track_session(
        user_id=user_id,
        jti=jti,
        ttl_seconds=tracked_for,
        # Uncapped here: the store's own cap counts the whole account, and the
        # cap is per membership (`_evict_over_cap` below).
        max_sessions=0,
        meta=_encode_meta(
            ip=_clip(ip),
            device=_clip(describe_user_agent(user_agent)),
            method=_clip(method),
            ttl_seconds=ttl,
            # Recorded a moment AFTER the token was minted, so both are at or
            # past the token's own claims: the list never prunes a live
            # session, and a revocation never blocklists too briefly.
            expires_at=now + ttl,
            session_expires_at=session_expires_at,
            ua_digest=user_agent_digest(user_agent),
            organization_id=organization_id,
            device_record=device_fields,
        ),
    )
    evicted = await _evict_over_cap(user_id, jti, organization_id)
    # An evicted session may have been renewed, and a renewal reuses the JTI,
    # so its blocklist entry must last as long as any token of it could: the
    # absolute limit, not one token lifetime (over-blocking costs a key).
    for evicted_jti in evicted:
        await block_token(evicted_jti, absolute_session_seconds())
    if evicted:
        logger.info(
            "Evicted %d oldest session(s) for user %s due to concurrent-session cap",
            len(evicted),
            user_id,
        )
    return evicted


async def _evict_over_cap(
    user_id: uuid.UUID, new_jti: str, organization_id: uuid.UUID | SessionScope
) -> list[str]:
    """Forget the oldest sessions past `FEOH_MAX_CONCURRENT_SESSIONS` among
    those recorded for the SAME workspace as ``new_jti``, or, for a supplier's
    session, among all of that login's. The session just registered is never
    the one evicted. The caller blocklists what this returns."""
    cap = settings.max_concurrent_sessions
    if not cap or cap <= 0:
        return []
    workspace = None if organization_id is SUPPLIER_PORTAL else organization_id
    meta = await get_session_meta(user_id)
    # Oldest first, as the store returns them.
    peers = [
        tracked_jti
        for tracked_jti, _ in await get_active_sessions_with_scores(user_id)
        if tracked_jti != new_jti and _in_workspace(_decode_meta(meta.get(tracked_jti)), workspace)
    ]
    overflow = len(peers) + 1 - cap
    if overflow <= 0:
        return []
    evicted = peers[:overflow]
    await drop_sessions(user_id, evicted)
    return evicted


def _in_workspace(detail: dict[str, str], organization_id: uuid.UUID | None) -> bool:
    """Whether a session record acts in ``organization_id``. ``None`` asks for
    the whole account."""
    return organization_id is None or detail.get("org") == str(organization_id)


async def _end_sessions_with_no_workspace(user_id: uuid.UUID) -> None:
    """End every session of this EMPLOYEE account whose record names no
    workspace, or that has no readable record at all.

    `register_session` cannot write one, so this finds nothing unless a record
    was damaged or came from a release before the workspace was stored. Such a
    session belongs to no workspace's list and no workspace could end it, so
    it is ended the first time any workspace-scoped read or revocation, or
    the account's next sign-in, meets it: the person signs in again, and no
    live session stays out of sight (``docs/decisions.md`` §890).

    Never call it for a supplier's sessions, which name none by design.
    """
    # The set first, then the records: `track_session` writes them in the
    # opposite order, so a sign-in in progress is never mistaken for one.
    tracked = await get_active_sessions_with_scores(user_id)
    if not tracked:
        return
    meta = await get_session_meta(user_id)
    unplaced = [jti for jti, _ in tracked if not _decode_meta(meta.get(jti)).get("org")]
    if not unplaced:
        return
    ttl = await blocklist_ttl_for(user_id)
    ended = 0
    for jti in unplaced:
        ended += await revoke_session(user_id, jti, ttl)
    if ended:
        logger.warning("Ended %d session(s) with no workspace for user %s", ended, user_id)


async def session_method(user_id: uuid.UUID, jti: str | None) -> str | None:
    """The sign-in method recorded for a TRACKED session of this account, or
    ``None`` when the session is not tracked or recorded none. The record is
    written by the server at sign-in and never by the client, so it is what
    `is_own_proof_method` may be asked about."""
    if not jti or await get_session_issued_at(user_id, jti) is None:
        return None
    return _decode_meta((await get_session_meta(user_id)).get(jti)).get("method")


async def session_is_live(
    user_id: uuid.UUID, jti: str | None, device_policy: object | None = None
) -> bool:
    """Whether ``jti`` is a session of this account that has not ended:
    tracked, not blocklisted, before the point it ends unless used again
    (`_expires_at`) and before its absolute deadline in force now
    (`_deadline_in_force`).

    For a record that outlives the session it was made in, such as a push
    registration (decisions §807): every way a session ends lands here as one
    of those four. A sign-out, an eviction and every revocation (admin
    force-logout, `revoke-others`, a password change, a role change, a reused
    device credential) untrack and blocklist the JTI; an idle or absolute
    expiry passes the deadline. For a browser session "unless used again" is
    its current token's expiry, since nothing renews a session after that
    (§681, §779). For the phone's device session (§796) it is the idle
    deadline, 30 days by default: its access tokens expire every half hour
    and the device credential trades for the next one on the SAME JTI, so a
    phone left on a desk keeps its session, and its push registration, until
    that deadline. A lowered absolute limit takes effect here at once, as it
    does at the next trade; the recorded idle deadline moves only when the
    session is used, as §796 has it. ``device_policy`` is the session's
    workspace's device-session policy (`services/device_session_policy`,
    §818): turned off, or a shorter limit passed, a device session is no
    longer live. ``None`` is never live.
    """
    if not jti:
        return False
    issued_at = await get_session_issued_at(user_id, jti)
    if issued_at is None or await is_token_blocked(jti):
        return False
    detail = _decode_meta((await get_session_meta(user_id)).get(jti))
    ends = min(
        _expires_at(detail, issued_at, _access_token_ttl_seconds()),
        _deadline_in_force(detail, issued_at),
    )
    if is_device_session(detail):
        # The workspace's device-session policy in force now (decisions §818):
        # off, or a shorter limit already passed, ends a phone that has not
        # been back since the change.
        by_policy = device_policy_deadline(
            issued_at, _last_used_at(detail, issued_at), device_policy
        )
        if by_policy is not None:
            ends = min(ends, by_policy)
    return time.time() < ends


@dataclass(frozen=True)
class RenewableSession:
    """A tracked session a renewal may extend, as its own records describe it."""

    issued_at: float
    session_expires_at: int
    method: str | None
    # `user_agent_digest` recorded at sign-in, or ``None`` for a session
    # recorded before it was — which cannot prove its client and is not renewed.
    ua_digest: str | None
    # The phone's device session (`docs/decisions.md` §796).
    device: bool = False
    # Its latest use (renewal or trade), else sign-in: what a workspace's idle
    # limit is measured from (decisions §818).
    last_used_at: float = 0.0


async def renewable_session(
    user_id: uuid.UUID, jti: str, token_deadline: object
) -> RenewableSession | None:
    """The tracked session behind ``jti``, or ``None`` when it is not tracked.

    Tracking is the renewal's precondition, on top of the blocklist check the
    caller already passed: a session that was revoked, evicted, logged out or
    pruned is gone from the set, and a renewal must never bring it back.

    The deadline is the EARLIEST of the token's own `sxp` claim, the one
    recorded at sign-in, and sign-in + the limit in force NOW for the session's
    method. The first two agree to within the second between minting and
    recording; the third is what makes an operator lowering
    `FEOH_SESSION_ABSOLUTE_MAX_MINUTES` (or the SSO limit) bite at each
    session's next renewal rather than only for sessions signed in after the
    change. Raising the limit moves nothing: the recorded deadline still binds.
    """
    issued_at = await get_session_issued_at(user_id, jti)
    if issued_at is None:
        return None
    detail = _decode_meta((await get_session_meta(user_id)).get(jti))
    method = detail.get("method")
    deadline = _deadline_in_force(detail, issued_at)
    if isinstance(token_deadline, int) and not isinstance(token_deadline, bool):
        if token_deadline > 0:
            deadline = min(deadline, token_deadline)
    return RenewableSession(
        issued_at=issued_at,
        session_expires_at=deadline,
        method=method,
        ua_digest=detail.get("uah"),
        device=is_device_session(detail),
        last_used_at=_last_used_at(detail, issued_at),
    )


@dataclass(frozen=True)
class DeviceSession:
    """A device session whose credential checked out, as its record describes
    it (`redeem_device_secret`)."""

    issued_at: float
    session_expires_at: int
    method: str | None
    ua_digest: str | None
    organization_id: str | None
    membership_id: str | None
    # The secret presented is the one the latest trade replaced: that trade's
    # answer never reached the phone (a tunnel, the app killed mid-request),
    # so this is the phone retrying, and the secret the lost answer carried is
    # the one retired instead.
    retry: bool = False
    # The secret presented was retired by an earlier rotation: a copy of the
    # credential, whose session the caller must end.
    reused: bool = False
    # Its latest use (renewal or trade), else sign-in (decisions §818).
    last_used_at: float = 0.0


def _secret_history(detail: dict[str, str]) -> list[str]:
    raw = detail.get("dhx") or ""
    return [d for d in raw.split(",") if d]


async def redeem_device_secret(user_id: uuid.UUID, jti: str, secret: str) -> DeviceSession | None:
    """Check a device credential against its session's record.

    Refresh-token rotation with reuse detection (decisions §796). The
    record holds the current secret's digest (`dsh`), the one the latest
    trade replaced (`dph`), and the ones retired before that (`dhx`):

    - the current secret: a `DeviceSession`;
    - the replaced one: a `DeviceSession` with ``retry`` set. Nothing has
      proved the latest answer arrived (its secret has never been presented),
      so this is the phone that lost it, however long ago; the caller rotates
      again and the undelivered secret is retired;
    - a retired one: a `DeviceSession` with ``reused`` set, deadlines or not.
      Both of the session's later secrets were issued to whoever traded the
      one before them, so a party still holding this one holds a copy; the
      caller ends the session and records where it acted.

    The first two also need the session tracked, flagged as a device session,
    and before its absolute deadline (`_deadline_in_force`) and idle deadline
    (`dlx`). ``None`` for everything else — not tracked, not a device session,
    over, or a secret that matches nothing — and the caller answers all of
    those alike.

    This only reads; the caller rotates through `record_renewal`, holding
    `session_record_lock` across both so no other write lands in between.
    """
    issued_at = await get_session_issued_at(user_id, jti)
    if issued_at is None:
        return None
    detail = _decode_meta((await get_session_meta(user_id)).get(jti))
    if not is_device_session(detail):
        return None
    presented = device_secret_digest(secret)
    current = detail.get("dsh") or ""
    previous = detail.get("dph") or ""
    now = int(time.time())
    retry = reused = False
    if hmac.compare_digest(presented, current):
        pass
    elif previous and hmac.compare_digest(presented, previous):
        retry = True
    elif any(hmac.compare_digest(presented, old) for old in _secret_history(detail)):
        reused = True
    else:
        return None
    deadline = _deadline_in_force(detail, issued_at)
    idle_deadline = _int_field(detail, "dlx")
    over = now >= deadline or (idle_deadline is not None and now >= idle_deadline)
    if over and not reused:
        return None
    return DeviceSession(
        issued_at=issued_at,
        session_expires_at=deadline,
        method=detail.get("method"),
        ua_digest=detail.get("uah"),
        organization_id=detail.get("org"),
        membership_id=detail.get("mid"),
        retry=retry,
        reused=reused,
        last_used_at=_last_used_at(detail, issued_at),
    )


#: How long a session record's write lock lasts if its holder never releases
#: it. A renewal or a trade holds it for a few Redis round trips.
_RECORD_LOCK_SECONDS = 10


class SessionRecordBusy(Exception):
    """Another renewal or trade of the same session holds its record."""


@asynccontextmanager
async def session_record_lock(user_id: uuid.UUID, jti: str):
    """Hold ``jti``'s session record for one read-modify-write.

    A renewal and a device trade both rewrite the session's whole record;
    without this, a renewal that read the record before a trade rotated the
    credential would write the old secret back, and the phone's new
    credential would match nothing. Never waits: a second writer gets
    `SessionRecordBusy` and the caller answers "try again" (503), which the
    phone treats like a dropped connection. Revocations do not take it: they
    delete the record, and `refresh_session` already refuses to write a
    record its session has lost.
    """
    key = f"session_lock:{user_id}:{jti}"
    owner = await claim_lock(key, _RECORD_LOCK_SECONDS)
    if owner is None:
        raise SessionRecordBusy
    try:
        yield
    finally:
        await release_lock(key, owner)


async def record_renewal(
    user_id: uuid.UUID,
    jti: str,
    *,
    expires_at: int,
    session_expires_at: int,
    ip: str | None = None,
    user_agent: str | None = None,
    rotated_secret: str | None = None,
    retry: bool = False,
    device_idle_limit: int | None = None,
) -> bool:
    """Record that ``jti``'s session now runs to ``expires_at``, renewed now
    from ``ip`` / ``user_agent`` (kept as the coarse device label, as at
    sign-in). False when the session stopped being tracked in the meantime (a
    revocation won the race), in which case the caller must not hand out the
    renewed token.

    A device session's idle deadline moves too, since a renewal is use; and
    ``rotated_secret`` rotates its credential (the device trade). Normally
    the current digest becomes the replaced one and the old replaced one is
    retired. On a ``retry`` (`redeem_device_secret`: the replaced secret came
    back) the replaced one stays as it is and the current one, whose answer
    never arrived, is retired instead. ``device_idle_limit`` is the
    workspace's shorter idle limit, if it set one (decisions §818).

    Read-modify-write of the session's record: the caller holds
    `session_record_lock`, so a renewal and a trade cannot overwrite each
    other's rotation.
    """
    detail = _decode_meta((await get_session_meta(user_id)).get(jti))
    now = int(time.time())
    detail["exp"] = str(expires_at)
    detail["sxp"] = str(session_expires_at)
    detail["rnw"] = str(now)
    keep_for = _access_token_ttl_seconds()
    if is_device_session(detail):
        idle_deadline = min(now + device_idle_seconds(device_idle_limit), session_expires_at)
        detail["dlx"] = str(idle_deadline)
        keep_for = max(keep_for, idle_deadline - now)
        if rotated_secret is not None:
            history = _secret_history(detail)
            retired = detail.get("dsh") if retry else detail.get("dph")
            if retired:
                history.append(retired)
            if not retry and detail.get("dsh"):
                detail["dph"] = detail["dsh"]
            detail["dsh"] = device_secret_digest(rotated_secret)
            detail["dhx"] = ",".join(history[-DEVICE_SECRET_HISTORY:])
            detail["drt"] = str(now)
    for name, value in (("rip", _clip(ip)), ("rdev", _clip(describe_user_agent(user_agent)))):
        if value:
            detail[name] = value
        else:
            detail.pop(name, None)
    return await refresh_session(
        user_id,
        jti,
        json.dumps(detail, separators=(",", ":")),
        keep_for,
    )


async def end_session(user_id: uuid.UUID, jti: str, expires_in: int) -> bool:
    """Drop a single JTI from the user's active-session set AND add it to
    the blocklist. Used by the logout endpoints.

    True only when THIS call ended the session: False when the JTI was
    already blocklisted (an earlier sign-out, or a revocation the client is
    replaying its refused token after). The claim is one atomic `SET NX`, so
    of two sign-outs racing on one token exactly one sees True; the caller
    records the sign-out only then (decisions §786). An entry that was already
    there is still re-armed to `expires_in`, as before, so a replay never
    leaves the token blocklisted for less time than a first sign-out would.
    """
    claimed = await claim_token_block(jti, expires_in)
    if not claimed:
        await block_token(jti, expires_in)
    await untrack_session(user_id, jti)
    return claimed


async def list_sessions(
    user_id: uuid.UUID, organization_id: uuid.UUID | None = None
) -> list[SessionInfo]:
    """Return the user's live sessions, newest first.

    With ``organization_id``, only the sessions that act in that workspace
    (`_in_workspace`): what a session of one membership may see of the account
    (``docs/decisions.md`` §721). Expired entries are pruned whichever
    workspace they were recorded for, and a session that names no workspace is
    ended rather than left out of sight (`_end_sessions_with_no_workspace`).

    Entries whose access token has already expired on its own are pruned in
    passing rather than listed. They accumulate because the tracking set's TTL
    is refreshed on *every* sign-in, so a set kept alive by recent logins can
    outlive the individual tokens inside it — listing those would show phantom
    sessions the user cannot meaningfully revoke.

    Expiry is judged against the expiry recorded FOR THAT SESSION — moved by
    each renewal — not the current setting, so neither changing
    `FEOH_ACCESS_TOKEN_EXPIRE_MINUTES` nor renewing can prune a session whose
    token is still authenticating (see `_encode_meta`).
    """
    if organization_id is not None:
        await _end_sessions_with_no_workspace(user_id)
    default_ttl = _access_token_ttl_seconds()
    now = datetime.now(UTC)
    tracked = await get_active_sessions_with_scores(user_id)
    if not tracked:
        return []
    meta = await get_session_meta(user_id)

    live: list[SessionInfo] = []
    stale: list[str] = []
    for jti, issued_at in tracked:
        detail = _decode_meta(meta.get(jti))
        created_at = datetime.fromtimestamp(issued_at, tz=UTC)
        expires_at = datetime.fromtimestamp(_expires_at(detail, issued_at, default_ttl), tz=UTC)
        if expires_at <= now:
            stale.append(jti)
            continue
        if not _in_workspace(detail, organization_id):
            continue
        live.append(
            SessionInfo(
                jti=jti,
                created_at=created_at,
                expires_at=expires_at,
                ip=detail.get("ip"),
                device=detail.get("device"),
                method=detail.get("method"),
                last_renewed_at=(
                    datetime.fromtimestamp(renewed, tz=UTC)
                    if (renewed := _int_field(detail, "rnw")) is not None
                    else None
                ),
                last_ip=detail.get("rip"),
                last_device=detail.get("rdev"),
                device_session=is_device_session(detail),
            )
        )
    await drop_sessions(user_id, stale)
    live.sort(key=lambda s: s.created_at, reverse=True)
    return live


async def blocklist_ttl_for(user_id: uuid.UUID) -> int:
    """How long a revoked token of this user's must stay blocklisted.

    A blocklist entry that expires BEFORE the JWT's own ``exp`` hands the
    "revoked" token straight back — the check in ``get_current_user`` simply
    stops finding it. Deriving the duration from the *current*
    ``FEOH_ACCESS_TOKEN_EXPIRE_MINUTES`` is therefore unsafe: shortening the
    setting leaves every token minted under the old, longer value revocable in
    name only, for the remainder of its original lifetime.

    Since sessions renew (`docs/decisions.md` §681) the horizon is not the
    current token's `exp` either: a renewal re-mints the SAME JTI, so a renewal
    racing the revocation could mint a token that outlives an entry sized to
    the old one. Every token of a session expires by its absolute deadline
    (`sxp`, recorded at sign-in), so the entry lasts until the latest deadline
    among this user's sessions, floored at the current token lifetime so a user
    with nothing tracked is still covered. Over-blocking is harmless — a Redis
    key outliving its token costs nothing; under-blocking is a revocation
    bypass, so this deliberately errs long. Call it BEFORE the revoke, while
    the records still exist.
    """
    default_ttl = _access_token_ttl_seconds()
    tracked = await get_active_sessions_with_scores(user_id)
    if not tracked:
        return default_ttl
    meta = await get_session_meta(user_id)
    now = time.time()
    longest = default_ttl
    for jti, issued_at in tracked:
        detail = _decode_meta(meta.get(jti))
        horizon = max(_expires_at(detail, issued_at, default_ttl), _deadline(detail, issued_at))
        longest = max(longest, int(horizon - now))
    return longest


async def revoke_one_session(
    user_id: uuid.UUID, jti: str, organization_id: uuid.UUID | None = None
) -> bool:
    """Blocklist a single session of this user. False when it isn't tracked,
    or, with ``organization_id``, when it acts in another workspace: the same
    answer, so a handle from one workspace says nothing in another."""
    if organization_id is not None:
        await _end_sessions_with_no_workspace(user_id)
        raw = (await get_session_meta(user_id)).get(jti)
        if not _in_workspace(_decode_meta(raw), organization_id):
            return False
    ttl = await blocklist_ttl_for(user_id)
    revoked = await revoke_session(user_id, jti, ttl)
    if revoked:
        logger.info("Revoked 1 session for user %s", user_id)
    return revoked


async def revoke_other_sessions(
    user_id: uuid.UUID, keep_jti: str | None, organization_id: uuid.UUID | None = None
) -> list[str]:
    """Blocklist every session for the user EXCEPT `keep_jti`.

    The "sign out everywhere else" action. `keep_jti` is the caller's own
    session; passing ``None`` degrades to signing out everywhere including the
    caller, which is the safe direction if the current JTI can't be resolved.

    With ``organization_id``, only the sessions that act in that workspace
    (`_in_workspace`) are ended: the account's sessions in its other
    workspaces are not this membership's to end (``docs/decisions.md``
    §721). Without it, the whole account's (the supplier portal's use;
    an employee account's account-wide sign-out is
    `revoke_other_account_sessions`, which also says which workspace each
    ended session acted in).
    """
    ttl = await blocklist_ttl_for(user_id)
    if organization_id is not None:
        await _end_sessions_with_no_workspace(user_id)
        revoked = []
        for jti, raw in (await get_session_meta(user_id)).items():
            if jti == keep_jti or not _in_workspace(_decode_meta(raw), organization_id):
                continue
            if await revoke_session(user_id, jti, ttl):
                revoked.append(jti)
        if revoked:
            logger.info(
                "Revoked %d other session(s) for user %s in organization %s",
                len(revoked),
                user_id,
                organization_id,
            )
        return revoked
    revoked = await revoke_all_sessions(user_id, ttl, except_jti=keep_jti)
    if revoked:
        logger.info("Revoked %d other session(s) for user %s", len(revoked), user_id)
    return revoked


async def revoke_other_account_sessions(
    user_id: uuid.UUID, keep_jti: str | None
) -> dict[str, str | None]:
    """End every session of the ACCOUNT except ``keep_jti``, in every
    workspace; returns ``{jti: workspace id}`` for the ones ended (``None``
    where the session recorded no workspace).

    The account-level "sign out everywhere else": a credential change, or the
    account-wide sign-out an own-proof session asks for. The workspace of each
    ended session is read in the same pass that ends it, so the caller can
    tell each workspace's audit trail how many of ITS sessions ended and
    nothing about any other's (``docs/decisions.md`` §721). It runs again
    until nothing but ``keep_jti`` is tracked, so a sign-in that lands while
    it works is ended too rather than surviving the sign-out.
    """
    ended: dict[str, str | None] = {}
    for _ in range(3):
        pending = [
            jti for jti, _ in await get_active_sessions_with_scores(user_id) if jti != keep_jti
        ]
        if not pending:
            break
        ttl = await blocklist_ttl_for(user_id)
        meta = await get_session_meta(user_id)
        for jti in pending:
            if await revoke_session(user_id, jti, ttl):
                ended[jti] = _decode_meta(meta.get(jti)).get("org")
    if ended:
        logger.info("Revoked %d other session(s) for user %s", len(ended), user_id)
    return ended


async def revoke_user_sessions(user_id: uuid.UUID) -> list[str]:
    """Blocklist + forget every active JTI for the user.

    Called by admin role change and deactivation — the existing sessions
    must no longer carry the old permissions (SOC 2 CC6.1 / CC6.2).
    Returns the JTIs that were revoked.
    """
    ttl = await blocklist_ttl_for(user_id)
    revoked = await revoke_all_sessions(user_id, ttl)
    if revoked:
        logger.info("Revoked %d active session(s) for user %s", len(revoked), user_id)
    return revoked


async def revoke_password_only_membership_sessions(
    user_id: uuid.UUID, organization_id: uuid.UUID, keep_jti: str | None = None
) -> list[str]:
    """Blocklist every session of this account that acts in
    ``organization_id`` and passed no second factor (`is_password_only_method`),
    except ``keep_jti``; returns the JTIs ended.

    Called when that workspace turns its second-factor requirement on
    (decisions §961): such a session would be refused at its next renewal
    (`second_factor_required`), and this ends it at once instead. Sessions
    that passed a second factor, identity-provider sessions, and the same
    person's sessions in other workspaces are left alone. A session that
    names no workspace is ended too, but not returned, as in
    `revoke_membership_sessions`.
    """
    await _end_sessions_with_no_workspace(user_id)
    meta = await get_session_meta(user_id)
    targets: list[str] = []
    for jti, raw in meta.items():
        detail = _decode_meta(raw)
        if (
            jti != keep_jti
            and _in_workspace(detail, organization_id)
            and is_password_only_method(detail.get("method"))
        ):
            targets.append(jti)
    if not targets:
        return []
    ttl = await blocklist_ttl_for(user_id)
    revoked = [jti for jti in targets if await revoke_session(user_id, jti, ttl)]
    if revoked:
        logger.info(
            "Revoked %d password-only session(s) for user %s in organization %s",
            len(revoked),
            user_id,
            organization_id,
        )
    return revoked


async def revoke_membership_sessions(user_id: uuid.UUID, organization_id: uuid.UUID) -> list[str]:
    """Blocklist every session of this account that acts in ``organization_id``.

    Called when a workspace ends or changes a membership (deactivation, a role
    change): that workspace's sessions must stop carrying the old grant, and
    the same person's sessions in their other workspaces are not this
    workspace's to end (#614 Security item 6). A session that names no
    workspace is ended too, but not returned: it was not this workspace's
    (`_end_sessions_with_no_workspace`). The membership check on every request
    (`deps.resolve_session_membership`) already refuses a deactivated
    membership's tokens; this is what also clears them from the list and
    blocklists them for a role change, where the membership stays active.
    """
    await _end_sessions_with_no_workspace(user_id)
    ttl = await blocklist_ttl_for(user_id)
    revoked: list[str] = []
    for jti, raw in (await get_session_meta(user_id)).items():
        if not _in_workspace(_decode_meta(raw), organization_id):
            continue
        if await revoke_session(user_id, jti, ttl):
            revoked.append(jti)
    if revoked:
        logger.info(
            "Revoked %d session(s) for user %s in organization %s",
            len(revoked),
            user_id,
            organization_id,
        )
    return revoked
