"""The vendor close-readiness threshold: which figure applies, and what it is
in a statement run's own currency.

Which figure (:func:`resolve_materiality`, decisions §919): the call's
``?materiality=``, else the workspace's own (``settings.close_readiness``,
written only by ``api/organization_close_materiality``), else the platform
default. The workspace's figure is stored with the currency it was set in and
stays an amount of that currency: a later change of reporting currency never
re-reads the number in the new one.

What it is in the run's currency: the threshold is one amount in one currency;
each vendor's latest statement run is in the supplier's currency. This module
states the first in the second through ``currency_conversion.convert_amount``, the
reporting-currency path, so the reconciliation engine
(``services/vendor_statement_recon``) stays pure and free of the FX stack
(decisions §899).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Literal

from app.config import settings
from app.services.currency_conversion import convert_amount, resolve_reporting_currency
from app.services.fx_adapters import FXAdapter
from app.utils.currency_code import iso_currency_or_none

logger = logging.getLogger(__name__)

#: The `Organization.settings` block holding the workspace's own figure:
#: ``{"materiality": "1500.00", "currency": "USD"}``.
SETTINGS_BLOCK = "close_readiness"

MaterialitySource = Literal["request", "workspace", "platform_default"]


@dataclass(frozen=True)
class Materiality:
    """The threshold in force: an amount of ``currency``, and where it came
    from. ``currency`` is ``""`` when nothing can be judged against it."""

    amount: Decimal
    currency: str
    source: MaterialitySource


def has_stored_materiality(org_settings: dict | None) -> bool:
    return isinstance(org_settings, dict) and org_settings.get(SETTINGS_BLOCK) is not None


def stored_materiality(org_settings: dict | None) -> tuple[Decimal, str] | None:
    """The workspace's own figure and the currency it was set in; ``None`` when
    there is none, or when what is stored cannot be read as one."""
    block = org_settings.get(SETTINGS_BLOCK) if isinstance(org_settings, dict) else None
    if not isinstance(block, dict):
        return None
    raw, currency = block.get("materiality"), iso_currency_or_none(block.get("currency"))
    if not isinstance(raw, str) or currency is None:
        return None
    try:
        amount = Decimal(raw)
    except InvalidOperation:
        return None
    return (amount, currency) if amount.is_finite() and amount >= 0 else None


def resolve_materiality(org_settings: dict | None, override: Decimal | None) -> Materiality:
    """The close-readiness threshold in force (decisions §919).

    ``override`` (the call's ``?materiality=``) and the platform default are
    amounts of the reporting currency. The workspace's figure is an amount of
    the currency stored with it. A stored block that cannot be read is not
    treated as absent, which could loosen the gate to the default unnoticed:
    it yields no currency, so every open balance blocks.
    """
    if override is not None:
        return Materiality(override, resolve_reporting_currency(org_settings), "request")
    if has_stored_materiality(org_settings):
        stored = stored_materiality(org_settings)
        if stored is None:
            logger.warning("close-readiness: the stored workspace threshold is unreadable")
            return Materiality(Decimal("0"), "", "workspace")
        return Materiality(*stored, "workspace")
    return Materiality(
        settings.statement_recon_materiality_default,
        resolve_reporting_currency(org_settings),
        "platform_default",
    )


async def materiality_in_run_currency(
    threshold: Decimal,
    *,
    threshold_currency: str,
    run_currency: str,
    fx_adapter: FXAdapter | None,
) -> Decimal | None:
    """The close-readiness threshold, stated in ``threshold_currency``, as an
    amount of ``run_currency``; ``None`` when it cannot be expressed there.

    A run in the threshold's own currency is measured against the figure as
    given, with no rate. Any other goes through
    ``currency_conversion.convert_amount`` (the reporting-currency path), which
    rounds half-up to ``run_currency``'s minor unit: whole yen, three places
    for a dinar. ``None`` covers every way a rate can be missing: no usable
    provider, a currency the provider does not quote, a provider error, a
    non-positive rate, a blank or malformed threshold currency. The caller
    treats ``None`` as "not judged" and blocks; the bare figure is never
    compared across currencies (decisions §899).
    """
    if not threshold_currency or not run_currency:
        return None
    if run_currency == threshold_currency:
        return threshold
    try:
        converted = await convert_amount(
            amount=threshold,
            source_currency=threshold_currency,
            reporting_currency=run_currency,
            fx_adapter=fx_adapter,
        )
    except Exception:  # noqa: BLE001 - any provider failure means "no rate"
        logger.warning("close-readiness: no FX rate for a statement run's currency")
        return None
    return converted.amount
