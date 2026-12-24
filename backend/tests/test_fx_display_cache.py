"""The FX display cache (`services/fx_adapters/display_cache.py`, decisions §920).

Unit tests over a counting provider, the two reads that use it on the realdb
harness, and the guard that keeps a rate which is locked, stored or acted on
out of it.
"""

from __future__ import annotations

import ast
import asyncio
import gc
import logging
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from app.config import settings
from app.models.entity import Entity
from app.models.invoice import Invoice, InvoiceStatus
from app.models.vendor import Vendor
from app.services.fx_adapters import (
    FXRate,
    UnknownFxProviderError,
    display_cache,
    get_display_fx_adapter,
)
from app.services.fx_adapters.dispatcher import _REGISTRY

ORG = uuid.UUID(int=1)
OTHER_ORG = uuid.UUID(int=2)
AS_OF = datetime(2026, 12, 23, 9, 0, tzinfo=UTC)
API_KEY = "fx-key-never-shown"


def _status_error(code: int) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", f"https://fx.example/latest?app_id={API_KEY}")
    return httpx.HTTPStatusError(
        f"{code} for {request.url}", request=request, response=httpx.Response(code, request=request)
    )


class _Provider:
    """A provider whose answer, failures and call count a test controls."""

    provider_name = "counting"

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.rate = Decimal("1.10000000")
        self.error: Exception | None = None
        self.gate: asyncio.Event | None = None

    def __call__(self, config: dict) -> _Provider:  # stands in for the registered class
        return self

    async def _answer(self, source: str, target: str, on: date | None) -> FXRate:
        self.calls.append((source, target, on))
        if self.gate is not None:
            await self.gate.wait()
        if self.error is not None:
            raise self.error
        return FXRate(source, target, self.rate, AS_OF, self.provider_name)

    async def get_rate(self, source: str, target: str) -> FXRate:
        return await self._answer(source, target, None)

    async def get_rate_on(self, source: str, target: str, on: date) -> FXRate:
        return await self._answer(source, target, on)

    async def test_connection(self) -> bool:
        return True


@pytest.fixture
def provider(monkeypatch) -> _Provider:
    fake = _Provider()
    monkeypatch.setitem(_REGISTRY, "counting", fake)
    return fake


@pytest.fixture
def clock(monkeypatch):
    class _Clock:
        now = 1_000.0

        def advance(self, seconds: float) -> None:
            self.now += seconds

    c = _Clock()
    monkeypatch.setattr(display_cache, "_now", lambda: c.now)
    return c


def _adapter(org_id=ORG, **config):
    return get_display_fx_adapter(org_id, {"provider": "counting", "api_key": API_KEY, **config})


async def test_a_rate_is_reused_until_the_ttl_and_stays_a_decimal(provider, clock):
    first = await _adapter().get_rate("eur", "usd")
    provider.rate = Decimal("1.20000000")
    clock.advance(settings.fx_display_cache_ttl_seconds - 1)
    reader = _adapter()
    again = await reader.get_rate("EUR", "USD")

    assert provider.calls == [("EUR", "USD", None)]
    assert again == first
    assert type(again.rate) is Decimal
    (used,) = reader.rates_used
    assert (used.rate.as_of, used.stale) == (AS_OF, False)

    clock.advance(1)
    assert (await _adapter().get_rate("EUR", "USD")).rate == Decimal("1.20000000")
    assert len(provider.calls) == 2


async def test_concurrent_reads_make_one_call_per_rate(provider):
    provider.gate = asyncio.Event()
    reads = [
        asyncio.create_task(_adapter().get_rate(source, "USD"))
        for source in ("EUR", "GBP")
        for _ in range(20)
    ]
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    provider.gate.set()
    await asyncio.gather(*reads)

    assert sorted(provider.calls) == [("EUR", "USD", None), ("GBP", "USD", None)]


async def test_a_reader_who_leaves_does_not_cancel_the_others_call(provider):
    provider.gate = asyncio.Event()
    leaver = asyncio.create_task(_adapter().get_rate("EUR", "USD"))
    await asyncio.sleep(0)
    stayer = asyncio.create_task(_adapter().get_rate("EUR", "USD"))
    await asyncio.sleep(0)
    leaver.cancel()
    with pytest.raises(asyncio.CancelledError):
        await leaver
    provider.gate.set()

    assert (await stayer).rate == provider.rate
    assert len(provider.calls) == 1


