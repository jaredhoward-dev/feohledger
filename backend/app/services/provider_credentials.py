"""Tenant provider credentials: the one accessor, the one writer, the catalogue.

The ERP, payment-rail, card-issuer, commerce and BYOK-extraction blocks of
`Organization.settings` — and the single-key adapter blocks (sanctions,
enrichment, financing, FX, QMS, PEPPOL, punch-out; decisions §659) — each mix
configuration (which provider, base URL,
sandbox flag) with secrets (API keys, OAuth client secrets, account tokens,
webhook signing secrets). The
configuration stays in the JSONB. The secrets live sealed in
`provider_credentials` (`models/provider_credential.py`, envelope-encrypted by
`services/credential_crypto`) and are:

* **read through one accessor** — :func:`provider_config` returns the block
  exactly as the adapters always received it, secrets merged back in. Any
  secret-named key still sitting in the JSONB is ignored, so a stray plaintext
  value can never be what an adapter authenticates with.
* **written through one writer** — :func:`update_secrets`, called by the
  audited `PUT /api/organization/credentials/{block}` for
  :data:`CREDENTIAL_BLOCKS` (`PATCH /api/organization` refuses a non-blank
  secret in these blocks), and by a block's own audited endpoint for
  :data:`DEDICATED_WRITER_BLOCKS` — the OIDC client secret, whose only writer
  is `PUT /api/organization/sso`.
* **never read back** — :func:`credential_status` reports which paths are set,
  by name, and nothing else.

**What counts as a secret** is :data:`SECRET_FIELDS`, an allow-list per block.
The payments block also carries an optional multi-route list
(`payments.providers`, `services/corridor_quotes`), whose entries hold their own
secrets; those are addressed as ``providers.<provider>.<field>`` — keyed by the
entry's ``provider`` name, which is stable across list edits where an index is
not.

Values never enter a log line or an exception message here; errors name paths.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Awaitable, Callable, Iterable, Mapping
from urllib.parse import urlsplit

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.provider_credential import ProviderCredential
from app.services import credential_crypto

# The settings blocks whose secrets live here and are written through the
# generic `PUT /api/organization/credentials/{block}` (`commerce`: decisions
# §273; `extraction`: the BYOK keys; the seven single-key adapter blocks from
# `sanctions` on: decisions §659).
CREDENTIAL_BLOCKS: tuple[str, ...] = (
    "erp",
    "payments",
    "cards",
    "commerce",
    "extraction",
    "sanctions",
    "enrichment",
    "financing",
    "fx",
    "qms",
    "peppol",
    "punchout",
)

# The single-key adapter blocks (decisions §659), in `CREDENTIAL_BLOCKS` order.
# Read through :func:`adapter_config`; a save that re-points one drops its
# secret (:func:`destination_secrets_to_drop`).
ADAPTER_BLOCKS: tuple[str, ...] = (
    "sanctions",
    "enrichment",
    "financing",
    "fx",
    "qms",
    "peppol",
    "punchout",
)

# Where a block sits in `Organization.settings` when it is not a top-level key.
# The sanctions provider's config is `settings.compliance.sanctions` (the rest of
# `compliance` is thresholds, not credentials), so the block is named `sanctions`
# and found at that path. Every other block is `settings[<block>]`.
BLOCK_LOCATIONS: dict[str, tuple[str, ...]] = {"sanctions": ("compliance", "sanctions")}


def _app_setting(name: str) -> str:
    from app.config import settings as app_settings

    return str(getattr(app_settings, name, "") or "mock")


# Per adapter block: the provider `get_<family>_adapter` falls back to when the
# block names none. The mock adapter takes no secret, so :func:`adapter_config`
# skips the sealed store when this resolves to `mock`.
_ADAPTER_DEFAULT_PROVIDER: dict[str, Callable[[], str]] = {
    "sanctions": lambda: "mock",
    "financing": lambda: "mock",
    "fx": lambda: "mock",
    "qms": lambda: "mock",
    "enrichment": lambda: _app_setting("vendor_enrichment_provider"),
    "peppol": lambda: _app_setting("peppol_provider"),
    "punchout": lambda: _app_setting("punchout_provider"),
}


def live_default_providers() -> dict[str, str]:
    """The adapter blocks whose process default is a live provider, and its name."""
    names = {block: default().strip() for block, default in _ADAPTER_DEFAULT_PROVIDER.items()}
    return {block: name for block, name in names.items() if name and name.lower() != "mock"}


def adapter_provider_in_force(block: str, cfg: object) -> tuple[str, str]:
    """The provider an adapter block resolves to, and what decided it.

    The second value is ``workspace`` (the block names one), ``deployment`` (it
    names none and the ``FEOH_*_PROVIDER`` process default is live) or
    ``built_in`` (neither, so ``mock``). Same order as :func:`adapter_config`.
    """
    named = cfg.get("provider") if isinstance(cfg, Mapping) else None
    named = named.strip() if isinstance(named, str) else ""
    if named:
        return named, "workspace"
    default = _ADAPTER_DEFAULT_PROVIDER[block]().strip() or "mock"
    return default, "built_in" if default.lower() == "mock" else "deployment"


# What decides WHERE an adapter block's secret is sent: the provider, and the
# host for an adapter whose host is configurable.
_DESTINATION_KEYS: dict[str, tuple[str, ...]] = {
    "sanctions": ("provider",),
    "enrichment": ("provider", "base_url"),
    "financing": ("provider",),
    "fx": ("provider",),
    "qms": ("provider", "base_url"),
    "peppol": ("provider", "gateway_url"),
    "punchout": ("provider",),
}

# Sealed here too, but NOT reachable through the generic credentials endpoint
# or reported by its status: the block has its own audited writer that owns the
# rest of the block's shape. `sso`: `PUT /api/organization/sso` (`client_secret`;
# `GET /api/organization/sso` reports `client_secret_configured`).
DEDICATED_WRITER_BLOCKS: tuple[str, ...] = ("sso",)

# Per block: the keys that are secrets. Everything else in the block is
# configuration and stays in the JSONB. Identifiers that are not secret on their
# own (an OAuth client id, a NetSuite consumer key / token id, an account id)
# stay configuration so the settings page can still show them.
SECRET_FIELDS: dict[str, frozenset[str]] = {
    # Every field the ERP catalogue marks `secret` (`erp_adapters/catalog`)
    # plus the inbound-webhook HMAC key; `tests/test_erp_catalog.py` fails when
    # a catalogue secret is missing here.
    "erp": frozenset(
        {
            "api_key",  # Merge.dev API key; Sage Accounting (ZA) API key
            "account_token",  # Merge.dev linked-account token
            "client_secret",  # Business Central / Intacct / a bring-your-own OAuth app
            "consumer_secret",  # NetSuite TBA
            "token_secret",  # NetSuite TBA
            "private_key",  # NetSuite OAuth 2.0 certificate key (JWT client assertion)
            "password",  # Sage Accounting (ZA) login
            "subscription_key",  # Blackbaud SKY API subscription key
            "operator_password",  # SYSPRO operator
            "company_password",  # SYSPRO company
            "webhook_signing_secret",  # inbound ERP webhook HMAC key
            "webhook_secret",  # its older spelling
        }
    ),
    "payments": frozenset(
        {
            "api_key",  # Modern Treasury / Column / Increase / Stripe / Checkeeper
            "client_secret",  # Dwolla
            "webhook_secret",  # inbound payment webhook HMAC key
        }
    ),
    "cards": frozenset(
        {
            "api_key",  # Lithic
            "client_secret",  # Nium
            "webhook_signing_secret",  # inbound card webhook HMAC key
        }
    ),
    # A bring-your-own-key extraction org's provider secret. `aws_access_key_id`
    # is an identifier and stays configuration, like an OAuth client id. Read
    # by `services/extraction` (and the three side features that may reuse a
    # `claude_vision` key) through :func:`byok_extraction_config`.
    "extraction": frozenset(
        {
            "api_key",  # claude_vision (Anthropic) / openai_vision (OpenAI)
            "aws_secret_access_key",  # aws_textract
        }
    ),
    # The OIDC client secret (`services/sso`). Written only by
    # `PUT /api/organization/sso`, read only by the OIDC callback.
    "sso": frozenset({"client_secret"}),
    # Every field a commerce provider's spec marks `secret`
    # (`commerce_adapters/<key>.py`, decisions §273); `tests/test_commerce_adapters.py`
    # fails when a registered provider's secret is missing here. A new provider
    # adds its names in the same change.
    "commerce": frozenset(
        {
            "access_token",  # Shopify Admin API / Square / Lightspeed X-Series token
            "application_key",  # Cin7 Core API application key
            "consumer_key",  # WooCommerce REST API key
            "consumer_secret",  # WooCommerce REST API secret
        }
    ),
    # The single-key adapter blocks (decisions §659): the one secret each
    # family's live adapters read (`<family>_adapters/*.py`).
    "sanctions": frozenset({"api_key"}),  # ComplyAdvantage / Dow Jones / Refinitiv
    "enrichment": frozenset({"api_key"}),  # Dun & Bradstreet / Clearbit
    "financing": frozenset({"api_key"}),  # C2FO
    "fx": frozenset({"api_key"}),  # Open Exchange Rates
    "qms": frozenset({"api_key"}),  # generic QMS
    "peppol": frozenset({"api_key"}),  # AS4 gateway
    # The cXML supplier credential, and the supplier host it was entered for
    # (:data:`BOUND_HOSTS`, decisions §895). The host is no secret; it is sealed
    # beside the secret so it has the secret's one audited writer, is dropped
    # with it, and cannot be changed without the secret being typed again.
    "punchout": frozenset({"shared_secret", "shared_secret_host"}),
}

# Per block: (secret path, host path) for a secret that is sent to a host
# chosen OUTSIDE the block — the cXML shared secret goes to each punch-out
# catalog's own `punchout_url`, which a catalog manager sets (decisions §895).
# The host is written only together with its secret (:func:`validate_update`),
# cleared with it, and the adapter refuses to send the secret to any other
# host. A secret stored with no host is never sent.
BOUND_HOSTS: dict[str, tuple[str, str]] = {"punchout": ("shared_secret", "shared_secret_host")}

# Per block: secrets only a SERVICE flow writes — never the PUT endpoint, never
# a PATCH. Sealed in the same row as the block's other secrets, but not merged
# back into the adapter config by :func:`resolve_block`: the ERP OAuth tokens
# are read by `services/erp_oauth` alone (an adapter asks it for an access
# token), and written by its consent callback, its refresher and its
# disconnect. Each path is ``<sub-block>.<key>``; a copy of one left in the
# JSONB sub-block is stripped like any other secret.
SERVICE_SECRET_FIELDS: dict[str, frozenset[str]] = {
    "erp": frozenset({"oauth.access_token", "oauth.refresh_token"}),
    # A commerce platform connected by OAuth consent (decisions §596): the same
    # flow, the same writer, in the commerce block.
    "commerce": frozenset({"oauth.access_token", "oauth.refresh_token"}),
}

# Blocks with a list of per-provider sub-configs, keyed by the entry's
# `provider`, whose entries carry the same secret fields as the block.
_PROVIDER_LISTS: dict[str, str] = {"payments": "providers"}

_PROVIDER_NAME = re.compile(r"^[a-z0-9_]{1,50}$")
# A host name as `urlsplit(...).hostname` gives it (lower-cased; an IPv6
# literal without its brackets).
_HOST_CHARS = re.compile(r"[a-z0-9._:-]{1,253}")
_MAX_SECRET_LENGTH = 8192


#: The client-facing sentence when a block's sealed credentials cannot be
#: opened (`credential_crypto.CredentialCryptoError`: KMS unreachable, a bad
#: envelope). Names no value; shared by every route that reaches a provider.
CREDENTIALS_UNAVAILABLE_DETAIL = (
    "The saved provider credentials could not be opened on this server (the credential "
    "store is unavailable). Nothing was sent; try again shortly, or ask the operator."
)


class CredentialPathError(ValueError):
    """A path names no secret slot of the block. The message names the path."""


class StoredCredentialUnopenableError(credential_crypto.CredentialCryptoError):
    """:func:`update_secrets` could not open the block's STORED row to merge into it.

    A subclass, so every existing ``except CredentialCryptoError`` still catches
    it. The writers tell it apart from a seal failure because the two have
    different ways out: a seal failure (KMS unreachable) is retried later, while
    a row that will not open (its KMS key disabled, a changed dev
    `FEOH_SECRET_KEY`) keeps every save of the block failing until it is cleared
    with :func:`reset_block` (decisions §464).
    """


def _context(org_id: uuid.UUID, block: str) -> dict[str, str]:
    return {
        "purpose": "feohledger/provider-credentials",
        "organization_id": str(org_id),
        "block": block,
    }


def _has_value(value: object) -> bool:
    return value is not None and value != ""


# ── pure shape helpers ───────────────────────────────────────────────────────


def validate_path(block: str, path: str, *, service: bool = False) -> None:
    """Raise :class:`CredentialPathError` unless ``path`` is a secret slot.

    ``service`` admits :data:`SERVICE_SECRET_FIELDS` too. The endpoint never
    passes it, so a token path is refused there like any unknown path.
    """
    fields = SECRET_FIELDS.get(block)
    if fields is None:
        raise CredentialPathError(f"{block} has no stored credentials.")
    if path in fields:
        return
    if service and path in SERVICE_SECRET_FIELDS.get(block, frozenset()):
        return
    list_key = _PROVIDER_LISTS.get(block)
    parts = path.split(".")
    if (
        list_key
        and len(parts) == 3
        and parts[0] == list_key
        and _PROVIDER_NAME.match(parts[1])
        and parts[2] in fields
    ):
        return
    raise CredentialPathError(f"{block}.{path} is not a credential field.")


def extract_secrets(block: str, cfg: object) -> dict[str, object]:
    """Every non-blank secret value in a settings block, by path."""
    if not isinstance(cfg, Mapping):
        return {}
    fields = SECRET_FIELDS[block]
    found: dict[str, object] = {k: cfg[k] for k in fields if _has_value(cfg.get(k))}
    list_key = _PROVIDER_LISTS.get(block)
    entries = cfg.get(list_key) if list_key else None
    if isinstance(entries, list):
        for entry in entries:
            if not isinstance(entry, Mapping):
                continue
            name = str(entry.get("provider") or "")
            for k in fields:
                if _has_value(entry.get(k)):
                    found[f"{list_key}.{name}.{k}"] = entry[k]
    return found


def strip_secrets(block: str, cfg: object) -> object:
    """A copy of ``cfg`` with every secret key removed (blank ones too).

    Non-mapping input is returned unchanged — there is nothing to strip.
    """
    if not isinstance(cfg, Mapping):
        return cfg
    fields = SECRET_FIELDS[block]
    out = {k: v for k, v in cfg.items() if k not in fields}
    for path in SERVICE_SECRET_FIELDS.get(block, frozenset()):
        sub, key = path.split(".", 1)
        if isinstance(out.get(sub), Mapping) and key in out[sub]:
            out[sub] = {k: v for k, v in out[sub].items() if k != key}
    list_key = _PROVIDER_LISTS.get(block)
    if list_key and isinstance(out.get(list_key), list):
        out[list_key] = [
            {k: v for k, v in e.items() if k not in fields} if isinstance(e, Mapping) else e
            for e in out[list_key]
        ]
    return out


def inject_secrets(block: str, cfg: Mapping, secrets: Mapping[str, object]) -> dict:
    """``cfg`` with ``secrets`` merged back in at their paths."""
    out = dict(cfg)
    fields = SECRET_FIELDS[block]
    for path, value in secrets.items():
        if path in fields:
            out[path] = value
    list_key = _PROVIDER_LISTS.get(block)
    if list_key and isinstance(out.get(list_key), list):
        merged = []
        for entry in out[list_key]:
            if isinstance(entry, Mapping):
                prefix = f"{list_key}.{entry.get('provider') or ''}."
                extra = {p[len(prefix) :]: v for p, v in secrets.items() if p.startswith(prefix)}
                entry = {**entry, **extra}
            merged.append(entry)
        out[list_key] = merged
    return out


def block_location(block: str) -> tuple[str, ...]:
    """The key path of ``block`` in `Organization.settings`."""
    return BLOCK_LOCATIONS.get(block, (block,))


def block_settings(settings: object, block: str) -> object:
    """``block``'s configuration out of a whole settings dict (``None`` if absent)."""
    node = settings
    for key in block_location(block):
        if not isinstance(node, Mapping):
            return None
        node = node.get(key)
    return node


