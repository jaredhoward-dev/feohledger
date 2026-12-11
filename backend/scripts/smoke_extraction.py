"""Post-deploy smoke: read a synthetic invoice through the real extraction path.

CI runs every provider as its `mock` adapter (guard rail 7), so nothing there
calls the real model. This script does, once per deploy, from inside the API
container that just went live (`deploy/deploy.sh`, after `smoke.sh`), so a
release whose real AI extraction is broken fails the day it ships
(docs/decisions.md §699).

What it reads: `scripts/fixtures/smoke_invoice.pdf` (a one-page digital PDF)
and `smoke_invoice.png` (the same page as an image), both synthetic: an
invented vendor, no person, no real company. Each goes through the path a
platform-mode upload takes — `extraction.platform_extraction_config` (the
platform half of `_resolve_extraction_config`: the platform key, never a
tenant's), `extraction.adapter_input` (the structured e-invoice probe and the
mime type), `get_extraction_adapter`, `adapter.extract`
— not a hand-built request. What it skips is the tenant half of
`run_extraction`: no invoice row, no S3 fetch, no RAG neighbours, no GL chart,
no `ExtractionUsage` meter. Nothing is written anywhere; the two reads are
billed to the platform's own Anthropic workspace (a few cents) and to no tenant.

What it checks, per fixture: the read succeeded, and the invoice number,
vendor, amount, currency, invoice date and the one line item's total read as
printed, through the cleaners `run_extraction` itself applies. Tolerated: the
vendor name's case, spacing and punctuation, and the invoice number's case and
spacing; a model may legitimately normalise those. Nothing else is.

On failure it prints a diagnosis: the adapter, model, HTTP status, the API's
error type, error code and message, and the request id. The message is safe to
print here, unlike in the server log (decisions §638), because everything this
script sends is synthetic. UUIDs are masked (an Anthropic organization id can
appear in a rate-limit message, and the deploy log is public) and the platform
key is scrubbed from every line, though nothing here should carry it.

Usage (from `backend/`, or `pnpm test:extraction:smoke` from the repo root):

    python scripts/smoke_extraction.py                  # in the container: exit 0 pass, 1 fail
    python scripts/smoke_extraction.py --dotenv         # on a laptop: reads backend/.env first
    python scripts/smoke_extraction.py --write-fixtures # regenerate the two files
    python scripts/smoke_extraction.py --require-real   # CI's nightly contract check: `mock` fails

On a laptop platform extraction resolves to the offline `mock` adapter (the
committed `.env.development` names it, and with no key it is the fallback),
whose fields are a fixture: the path is exercised and the values are not
checked. Your own `FEOH_ANTHROPIC_API_KEY` plus
`FEOH_EXTRACTION_PROVIDER=claude_vision` in `backend/.env` make it a real read,
billed to your own Anthropic account. In a
deployed environment `mock` is a failure: production would be booking
fabricated invoices. `--require-real` makes it one anywhere: the nightly live
contract check (`.github/workflows/live-contracts.yml`, decisions §776) runs in
a `development` environment with no database, so without the flag a missing
key would quietly resolve to `mock` and pass.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import re
import sys
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

# Anchor THIS checkout's `backend/` on sys.path before `app` is imported below.
# See the identical preamble in create_tenant.py for why (a worktree reusing the
# primary checkout's venv otherwise resolves `app` to the WRONG tree, silently).
if str(Path(__file__).resolve().parent.parent) not in sys.path:
    sys.path.insert(1, str(Path(__file__).resolve().parent.parent))

# `--dotenv` (what `pnpm test:extraction:smoke` passes) reads the laptop's env files
# the way `main.py` does — a personal `backend/.env` (where an operator's own
# FEOH_ANTHROPIC_API_KEY goes) over the committed `.env.development`, the real
# environment over both. Before `app` is imported, because `settings` is built
# at import. Never in the container: deploy.sh does not pass it, and the image
# carries no `.env`.
if __name__ == "__main__" and "--dotenv" in sys.argv[1:]:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=False)
    load_dotenv(Path(__file__).resolve().parent.parent / ".env.development", override=False)

from app.config import settings  # noqa: E402
from app.services import claude_client, extraction  # noqa: E402
from app.services.extraction_adapters import get_extraction_adapter  # noqa: E402
from app.services.extraction_adapters.base import ExtractionResult  # noqa: E402

EXIT_OK = 0
EXIT_FAILED = 1

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures"
#: Read in this order. No mime type here: `extraction.adapter_input` picks the
#: one an upload of these bytes would be sent with.
FIXTURES = ("smoke_invoice.pdf", "smoke_invoice.png")

# What the fixtures print. `--write-fixtures` draws them from these values, and
# tests/test_smoke_extraction.py reads the committed PDF's text layer back
# against them, so the file and the expectation cannot drift apart.
VENDOR = "FeohLedger Smoke Fixture Co"
VENDOR_ADDRESS = "1 Example Way, Sampletown"
BUYER = "Smoke Check Buyer"
INVOICE_NUMBER = "SMK-20260115"
INVOICE_DATE = date(2026, 1, 15)
DUE_DATE = date(2026, 2, 14)
CURRENCY = "USD"
LINE_DESCRIPTION = "Calibration widget"
LINE_QUANTITY = 5
LINE_UNIT_PRICE = Decimal("97.25")
AMOUNT = LINE_UNIT_PRICE * LINE_QUANTITY  # 486.25, no tax

_UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
_MESSAGE_LIMIT = 500


def scrub(text: object) -> str:
    """One line fit for the public deploy log: no key, no UUID, bounded."""
    out = " ".join(str(text).split())
    key = settings.anthropic_api_key.strip()
    if key:
        out = out.replace(key, "<redacted>")
    out = _UUID.sub("<id>", out)
    return out if len(out) <= _MESSAGE_LIMIT else out[: _MESSAGE_LIMIT - 1] + "…"


# ── Capturing the provider's error ──────────────────────────────────────────


class _RecordingMessages:
    def __init__(self, inner, errors: list[BaseException]):
        self._inner = inner
        self._errors = errors

    async def create(self, **kwargs):
        try:
            return await self._inner.create(**kwargs)
        except BaseException as exc:
            self._errors.append(exc)
            raise


class _RecordingClient:
    def __init__(self, inner, errors: list[BaseException]):
        self._inner = inner
        self.messages = _RecordingMessages(inner.messages, errors)

    def __getattr__(self, name):
        return getattr(self._inner, name)


@contextlib.contextmanager
def recording_claude_errors():
    """Keep each exception a Claude call raises, for the diagnosis.

    The adapter turns a failure into a coded string with the API's prose
    dropped (decisions §638), which is right for a tenant's document and why
    the outage this exists for could not be diagnosed. This wraps the one client
    factory (`claude_client.open_claude_client`, also the seam the tests use),
    so the request is still the adapter's own; it only sees the exception
    pass on its way out.
    """
    errors: list[BaseException] = []
    original = claude_client.open_claude_client

    @contextlib.asynccontextmanager
    async def recording(**kwargs):
        try:
            async with original(**kwargs) as client:
                yield _RecordingClient(client, errors)
        except claude_client.ClaudeNotConfigured as exc:
            errors.append(exc)
            raise

    claude_client.open_claude_client = recording
    try:
        yield errors
    finally:
        claude_client.open_claude_client = original


# ── Checking one read ───────────────────────────────────────────────────────


def _loose(text: str | None) -> str:
    """Case, spacing and punctuation folded away."""
    return " ".join(re.sub(r"[^\w\s-]", " ", text or "").casefold().split())


def check_result(result: ExtractionResult) -> list[str]:
    """What this read got wrong, as printable lines; empty when it is right."""
    if not result.success:
        return [f"the read failed: {scrub(result.error or 'no error given')}"]

    problems: list[str] = []

    def expect(name: str, got: object, want: object) -> None:
        if got != want:
            problems.append(f"{name}: expected {want!s}, read {scrub(got)}")

    number = result.invoice_number.value
    expect(
        "invoice_number",
        "".join((number or "").split()).upper() or None,
        INVOICE_NUMBER,
    )
    vendor = result.vendor_name.value
    if _loose(vendor) != _loose(VENDOR):
        problems.append(f"vendor_name: expected {VENDOR}, read {scrub(vendor)}")
    convention = extraction.extraction_amount_convention(result)
    expect("amount", extraction._clean_decimal(result.amount.value, convention), AMOUNT)
    expect("currency", extraction._clean_currency_code(result.currency.value), CURRENCY)
    expect("invoice_date", extraction._clean_date(result.invoice_date.value), INVOICE_DATE)
    if len(result.line_items) != 1:
        problems.append(f"line_items: expected 1, read {len(result.line_items)}")
    else:
        line_total = extraction._clean_decimal(result.line_items[0].total.value, convention)
        expect("line_items[0].total", line_total, AMOUNT)
    return problems


def diagnose(errors: list[BaseException]) -> list[str]:
    """The provider's own account of the last failed call, PII-free."""
    if not errors:
        return []
    exc = errors[-1]
    lines = [f"error class: {type(exc).__name__}"]
    status = getattr(exc, "status_code", None)
    if status is not None:
        lines.append(f"HTTP status: {status}")
    for label, attr in (
        ("error type", "type"),
        ("error code", "error_code"),
        ("message", "api_message"),
        ("request_id", "request_id"),
    ):
        value = getattr(exc, attr, None)
        if value:
            lines.append(f"{label}: {scrub(value)}")
    if isinstance(exc, claude_client.ClaudeNotConfigured):
        lines.append(f"message: {scrub(exc)}")
    return lines