async def test_the_key_separates_workspace_configuration_pair_and_day(provider):
    day = date(2026, 7, 1)
    await _adapter().get_rate("EUR", "USD")
    await _adapter(OTHER_ORG).get_rate("EUR", "USD")  # same credential, another workspace
    await _adapter(api_key="rotated").get_rate("EUR", "USD")
    await _adapter(plan="paid").get_rate("EUR", "USD")
    await _adapter().get_rate("USD", "EUR")
    await _adapter().get_rate_on("EUR", "USD", day)
    await _adapter().get_rate_on("EUR", "USD", day + timedelta(days=1))
    assert len(provider.calls) == 7

    await _adapter().get_rate_on("EUR", "USD", day)
    assert len(provider.calls) == 7


async def test_the_credential_is_in_no_key_and_no_log(provider, clock, caplog):
    caplog.set_level(logging.DEBUG)
    await _adapter().get_rate("EUR", "USD")
    clock.advance(settings.fx_display_cache_ttl_seconds)
    provider.error = _status_error(503)
    await _adapter().get_rate("EUR", "USD")

    assert "last good EUR->USD rate" in caplog.text
    assert API_KEY not in caplog.text
    assert API_KEY not in repr(display_cache._entries)


async def test_a_failure_nobody_waits_for_is_not_logged_with_the_key(provider):
    provider.gate = asyncio.Event()
    provider.error = _status_error(503)
    reader = asyncio.create_task(_adapter().get_rate("EUR", "USD"))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    (task,) = display_cache._in_flight.values()
    reader.cancel()
    with pytest.raises(asyncio.CancelledError):
        await reader
    reported: list[dict] = []
    asyncio.get_running_loop().set_exception_handler(lambda _loop, ctx: reported.append(ctx))
    provider.gate.set()
    await asyncio.wait([task])
    await asyncio.sleep(0)
    assert display_cache._in_flight == {}

    # asyncio reports an unseen failure when the task is collected.
    del task
    gc.collect()
    assert reported == []


@pytest.mark.parametrize(
    "outage",
    [
        httpx.ConnectError("down"),
        httpx.ReadTimeout("slow"),
        TimeoutError(),
        _status_error(503),
        _status_error(429),
    ],
    ids=["connect", "timeout", "os-timeout", "503", "429"],
)
async def test_an_outage_shows_the_last_good_rate_only_inside_the_window(provider, clock, outage):
    good = await _adapter().get_rate("EUR", "USD")
    provider.error = outage
    clock.advance(settings.fx_display_cache_max_stale_seconds - 1)
    reader = _adapter()
    assert await reader.get_rate("EUR", "USD") == good
    (used,) = reader.rates_used
    assert (used.rate.as_of, used.stale) == (AS_OF, True)

    # The failed refresh did not extend the window.
    clock.advance(1)
    late = _adapter()
    with pytest.raises(type(outage)):
        await late.get_rate("EUR", "USD")
    assert late.rates_used == []


async def test_an_outage_is_retried_at_intervals_and_ends_with_a_fresh_rate(provider, clock):
    await _adapter().get_rate("EUR", "USD")
    clock.advance(settings.fx_display_cache_ttl_seconds)
    provider.error = httpx.ConnectError("down")
    for _ in range(5):
        await _adapter().get_rate("EUR", "USD")
    assert len(provider.calls) == 2

    provider.error = None
    provider.rate = Decimal("1.30000000")
    clock.advance(display_cache.OUTAGE_RETRY_SECONDS)
    reader = _adapter()
    assert (await reader.get_rate("EUR", "USD")).rate == Decimal("1.30000000")
    assert reader.rates_used[0].stale is False


@pytest.mark.parametrize(
    "refusal",
    [_status_error(401), LookupError("no such currency"), RuntimeError("no rates returned")],
    ids=["401", "unknown-currency", "bad-body"],
)
async def test_an_answer_of_no_is_never_hidden_by_an_old_rate(provider, clock, refusal):
    await _adapter().get_rate("EUR", "USD")
    clock.advance(settings.fx_display_cache_ttl_seconds)
    provider.error = refusal
    with pytest.raises(type(refusal)):
        await _adapter().get_rate("EUR", "USD")


