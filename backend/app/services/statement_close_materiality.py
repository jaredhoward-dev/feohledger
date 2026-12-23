"""The vendor close-readiness threshold in a statement run's own currency.

The threshold is one amount of the organisation's reporting currency; each
vendor's latest statement run is in the supplier's currency. This module states
the first in the second through ``currency_conversion.convert_amount``, the
reporting-currency path, so the reconciliation engine
(``services/vendor_statement_recon``) stays pure and free of the FX stack
(decisions §900).
"""

from __future__ import annotations

import logging
from decimal import Decimal

from app.services.currency_conversion import convert_amount
from app.services.fx_adapters import FXAdapter

logger = logging.getLogger(__name__)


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
    compared across currencies (decisions §900).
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
