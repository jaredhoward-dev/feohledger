"""Optional LLM polish for an exception-agent's decision rationale.

Mirrors ``services.audit_summary``'s fail-soft contract: a deterministic
``template`` is ALWAYS the fallback, an LLM is consulted only when
``FEOH_EXCEPTION_AGENT_RATIONALE_ENABLED`` is on *and* a Claude credential is
configured, and there is zero network call in the default. Claude is reached
only through ``claude_client.open_claude_client``, which tests replace.

That master switch is the half this module used to be missing while claiming to
mirror the contract: it gated on key-presence alone, and the key belongs to
extraction.

Invariant: the *decision* (action + confidence + the actual amount change) is
100% rules-derived in the resolver. The LLM only rewords the rationale string —
the agent behaves identically (and offline) with no key.

Lock-free: the coordinator runs its resolvers under the invoice's lock, so
inside :func:`rationales_asked_by_caller` ``build_rationale`` never calls the
model. It raises :class:`RationaleNeeded`, and the coordinator ends its
transaction, asks, and runs the resolver again (decisions §982).
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

import anthropic

from app.config import settings
from app.services import claude_client, provider_credentials
from app.services.inference_geo import inference_geo_for, inference_geo_param
from app.services.outside_answers import OUTSIDE_ASK_ATTEMPTS

logger = logging.getLogger(__name__)


#: The off state: the deterministic template, no client opened.
_RATIONALE_OFF: dict = {"enabled": False, "byok_api_key": None, "model": ""}

#: One bounded attempt: the template is always ready, so a slow call is a
#: fallback, not a retry.
_LLM_TIMEOUT_SECONDS = 30.0
_LLM_MAX_RETRIES = 0


async def _resolve_config(org_settings: dict | None, *, organization_id: uuid.UUID) -> dict:
    """Reuse the extraction credential/model (same pattern as audit_summary).

    Returns ``{"enabled", "byok_api_key", "model", "inference_geo"}``; ``enabled=False`` is the
    template path (the local-dev default). ``byok_api_key=None`` is
    FeohLedger's own Claude; a string is a BYOK org's own Anthropic key."""
    # The master switch, and the reason it has to exist: sharing the extraction
    # credential means the credential cannot serve as this feature's gate.
    # Defaulted on, an operator who configured Claude for extraction also
    # started sending resolver rationales — PO number and invoice amount
    # included — for a second purpose nobody chose. Same defect the sibling
    # `audit_summary_enabled` closes; docs/decisions.md §176.
    if not settings.exception_agent_rationale_enabled:
        return dict(_RATIONALE_OFF)

    extraction = await provider_credentials.byok_extraction_config(organization_id, org_settings)
    if extraction is not None:
        # Only a `claude_vision` org's key is an Anthropic key; another
        # provider's secret must never reach Anthropic, and the platform Claude
        # is no fallback (`llm_fraud_detection.resolve_anomaly_llm_config`).
        if extraction.get("provider") != "claude_vision":
            return dict(_RATIONALE_OFF)
        org_key = extraction.get("api_key") or ""
        if not org_key.strip():
            return dict(_RATIONALE_OFF)
        return {
            "enabled": True,
            "byok_api_key": org_key,
            "model": extraction.get("model") or settings.extraction_model,
            "inference_geo": inference_geo_for(org_settings),
        }
    if not claude_client.platform_claude_configured():
        return dict(_RATIONALE_OFF)
    return {
        "enabled": True,
        "byok_api_key": None,
        "model": settings.extraction_model,
        "inference_geo": inference_geo_for(org_settings),
    }


def _build_prompt(template: str, facts: dict) -> str:
    return (
        "You are writing a one-sentence plain-English rationale for an "
        "accounts-payable exception that an autonomous agent just resolved. "
        "Keep it factual, concise, and free of any banking / PII details.\n\n"
        f"Deterministic draft (you may polish, but keep its meaning):\n{template}\n\n"
        f"Facts (JSON):\n{json.dumps(facts, indent=2)}\n\n"
        "Respond with a single JSON object, no surrounding prose:\n\n"
        '{"rationale": "<one concise sentence>"}'
    )


def _parse_response(text: str) -> str | None:
    text = text.strip()
    if text.startswith("```"):
        first_newline = text.find("\n")
        if first_newline != -1:
            text = text[first_newline + 1 :]
        if text.endswith("```"):
            text = text[:-3]
        text = text.strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            return None
        try:
            data = json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            return None
    if not isinstance(data, dict):
        return None
    rationale = data.get("rationale")
    if isinstance(rationale, str) and rationale.strip():
        return rationale.strip()
    return None


@dataclass(frozen=True)
class RationaleQuestion:
    organization_id: uuid.UUID
    template: str
    facts_json: str


class RationaleNeeded(Exception):  # noqa: N818
    """The rationale's wording must be asked for with nothing held."""

    def __init__(self, question: RationaleQuestion):
        super().__init__()
        self.question = question