async def test_a_failure_with_nothing_held_is_raised_and_not_remembered(provider):
    provider.error = httpx.ConnectError("down")
    with pytest.raises(httpx.ConnectError):
        await _adapter().get_rate("EUR", "USD")
    provider.error = None
    assert (await _adapter().get_rate("EUR", "USD")).rate == provider.rate


@pytest.mark.parametrize("bad", ["0", "-1", "NaN"])
async def test_an_unusable_rate_is_neither_kept_nor_listed(provider, bad):
    provider.rate = Decimal(bad)
    reader = _adapter()
    await reader.get_rate("EUR", "USD")  # handed on: the caller's own check refuses it
    await reader.get_rate("EUR", "USD")
    assert len(provider.calls) == 2
    assert reader.rates_used == []


async def test_a_zero_ttl_turns_the_cache_off(provider, monkeypatch):
    monkeypatch.setattr(settings, "fx_display_cache_ttl_seconds", 0)
    await _adapter().get_rate("EUR", "USD")
    reader = _adapter()
    await reader.get_rate("EUR", "USD")
    assert len(provider.calls) == 2
    assert reader.rates_used[0].rate.as_of == AS_OF
    provider.error = httpx.ConnectError("down")
    with pytest.raises(httpx.ConnectError):
        await _adapter().get_rate("EUR", "USD")


async def test_the_cache_is_bounded_and_drops_the_least_recently_used(provider, monkeypatch):
    monkeypatch.setattr(display_cache, "MAX_ENTRIES", 2)
    for source in ("EUR", "GBP", "EUR", "CHF"):
        await _adapter().get_rate(source, "USD")
    assert [k.source for k in display_cache._entries] == ["EUR", "CHF"]


def test_another_event_loop_is_never_handed_this_ones_call(provider):
    async def abandon():
        provider.gate = asyncio.Event()
        reader = asyncio.create_task(_adapter().get_rate("EUR", "USD"))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        reader.cancel()

    async def read():
        provider.gate = None
        return await _adapter().get_rate("EUR", "USD")

    first = asyncio.new_event_loop()
    try:
        first.run_until_complete(abandon())
        assert asyncio.run(read()).rate == provider.rate
    finally:
        left = asyncio.all_tasks(first)
        for task in left:
            task.cancel()
        first.run_until_complete(asyncio.gather(*left, return_exceptions=True))
        first.close()


def test_an_unknown_provider_is_refused_as_before():
    with pytest.raises(UnknownFxProviderError):
        get_display_fx_adapter(ORG, {"provider": "nope"})


# --- who may use which door -------------------------------------------------

#: Locks, stores or acts on the rate, so it asks the provider every time.
LIVE_CALLERS = {
    "api/payments.py::_execute_single_payment",  # locks the rate a payment goes out at
    "api/expenses.py::_fx_adapter_for",  # locks an expense line, and the report total the CFO gate reads
    "services/invoice_warnings.py::_refresh_reporting_amount",  # stores Invoice.reporting_amount
    "services/payment_usd_figure.py::dated_usd_rate",  # decides whether a figure needs a confirmation; audited
}
#: Shows a figure and stores nothing.
DISPLAY_CALLERS = {
    "api/analytics.py::get_cfo_analytics",
    "api/vendor_statement_recon.py::close_readiness::threshold_for",
}


