"""Where Claude runs a tenant's requests (decisions §1011).

The tenant's data-residency choice becomes the Messages API's `inference_geo`
in one place (`services/inference_geo`), and every Claude call sends it. The
request bodies are read off the shared fakes; nothing here calls out.
"""

from __future__ import annotations

import ast
import uuid
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.config import settings
from app.services import audit_summary, claude_client, extraction, inference_geo
from app.services import llm_fraud_detection as fraud
from app.services.assistant import orchestrator
from app.services.assistant.claude_adapter import ClaudeAssistantAdapter
from app.services.data_residency import SUPPORTED_REGIONS
from app.services.exception_agents import llm_rationale
from app.services.extraction_adapters import claude_vision
from tests.claude_fakes import (
    api_status_error,
    fake_stream_client,
    install_fake_claude,
    make_message,
    text_stream,
)

# The BYOK key is sealed; these DB-free tests declare it inline and the fixture
# serves it as the sealed store.
pytestmark = pytest.mark.usefixtures("provider_store_from_settings")

ORG = uuid.uuid4()
US = {"residency": {"region": "us"}}
EU = {"residency": {"region": "eu"}}
OWN_KEY = {
    "extraction": {
        "program_type": "byok",
        "provider": "claude_vision",
        "api_key": "sk-ant-org",
        "model": "claude-opus-5-5",
    }
}


@pytest.fixture(autouse=True)
def _platform_claude(monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "sk-ant-platform")
    monkeypatch.setattr(settings, "extraction_provider", "")
    monkeypatch.setattr(settings, "extraction_model", "claude-sonnet-5-5")
    monkeypatch.setattr(settings, "assistant_provider", "claude")
    monkeypatch.setattr(settings, "assistant_model", "")
    monkeypatch.setattr(settings, "audit_summary_model", "")
    monkeypatch.setattr(settings, "audit_summary_enabled", True)
    monkeypatch.setattr(settings, "exception_agent_rationale_enabled", True)


# ── The choice ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "org_settings",
    [
        None,
        {},
        {"residency": None},
        {"residency": "us"},
        {"residency": {}},
        {"residency": {"region": "mars"}},
        {"residency": {"region": ["us"]}},
    ],
)
def test_no_choice_is_not_the_platform_default(org_settings):
    assert inference_geo.inference_geo_for(org_settings) is None


def test_only_the_us_has_a_location_and_no_other_region_is_given_one():
    got = {
        r: inference_geo.inference_geo_for({"residency": {"region": r}}) for r in SUPPORTED_REGIONS
    }
    assert got == {"us": "us", "eu": None, "uk": None, "ca": None, "au": None}


@pytest.mark.parametrize(
    ("model", "takes"),
    [
        ("claude-sonnet-5-5", True),
        ("claude-opus-5-6", True),
        ("claude-haiku-5-5", True),
        ("claude-opus-4-6", True),
        ("claude-sonnet-4-6", True),
        ("claude-fable-5", True),
        ("claude-some-later-model-7", True),
        ("claude-opus-4-5", False),
        ("claude-opus-4-5-20251101", False),
        ("claude-haiku-4-5", False),
        ("claude-sonnet-4-5-20250929", False),
        ("claude-sonnet-4-20250514", False),
        ("claude-opus-4-1-20250805", False),
        ("claude-sonnet-4-0", False),
        ("claude-3-7-sonnet-latest", False),
        ("claude-3-haiku-20240307", False),
        ("claude-2.1", False),
        ("claude-instant-1.2", False),
    ],
)
def test_models_before_4_6_are_not_sent_the_field(model, takes):
    expected = {"inference_geo": "us"} if takes else {}
    assert inference_geo.inference_geo_param("us", model) == expected
    assert inference_geo.inference_geo_param(None, model) == {}


# ── Every feature's request ─────────────────────────────────────────────────


async def _extraction(org_settings):
    config = await extraction._resolve_extraction_config(org_settings, organization_id=ORG)
    await claude_vision.ClaudeVisionAdapter(config).extract(b"%PDF-1.4")


async def _statement(org_settings):
    config = await extraction._resolve_extraction_config(org_settings, organization_id=ORG)
    await claude_vision.ClaudeVisionAdapter(config).extract_statement(b"%PDF-1.4")


