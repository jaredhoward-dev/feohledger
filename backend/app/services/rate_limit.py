"""Redis-backed sliding-window rate limiter.

Used to cap abuse vectors on unauthenticated endpoints (signup, captcha).
Each bucket is a Redis key holding a sorted-set of timestamps; we trim
entries older than the window and count what remains. ZADD/ZREMRANGEBYSCORE/
ZCARD are all O(log n) and run in a single MULTI.

Scope: one counter per (endpoint, client IP). For shared-IP networks this
is coarse but acceptable for the low-volume abuse surface of tenant signup.

This module also owns the **per-identity authentication-failure throttle**
(bottom half): the per-IP brake above cannot see a credential-stuffing or
TOTP-guessing run distributed across rotating source addresses, which is the
cheap, commodity shape of that attack. See ``check_auth_failures``.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import re
import secrets
import time
import uuid

from fastapi import HTTPException, Request, status

from app.api.refusals import coded_refusal
from app.config import TRUSTED_PROXY_NONE, settings
from app.redis import get_redis

KEY_PREFIX = "ratelimit:"

#: The one code both axes answer with. No more specific than the English it
#: replaces: which bucket tripped, its limit and count stay server-side
#: (`docs/authentication.md` § Brute-force protection).
RATE_LIMITED = "rate_limited"


class RateLimitExceeded(HTTPException):
    """The limiter's 429: ``Retry-After`` plus the coded ``rate_limited`` refusal,
    whose only param is the header's own figure."""

    def __init__(self, retry_after_seconds: int):
        super().__init__(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=coded_refusal(
                RATE_LIMITED,
                f"Too many requests. Please wait {retry_after_seconds} seconds "
                "before trying again.",
                retry_after_seconds=retry_after_seconds,
            ),
            headers={"Retry-After": str(retry_after_seconds)},
        )


