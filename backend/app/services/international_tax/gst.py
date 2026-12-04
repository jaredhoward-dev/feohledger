"""GST computation — Australia, India, Canada (and other GST jurisdictions).

GST mechanics differ by country, so this layer reads the country-rules
engine and applies the right split:

- **Australia (AU)** — single 10% GST.
- **India (IN)** — dual GST. Intra-state supplies split the rate into
  equal CGST + SGST halves; inter-state supplies levy a single IGST at the
  full rate. ``interstate=True`` selects IGST.
- **Canada (CA)** — federal GST (5%) plus an optional provincial component
  (PST, or HST which combines both). The caller passes the province rate
  (percent) when applicable; we keep the federal and provincial figures
  separate so a tax report can break them out.

All amounts are ``Decimal``; tax rounds half-up to the minor unit of the
currency the caller states (``quantize_money``), never the country's currency.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from app.services.international_tax.country_rules import (
    TaxRegime,
    get_country_rule,
)
from app.utils.minor_units import quantize_money


@dataclass(frozen=True)
class GSTComputation:
    """Result of a GST computation.

    ``components`` breaks the total tax into named parts (e.g. ``cgst`` +
    ``sgst`` for India, ``gst`` + ``pst`` for Canada) so a tax report can
    reconcile each line. Every component value is a ``Decimal``.
    """

    country_code: str
    currency: str
    net_amount: Decimal
    gst_rate: Decimal
    gst_amount: Decimal
    gross_amount: Decimal
    components: dict[str, Decimal] = field(default_factory=dict)
    notes: str = ""


def compute_gst(
    *,
    net_amount: Decimal,
    rate: Decimal,
    country: str,
    interstate: bool = False,
    province_rate: Decimal | None = None,
    currency: str,
) -> GSTComputation:
    """Compute GST on a supply for a GST jurisdiction.

    ``rate`` is the percent resolved by the tax-rate adapter for the
    country. ``interstate`` selects IGST vs CGST/SGST for India.
    ``province_rate`` adds a Canadian provincial component on top of federal
    GST. Raises if the country isn't a GST jurisdiction.
    """
    # Round the base ONCE to the currency's minor unit, before any tax maths, so
    # the echoed base and the tax computed on it always agree (the endpoint
    # refuses a base finer than the currency allows; this keeps direct callers
    # consistent too).
    net = quantize_money(Decimal(net_amount), currency)
    rate = Decimal(rate)
    rule = get_country_rule(country)
    if rule.regime != TaxRegime.GST:
        raise ValueError(
            f"{rule.country_code} is not a GST jurisdiction (regime={rule.regime}); "
            "use the VAT path."
        )

    code = rule.country_code
    if code == "IN":
        return _compute_india(net, rate, currency, interstate)
    if code == "CA":
        return _compute_canada(net, rate, currency, province_rate)
    return _compute_single(net, rate, code, currency)


def _compute_single(net: Decimal, rate: Decimal, code: str, currency: str) -> GSTComputation:
    gst = quantize_money(net * rate / Decimal("100"), currency)
    return GSTComputation(
        country_code=code,
        currency=currency,
        net_amount=quantize_money(net, currency),
        gst_rate=rate,
        gst_amount=gst,
        gross_amount=quantize_money(net + gst, currency),
        components={"gst": gst},
        notes=f"Single GST at {rate}%.",
    )


def _compute_india(net: Decimal, rate: Decimal, currency: str, interstate: bool) -> GSTComputation:
    total = quantize_money(net * rate / Decimal("100"), currency)
    if interstate:
        components = {"igst": total}
        notes = f"Inter-state supply: IGST at {rate}%."
    else:
        # CGST + SGST each take half the rate. Compute one half then derive
        # the other as the remainder so the two always sum to `total` even
        # when the half-cent rounds.
        cgst = quantize_money(net * (rate / Decimal("2")) / Decimal("100"), currency)
        sgst = quantize_money(total - cgst, currency)
        components = {"cgst": cgst, "sgst": sgst}
        notes = f"Intra-state supply: CGST + SGST, {rate}% combined."
    return GSTComputation(
        country_code="IN",
        currency=currency,
        net_amount=quantize_money(net, currency),
        gst_rate=rate,
        gst_amount=total,
        gross_amount=quantize_money(net + total, currency),
        components=components,
        notes=notes,
    )


def _compute_canada(
    net: Decimal, federal_rate: Decimal, currency: str, province_rate: Decimal | None
) -> GSTComputation:
    gst = quantize_money(net * federal_rate / Decimal("100"), currency)
    components: dict[str, Decimal] = {"gst": gst}
    total = gst
    notes = f"Federal GST at {federal_rate}%."
    if province_rate is not None:
        prov_rate = Decimal(province_rate)
        pst = quantize_money(net * prov_rate / Decimal("100"), currency)
        components["pst"] = pst
        total = quantize_money(total + pst, currency)
        notes = f"Federal GST {federal_rate}% + provincial {prov_rate}%."
    return GSTComputation(
        country_code="CA",
        currency=currency,
        net_amount=quantize_money(net, currency),
        gst_rate=federal_rate,
        gst_amount=total,
        gross_amount=quantize_money(net + total, currency),
        components=components,
        notes=notes,
    )