def with_block_settings(settings: Mapping | None, block: str, cfg: object) -> dict:
    """A copy of ``settings`` with ``block``'s configuration replaced by ``cfg``.

    Copies only the path it touches, creating a missing parent. A parent that
    is present but not a mapping is left alone (there is no block under it).
    """
    out = dict(settings or {})
    loc = block_location(block)
    node = out
    for key in loc[:-1]:
        child = node.get(key)
        if child is None:
            child = {}
        if not isinstance(child, Mapping):
            return out
        child = dict(child)
        node[key] = child
        node = child
    node[loc[-1]] = cfg
    return out


def strip_all_blocks(settings: Mapping | None) -> dict:
    """``settings`` with every credential block's secret keys removed."""
    out = dict(settings or {})
    for block in CREDENTIAL_BLOCKS:
        cfg = block_settings(out, block)
        if isinstance(cfg, Mapping):
            out = with_block_settings(out, block, strip_secrets(block, cfg))
    return out


def destination_secrets_to_drop(block: str, before: object, after: object) -> bool:
    """Does a save of an adapter block point its stored secret somewhere new?

    True when the provider, or the configurable host (`base_url`,
    `gateway_url`), differs between the stored and the saved configuration: a
    key typed for one provider or host must not be sent to another, and an
    admin able to re-point it could otherwise read it back by proxy. `PATCH
    /api/organization` then drops the block's sealed secret in the same
    transaction, audited (decisions §659, the shape §271 set for the ERP).
    The provider compares stripped and case-folded, a host stripped; absent
    and blank are the same. Pure.
    """
    keys = _DESTINATION_KEYS.get(block)
    if keys is None:
        raise CredentialPathError(f"{block} is not an adapter block.")

    def _identity(cfg: object) -> tuple:
        cfg = cfg if isinstance(cfg, Mapping) else {}
        out = []
        for key in keys:
            value = cfg.get(key)
            value = value.strip() if isinstance(value, str) else (value or "")
            if key == "provider" and isinstance(value, str):
                value = value.lower()
            out.append(value)
        return tuple(out)

    return _identity(before) != _identity(after)