def _trusted_proxy_networks() -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    raw = (settings.trusted_proxy_cidrs or "").strip()
    # Empty (local dev) and the explicit `none` (a deployed API clients reach
    # directly, decisions §553) both trust no proxy: the socket peer is the
    # client. Only a deployed env distinguishes them, at boot (config.py).
    if not raw or raw.lower() == TRUSTED_PROXY_NONE:
        return ()
    nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for entry in raw.split(","):
        entry = entry.strip()
        if not entry:
            continue
        try:
            nets.append(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            # config.py refuses a junk entry at boot; skipping one here keeps
            # a value patched in at runtime (tests) from crashing the limiter.
            continue
    return tuple(nets)


def _in_networks(ip: str, nets: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(addr in n for n in nets)


def _ip_in_trusted_proxy(ip: str) -> bool:
    nets = _trusted_proxy_networks()
    if not nets:
        return False
    return _in_networks(ip, nets)


def _parse_forwarded_entry(entry: str) -> str | None:
    """One ``X-Forwarded-For`` element as a normalised address, or None.

    Anything that is not an IP literal (``unknown``, an obfuscated ``_node``
    identifier, a hostname, junk) yields None, so a malformed entry can never
    become a rate-limit key."""
    try:
        return str(ipaddress.ip_address(entry.strip()))
    except ValueError:
        return None


def resolve_client_ip(request: Request | None) -> str | None:
    """Resolve the originating client IP.

    ``X-Forwarded-For`` is read only when the socket peer is inside the
    configured ``trusted_proxy_cidrs``; otherwise a direct caller could rotate
    through arbitrary addresses by forging the header and dodge every per-IP
    limit. With an empty value or ``none`` (decisions §553) no peer is trusted
    and the socket peer is the client.

    When the peer is trusted, the header is walked **from the right**: each
    trusted proxy appends the address it received the request from, so the
    rightmost entries are the hops we trust, and the first address that is
    not inside ``trusted_proxy_cidrs`` is the client. Everything to its left
    was written by that client and is ignored. This is what makes an
    *appending* proxy safe (the AWS ALB appends to whatever the client sent,
    so a forged leftmost entry survives into the header); a *replacing* proxy
    (Caddy, for an untrusted client) leaves one entry and gives the same
    answer. Entries that are not IP literals are skipped. If every entry is a
    trusted address, the leftmost is the client (an internal caller behind the
    proxy); a trusted peer with no usable entry keys on the peer itself
    (decisions §558).

    This is the single shared resolver: every request-path caller that
    records or keys on a client IP (limiter buckets, login/signup/SSO audit
    rows, captcha verification) goes through here, so they all agree on who
    the client is.
    """
    if request is None or request.client is None:
        return None
    peer = request.client.host
    nets = _trusted_proxy_networks()
    if not nets or not _in_networks(peer, nets):
        return peer
    # Several X-Forwarded-For headers are one list, in order (RFC 9110 §5.3).
    raw = ",".join(request.headers.getlist("x-forwarded-for"))
    hops = [ip for ip in (_parse_forwarded_entry(e) for e in raw.split(",")) if ip]
    if not hops:
        return peer
    for ip in reversed(hops):
        if not _in_networks(ip, nets):
            return ip
    return hops[0]


def _client_ip(request: Request) -> str:
    return resolve_client_ip(request) or "unknown"


async def check_rate_limit(
    endpoint: str,
    request: Request | None = None,
    *,
    limit: int,
    window_seconds: int,
    subject: str | None = None,
) -> None:
    """Record this request and raise 429 if the caller is over the limit.

    The bucket is keyed on ``(endpoint, subject)``. ``subject`` defaults to the
    resolved client IP, but callers can pass an explicit value — e.g. the
    target email address, or an authenticated API key id — to cap abuse that a
    per-IP limit can't (an attacker rotating IPs to email-bomb one victim
    address, or a single API key flooding the public API). When ``subject`` is
    given the ``request`` is unused, so callers keying on an explicit subject
    may omit it; only the IP-fallback path needs the request.

    No-ops when ``settings.rate_limit_enabled`` is False. The switch
    exists so CI's e2e job (where every shard's 4 workers hit
    ``/api/auth/login`` from the same loopback IP) doesn't saturate
    the 10/min cap before the storage-state preload finishes.
    Deployed envs keep the limiter on by default.
    """
    if not settings.rate_limit_enabled:
        return

    if subject is not None:
        client = subject
    elif request is not None:
        client = _client_ip(request)
    else:
        raise ValueError("check_rate_limit requires either a request or an explicit subject")
    key = f"{KEY_PREFIX}{endpoint}:{client}"
    now = time.time()
    cutoff = now - window_seconds

    r = await get_redis()
    async with r.pipeline(transaction=True) as pipe:
        pipe.zremrangebyscore(key, 0, cutoff)
        pipe.zadd(key, {str(uuid.uuid4()): now})
        pipe.zcard(key)
        pipe.expire(key, window_seconds)
        _, _, count, _ = await pipe.execute()

    if count > limit:
        # Retry-After: time until oldest entry in the window ages out.
        oldest = await r.zrange(key, 0, 0, withscores=True)
        if oldest:
            wait = int(oldest[0][1] + window_seconds - now)
            raise RateLimitExceeded(max(wait, 1))
        raise RateLimitExceeded(window_seconds)


# ---------------------------------------------------------------------------
# Per-identity authentication-failure throttle
# ---------------------------------------------------------------------------
#
# The limiter above buckets on the client IP. That stops one host hammering an
# endpoint, but it is blind to the actual shape of a modern password spray or
# second-factor guessing run: the same account attacked from thousands of
# residential-proxy addresses, each staying comfortably under the per-IP cap.
# The primitives below add the missing axis — a counter keyed on the IDENTITY
# being authenticated, so the budget is shared across every source address.
#
# Three properties make this safe to put in front of a login form:
#
#   1. **Failures only.** ``check_auth_failures`` never records anything; only
#      ``record_auth_failure`` does, and a successful authentication calls
#      ``clear_auth_failures``. A user typing the right credential is therefore
#      never counted against, however often they sign in.
#   2. **Keyed on the SUBMITTED identifier, checked before the account lookup.**
#      An address with no account throttles exactly like one that has an
#      account, so the 429 can never be used as an account-existence oracle.
#   3. **Hashed.** The identifier is digested before it becomes a Redis key, so
#      an email address never lands in the keyspace (or in anything that dumps
#      it, e.g. `redis-cli --scan`).
#
# Accepted trade-off: because the bucket is keyed on the identity, an attacker
# who knows an address can burn that account's *password* budget and delay a
# legitimate sign-in until the window rolls off — on every workspace the
# address belongs to, and with it the passkey and mailed-code second factors,
# which are only reached through the password step. A client that has signed
# in to the address before is spared that: it carries a known-client proof and
# spends a budget of its own (below, decisions §892).

AUTH_FAILURE_PREFIX = "authfail:"

# Password login. High enough that a human cycling through the passwords they
# might have used never notices; low enough that a distributed spray drops from
# unbounded to a few dozen guesses per account per day.
LOGIN_FAILURE_LIMIT = 10
LOGIN_FAILURE_WINDOW_SECONDS = 900  # 15 minutes

# Second factor. A TOTP code is 6 digits (10^6 keyspace) and an email OTP is
# single-use, so online guessing is the only avenue — 5 per 15 minutes puts a
# meaningful sweep of that keyspace orders of magnitude out of reach, where the
# per-IP cap alone left it reachable for anyone with a few hundred addresses.
MFA_FAILURE_LIMIT = 5
MFA_FAILURE_WINDOW_SECONDS = 900

# Emailed backup codes are *sent* mail, not a guess, so they are capped as a
# plain request budget (via `check_rate_limit(subject=...)`) rather than a
# failure budget. Per ACCOUNT and per hour, because the per-IP cap can't stop
# one valid challenge token being replayed from rotating addresses to bomb a
# victim's inbox. Generous enough for someone legitimately re-requesting a code
# that hasn't landed yet.
EMAIL_OTP_PER_ACCOUNT_PER_HOUR = 10


def auth_identity_key(*parts: str) -> str:
    """Digest an identity into an opaque, stable bucket key.

    ``parts`` are joined and hashed, so the raw value (an email address, a
    tenant slug, a user id) never becomes part of a Redis key. Case- and
    whitespace-normalised so ``Ada@Example.com `` and ``ada@example.com`` share
    one budget — otherwise the throttle is trivially side-stepped by varying
    the capitalisation of the address being sprayed.

    Multi-part callers (the supplier portal passes ``slug, email``) get a
    tenant-scoped bucket: a vendor address is unique only *within* a tenant DB,
    so keying on the address alone would let one tenant's traffic throttle
    another tenant's supplier.
    """
    raw = "\x1f".join(p.strip().casefold() for p in parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


# A known-client proof (decisions §892, OWASP's "device cookie"). The password
# step mints one for the client that just proved the password; a later sign-in
# that presents it for the SAME identity is counted in a budget of its own,
# keyed on that client, instead of the shared one anyone can spend by typing
# the address. So wrong passwords from elsewhere no longer refuse the owner's
# own browser, and the owner's own typos still meet the same limit. Stateless:
# an HMAC under a key derived from `FEOH_SECRET_KEY`, bound to the scope, the
# identity key and the account's stored password hash, so a proof minted for
# one address (or one tenant's portal) is worthless for another, and every
# proof dies with the password it proved: someone who knew an old password
# cannot keep minted proofs as extra budgets after it is changed or reset.
# Rotating the secret key forgets every client, which fails safe: they fall
# back to the shared budget.
KNOWN_CLIENT_TTL_SECONDS = 90 * 24 * 3600
_KNOWN_CLIENT_MAX_LEN = 200


# What ``mint_known_client`` writes: ``secrets.token_urlsafe(12)`` (16
# characters of the URL-safe base64 alphabet) and 32 lower-case hex digits.
_KNOWN_CLIENT_ID_RE = re.compile(r"[A-Za-z0-9_-]{16}")
_KNOWN_CLIENT_MAC_RE = re.compile(r"[0-9a-f]{32}")


def _known_client_mac(
    scope: str, identity_key: str, client_id: str, expires: int, credential: str
) -> str:
    key = hmac.new(settings.secret_key.encode(), b"known-client", hashlib.sha256).digest()
    msg = "\x1f".join((scope, identity_key, client_id, str(expires), credential)).encode()
    return hmac.new(key, msg, hashlib.sha256).hexdigest()[:32]


def _known_client_parts(proof: object) -> tuple[str, int, str] | None:
    """``(client id, expiry, mac)`` of a well-formed, unexpired proof."""
    if not isinstance(proof, str) or not proof or len(proof) > _KNOWN_CLIENT_MAX_LEN:
        return None
    parts = proof.split(".")
    if len(parts) != 3:
        return None
    client_id, expires_s, mac = parts
    # Every part is checked against the exact alphabet the minter writes, so
    # nothing past this point sees a non-ASCII string: ``hmac.compare_digest``
    # raises on one, and a 500 reached only for an address with a password
    # would tell a caller which addresses have accounts.
    if not _KNOWN_CLIENT_ID_RE.fullmatch(client_id):
        return None
    if not (expires_s.isascii() and expires_s.isdigit()):
        return None
    if not _KNOWN_CLIENT_MAC_RE.fullmatch(mac):
        return None
    expires = int(expires_s)
    if expires < time.time():
        return None
    return client_id, expires, mac


def presents_known_client(proof: object) -> bool:
    """Whether a request carries something shaped like a live proof. Such a
    request has its budget decided after the account lookup, since checking
    the proof needs the account's password hash; every other request is
    checked against the shared budget before the lookup, as always."""
    return _known_client_parts(proof) is not None


def mint_known_client(scope: str, identity_key: str, credential: str) -> str:
    """A proof that this client proved ``credential`` (the stored password
    hash) for ``identity_key``. Call it only once the password has checked out."""
    client_id = secrets.token_urlsafe(12)
    expires = int(time.time()) + KNOWN_CLIENT_TTL_SECONDS
    mac = _known_client_mac(scope, identity_key, client_id, expires, credential)
    return f"{client_id}.{expires}.{mac}"


def known_client_id(
    scope: str, identity_key: str, proof: object, credential: str | None
) -> str | None:
    """The client id a valid, unexpired proof for this identity and stored
    password hash names, else ``None`` (always ``None`` with no credential: an
    address with no account or no password). Never raises: whatever a request
    sends, a bad proof only means the shared budget."""
    parts = _known_client_parts(proof)
    if parts is None or not credential:
        return None
    client_id, expires, mac = parts
    expected = _known_client_mac(scope, identity_key, client_id, expires, credential)
    if not hmac.compare_digest(expected.encode(), mac.encode()):
        return None
    return client_id


def login_failure_bucket(
    scope: str, identity_key: str, proof: object, credential: str | None
) -> tuple[str, str]:
    """``(scope, identity key)`` of the budget a password attempt spends.

    The shared budget of the submitted identity, unless the request carries a
    valid known-client proof for it: then a budget of that client's own, under
    ``<scope>_client``. A valid proof exists only for an account whose password
    was proven, so this tells the holder nothing about whether the address has
    an account; a forged or stale one lands in the shared budget, like an
    unknown address."""
    client_id = known_client_id(scope, identity_key, proof, credential)
    if client_id is None:
        return scope, identity_key
    return f"{scope}_client", auth_identity_key(identity_key, client_id)


def _auth_failure_key(scope: str, identity_key: str) -> str:
    return f"{AUTH_FAILURE_PREFIX}{scope}:{identity_key}"


async def check_auth_failures(
    scope: str,
    identity_key: str,
    *,
    limit: int,
    window_seconds: int,
) -> None:
    """Raise 429 if this identity already has ``limit`` recent failures.

    Read-only — it trims the window and counts, but never records an attempt.
    Call it *before* looking the account up (see property 2 above).
    """
    if not settings.rate_limit_enabled:
        return

    key = _auth_failure_key(scope, identity_key)
    now = time.time()

    r = await get_redis()
    async with r.pipeline(transaction=True) as pipe:
        pipe.zremrangebyscore(key, 0, now - window_seconds)
        pipe.zcard(key)
        _, count = await pipe.execute()

    if count >= limit:
        oldest = await r.zrange(key, 0, 0, withscores=True)
        if oldest:
            wait = int(oldest[0][1] + window_seconds - now)
            raise RateLimitExceeded(max(wait, 1))
        raise RateLimitExceeded(window_seconds)


async def record_auth_failure(
    scope: str, identity_key: str, *, window_seconds: int, member: str | None = None
) -> None:
    """Record one failed authentication attempt against this identity.

    ``member`` turns the budget into a count of DISTINCT things that failed:
    a sorted set holds each member once, so re-recording one refreshes its
    timestamp instead of adding to the count. The ERP webhooks use it to count
    the tenants a source has failed against, not its attempts (decisions §525).
    Without it every call is a new entry, as for a login.
    """
    if not settings.rate_limit_enabled:
        return

    key = _auth_failure_key(scope, identity_key)
    now = time.time()

    r = await get_redis()
    async with r.pipeline(transaction=True) as pipe:
        pipe.zremrangebyscore(key, 0, now - window_seconds)
        pipe.zadd(key, {member if member is not None else str(uuid.uuid4()): now})
        pipe.expire(key, window_seconds)
        await pipe.execute()


async def clear_auth_failures(scope: str, identity_key: str) -> None:
    """Drop this identity's failure budget — call it once the credential checks
    out, so a legitimate user is never penalised for earlier typos (or for
    someone else's spray against their address)."""
    if not settings.rate_limit_enabled:
        return

    r = await get_redis()
    await r.delete(_auth_failure_key(scope, identity_key))
