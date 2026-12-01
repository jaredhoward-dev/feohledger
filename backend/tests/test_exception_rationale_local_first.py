"""An exception agent's rationale never reaches Anthropic on a default config.

The sibling of `test_audit_summary_local_first.py`, and the same defect:
`llm_rationale` reuses the platform Claude credential — extraction's —
deliberately, so it has no credential of its own to act as its gate. It shipped
gating on key-presence alone, which meant an operator who configured Anthropic
for invoice *extraction* silently also began POSTing resolver rationales to
`api.anthropic.com` for a second purpose. Those rationales are not abstract: the
deterministic template carries the PO number and the invoice amount in prose,
and it is interpolated straight into the prompt.

Four of the seven resolvers call it (`amount_mismatch`, `gl_coding`,
`missing_po`, `multi_po_split`), so the reach is most of the agent surface.

`docs/decisions.md` §176 is the rule this restores: a feature that reuses
another feature's credential must carry its own switch, because the credential
can no longer be one. The module's own docstring claimed to mirror
`audit_summary`'s contract while omitting exactly that half of it.

What must NOT change: the deterministic template is the off-state and the
agent's *decision* — action, confidence, the amount change — is rules-derived in
the resolver either way. Turning the flag off costs a reworded sentence, never a
different outcome.
"""

from __future__ import annotations

import uuid

import pytest

from app.config import Settings
from app.services.exception_agents import llm_rationale

# The BYOK key is sealed (`provider_credentials`); these DB-free tests declare it
# inline in the settings block, which the fixture serves as the sealed store.
pytestmark = pytest.mark.usefixtures("provider_store_from_settings")
ORG = uuid.uuid4()


def test_shipped_default_is_off():
    assert Settings().exception_agent_rationale_enabled is False


@pytest.fixture
def platform_key(monkeypatch):
    """A platform credential IS configured (the local-dev key; no AWS workspace)."""
    monkeypatch.setattr(llm_rationale.settings, "anthropic_aws_workspace_id", "")
    monkeypatch.setattr(llm_rationale.settings, "anthropic_api_key", "sk-ant-configured")
    monkeypatch.setattr(llm_rationale.settings, "extraction_model", "claude-opus-5")


async def test_disabled_resolves_off_even_when_platform_claude_is_configured(
    monkeypatch, platform_key
):
    # The precise failure mode: a credential IS present, configured for
    # extraction, and this path must still decline to use it.
    monkeypatch.setattr(llm_rationale.settings, "exception_agent_rationale_enabled", False)

    # `enabled=False` is what selects the deterministic template downstream.
    config = await llm_rationale._resolve_config({}, organization_id=ORG)
    assert config["enabled"] is False


async def test_disabled_ignores_a_byok_org_key_too(monkeypatch):
    # BYOK resolves the key from org settings rather than the platform config,
    # so it is a second route to the same call and needs the same gate.
    monkeypatch.setattr(llm_rationale.settings, "exception_agent_rationale_enabled", False)
    org_settings = {
        "extraction": {"program_type": "byok", "provider": "claude_vision", "api_key": "sk-ant-org"}
    }

    config = await llm_rationale._resolve_config(org_settings, organization_id=ORG)

    assert config["enabled"] is False
    assert config["byok_api_key"] is None


async def test_enabled_resolves_the_platform_claude(monkeypatch, platform_key):
    # Opting in must genuinely work — the fix is a changed default, not a
    # disabled feature. The platform call carries no key: the factory picks
    # Claude Platform on AWS or the local key itself.
    monkeypatch.setattr(llm_rationale.settings, "exception_agent_rationale_enabled", True)

    config = await llm_rationale._resolve_config({}, organization_id=ORG)

    assert config == {"enabled": True, "byok_api_key": None, "model": "claude-opus-5"}


async def test_enabled_on_claude_platform_on_aws_needs_no_stored_key(monkeypatch):
    # Deployed, the AWS workspace is the credential and no key is stored.
    monkeypatch.setattr(llm_rationale.settings, "exception_agent_rationale_enabled", True)
    monkeypatch.setattr(llm_rationale.settings, "anthropic_api_key", "")
    monkeypatch.setattr(llm_rationale.settings, "anthropic_aws_workspace_id", "wrkspc_01Test")

    config = await llm_rationale._resolve_config({}, organization_id=ORG)

    assert config["enabled"] is True
    assert config["byok_api_key"] is None


async def test_enabled_without_any_platform_credential_is_off(monkeypatch):
    monkeypatch.setattr(llm_rationale.settings, "exception_agent_rationale_enabled", True)
    monkeypatch.setattr(llm_rationale.settings, "anthropic_api_key", "")
    monkeypatch.setattr(llm_rationale.settings, "anthropic_aws_workspace_id", "")

    config = await llm_rationale._resolve_config({}, organization_id=ORG)
    assert config["enabled"] is False


async def test_enabled_still_resolves_a_byok_org_key(monkeypatch, platform_key):
    monkeypatch.setattr(llm_rationale.settings, "exception_agent_rationale_enabled", True)
    org_settings = {
        "extraction": {
            "program_type": "byok",
            "provider": "claude_vision",
            "api_key": "sk-ant-org",
            "model": "claude-haiku-4-5",
        }
    }

    config = await llm_rationale._resolve_config(org_settings, organization_id=ORG)

    assert config == {"enabled": True, "byok_api_key": "sk-ant-org", "model": "claude-haiku-4-5"}


async def test_a_byok_claude_org_without_a_key_is_off(monkeypatch, platform_key):
    # Its own key or nothing: the platform Claude is not substituted.
    monkeypatch.setattr(llm_rationale.settings, "exception_agent_rationale_enabled", True)
    org_settings = {"extraction": {"program_type": "byok", "provider": "claude_vision"}}

    assert (await llm_rationale._resolve_config(org_settings, organization_id=ORG))[
        "enabled"
    ] is False


@pytest.mark.parametrize("provider", ["openai_vision", None])
async def test_a_byok_key_for_another_provider_never_goes_to_anthropic(
    monkeypatch, platform_key, provider
):
    """Only a `claude_vision` org holds an Anthropic key. An OpenAI (or
    unspecified) BYOK secret used to be posted to Anthropic as `x-api-key`;
    the platform Claude is no fallback either."""
    monkeypatch.setattr(llm_rationale.settings, "exception_agent_rationale_enabled", True)
    org_settings = {
        "extraction": {"program_type": "byok", "provider": provider, "api_key": "sk-openai-org"}
    }

    config = await llm_rationale._resolve_config(org_settings, organization_id=ORG)

    assert config["enabled"] is False
    assert config["byok_api_key"] is None