# ── sealing ──────────────────────────────────────────────────────────────────


def seal_secrets_sync(
    org_id: uuid.UUID, block: str, secrets: Mapping[str, object]
) -> credential_crypto.Envelope:
    """Seal a block's secret map. **Blocking** with KMS (used by migration 0110)."""
    plaintext = json.dumps(dict(secrets), sort_keys=True).encode()
    return credential_crypto.seal_sync(plaintext, _context(org_id, block))


def open_secrets_sync(
    org_id: uuid.UUID, block: str, envelope: credential_crypto.Envelope
) -> dict[str, object]:
    """Open a block's sealed secret map. **Blocking** with KMS."""
    return json.loads(credential_crypto.open_sync(envelope, _context(org_id, block)))


def _envelope(row: ProviderCredential) -> credential_crypto.Envelope:
    return credential_crypto.Envelope(
        ciphertext=bytes(row.ciphertext),
        wrapped_key=bytes(row.wrapped_key),
        key_provider=row.key_provider,
        key_id=row.key_id,
    )


async def _open_row(row: ProviderCredential) -> dict[str, object]:
    raw = await credential_crypto.open_envelope(
        _envelope(row), _context(row.organization_id, row.block)
    )
    return json.loads(raw)


async def _row(db: AsyncSession, org_id: uuid.UUID, block: str, *, for_update: bool = False):
    stmt = select(ProviderCredential).where(
        ProviderCredential.organization_id == org_id, ProviderCredential.block == block
    )
    if for_update:
        stmt = stmt.with_for_update()
    return (await db.execute(stmt)).scalar_one_or_none()