def test_every_caller_of_an_fx_adapter_is_classified():
    app = Path(__file__).resolve().parents[1] / "app"
    found: dict[str, set[str]] = {"get_fx_adapter": set(), "get_display_fx_adapter": set()}

    def visit(node: ast.AST, where: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                visit(child, f"{where}::{child.name}")
                continue
            name = getattr(child, "id", None) or getattr(child, "attr", None)
            if name in found:
                found[name].add(where)
            visit(child, where)

    for source_file in app.rglob("*.py"):
        relative = source_file.relative_to(app).as_posix()
        if not relative.startswith("services/fx_adapters/"):
            visit(ast.parse(source_file.read_text()), relative)
    assert found == {"get_fx_adapter": LIVE_CALLERS, "get_display_fx_adapter": DISPLAY_CALLERS}, (
        "A rate that is locked, stored or acted on uses get_fx_adapter; one that is only "
        "shown may use get_display_fx_adapter (decisions §920). Classify the caller here."
    )


# --- the two reads ----------------------------------------------------------


def _use_counting_provider(monkeypatch) -> None:
    """Both reads take their FX config from the counting provider."""
    from app.api import vendor_statement_recon
    from app.services import provider_credentials

    async def config(*_a, **_k):
        return {"provider": "counting", "api_key": API_KEY}

    monkeypatch.setattr(vendor_statement_recon, "org_adapter_config", config)
    # The dashboard imports it inside the handler.
    monkeypatch.setattr(provider_credentials, "org_adapter_config", config)


async def test_close_readiness_reuses_the_rate_and_rides_out_an_outage(
    realdb, monkeypatch, provider, clock
):
    _use_counting_provider(monkeypatch)
    provider.rate = Decimal("0.90000000")
    url = "/api/vendor-statements/close-readiness?materiality=1000"
    async with realdb.sessionmaker("a")() as s:
        entity_id = (await s.execute(select(Entity.id).where(Entity.is_default))).scalar_one()
        vendor = Vendor(
            organization_id=realdb.info("a").org_id, name="Euro Co", entity_id=entity_id
        )
        s.add(vendor)
        await s.commit()
        vendor_id = str(vendor.id)

    async with realdb.client(key="a", role="ap_manager") as c:
        created = await c.post(
            "/api/vendor-statements",
            json={
                "vendor_id": vendor_id,
                "statement_date": "2026-12-01",
                "currency": "EUR",
                "lines": [{"invoice_number": "EU-1", "amount": "899.00"}],
            },
        )
        assert created.status_code == 201, created.text
        fresh = (await c.get(url)).json()
        await c.get(url)
        assert provider.calls == [("USD", "EUR", None)]

        provider.error = httpx.ConnectError("down")
        clock.advance(settings.fx_display_cache_ttl_seconds)
        held = (await c.get(url)).json()
        clock.advance(settings.fx_display_cache_max_stale_seconds)
        gone = (await c.get(url)).json()

    # EUR 899 is under the converted EUR 900, so no vendor row carries the
    # rate: the response does.
    assert fresh["is_close_ready"] is True
    (rate,) = fresh["fx_rates"]
    assert (rate["source_currency"], rate["target_currency"]) == ("USD", "EUR")
    assert isinstance(rate["rate"], str)
    assert Decimal(rate["rate"]) == Decimal("0.9")
    assert datetime.fromisoformat(rate["as_of"]) == AS_OF
    assert rate["stale"] is False

    assert held["is_close_ready"] is True
    assert held["fx_rates"] == [{**rate, "stale": True}]

    assert gone["is_close_ready"] is False
    assert gone["unconverted_count"] == 1
    assert gone["fx_rates"] == []


async def test_the_cfo_dashboard_reuses_the_rate_and_states_its_age(
    realdb, monkeypatch, provider, clock
):
    _use_counting_provider(monkeypatch)
    async with realdb.sessionmaker("a")() as s:
        s.add(
            Invoice(
                organization_id=realdb.info("a").org_id,
                invoice_number="FXC-1",
                vendor_name="Euro Co",
                amount=Decimal("100.00"),
                currency="EUR",
                reporting_amount=Decimal("105.00"),
                reporting_currency="USD",
                reporting_fx_rate=Decimal("1.05"),
                reporting_source_currency="EUR",
                status=InvoiceStatus.approved,
                invoice_date=date(2026, 12, 1),
            )
        )
        await s.commit()

    async with realdb.client(key="a", role="cfo") as c:
        first = (await c.get("/api/analytics/cfo")).json()["unrealized_fx"]
        await c.get("/api/analytics/cfo")
        assert provider.calls == [("EUR", "USD", None)]
        provider.error = httpx.ConnectError("down")
        clock.advance(settings.fx_display_cache_ttl_seconds)
        held = (await c.get("/api/analytics/cfo")).json()["unrealized_fx"]
        clock.advance(settings.fx_display_cache_max_stale_seconds)
        gone = (await c.get("/api/analytics/cfo")).json()["unrealized_fx"]

    assert first["available"] is True
    assert Decimal(first["total_unrealized_gain_loss"]) == Decimal("-5.00")
    assert first["fx_rates"] == [
        {
            "source_currency": "EUR",
            "target_currency": "USD",
            "rate": "1.10000000",
            "as_of": AS_OF.isoformat(),
            "stale": False,
        }
    ]
    assert held == {**first, "fx_rates": [{**first["fx_rates"][0], "stale": True}]}
    assert gone["available"] is False
    assert gone["fx_rates"] == []
