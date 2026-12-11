"""The post-deploy extraction smoke (`scripts/smoke_extraction.py`, decisions §699).

The Claude client is faked at the one factory (`tests/claude_fakes.py`), so the
real adapter, config resolution and cleaners run and nothing reaches the
network. What is pinned:

* a correct read passes, and a wrong one fails naming the field;
* a provider error fails with a diagnosis carrying the HTTP status, the API's
  error type, code and message, and the request id;
* the platform key never appears in the output, even when the provider echoes
  it, and a UUID (an Anthropic organization id in a rate-limit message) is masked;
* `mock` passes locally without checking values, and fails a deployed environment
  or `--require-real` (the nightly contract check, decisions §776);
* the committed fixtures print exactly what the smoke expects.
"""

from __future__ import annotations

import importlib.util
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from app.config import settings
from app.services.extraction_adapters.base import (
    ExtractedField,
    ExtractedLineItem,
    ExtractionResult,
)
from tests.claude_fakes import api_status_error, install_fake_claude, make_message

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "smoke_extraction.py"
SECRET = "fake-platform-key-for-the-smoke-tests"
ORG_UUID = "0f9e8d7c-6b5a-4c3d-9e2f-1a2b3c4d5e6f"


def _load():
    spec = importlib.util.spec_from_file_location("smoke_extraction", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["smoke_extraction"] = module
    spec.loader.exec_module(module)
    return module


smoke = _load()


def _answer_json(**overrides: str) -> dict:
    """A whole answer in the shape Claude's schema asks for (decisions §696):
    every field a plain string, its confidence in a sibling ``confidence``
    object, at the header and in each line item. A field the fixture does not
    print is ``""``, as the prompt asks. ``overrides`` replace header values."""
    from app.services.extraction_adapters.claude_vision import INVOICE_OUTPUT_SCHEMA

    header = dict.fromkeys(INVOICE_OUTPUT_SCHEMA["properties"]["confidence"]["properties"], "")
    header.update(
        invoice_number="SMK-20260115",
        vendor_name="FeohLedger Smoke Fixture Co",
        amount="486.25",
        currency="USD",
        invoice_date="2026-01-15",
    )
    header.update(overrides)
    line_schema = INVOICE_OUTPUT_SCHEMA["properties"]["line_items"]["items"]
    line = dict.fromkeys(line_schema["properties"]["confidence"]["properties"], "")
    line.update(description="Calibration widget", quantity="5", unit_price="97.25", total="486.25")
    return {
        **header,
        "confidence": {name: 0.97 if value else 0.0 for name, value in header.items()},
        "line_items": [
            {
                "line_number": 1,
                **line,
                "confidence": {name: 0.97 if value else 0.0 for name, value in line.items()},
            }
        ],
    }


@pytest.fixture
def platform_key(monkeypatch):
    """A configured platform key, so platform mode resolves to `claude_vision`
    (the fake factory stands in for the client, so the key is never sent)."""
    monkeypatch.setattr(settings, "anthropic_api_key", SECRET)
    monkeypatch.setattr(settings, "extraction_provider", "")
    monkeypatch.setattr(settings, "environment", "development")


async def _run(capsys, **kwargs) -> tuple[int, str]:
    code = await smoke.run(**kwargs)
    out = capsys.readouterr()
    return code, out.out + out.err


# ── Pass / fail ─────────────────────────────────────────────────────────────


async def test_a_correct_read_of_both_fixtures_passes(monkeypatch, capsys, platform_key):
    fake = install_fake_claude(monkeypatch, make_message(json_payload=_answer_json()))

    code, out = await _run(capsys)

    assert code == smoke.EXIT_OK, out
    assert "smoke_invoice.pdf OK" in out and "smoke_invoice.png OK" in out
    assert "extraction smoke passed." in out
    # The platform path: no BYOK key, the configured model, one call per fixture.
    assert [o["byok_api_key"] for o in fake.opens] == [None, None]
    assert [c["model"] for c in fake.calls] == [settings.extraction_model] * 2
    # The adapter built the request, from the fixture bytes.
    first_block = fake.calls[0]["messages"][0]["content"][0]
    assert first_block["type"] == "document"
    assert first_block["source"]["media_type"] == "application/pdf"
    # The PNG goes as an image. Sent as a PDF, the real API refuses it
    # (`media_processing_failed`), which is how v0.11.0's smoke failed.
    second_block = fake.calls[1]["messages"][0]["content"][0]
    assert second_block["type"] == "image"
    assert second_block["source"]["media_type"] == "image/png"


async def test_the_smoke_sends_what_an_upload_sends(monkeypatch, capsys, platform_key):
    """Both fixtures go through `extraction.adapter_input`, the step
    `run_extraction` takes, so the mime type is production's, not the smoke's."""
    seen: list[str] = []
    real = smoke.extraction.adapter_input

    async def spy(config, file_bytes, file_key):
        out = await real(config, file_bytes, file_key)
        seen.append(out[2])
        return out

    monkeypatch.setattr(smoke.extraction, "adapter_input", spy)
    install_fake_claude(monkeypatch, make_message(json_payload=_answer_json()))

    code, _ = await _run(capsys)

    assert code == smoke.EXIT_OK
    assert seen == ["application/pdf", "image/png"]


async def test_the_smoke_never_resolves_a_tenants_byok_config(monkeypatch, capsys, platform_key):
    """The adapter header goes to a public deploy log, so the config it is read
    from must be the platform half, never `_resolve_extraction_config`, whose
    BYOK branch returns a dict holding a tenant's opened key."""
    install_fake_claude(monkeypatch, make_message(json_payload=_answer_json()))

    async def refuse(*_args, **_kwargs):
        raise AssertionError("the smoke resolved the BYOK-capable config")

    monkeypatch.setattr(smoke.extraction, "_resolve_extraction_config", refuse)

    code, out = await _run(capsys)

    assert code == smoke.EXIT_OK, out
    assert "adapter: claude_vision (program_type=platform" in out


async def test_a_wrong_read_fails_and_names_each_field(monkeypatch, capsys, platform_key):
    wrong = _answer_json(amount="468.25", currency="EUR", vendor_name="Other Supplier")
    install_fake_claude(monkeypatch, make_message(json_payload=wrong))

    code, out = await _run(capsys)

    assert code == smoke.EXIT_FAILED
    assert "smoke_invoice.pdf" in out and "FAILED" in out
    assert "amount: expected 486.25, read 468.25" in out
    assert "currency: expected USD, read EUR" in out
    assert "vendor_name: expected FeohLedger Smoke Fixture Co, read Other Supplier" in out
    assert "extraction smoke passed." not in out


async def test_a_400_prints_status_type_message_and_request_id(monkeypatch, capsys, platform_key):
    error = api_status_error(
        400,
        message="messages.0.content.0.document.source: invalid PDF",
        request_id="req_011SMOKE",
    )
    install_fake_claude(monkeypatch, error)

    code, out = await _run(capsys)

    assert code == smoke.EXIT_FAILED
    assert "HTTP status: 400" in out
    assert "error type: invalid_request_error" in out
    assert "message: messages.0.content.0.document.source: invalid PDF" in out
    assert "request_id: req_011SMOKE" in out
    assert "adapter: claude_vision" in out
    assert f"model: {settings.extraction_model}" in out


async def test_the_key_never_reaches_the_output_and_ids_are_masked(
    monkeypatch, capsys, platform_key
):
    """Even a provider message that echoed the key, and the rate-limit shape
    that names an organization id, print neither (the deploy log is public)."""
    error = api_status_error(
        400,
        message=f"bad key {SECRET} for organization ({ORG_UUID})",
    )
    install_fake_claude(monkeypatch, error)

    code, out = await _run(capsys)

    assert code == smoke.EXIT_FAILED
    assert SECRET not in out
    assert ORG_UUID not in out
    assert "<redacted>" in out and "<id>" in out


async def test_a_missing_platform_key_in_a_deployed_environment_fails_loudly(monkeypatch, capsys):
    """No fake: the real factory refuses before any request (no key, no spend)."""
    monkeypatch.setattr(settings, "anthropic_api_key", "")
    monkeypatch.setattr(settings, "extraction_provider", "")
    monkeypatch.setattr(settings, "environment", "production")

    code, out = await _run(capsys)

    assert code == smoke.EXIT_FAILED
    assert "reason=no_platform_key_deployed" in out
    assert "error class: ClaudeNotConfigured" in out
    assert "FEOH_ANTHROPIC_API_KEY" in out


async def test_mock_passes_locally_without_checking_values(monkeypatch, capsys):
    monkeypatch.setattr(settings, "anthropic_api_key", "")
    monkeypatch.setattr(settings, "extraction_provider", "mock")
    monkeypatch.setattr(settings, "environment", "development")

    code, out = await _run(capsys)

    assert code == smoke.EXIT_OK, out
    assert "offline 'mock' adapter" in out
    assert "not checked" in out


async def test_mock_in_a_deployed_environment_fails(monkeypatch, capsys):
    monkeypatch.setattr(settings, "extraction_provider", "mock")
    monkeypatch.setattr(settings, "environment", "production")

    code, out = await _run(capsys)

    assert code == smoke.EXIT_FAILED
    assert "offline 'mock' adapter, whose invoice fields are a fixture" in out


async def test_require_real_fails_on_mock_outside_a_deployed_environment(monkeypatch, capsys):
    """The nightly contract check runs in a `development` environment with no
    database (decisions §776): without the key it resolves to `mock`, and the
    flag turns that into the failure the check exists to report."""
    monkeypatch.setattr(settings, "anthropic_api_key", "")
    monkeypatch.setattr(settings, "extraction_provider", "")
    monkeypatch.setattr(settings, "environment", "development")

    code, out = await _run(capsys, require_real=True)

    assert code == smoke.EXIT_FAILED
    assert "--require-real resolved platform extraction to the offline 'mock' adapter" in out
    assert "FEOH_ANTHROPIC_API_KEY" in out


def test_the_require_real_flag_reaches_run(monkeypatch):
    seen: dict[str, bool] = {}

    async def fake_run(*, require_real: bool = False) -> int:
        seen["require_real"] = require_real
        return smoke.EXIT_OK

    monkeypatch.setattr(smoke, "run", fake_run)

    assert smoke.main(["--require-real"]) == smoke.EXIT_OK
    assert seen == {"require_real": True}
    assert smoke.main([]) == smoke.EXIT_OK
    assert seen == {"require_real": False}


# ── What counts as a correct read ───────────────────────────────────────────


def _result(**fields) -> ExtractionResult:
    values = {
        "invoice_number": "SMK-20260115",
        "vendor_name": "FeohLedger Smoke Fixture Co",
        "amount": "486.25",
        "currency": "USD",
        "invoice_date": "2026-01-15",
    }
    values.update(fields)
    return ExtractionResult(
        success=True,
        **{k: ExtractedField(v, 0.9) for k, v in values.items()},
        line_items=[ExtractedLineItem(line_number=1, total=ExtractedField("486.25", 0.9))],
    )


@pytest.mark.parametrize(
    "vendor",
    [
        "FEOHLEDGER SMOKE FIXTURE CO",
        "FeohLedger Smoke Fixture Co.",
        " feohledger  smoke fixture co ",
    ],
)
def test_vendor_case_spacing_and_punctuation_are_tolerated(vendor):
    assert smoke.check_result(_result(vendor_name=vendor)) == []


@pytest.mark.parametrize("number", ["smk-20260115", "SMK - 20260115"])
def test_invoice_number_case_and_spacing_are_tolerated(number):
    assert smoke.check_result(_result(invoice_number=number)) == []


@pytest.mark.parametrize(
    ("fields", "problem"),
    [
        ({"vendor_name": "FeohLedger Smoke Co"}, "vendor_name"),
        ({"invoice_number": "SMK-2026011"}, "invoice_number"),
        ({"amount": "486.52"}, "amount"),
        ({"amount": None}, "amount"),
        ({"currency": "GBP"}, "currency"),
        ({"invoice_date": "2026-01-16"}, "invoice_date"),
    ],
)
def test_anything_else_is_a_failure(fields, problem):
    problems = smoke.check_result(_result(**fields))
    assert len(problems) == 1 and problems[0].startswith(problem), problems


def test_a_missing_or_extra_line_item_is_a_failure():
    result = _result()
    result.line_items = []
    assert smoke.check_result(result) == ["line_items: expected 1, read 0"]


def test_a_failed_read_reports_its_coded_error_scrubbed(monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", SECRET)
    result = ExtractionResult(success=False, error=f"oops {SECRET}")
    assert smoke.check_result(result) == ["the read failed: oops <redacted>"]


# ── The fixtures ────────────────────────────────────────────────────────────


def test_the_committed_pdf_prints_what_the_smoke_expects():
    import pymupdf

    with pymupdf.open(smoke.FIXTURE_DIR / "smoke_invoice.pdf") as doc:
        assert doc.page_count == 1
        text = doc[0].get_text()
    for expected in (
        smoke.VENDOR,
        smoke.INVOICE_NUMBER,
        smoke.INVOICE_DATE.isoformat(),
        f"{smoke.CURRENCY} {smoke.AMOUNT}",
        smoke.LINE_DESCRIPTION,
        str(smoke.LINE_UNIT_PRICE),
    ):
        assert expected in text, expected
    assert smoke.AMOUNT == Decimal("486.25")


def test_the_fixtures_are_small_and_what_they_say_they_are():
    pdf = (smoke.FIXTURE_DIR / "smoke_invoice.pdf").read_bytes()
    png = (smoke.FIXTURE_DIR / "smoke_invoice.png").read_bytes()
    assert pdf.startswith(b"%PDF-") and len(pdf) < 16_000
    assert png.startswith(b"\x89PNG\r\n\x1a\n") and len(png) < 64_000


def _schema_problems(instance, schema: dict, path: str = "$") -> list[str]:
    """Where ``instance`` breaks ``schema``, for the subset of JSON Schema the
    adapter's output schema uses (type, properties, required,
    additionalProperties, items)."""
    kinds = {
        "object": dict,
        "array": list,
        "string": str,
        "integer": int,
        "number": (int, float),
    }
    if not isinstance(instance, kinds[schema["type"]]) or isinstance(instance, bool):
        return [f"{path}: not {schema['type']}"]
    problems: list[str] = []
    if schema["type"] == "object":
        properties = schema.get("properties", {})
        required = schema.get("required", [])
        problems += [f"{path}.{k}: missing" for k in required if k not in instance]
        if schema.get("additionalProperties") is False:
            problems += [f"{path}.{k}: not in the schema" for k in instance if k not in properties]
        for key, value in instance.items():
            if key in properties:
                problems += _schema_problems(value, properties[key], f"{path}.{key}")
    elif schema["type"] == "array":
        for i, item in enumerate(instance):
            problems += _schema_problems(item, schema["items"], f"{path}[{i}]")
    return problems


def test_the_fake_answer_matches_the_schema_the_adapter_sends():
    """The fake's answer is one the API could return under the schema the
    adapter sends, or the pass test proves nothing: the parser still reads the
    older per-field ``{value, confidence}`` objects other providers answer in,
    so a fake in that shape passed while Claude's own shape went untested."""
    from app.services.extraction_adapters.claude_vision import INVOICE_OUTPUT_SCHEMA

    assert _schema_problems(_answer_json(), INVOICE_OUTPUT_SCHEMA) == []
    # The validator itself catches the shape the schema no longer allows.
    stale = _answer_json()
    stale["amount"] = {"value": "486.25", "confidence": 0.97}
    assert _schema_problems(stale, INVOICE_OUTPUT_SCHEMA) == ["$.amount: not string"]