@dataclass
class Outcome:
    fixture: str
    problems: list[str] = field(default_factory=list)
    diagnosis: list[str] = field(default_factory=list)
    usage: str = ""

    @property
    def ok(self) -> bool:
        return not self.problems


async def read_fixture(name: str, config: dict, *, check_values: bool) -> Outcome:
    file_bytes = (FIXTURE_DIR / name).read_bytes()
    file_key = f"smoke/{name}"
    read_config, file_bytes, mime_type = await extraction.adapter_input(
        dict(config), file_bytes, file_key
    )
    adapter = get_extraction_adapter(read_config)
    with recording_claude_errors() as errors:
        result = await adapter.extract(
            file_bytes=file_bytes, file_key=file_key, mime_type=mime_type
        )
    outcome = Outcome(fixture=name)
    if check_values or not result.success:
        outcome.problems = check_result(result)
    if not outcome.ok:
        outcome.diagnosis = diagnose(errors)
    if result.usage is not None:
        outcome.usage = (
            f"{result.usage.model or '?'}: {result.usage.input_tokens or 0} in / "
            f"{result.usage.output_tokens or 0} out tokens"
        )
    return outcome


async def run(*, require_real: bool = False) -> int:
    """``require_real``: the offline ``mock`` adapter fails even outside a
    deployed environment (the nightly contract check in CI, decisions §776)."""
    # The platform half only: the BYOK branch's dict carries a tenant's opened
    # key, and this header is printed to a public deploy log.
    config = extraction.platform_extraction_config(announce=False)
    provider = config.get("provider")
    model = config.get("model") or "(adapter default)"
    header = (
        f"adapter: {provider} (program_type={config.get('program_type')}, "
        f"reason={config.get('platform_provider_reason')}), model: {model}, "
        f"environment: {settings.environment}"
    )
    print(f"extraction smoke: {scrub(header)}")

    offline = provider == extraction.PLATFORM_OFFLINE_PROVIDER
    if offline and (settings.is_deployed or require_real):
        where = "a deployed environment" if settings.is_deployed else "--require-real"
        print(
            f"extraction smoke FAILED: {where} resolved platform extraction to "
            "the offline 'mock' adapter, whose invoice fields are a fixture. Set "
            "FEOH_ANTHROPIC_API_KEY and unset FEOH_EXTRACTION_PROVIDER."
        )
        return EXIT_FAILED
    if offline:
        print(
            "extraction smoke: this runs the offline 'mock' adapter: the path is exercised, "
            "the values are a fixture and are not checked. For a real read, put your own "
            "FEOH_ANTHROPIC_API_KEY and FEOH_EXTRACTION_PROVIDER=claude_vision in backend/.env."
        )

    failed = False
    for name in FIXTURES:
        outcome = await read_fixture(name, config, check_values=not offline)
        usage = f" ({outcome.usage})" if outcome.usage else ""
        if outcome.ok:
            print(f"extraction smoke: {name} OK{usage}")
            continue
        failed = True
        print(f"extraction smoke FAILED: {name}{usage}")
        for line in outcome.problems + outcome.diagnosis:
            print(f"  {line}")
    if failed:
        print(
            "extraction smoke FAILED: real AI extraction does not work on this deploy. "
            "Uploads will land in `failed` until it does (deploy/README.md § Extraction smoke)."
        )
        return EXIT_FAILED
    print("extraction smoke passed.")
    return EXIT_OK