async def sealed_paths(db: AsyncSession, org_id: uuid.UUID, block: str) -> frozenset[str]:
    """Every path sealed for ``block`` — service-only ones included — WITHOUT
    opening the row. For a writer that must clear what a save invalidates,
    where :func:`credential_status` hides the service paths from admins."""
    row = await _row(db, org_id, block)
    return frozenset(row.secret_fields or []) if row is not None else frozenset()


# ── the accessor ─────────────────────────────────────────────────────────────


async def load_secrets(
    org_id: uuid.UUID,
    block: str,
    *,
    db: AsyncSession | None = None,
    include_suspended: bool = False,
) -> dict[str, object]:
    """The decrypted secrets of one block (``{}`` when none are stored).

    A block whose keys were last set by a partner's staffer who has since
    left is SUSPENDED until the workspace re-confirms it (decisions §703,
    ``services/config_suspension``): it reads as absent here, so every
    adapter fails closed exactly as with no credential.

    ``include_suspended`` opens a suspended block anyway. Its one use is an
    inbound webhook checking a delivery's signature so a genuine one can be
    deferred rather than dropped (the payment, card and per-tenant ERP
    webhooks); nothing is ever sent to a provider, and no event is applied,
    with what it returns. `tests/test_payment_webhook_security.py` pins the
    callers."""
    if block not in SECRET_FIELDS:
        raise CredentialPathError(f"{block} has no stored credentials.")
    if db is not None:
        row, suspended = await _row_unless_suspended(db, org_id, block)
        if suspended and include_suspended:
            row, suspended = await _row(db, org_id, block), False
    else:
        from app.database import control_session_factory

        async with control_session_factory() as session:
            row, suspended = await _row_unless_suspended(session, org_id, block)
            if suspended and include_suspended:
                row, suspended = await _row(session, org_id, block), False
    if suspended:
        return {}
    return await _open_row(row) if row is not None else {}


async def _row_unless_suspended(db: AsyncSession, org_id: uuid.UUID, block: str):
    from app.services import config_suspension

    if await config_suspension.is_suspended(db, org_id, config_suspension.KIND_CREDENTIAL, block):
        return None, True
    return await _row(db, org_id, block), False