async def _audit_summary(org_settings):
    config = await audit_summary._resolve_summary_config(org_settings, organization_id=ORG)
    invoice = SimpleNamespace(
        invoice_number="INV-1",
        vendor_name="Vendor",
        amount=Decimal("10.00"),
        currency="USD",
        status="new",
        invoice_date=None,
        due_date=None,
    )
    event = audit_summary.AuditEvent(
        action="invoice.created", actor_name=None, created_at=None, details={}
    )
    await audit_summary.summarize(invoice, [event], None, config=config)


async def _anomaly(org_settings):
    config = await fraud.resolve_anomaly_llm_config(org_settings, organization_id=ORG)
    fields = dict(
        invoice_number="INV-1",
        invoice_date=None,
        amount=Decimal("10.00"),
        currency="USD",
        description=None,
        payment_method=None,
        remit_to_address=None,
        po_number=None,
    )
    await fraud.detect_anomaly(
        fraud.CandidateInvoice(**fields, vendor_name="Vendor"),
        [fraud.HistoricalInvoice(**fields)],
        config=config,
    )


async def _rationale(org_settings):
    await llm_rationale.build_rationale(
        org_settings, organization_id=ORG, template="Matched.", facts={}
    )


async def _assistant(org_settings):
    org = SimpleNamespace(settings=org_settings)
    adapter = ClaudeAssistantAdapter(orchestrator._assistant_config(org))
    await adapter.respond(message="hi", history=[], tool_specs=[], run_tool=None)


FEATURES = [_extraction, _statement, _audit_summary, _anomaly, _rationale, _assistant]


@pytest.mark.parametrize("feature", FEATURES, ids=lambda f: f.__name__.strip("_"))
@pytest.mark.parametrize(
    ("org_settings", "sent"),
    [(US, "us"), (EU, None), ({}, None)],
    ids=["us", "eu", "no-choice"],
)
async def test_each_feature_sends_the_tenants_location(monkeypatch, feature, org_settings, sent):
    fake = install_fake_claude(monkeypatch, make_message(text="{}"))
    await feature(org_settings)
    assert len(fake.calls) == 1
    if sent:
        assert fake.last_call["inference_geo"] == sent
    else:
        # Omitted, not "global": the Anthropic workspace's own default decides.
        assert "inference_geo" not in fake.last_call


@pytest.mark.parametrize("feature", FEATURES[:-1], ids=lambda f: f.__name__.strip("_"))
async def test_an_orgs_own_key_carries_its_choice_too(monkeypatch, feature):
    fake = install_fake_claude(monkeypatch, make_message(text="{}"))
    await feature({**US, **OWN_KEY})
    assert fake.opens[-1]["byok_api_key"] == "sk-ant-org"
    assert fake.last_call["inference_geo"] == "us"

    await feature(OWN_KEY)
    assert "inference_geo" not in fake.last_call


async def test_the_assistant_stream_sends_it_on_the_wire(monkeypatch):
    rec = fake_stream_client(
        monkeypatch, [text_stream(tokens=["ok"], input_tokens=1, output_tokens=1)]
    )
    adapter = ClaudeAssistantAdapter(orchestrator._assistant_config(SimpleNamespace(settings=US)))
    async for _ in adapter.respond_streaming(
        message="hi", history=[], tool_specs=[], run_tool=None
    ):
        pass
    assert rec.requests[0]["inference_geo"] == "us"


async def test_a_location_stored_in_the_extraction_block_is_ignored():
    stored = {"extraction": {**OWN_KEY["extraction"], "inference_geo": "global"}}
    config = await extraction._resolve_extraction_config(stored, organization_id=ORG)
    assert "inference_geo" not in config
    config = await extraction._resolve_extraction_config({**stored, **US}, organization_id=ORG)
    assert config["inference_geo"] == "us"


def test_a_read_with_no_tenant_names_no_location():
    assert "inference_geo" not in extraction.platform_extraction_config(announce=False)


async def test_a_refused_location_is_named_and_never_retried_without_it(monkeypatch):
    fake = install_fake_claude(
        monkeypatch, api_status_error(400, message="inference_geo: 'us' is not allowed")
    )
    config = await extraction._resolve_extraction_config({**US, **OWN_KEY}, organization_id=ORG)
    result = await claude_vision.ClaudeVisionAdapter(config).extract(b"%PDF-1.4")
    assert result.success is False
    assert result.error == claude_vision.INFERENCE_GEO_REFUSED_ERROR
    assert result.reason == claude_vision.INVOICE_REASON_AI_NOT_CONFIGURED
    assert [call.get("inference_geo") for call in fake.calls] == ["us"]


