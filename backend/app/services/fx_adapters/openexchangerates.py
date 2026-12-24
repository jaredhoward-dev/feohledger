"""Open Exchange Rates adapter — production FX rate provider.

OXR exposes a JSON endpoint that returns USD-anchored mid rates for
~170 currencies. The free tier covers USD as the base; paid tiers
allow other bases. We treat USD as the pivot regardless to keep the
contract identical between tiers.

API: https://docs.openexchangerates.org/reference/latest-json
     https://docs.openexchangerates.org/reference/historical-json

Auth is via `?app_id=<key>` on every request. There is no rate-limit
header to honor — quota is enforced by the provider as 429s.
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime
from decimal import Decimal

import httpx

from app.services.fx_adapters.base import FXRate, FXRateDateUnavailable, quantize_rate
from app.services.fx_adapters.dispatcher import register_fx_adapter
from app.utils.dates import utc_today

logger = logging.getLogger(__name__)

_BASE_URL = "https://openexchangerates.org/api"


@register_fx_adapter("openexchangerates")
class OpenExchangeRatesAdapter:
    provider_name = "openexchangerates"

    def __init__(self, config: dict | None = None):
        cfg = config or {}
        self.app_id: str = cfg.get("api_key", "")
        self.timeout = float(cfg.get("timeout_seconds", 5.0))

    async def get_rate(self, source: str, target: str) -> FXRate:
        src = source.upper()
        tgt = target.upper()
        if src == tgt:
            return FXRate(
                source=src,
                target=tgt,
                rate=Decimal("1.0000"),
                as_of=datetime.now(UTC),
                provider=self.provider_name,
            )

        if not self.app_id:
            raise RuntimeError("openexchangerates adapter requires `api_key` in fx config")

        # OXR returns USD-base rates by default; we anchor on that and
        # compute the cross rate. `symbols=...` reduces payload size.
        symbols = ",".join({src, tgt})
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.get(
                f"{_BASE_URL}/latest.json",
                params={"app_id": self.app_id, "symbols": symbols, "prettyprint": "false"},
            )
            response.raise_for_status()
            body = response.json()

        as_of_unix = body.get("timestamp")
        as_of = datetime.fromtimestamp(as_of_unix, tz=UTC) if as_of_unix else datetime.now(UTC)
        return self._cross_rate(body, src, tgt, as_of)

    async def get_rate_on(self, source: str, target: str, on: date) -> FXRate:
        """The last rate published on the UTC day `on` (`historical/<day>.json`).

        No `symbols` parameter: on this endpoint the provider documents it as
        paid-plan only, and the whole table is one small response. The
        provider documents today's file as the latest rates and says to ask
        `latest.json` for them, so today does.
        """
        today = utc_today()
        if on > today:
            raise FXRateDateUnavailable(f"No rate is published yet for {on.isoformat()}")
        if on == today:
            return await self.get_rate(source, target)
        if not self.app_id:
            raise RuntimeError("openexchangerates adapter requires `api_key` in fx config")
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.get(
                f"{_BASE_URL}/historical/{on.isoformat()}.json",
                params={"app_id": self.app_id, "prettyprint": "false"},
            )
            response.raise_for_status()
            body = response.json()
        as_of_unix = body.get("timestamp")
        if not as_of_unix:
            # Never assumed to be the day asked for.
            raise FXRateDateUnavailable("openexchangerates did not date its rates")
        as_of = datetime.fromtimestamp(as_of_unix, tz=UTC)
        return self._cross_rate(body, source.upper(), target.upper(), as_of)

    def _cross_rate(self, body: dict, src: str, tgt: str, as_of: datetime) -> FXRate:
        rates: dict[str, float] = body.get("rates") or {}
        usd_to_src = _quantize(rates.get(src))
        usd_to_tgt = _quantize(rates.get(tgt))
        if usd_to_src is None or usd_to_tgt is None:
            raise RuntimeError(f"openexchangerates did not return rates for {src}/{tgt}")

        rate = quantize_rate(usd_to_tgt / usd_to_src)
        return FXRate(
            source=src,
            target=tgt,
            rate=rate,
            as_of=as_of,
            provider=self.provider_name,
        )

    async def test_connection(self) -> bool:
        try:
            # Fetching USD → EUR is the cheapest auth check.
            await self.get_rate("USD", "EUR")
        except Exception:  # noqa: BLE001
            return False
        return True


def _quantize(raw: float | int | None) -> Decimal | None:
    """The provider's USD-based rate as an exact Decimal, unrounded: the cross
    rate is divided out of two of these and rounded once, by `quantize_rate`.
    Rounding each leg first would throw away the significant digits of a
    currency whose USD rate is tiny before the division ever saw them."""
    if raw is None:
        return None
    return Decimal(str(raw))