async def resolve_block(
    org_id: uuid.UUID,
    settings: Mapping | None,
    block: str,
    *,
    db: AsyncSession | None = None,
    include_suspended: bool = False,
) -> dict | None:
    """The ``settings[block]`` an adapter needs: configuration + secrets.

    THE read path for a credential block — adapters, connection tests and
    webhook verifiers all come through here (or :func:`provider_config`, its
    ORM-row spelling). ``None`` when the org has neither configuration nor
    secrets for the block, matching ``settings.get(block)``, which is what
    every caller used to read. ``db`` is a control-plane session to reuse;
    without one the accessor opens its own.
    """
    public = block_settings(settings, block)
    # The flag is passed only when set: every other read keeps the accessor's
    # plain call, which is the seam DB-free tests stand in for.
    extra = {"include_suspended": True} if include_suspended else {}
    secrets = await load_secrets(org_id, block, db=db, **extra)
    if public is None and not secrets:
        return None
    if not isinstance(public, Mapping):
        public = {}
    return inject_secrets(block, strip_secrets(block, public), secrets)


async def provider_config(
    org, block: str, *, db: AsyncSession | None = None, include_suspended: bool = False
) -> dict | None:
    """:func:`resolve_block` for an ``Organization`` row."""
    extra = {"include_suspended": True} if include_suspended else {}
    return await resolve_block(org.id, org.settings, block, db=db, **extra)


async def adapter_config(
    org_id: uuid.UUID, block: str, cfg: object, *, db: AsyncSession | None = None
) -> dict | None:
    """An adapter block's configuration (``cfg``, as stored) with its sealed secret.

    THE read path for :data:`ADAPTER_BLOCKS` (decisions §659): every
    ``get_<family>_adapter`` call that may build a live adapter takes its config
    from here. A block whose provider resolves to ``mock`` — named, or the
    family's process default when it names none — needs no secret, so it costs
    no control-plane read and no unseal (the local-first default). A
    secret-named key left in ``cfg`` is ignored either way, as in
    :func:`resolve_block`. ``None`` when there is neither configuration nor a
    stored secret, matching the ``settings.get(block)`` callers used to pass.
    """
    default = _ADAPTER_DEFAULT_PROVIDER.get(block)
    if default is None:
        raise CredentialPathError(f"{block} is not an adapter block.")
    public = cfg if isinstance(cfg, Mapping) else None
    provider = public.get("provider") if public is not None else None
    provider = (provider.strip() if isinstance(provider, str) else "") or default()
    if provider.lower() == "mock" or not _is_registered(block, provider):
        # `mock` takes no secret; a provider with no adapter is refused by the
        # dispatcher (decisions §29), so a stored key is never opened for it.
        return strip_secrets(block, public) if public is not None else None
    secrets = await load_secrets(org_id, block, db=db)
    if public is None and not secrets:
        return None
    return inject_secrets(block, strip_secrets(block, public or {}), secrets)


def registered_providers(block: str) -> frozenset[str]:
    """Every provider name the adapter block's dispatcher has an adapter for."""
    import importlib
    import pkgutil

    package = importlib.import_module(f"app.services.{block}_adapters")
    # Each dispatcher imports its built-in adapters lazily, on its first call;
    # importing the package's modules registers them the same way.
    for module in pkgutil.iter_modules(package.__path__):
        importlib.import_module(f"{package.__name__}.{module.name}")
    dispatcher = importlib.import_module(f"{package.__name__}.dispatcher")
    registry = getattr(dispatcher, "_REGISTRY", None) or getattr(
        dispatcher, "_ADAPTER_REGISTRY", {}
    )
    return frozenset(registry)


def _is_registered(block: str, provider: str) -> bool:
    """Does the family's dispatcher have an adapter registered under ``provider``?"""
    registry = registered_providers(block)
    return provider in registry or provider.lower() in registry


async def org_adapter_config(org, block: str, *, db: AsyncSession | None = None) -> dict | None:
    """:func:`adapter_config` for an ``Organization`` row's stored block."""
    return await adapter_config(org.id, block, block_settings(org.settings, block), db=db)


def _comparable(block: str, cfg: object) -> dict:
    stripped = strip_secrets(block, cfg if isinstance(cfg, Mapping) else {})
    return {k: v for k, v in stripped.items() if _has_value(v)}


async def config_for_connection_test(
    org, block: str, request_cfg: Mapping | None, *, db: AsyncSession | None = None
) -> dict | None:
    """The config a "Test connection" button should exercise.

    No request body → the saved block, resolved. A request body (the form,
    possibly unsaved) → its configuration plus only the secrets it carries
    itself; the STORED secrets fill in only when the request's configuration
    is the saved configuration (for `erp`: the same ERP at the same
    destination, the catalogue's rule). Otherwise a test would be a way to send
    a sealed credential to a base URL the admin has typed but not saved —
    reading it back by proxy, unaudited.
    """
    if not request_cfg:
        return await provider_config(org, block, db=db)
    own = extract_secrets(block, request_cfg)
    public = strip_secrets(block, request_cfg)
    saved = (org.settings or {}).get(block)
    if block == "erp":
        # The ERP form sends only what it renders: complete it from the saved
        # block exactly as a save would (OAuth metadata, unrendered keys), and
        # let the stored secrets join while it names the same ERP at the same
        # destination — the one condition under which a save keeps them
        # (`erp_adapters/catalog.same_connection`).
        from app.services.erp_adapters import catalog as erp_catalog

        public = erp_catalog.merge_erp_update(saved, public)
        same = erp_catalog.same_connection(saved, public)
    elif block == "commerce":
        # Same shape: the form omits the location mapping it does not render,
        # and the stored secrets join only for the same platform at the same
        # destination (`commerce_adapters/catalog.same_connection`, §273).
        from app.services.commerce_adapters import catalog as commerce_catalog

        public = commerce_catalog.merge_commerce_update(saved, public)
        same = commerce_catalog.same_connection(saved, public)
    elif block == "extraction":
        # The form posts its whole panel — every provider's fields, never
        # `program_type` — so the generic comparison would never match and a
        # saved key could not be tested. What decides where an extraction key
        # is sent is the provider alone (no adapter takes a key to a
        # configurable host), so the stored key joins only for the saved one.
        same = _extraction_provider(saved) is not None and _extraction_provider(
            saved
        ) == _extraction_provider(public)
        # A request body is the org's own configuration, never FeohLedger's:
        # `claude_vision` treats `program_type: "platform"` as a call on the
        # platform key (decisions §638), so a posted one would make the
        # test ping on our account and report "Connected" without trying the
        # key the admin typed. Only the saved block (no body) may be platform.
        public = {k: v for k, v in public.items() if k != "program_type"}
    else:
        same = _comparable(block, request_cfg) == _comparable(block, saved)
    if same:
        stored = await load_secrets(org.id, block, db=db)
        return inject_secrets(block, public, {**stored, **own})
    return inject_secrets(block, public, own)