# ── What the admin is told ──────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("org_settings", "expected"),
    [
        ({}, ("not_pinned", None, "no_region_chosen")),
        (EU, ("not_pinned", None, "region_not_offered")),
        (US, ("pinned", "us", None)),
        ({**US, **OWN_KEY}, ("pinned", "us", None)),
        (
            {**US, "extraction": {**OWN_KEY["extraction"], "model": "claude-haiku-4-5"}},
            ("not_pinned", None, "model_unsupported"),
        ),
        # Another provider's model is not Claude's; the assistant still is.
        (
            {**US, "extraction": {"program_type": "byok", "provider": "ollama", "model": "x"}},
            ("pinned", "us", None),
        ),
    ],
)
def test_the_status_never_claims_a_pin_that_is_not_sent(org_settings, expected):
    got = inference_geo.inference_status(org_settings)
    assert (got.status, got.inference_geo, got.reason) == expected


@pytest.mark.parametrize("field", ["extraction_model", "assistant_model", "audit_summary_model"])
def test_a_platform_model_that_cannot_be_pinned_is_reported(monkeypatch, field):
    monkeypatch.setattr(settings, field, "claude-haiku-4-5")
    if field == "extraction_model":
        monkeypatch.setattr(settings, "assistant_model", "claude-sonnet-5-5")
    assert inference_geo.inference_status(US).reason == "model_unsupported"


async def test_the_endpoint_tells_a_choice_from_the_default(realdb):
    from sqlalchemy import select

    from app.models.organization import Organization

    async with realdb.control_sessionmaker()() as s:
        org = (
            await s.execute(select(Organization).where(Organization.id == realdb.info("a").org_id))
        ).scalar_one()
        org.settings = {k: v for k, v in (org.settings or {}).items() if k != "residency"}
        await s.commit()

    async with realdb.client(key="a", role="admin") as c:
        before = (await c.get("/api/organization/data-residency")).json()
        us = (await c.put("/api/organization/data-residency", json={"region": "us"})).json()
        eu = (await c.put("/api/organization/data-residency", json={"region": "eu"})).json()

    assert (before["region"], before["chosen"]) == ("us", False)
    assert before["ai_processing"]["reason"] == "no_region_chosen"
    assert us["chosen"] is True
    assert us["ai_processing"] == {"status": "pinned", "inference_geo": "us", "reason": None}
    assert eu["ai_processing"] == {
        "status": "not_pinned",
        "inference_geo": None,
        "reason": "region_not_offered",
    }


# ── No call can be added without it ─────────────────────────────────────────

APP = Path(claude_client.__file__).resolve().parents[1]
CALLS = ("create", "stream", "parse", "count_tokens")


def _builds_param(node: ast.AST) -> bool:
    return any(
        isinstance(n, ast.Call) and getattr(n.func, "id", "") == "inference_geo_param"
        for n in ast.walk(node)
    )


def _sends_location(call: ast.Call, tree: ast.Module) -> bool:
    spreads = [kw.value for kw in call.keywords if kw.arg is None]
    if any(_builds_param(v) for v in spreads):
        return True
    # `**body`, built by the module's own `_request_body` (the assistant).
    return any(getattr(v, "id", "") == "body" for v in spreads) and any(
        isinstance(f, ast.FunctionDef) and f.name == "_request_body" and _builds_param(f)
        for f in ast.walk(tree)
    )


def test_every_claude_call_in_the_app_sends_the_location():
    seen, missing = [], []
    for module in APP.rglob("*.py"):
        source = module.read_text()
        if "messages." not in source:
            continue
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in CALLS
                and isinstance(node.func.value, ast.Attribute)
                and node.func.value.attr == "messages"
            ):
                where = f"{module.relative_to(APP)}:{node.lineno}"
                seen.append(where)
                if not _sends_location(node, tree):
                    missing.append(where)
    # Extraction, audit summary, anomaly check, rationale, assistant x 3.
    assert len(seen) >= 7, seen
    assert missing == []
