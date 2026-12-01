"""Audit-log summarization never reaches Anthropic on a default configuration.

Guard rail 7 (local-first) and the root `CLAUDE.md` convention that every
external integration defaults to its safe local value. Audit summarization
breaks the usual shape of that rule in a way worth pinning: it has **no
credential of its own**. It reuses the platform Claude credential that
extraction uses (`FEOH_ANTHROPIC_AWS_WORKSPACE_ID` deployed, `FEOH_ANTHROPIC_API_KEY`
locally), deliberately — "no new secret" is a feature.

That is exactly why its own flag has to carry the gate. Defaulted `True`, the
key an operator configured for invoice *extraction* silently enrolled them in a
second, unrelated outbound flow: invoice numbers, vendor names, amounts and
audit timelines to Anthropic, for a purpose no per-org setting named and no
sub-processor disclosure covered. The usual local-first check could not catch
it, because with no key at all the resolver short-circuits either way — the
flag only misbehaves on precisely the deployments where it matters.

Same class of defect as the card family's (`test_card_provider_local_first.py`):
a default that is harmless on a laptop and wrong in production.

What must NOT change: the deterministic template summary is the off-state, and
it is a real feature, not a degraded one. Turning the flag on is an opt-in to a
sub-processor (`/legal/sub-processors`), not a performance setting.
"""

from __future__ import annotations

import uuid

import pytest

from app.config import Settings
from app.services import audit_summary

# The BYOK key is sealed (`provider_credentials`); these DB-free tests declare it
# inline in the settings block, which the fixture serves as the sealed store.
pytestmark = pytest.mark.usefixtures("provider_store_from_settings")
ORG = uuid.uuid4()


def test_shipped_default_is_off():
    assert Settings().audit_summary_enabled is False


@pytest.fixture
def platform_key(monkeypatch):
    """A platform credential IS configured (the local-dev key; no AWS workspace)."""
    monkeypatch.setattr(audit_summary.settings, "anthropic_aws_workspace_id", "")
    monkeypatch.setattr(audit_summary.settings, "anthropic_api_key", "sk-ant-configured")
    monkeypatch.setattr(audit_summary.settings, "extraction_model", "claude-opus-5")
    monkeypatch.setattr(audit_summary.settings, "audit_summary_model", "")


async def test_disabled_resolves_off_even_when_platform_claude_is_configured(
    monkeypatch, platform_key
):
    # The precise failure mode: a credential IS present, configured for
    # extraction, and this path must still decline to use it.
    monkeypatch.setattr(audit_summary.settings, "audit_summary_enabled", False)

    # `enabled=False` is what selects the deterministic template downstream.
    assert (await audit_summary._resolve_summary_config({}, organization_id=ORG))[
        "enabled"
    ] is False


async def test_disabled_ignores_a_byok_org_key_too(monkeypatch):
    # BYOK resolves the key from org settings rather than the platform config,
    # so it is a second route to the same call and needs the same gate.
    monkeypatch.setattr(audit_summary.settings, "audit_summary_enabled", False)
    org_settings = {
        "extraction": {"program_type": "byok", "provider": "claude_vision", "api_key": "sk-ant-org"}
    }

    config = await audit_summary._resolve_summary_config(org_settings, organization_id=ORG)

    assert config["enabled"] is False
    assert config["byok_api_key"] is None


async def test_enabled_resolves_the_platform_claude(monkeypatch, platform_key):
    # Opting in must genuinely work — the fix is a changed default, not a
    # disabled feature. The platform call carries no key: the factory picks
    # Claude Platform on AWS or the local key itself.
    monkeypatch.setattr(audit_summary.settings, "audit_summary_enabled", True)

    config = await audit_summary._resolve_summary_config({}, organization_id=ORG)

    assert config == {"enabled": True, "byok_api_key": None, "model": "claude-opus-5"}


async def test_enabled_on_claude_platform_on_aws_needs_no_stored_key(monkeypatch):
    # Deployed, the AWS workspace is the credential and no key is stored.
    monkeypatch.setattr(audit_summary.settings, "audit_summary_enabled", True)
    monkeypatch.setattr(audit_summary.settings, "anthropic_api_key", "")
    monkeypatch.setattr(audit_summary.settings, "anthropic_aws_workspace_id", "wrkspc_01Test")

    config = await audit_summary._resolve_summary_config({}, organization_id=ORG)

    assert config["enabled"] is True
    assert config["byok_api_key"] is None


async def test_enabled_without_any_platform_credential_is_off(monkeypatch):
    monkeypatch.setattr(audit_summary.settings, "audit_summary_enabled", True)
    monkeypatch.setattr(audit_summary.settings, "anthropic_api_key", "")
    monkeypatch.setattr(audit_summary.settings, "anthropic_aws_workspace_id", "")

    assert (await audit_summary._resolve_summary_config({}, organization_id=ORG))[
        "enabled"
    ] is False


async def test_enabled_still_resolves_a_byok_org_key(monkeypatch, platform_key):
    monkeypatch.setattr(audit_summary.settings, "audit_summary_enabled", True)
    org_settings = {
        "extraction": {
            "program_type": "byok",
            "provider": "claude_vision",
            "api_key": "sk-ant-org",
            "model": "claude-haiku-4-5",
        }
    }

    config = await audit_summary._resolve_summary_config(org_settings, organization_id=ORG)

    assert config == {"enabled": True, "byok_api_key": "sk-ant-org", "model": "claude-haiku-4-5"}


async def test_a_byok_claude_org_without_a_key_is_off(monkeypatch, platform_key):
    # Its own key or nothing: the platform Claude is not substituted.
    monkeypatch.setattr(audit_summary.settings, "audit_summary_enabled", True)
    org_settings = {"extraction": {"program_type": "byok", "provider": "claude_vision"}}

    assert (await audit_summary._resolve_summary_config(org_settings, organization_id=ORG))[
        "enabled"
    ] is False


@pytest.mark.parametrize("provider", ["openai_vision", None])
async def test_a_byok_key_for_another_provider_never_goes_to_anthropic(
    monkeypatch, platform_key, provider
):
    """Only a `claude_vision` org holds an Anthropic key. An OpenAI (or
    unspecified) BYOK secret used to be posted to Anthropic as `x-api-key`;
    the platform Claude is no fallback either."""
    monkeypatch.setattr(audit_summary.settings, "audit_summary_enabled", True)
    org_settings = {
        "extraction": {"program_type": "byok", "provider": provider, "api_key": "sk-openai-org"}
    }

    config = await audit_summary._resolve_summary_config(org_settings, organization_id=ORG)

    assert config["enabled"] is False
    assert config["byok_api_key"] is None