def _extraction_provider(cfg: object) -> str | None:
    """The block's ``provider``, stripped, or ``None`` when it names none."""
    if not isinstance(cfg, Mapping):
        return None
    value = cfg.get("provider")
    return (value.strip() or None) if isinstance(value, str) else None


def extraction_secrets_to_drop(before: object, after: object) -> bool:
    """Does a save of ``settings.extraction`` leave the stored key with a new provider?

    ``claude_vision`` and ``openai_vision`` share the one ``api_key`` slot, so a
    save that switches provider and keeps the stored key would post an OpenAI
    secret to Anthropic (or the reverse) on the next extraction. `PATCH
    /api/organization` drops the block's sealed secrets in the same
    transaction when this is true; the admin types the new provider's key.
    """
    return _extraction_provider(before) != _extraction_provider(after)


# Where a payment-rail or card-issuer secret is SENT: the provider, and the
# sandbox flag that picks the host (`payment_adapters/{column,increase,dwolla,
# checkeeper}.py`, `card_adapters/{lithic,nium}.py`), read with the default the
# adapters apply when it is absent. A card block with no provider resolves
# through its region (`card_adapters/dispatcher.get_card_adapter`), so the region
# is part of the identity only then.
_RAIL_SANDBOX_DEFAULT: dict[str, bool] = {"payments": True, "cards": False}


def _rail_identity(block: str, cfg: object) -> tuple[str | None, str | None, bool]:
    cfg = cfg if isinstance(cfg, Mapping) else {}
    provider = _extraction_provider(cfg)
    region = None
    if block == "cards" and provider is None:
        raw_region = cfg.get("region")
        region = (raw_region.strip() if isinstance(raw_region, str) else "") or "US"
    return provider, region, bool(cfg.get("sandbox", _RAIL_SANDBOX_DEFAULT[block]))


def rail_secrets_to_drop(block: str, before: object, after: object) -> frozenset[str]:
    """The sealed paths a save of ``settings.payments`` / ``settings.cards`` strands.

    A key is typed for one provider in one environment. The block's own
    secrets (``api_key``, ``client_secret``, the webhook key) go when the save
    changes the provider or its sandbox flag (for cards with no provider, the
    region that picks one) — kept, the next call would send them to the new
    provider's host. A multi-route entry's secrets
    (``providers.<provider>.<field>``) are already keyed by its provider, so
    they go when that entry is removed or its own sandbox flag changes.
    `PATCH /api/organization` clears the returned paths that are actually
    stored, in the save's transaction, audited (decisions §271's shape for the
    ERP block). Pure: no I/O.
    """
    if block not in _RAIL_SANDBOX_DEFAULT:
        raise CredentialPathError(f"{block} is not a payment or card block.")
    fields = SECRET_FIELDS[block]
    drop: set[str] = set()
    if _rail_identity(block, before) != _rail_identity(block, after):
        drop |= fields
    list_key = _PROVIDER_LISTS.get(block)
    if list_key:

        def _entries(cfg: object) -> dict[str, Mapping]:
            raw = cfg.get(list_key) if isinstance(cfg, Mapping) else None
            out: dict[str, Mapping] = {}
            for entry in raw if isinstance(raw, list) else []:
                if isinstance(entry, Mapping) and entry.get("provider"):
                    out.setdefault(str(entry["provider"]), entry)
            return out

        old, new = _entries(before), _entries(after)
        for name, entry in old.items():
            if name not in new or _rail_identity(block, entry) != _rail_identity(block, new[name]):
                drop |= {f"{list_key}.{name}.{f}" for f in fields}
    return frozenset(drop)


async def byok_extraction_config(
    org_id: uuid.UUID, settings: Mapping | None, *, db: AsyncSession | None = None
) -> dict | None:
    """The BYOK extraction block with its sealed secrets, or ``None`` when not BYOK.

    THE read path for a tenant's own extraction key: `services/extraction`
    (adapter config) and the side features that may reuse a `claude_vision` key
    (`audit_summary`, `llm_fraud_detection`, the exception-agent rationale).
    A platform-mode org needs no tenant secret, so it costs no control-plane
    read and no unseal. A secret-named key left in the JSONB is ignored, as in
    :func:`resolve_block`.
    """
    extraction = (settings or {}).get("extraction")
    if not isinstance(extraction, Mapping) or extraction.get("program_type") != "byok":
        return None
    return await resolve_block(org_id, settings, "extraction", db=db) or {}


