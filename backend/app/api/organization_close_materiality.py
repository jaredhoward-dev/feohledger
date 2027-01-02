"""The audited writer of the vendor close-readiness threshold (decisions §919).

`settings.close_readiness` holds the workspace's own materiality figure for
`GET /api/vendor-statements/close-readiness` as `{"materiality": "1500.00",
"currency": "USD"}`: exact decimal text, and the currency it was set in. It is
always set in the reporting currency of the moment. If the reporting currency
changes later the figure stays an amount of the stored currency and is
converted like any other threshold; the number is never re-read in the new
currency (`services/statement_close_materiality.resolve_materiality`).

Admin only, written under the organization row lock and recorded FIRST: an
audit row that cannot be written is a 503 with nothing saved
(`record_auth_audit_or_raise`, the decisions §502 rule). The generic
`PATCH /api/organization` refuses a change to the block
(`guard_close_materiality`).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.api.deps import ROLE_ADMIN, require_roles
from app.api.openapi_refusals import refusal_responses
from app.api.organization_controls import AUDIT_UNWRITABLE_DETAIL
from app.api.refusals import coded_refusal
from app.config import settings
from app.database import get_control_db
from app.models.organization import Organization
from app.models.user import User
from app.schemas.currency import CurrencyCode
from app.schemas.money import OptionalExactMoneyInput, json_money_string
from app.services.audit_dispatch import record_auth_audit_or_raise
from app.services.currency_conversion import resolve_reporting_currency
from app.services.statement_close_materiality import (
    SETTINGS_BLOCK,
    stored_materiality,
)
from app.tenant import get_tenant, lock_organization
from app.utils.minor_units import money_scale, quantize_money

router = APIRouter(prefix="/organization", tags=["organization"])

CLOSE_MATERIALITY_PATH = "/api/organization/close-materiality"
AUDIT_ACTION = "organization.close_materiality_updated"

#: More decimal places than the reporting currency has (¥1,000.50). `params`:
#: `currency`, `places`.
CLOSE_MATERIALITY_PLACES = "close_materiality_places"
#: The figure was typed for a currency that is no longer the reporting
#: currency (or the reporting currency is malformed): nothing is saved.
#: `params`: `currency` (sent), `reporting_currency` (now; `""` if malformed).
CLOSE_MATERIALITY_CURRENCY_CHANGED = "close_materiality_currency_changed"
#: `PATCH /api/organization` naming the block with a different value.
CLOSE_MATERIALITY_OWNED = "close_materiality_owned"


class CloseMaterialityBody(BaseModel):
    """`materiality`: zero or more, as an exact decimal string; `null` clears
    it, so the platform default applies. `currency`: the reporting currency the
    figure was entered in, required with a figure. It is checked, never
    adopted: a save based on a stale page is refused, not relabelled."""

    model_config = ConfigDict(extra="forbid")

    materiality: OptionalExactMoneyInput = Field(ge=0, max_digits=18, decimal_places=3)
    currency: CurrencyCode | None = None

    @model_validator(mode="after")
    def _figure_names_its_currency(self):
        if self.materiality is not None and self.currency is None:
            raise ValueError("currency is required with a materiality figure")
        return self


class CloseMaterialityOut(BaseModel):
    """Amounts are exact decimal strings. `materiality` / `currency` are `null`
    when the platform default applies; `currency` differs from
    `reporting_currency` when that changed after the figure was set."""

    materiality: str | None
    currency: str | None
    reporting_currency: str
    platform_default: str


def _out(org_settings: dict | None) -> CloseMaterialityOut:
    amount, currency = stored_materiality(org_settings) or (None, None)
    return CloseMaterialityOut(
        materiality=json_money_string(amount),
        currency=currency,
        reporting_currency=resolve_reporting_currency(org_settings),
        platform_default=json_money_string(settings.statement_recon_materiality_default),
    )


def _validated(body: CloseMaterialityBody, org_settings: dict | None) -> dict | None:
    """The block to store, judged against the locked row's reporting currency."""
    if body.materiality is None:
        return None
    reporting = resolve_reporting_currency(org_settings)
    if body.currency != reporting:
        raise HTTPException(
            status_code=409,
            detail=coded_refusal(
                CLOSE_MATERIALITY_CURRENCY_CHANGED,
                f"The figure was entered in {body.currency}, which is not the "
                "workspace's reporting currency. Reload and enter it again.",
                currency=body.currency,
                reporting_currency=reporting,
            ),
        )
    exact = quantize_money(body.materiality, reporting)
    if exact != body.materiality:
        places = money_scale(reporting)
        raise HTTPException(
            status_code=422,
            detail=coded_refusal(
                CLOSE_MATERIALITY_PLACES,
                f"An amount in {reporting} has at most {places} decimal places.",
                currency=reporting,
                places=places,
            ),
        )
    return {"materiality": json_money_string(exact), "currency": reporting}


def guard_close_materiality(incoming: dict, stored: dict | None) -> None:
    """Keep the generic `PATCH /api/organization` from being a second,
    unaudited writer: an echoed block is dropped from the save (the stored one
    stands), a different one is the coded 422. Mutates `incoming`."""
    if SETTINGS_BLOCK not in incoming:
        return
    if incoming[SETTINGS_BLOCK] != (stored or {}).get(SETTINGS_BLOCK):
        raise HTTPException(
            status_code=422,
            detail=coded_refusal(
                CLOSE_MATERIALITY_OWNED,
                f"{SETTINGS_BLOCK} is changed through {CLOSE_MATERIALITY_PATH}, which "
                "audits the change; leave it out of this save.",
                path=CLOSE_MATERIALITY_PATH,
            ),
        )
    del incoming[SETTINGS_BLOCK]


@router.get("/close-materiality", response_model=CloseMaterialityOut)
async def get_close_materiality(
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
):
    """The workspace's own close-readiness threshold, the reporting currency a
    new one would be set in, and the platform default. Admin only."""
    return _out(org.settings)


@router.put(
    "/close-materiality",
    response_model=CloseMaterialityOut,
    responses=refusal_responses(
        {409: "The reporting currency has changed since the figure was entered."}
    ),
)
async def put_close_materiality(
    body: CloseMaterialityBody,
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    db: AsyncSession = Depends(get_control_db),
):
    """Set the workspace's close-readiness threshold, or clear it with `null`.
    Admin only; audited (`organization.close_materiality_updated`, old and new
    figure with their currencies). A save that changes nothing writes nothing.
    Applies from the next close-readiness read."""
    org = await lock_organization(db, org)
    new = _validated(body, org.settings)
    old = (org.settings or {}).get(SETTINGS_BLOCK)
    if new == old:
        return _out(org.settings)
    try:
        await record_auth_audit_or_raise(
            organization_id=org.id,
            actor_id=user.id,
            action=AUDIT_ACTION,
            entity_type="organization",
            entity_id=org.id,
            details={"setting": SETTINGS_BLOCK, "old": old, "new": new},
        )
    except Exception:
        await db.rollback()
        raise HTTPException(status_code=503, detail=AUDIT_UNWRITABLE_DETAIL) from None
    existing = dict(org.settings or {})
    if new is None:
        existing.pop(SETTINGS_BLOCK, None)
    else:
        existing[SETTINGS_BLOCK] = new
    org.settings = existing
    flag_modified(org, "settings")
    await db.commit()
    return _out(org.settings)