# ── The fixtures ────────────────────────────────────────────────────────────


def write_fixtures() -> None:
    """Draw the two fixture files from the constants above (PyMuPDF)."""
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=420, height=300)
    lines = [
        (24, 36, 16, "INVOICE"),
        (24, 60, 11, VENDOR),
        (24, 74, 9, VENDOR_ADDRESS),
        (250, 60, 9, f"Invoice number: {INVOICE_NUMBER}"),
        (250, 74, 9, f"Invoice date: {INVOICE_DATE.isoformat()}"),
        (250, 88, 9, f"Due date: {DUE_DATE.isoformat()}"),
        (24, 106, 9, f"Bill to: {BUYER}"),
        (24, 140, 9, "Description"),
        (220, 140, 9, "Qty"),
        (270, 140, 9, "Unit price"),
        (350, 140, 9, "Amount"),
        (24, 160, 9, LINE_DESCRIPTION),
        (220, 160, 9, str(LINE_QUANTITY)),
        (270, 160, 9, f"{LINE_UNIT_PRICE}"),
        (350, 160, 9, f"{AMOUNT}"),
        (270, 200, 10, f"Total due ({CURRENCY}):"),
        (270, 216, 12, f"{CURRENCY} {AMOUNT}"),
    ]
    for x, y, size, text in lines:
        page.insert_text((x, y), text, fontsize=size, fontname="helv")
    page.draw_line((24, 146), (396, 146), width=0.5)
    pdf_bytes = doc.tobytes(garbage=4, deflate=True, no_new_id=True)
    (FIXTURE_DIR / "smoke_invoice.pdf").write_bytes(pdf_bytes)
    pix = page.get_pixmap(dpi=144, colorspace=pymupdf.csGRAY)
    (FIXTURE_DIR / "smoke_invoice.png").write_bytes(pix.tobytes("png"))
    doc.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument(
        "--write-fixtures",
        action="store_true",
        help="regenerate scripts/fixtures/smoke_invoice.{pdf,png} and exit",
    )
    parser.add_argument(
        "--dotenv",
        action="store_true",
        help="local runs: load backend/.env and backend/.env.development first (read at import)",
    )
    parser.add_argument(
        "--require-real",
        action="store_true",
        help="fail on the offline 'mock' adapter in any environment (the nightly contract check)",
    )
    args = parser.parse_args(argv)
    if args.write_fixtures:
        write_fixtures()
        return EXIT_OK
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    return asyncio.run(run(require_real=args.require_real))


if __name__ == "__main__":
    sys.exit(main())