async def settings_with_secrets(org, *blocks: str, db: AsyncSession | None = None) -> dict:
    """``org.settings`` with the named credential blocks resolved.

    For a callee that takes the whole settings dict (`corridor_quotes`).
    """
    out = dict(org.settings or {})
    for block in blocks:
        resolved = await provider_config(org, block, db=db)
        if resolved is not None:
            out = with_block_settings(out, block, resolved)
    return out


async def settings_with_adapter_secrets(org, *blocks: str, db: AsyncSession | None = None) -> dict:
    """``org.settings`` with the named adapter blocks resolved by :func:`adapter_config`.

    For a callee that takes the whole settings dict (`catalog_service`'s
    punch-out session start).
    """
    out = dict(org.settings or {})
    for block in blocks:
        resolved = await org_adapter_config(org, block, db=db)
        if resolved is not None:
            out = with_block_settings(out, block, resolved)
    return out


async def stored_secret_paths(org, block: str, *, db: AsyncSession) -> frozenset[str]:
    """The secret paths sealed in ``org``'s ``block`` row — names only, no decrypt.

    For a caller that must decide whether opening the row is worth it before
    it opens it: the per-tenant ERP webhook routes check that a signing key is
    stored at all before an unauthenticated request can make them unseal
    (decisions §408). An org with no row has nothing stored.
    """
    fields = (
        await db.execute(
            select(ProviderCredential.secret_fields).where(
                ProviderCredential.organization_id == org.id, ProviderCredential.block == block
            )
        )
    ).scalar_one_or_none()
    return frozenset(fields or ())


async def stored_block_opens_from_cache(org, block: str, *, db: AsyncSession) -> bool:
    """Would opening ``org``'s sealed ``block`` now cost no KMS call? No decrypt.

    Reads the row's wrapped key and asks
    :func:`credential_crypto.opens_from_cache`, which neither opens nor warms
    anything. The per-tenant ERP webhooks ask it when the source's unseal
    budget is spent: an opening the DEK cache would serve is not what the
    budget bounds, so it goes ahead (decisions §527). False with no row.
    """
    row = (
        await db.execute(
            select(ProviderCredential.wrapped_key, ProviderCredential.key_provider).where(
                ProviderCredential.organization_id == org.id, ProviderCredential.block == block
            )
        )
    ).one_or_none()
    if row is None:
        return False
    envelope = credential_crypto.Envelope(
        ciphertext=b"", wrapped_key=bytes(row.wrapped_key), key_provider=row.key_provider, key_id=""
    )
    return credential_crypto.opens_from_cache(envelope, _context(org.id, block))


async def credential_status(db: AsyncSession, org_id: uuid.UUID) -> dict[str, list[str]]:
    """Which secret paths are set, per block — names only, no decrypt."""
    rows = (
        (
            await db.execute(
                select(ProviderCredential).where(ProviderCredential.organization_id == org_id)
            )
        )
        .scalars()
        .all()
    )
    status: dict[str, list[str]] = {block: [] for block in CREDENTIAL_BLOCKS}
    for row in rows:
        if row.block in status:
            # Service-only paths (the ERP OAuth tokens) are no admin's to set or
            # clear; the OAuth status route reports the connection instead.
            hidden = SERVICE_SECRET_FIELDS.get(row.block, frozenset())
            status[row.block] = sorted(p for p in (row.secret_fields or []) if p not in hidden)
    return status


# ── the writer ───────────────────────────────────────────────────────────────


async def reset_block(
    db: AsyncSession,
    org_id: uuid.UUID,
    block: str,
    *,
    before_write: Callable[[list[str]], Awaitable[None]],
) -> list[str]:
    """Remove every sealed secret of ``block`` WITHOUT opening the row.

    The recovery for a row that can no longer be opened (its KMS key disabled,
    or in dev a changed `FEOH_SECRET_KEY`): :func:`update_secrets` opens the
    row to merge into it, so every save of such a block fails. This deletes the
    row instead, naming what was stored from ``secret_fields`` (names, never
    values) — service-only paths included, so an ERP OAuth connection reads
    as "reconnect". ``before_write`` (the audit row) runs before the delete and
    aborts it by raising. Returns ``[]``, without calling ``before_write``,
    when nothing is stored. Never commits; the caller holds the org row lock.
    """
    if block not in SECRET_FIELDS:
        raise CredentialPathError(f"{block} has no stored credentials.")
    row = await _row(db, org_id, block, for_update=True)
    if row is None:
        return []
    names = sorted(row.secret_fields or [])
    await before_write(names)
    await db.execute(delete(ProviderCredential).where(ProviderCredential.id == row.id))
    await db.flush()
    return names


def normalize_host(value: str) -> str | None:
    """The lower-cased host name of ``value`` — a bare host or an http(s) URL.

    ``None`` when there is no usable host in it. The port is not part of the
    host: a supplier's catalog on another port of the same host is the same
    supplier. Pure; used on both sides of the comparison
    (:data:`BOUND_HOSTS`), so they normalise alike.
    """
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or any(c.isspace() for c in value):
        return None
    # A backslash is a path separator to a WHATWG URL parser (browsers, many
    # HTTP clients) but not to urlsplit: "https://evil.example\@good.example/"
    # would read as good.example here and connect to evil.example there.
    if "\\" in value:
        return None
    if "://" not in value:
        value = f"https://{value}"
    try:
        parts = urlsplit(value)
        host = parts.hostname
        parts.port  # noqa: B018 — raises ValueError on a malformed port
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not host:
        return None
    # Credentials or an escaped character in the authority are two more
    # spellings where parsers disagree on the host; a supplier URL needs neither.
    if parts.username is not None or parts.password is not None or "%" in parts.netloc:
        return None
    host = host.rstrip(".")
    return host if _HOST_CHARS.fullmatch(host) else None