@dataclass
class AskedRationales:
    """The wordings one agent run has asked for. A fallback to the template is
    kept too, so a model that is down is waited on once."""

    answers: dict[RationaleQuestion, str] = field(default_factory=dict)

    async def ask(self, question: RationaleQuestion, *, org_settings: dict | None) -> None:
        self.answers[question] = await _ask_rationale(
            org_settings,
            organization_id=question.organization_id,
            template=question.template,
            facts=json.loads(question.facts_json),
        )


_ASKED: ContextVar[AskedRationales | None] = ContextVar("agent_rationales_asked", default=None)


@contextmanager
def rationales_asked_by_caller() -> Iterator[AskedRationales]:
    """Inside this block ``build_rationale`` raises instead of calling out."""
    asked = AskedRationales()
    token = _ASKED.set(asked)
    try:
        yield asked
    finally:
        _ASKED.reset(token)


async def build_rationale(
    org_settings: dict | None,
    *,
    organization_id: uuid.UUID,
    template: str,
    facts: dict,
) -> str:
    """Return a human-readable rationale. Deterministic ``template`` is always
    the fallback; an LLM is consulted ONLY when the feature is on and a Claude
    credential is configured. Any failure (no credential, network, parse)
    returns ``template``. No network call in the local default.

    Inside :func:`rationales_asked_by_caller` the answer in hand is used, or
    :class:`RationaleNeeded` is raised. The wording decides nothing, so after
    ``OUTSIDE_ASK_ATTEMPTS`` different questions the template is used as is."""
    if not settings.exception_agent_rationale_enabled:
        return template
    asked = _ASKED.get()
    if asked is None:
        return await _ask_rationale(
            org_settings, organization_id=organization_id, template=template, facts=facts
        )
    question = RationaleQuestion(organization_id, template, json.dumps(facts, sort_keys=True))
    if question in asked.answers:
        return asked.answers[question]
    if len(asked.answers) >= OUTSIDE_ASK_ATTEMPTS:
        return template
    raise RationaleNeeded(question)


async def _ask_rationale(
    org_settings: dict | None,
    *,
    organization_id: uuid.UUID,
    template: str,
    facts: dict,
) -> str:
    try:
        cfg = await _resolve_config(org_settings, organization_id=organization_id)
    except Exception as exc:  # noqa: BLE001 — the wording decides nothing
        logger.warning("Agent rationale: settings not read (%s)", type(exc).__name__)
        return template
    if not cfg.get("enabled"):
        return template  # local-first default: deterministic, no network.

    model = cfg.get("model") or settings.extraction_model

    try:
        async with claude_client.open_claude_client(
            byok_api_key=cfg.get("byok_api_key"),
            timeout=_LLM_TIMEOUT_SECONDS,
            max_retries=_LLM_MAX_RETRIES,
        ) as client:
            message = await client.messages.create(
                model=model,
                # Sized for adaptive thinking as well as the one sentence —
                # thinking counts toward this cap on current models (see
                # audit_summary).
                max_tokens=4096,
                messages=[
                    {
                        "role": "user",
                        "content": [{"type": "text", "text": _build_prompt(template, facts)}],
                    }
                ],
                **inference_geo_param(cfg.get("inference_geo"), model),
            )
    # Most specific first; only status codes and error classes are logged.
    except anthropic.AuthenticationError:
        logger.warning("Agent rationale: Claude rejected the credential; using template")
        return template
    except anthropic.RateLimitError:
        logger.warning("Agent rationale: Claude rate-limited the call; using template")
        return template
    except anthropic.APIStatusError as exc:
        logger.warning("Agent rationale: LLM returned %s; using template", exc.status_code)
        return template
    except anthropic.APITimeoutError:
        logger.warning("Agent rationale: Claude call timed out; using template")
        return template
    except anthropic.APIConnectionError:
        logger.warning("Agent rationale: could not reach Claude; using template")
        return template
    except claude_client.ClaudeNotConfigured:
        logger.warning("Agent rationale: no Claude credential; using template")
        return template
    except Exception:
        logger.exception("Agent rationale LLM call failed; using template")
        return template

    text = next((b.text for b in message.content if b.type == "text"), "")
    parsed = _parse_response(text) if text else None
    return parsed if parsed else template