def _check_bound_host(block: str, to_set: dict[str, str], to_clear: set[str]) -> None:
    """A bound secret and its host are written together (:data:`BOUND_HOSTS`).

    Setting the secret requires its host in the same save; a host on its own
    is refused (re-pointing a stored secret is typing it again for the new
    host); clearing the secret clears its host. Mutates ``to_set`` (the host,
    normalised) and ``to_clear``.
    """
    bound = BOUND_HOSTS.get(block)
    if bound is None:
        return
    secret_path, host_path = bound
    if host_path in to_set:
        if secret_path not in to_set:
            raise CredentialPathError(
                f"{block}.{host_path} is set only together with {block}.{secret_path}: "
                "type the secret again for the new host."
            )
        host = normalize_host(to_set[host_path])
        if host is None:
            raise CredentialPathError(f"{block}.{host_path} must be a host name or an http(s) URL.")
        to_set[host_path] = host
    elif secret_path in to_set:
        raise CredentialPathError(
            f"{block}.{secret_path} needs {block}.{host_path}: the supplier host it may be sent to."
        )
    if host_path in to_clear and secret_path not in to_clear:
        raise CredentialPathError(
            f"{block}.{host_path} is cleared only together with {block}.{secret_path}."
        )
    if secret_path in to_clear:
        to_clear.add(host_path)


def validate_update(
    block: str, set_values: Mapping[str, object], clear: Iterable[str]
) -> tuple[dict[str, str], set[str]]:
    """Normalise a write: blank values dropped, every path checked.

    Raises :class:`CredentialPathError` naming the offending path (never a
    value). A path both set and cleared is refused rather than guessed at. A
    secret bound to a host (:data:`BOUND_HOSTS`) is set and cleared with it.
    """
    to_set: dict[str, str] = {}
    for path, value in set_values.items():
        validate_path(block, path)
        if value is None:
            continue
        if not isinstance(value, str):
            raise CredentialPathError(f"{block}.{path} must be text.")
        value = value.strip()
        if not value:
            continue
        if len(value) > _MAX_SECRET_LENGTH:
            raise CredentialPathError(f"{block}.{path} is too long.")
        to_set[path] = value
    to_clear = set()
    for path in clear:
        validate_path(block, path)
        to_clear.add(path)
    both = sorted(to_clear & set(to_set))
    if both:
        raise CredentialPathError(f"{block}.{both[0]} is both set and cleared.")
    _check_bound_host(block, to_set, to_clear)
    return to_set, to_clear


async def update_secrets(
    db: AsyncSession,
    org_id: uuid.UUID,
    block: str,
    to_set: Mapping[str, str],
    to_clear: Iterable[str],
    *,
    before_write: Callable[[list[str]], Awaitable[None]] | None = None,
) -> list[str]:
    """Apply a validated write and return the changed path NAMES.

    The caller has validated (:func:`validate_update`) and taken the org row
    lock. This function never commits: it writes and flushes inside the
    caller's transaction, and the CALLER commits — or rolls back, which is how
    `PUT /api/organization/sso` undoes a secret it could not audit. Every
    caller takes that lock first, so one holding it may read the current values
    (:func:`load_secrets`) and decide on them — the ERP token refresher's
    compare-and-swap does. The callers: the audited endpoint,
    `PATCH /api/organization` dropping an ERP's, a payment rail's, a card
    issuer's or a BYOK extraction provider's secrets when the save points them
    somewhere new,
    `PUT /api/organization/sso` (the OIDC client secret, which audits after
    this returns and rolls the write back if it cannot), and
    `services/erp_oauth` (consent, refresh, disconnect) — the only writer of
    :data:`SERVICE_SECRET_FIELDS`.

    ``before_write`` receives the changed names once they are known and the new
    value is sealed, and before anything is persisted — every person-driven
    caller writes its audit row there, so a change with no record is
    impossible (it raises to abort), and a seal failure leaves no record of a
    change that never happened. It is not called when nothing would change. A
    block left with no secrets loses its row, so "is anything stored" is "is
    there a row".
    """
    for path in [*to_set, *to_clear]:
        validate_path(block, path, service=True)
    row = await _row(db, org_id, block, for_update=True)
    try:
        current = await _open_row(row) if row is not None else {}
    except credential_crypto.CredentialCryptoError as exc:
        raise StoredCredentialUnopenableError(str(exc)) from None
    merged = dict(current)
    changed: set[str] = set()
    for path, value in to_set.items():
        if merged.get(path) != value:
            changed.add(path)
        merged[path] = value
    for path in to_clear:
        if path in merged:
            changed.add(path)
            merged.pop(path)
    if not changed:
        return []
    # Seal BEFORE the audit hook: sealing can fail (KMS unreachable), and an
    # audit row for a change that was then never written would be a false
    # record. Audit-first only has to precede the database write.
    envelope = None
    if merged:
        envelope = await credential_crypto.seal(
            json.dumps(merged, sort_keys=True).encode(), _context(org_id, block)
        )
    if before_write is not None:
        await before_write(sorted(changed))
    if envelope is None:
        await db.execute(delete(ProviderCredential).where(ProviderCredential.id == row.id))
        return sorted(changed)
    if row is None:
        row = ProviderCredential(organization_id=org_id, block=block)
        db.add(row)
    row.secret_fields = sorted(merged)
    row.ciphertext = envelope.ciphertext
    row.wrapped_key = envelope.wrapped_key
    row.key_provider = envelope.key_provider
    row.key_id = envelope.key_id
    await db.flush()
    return sorted(changed)
