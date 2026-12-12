"""The audited writer of the three billing-drift thresholds (decisions §804).

`settings.enrichment` holds the vendor billing-drift thresholds
(`new_charge_min_prior_invoices`, `charge_match_similarity`,
`fee_increase_tolerance_pct`; `services/billing_drift`) beside other keys:
the price-variance knobs and the enrichment provider and host. The only writer
of the thresholds used to be the generic `PATCH /api/organization`, which
replaces a top-level block whole and writes no audit row, so the Fraud
Detection panel had to send the whole stored block back with its three keys
changed. A save that landed between the panel's re-read and its PATCH was lost
(decisions §798).

Here the three keys are written on their own: admin-only, each validated
against `billing_drift.BILLING_DRIFT_THRESHOLD_BOUNDS`, merged into the block
under the organization row lock (every other key of the block is the one
stored at the moment of the write, never a copy the client read earlier), and
recorded FIRST: an audit row that cannot be written is a 503 with nothing saved
(`record_auth_audit_or_raise`, the decisions §502 rule). The generic PATCH
carries the stored thresholds across an `enrichment` save that leaves them out
and refuses a different value (`guard_billing_drift_thresholds`), so this is
the one way to change them.

None of the three is an amount (a count, a `difflib` ratio, a percent), so
nothing here carries a currency.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, StrictFloat, StrictInt, StrictStr
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.api.deps import ROLE_ADMIN, require_roles
from app.api.organization_controls import AUDIT_UNWRITABLE_DETAIL
from app.api.refusals import coded_refusal
from app.database import get_control_db
from app.models.organization import Organization
from app.models.user import User
from app.services.audit_dispatch import record_auth_audit_or_raise
from app.services.billing_drift import (
    BILLING_DRIFT_THRESHOLD_BOUNDS,
    billing_drift_threshold_problem,
)
from app.tenant import get_tenant, lock_organization

router = APIRouter(prefix="/organization", tags=["organization"])

BLOCK = "enrichment"
THRESHOLD_KEYS: tuple[str, ...] = tuple(BILLING_DRIFT_THRESHOLD_BOUNDS)
THRESHOLDS_PATH = "/api/organization/billing-drift-thresholds"
AUDIT_ACTION = "organization.billing_drift_thresholds_updated"

#: A threshold outside its range (decisions §798). `params.field` names the
#: key, so the Fraud Detection panel marks that field.
BILLING_DRIFT_THRESHOLD_INVALID = "billing_drift_threshold_invalid"
#: `PATCH /api/organization` naming a threshold with a value other than the
#: stored one, or clearing a block that holds one (decisions §804).
#: `params.path` is this router's path.
BILLING_DRIFT_THRESHOLD_OWNED = "billing_drift_threshold_owned"

ThresholdValue = StrictInt | StrictFloat | StrictStr | None


class BillingDriftThresholdsBody(BaseModel):
    """The thresholds to change. A key left out is left as stored, so a client
    sends only what its user changed and never writes back a value it read
    before another admin's save; `null` clears the override (the engine's
    default applies, and a later change to that default reaches this tenant).
    An unknown key is refused."""

    model_config = ConfigDict(extra="forbid")

    new_charge_min_prior_invoices: ThresholdValue = None
    charge_match_similarity: ThresholdValue = None
    fee_increase_tolerance_pct: ThresholdValue = None


class BillingDriftThresholdsOut(BaseModel):
    """Each stored override as stored, `null` where the default applies. A
    value stored before the save-side range existed is returned as it is: the
    engine's reader still applies it (`billing_drift_settings`, §798)."""

    new_charge_min_prior_invoices: StrictInt | StrictFloat | StrictStr | None
    charge_match_similarity: StrictInt | StrictFloat | StrictStr | None
    fee_increase_tolerance_pct: StrictInt | StrictFloat | StrictStr | None


def _block(org_settings: dict | None) -> dict:
    block = (org_settings or {}).get(BLOCK)
    return block if isinstance(block, dict) else {}


def _stored(org_settings: dict | None) -> dict:
    """The three overrides, a non-scalar stored value read as none (the
    engine's reader cannot apply one either)."""
    block = _block(org_settings)
    out: dict = {}
    for key in THRESHOLD_KEYS:
        value = block.get(key)
        ok = isinstance(value, int | float | str) and not isinstance(value, bool)
        out[key] = value if ok else None
    return out


def _same(a: object, b: object) -> bool:
    """Equal as stored values: numbers by value (a stored `8` is the `8.0` a
    save writes), but a stored `"6"` is not `6`, and `True` is not `1` (bool
    is an int subclass)."""

    def kind(v: object) -> str:
        if isinstance(v, bool):
            return "bool"
        return "number" if isinstance(v, int | float) else type(v).__name__

    return kind(a) == kind(b) and a == b


def _validated(body: BillingDriftThresholdsBody) -> dict:
    """The keys the body names, as they will be stored (a count an int, a ratio
    or percent a JSON number), or the coded 422 naming the first refused one."""
    values = body.model_dump(include=body.model_fields_set)
    problem = billing_drift_threshold_problem(values)
    if problem is not None:
        field, low, high = problem
        raise HTTPException(
            status_code=422,
            detail=coded_refusal(
                BILLING_DRIFT_THRESHOLD_INVALID,
                f"enrichment.{field} must be a number from {low} to {high}.",
                field=field,
                min=float(low),
                max=float(high),
            ),
        )
    return values


async def _write(db: AsyncSession, org: Organization, user: User, new: dict) -> Organization:
    """Under the org row lock: compare the keys the save names with the stored
    ones, and when any differs write the audit row FIRST (only the changed
    keys, old and new), then merge just those keys into the block as it stands
    now. A save that changes nothing writes nothing."""
    org = await lock_organization(db, org)
    block = dict(_block(org.settings))
    # A stored `null` is no override, the same as an absent key.
    changed = [
        key
        for key in THRESHOLD_KEYS
        if key in new
        and (
            block.get(key) is not None if new[key] is None else not _same(block.get(key), new[key])
        )
    ]
    if not changed:
        return org
    try:
        await record_auth_audit_or_raise(
            organization_id=org.id,
            actor_id=user.id,
            action=AUDIT_ACTION,
            entity_type="organization",
            entity_id=org.id,
            details={
                "setting": BLOCK,
                "changed": changed,
                "old": {key: block.get(key) for key in changed},
                "new": {key: new[key] for key in changed},
            },
        )
    except Exception:
        await db.rollback()
        raise HTTPException(status_code=503, detail=AUDIT_UNWRITABLE_DETAIL) from None
    for key in changed:
        if new[key] is None:
            block.pop(key, None)
        else:
            block[key] = new[key]
    existing = dict(org.settings or {})
    existing[BLOCK] = block
    org.settings = existing
    flag_modified(org, "settings")
    await db.commit()
    return org


def _owned_refusal(field: str | None) -> HTTPException:
    where = f"enrichment.{field}" if field else "The billing-drift thresholds"
    return HTTPException(
        status_code=422,
        detail=coded_refusal(
            BILLING_DRIFT_THRESHOLD_OWNED,
            f"{where} is changed through {THRESHOLDS_PATH}, which audits the change; "
            "leave it out of this save.",
            field=field,
            path=THRESHOLDS_PATH,
        ),
    )


def guard_billing_drift_thresholds(incoming: dict, stored: dict | None) -> None:
    """Keep the generic `PATCH /api/organization` from being a second,
    unaudited writer of the thresholds. It replaces `enrichment` whole, so:

    * an `enrichment` block that leaves a threshold out gets the stored value
      carried across (a provider or price-variance save never drops one);
    * a named threshold must equal the stored value (absent reads as `null`),
      and the stored value is what is kept; a different one is the coded 422
      `billing_drift_threshold_owned` naming the field and this router;
    * a non-object block (`null` clears it) is refused only when it would drop
      a stored threshold.

    Mutates `incoming` in place."""
    if BLOCK not in incoming:
        return
    stored_block = _block(stored)
    held = {key: stored_block[key] for key in THRESHOLD_KEYS if key in stored_block}
    new_block = incoming[BLOCK]
    if not isinstance(new_block, dict):
        if any(value is not None for value in held.values()):
            raise _owned_refusal(None)
        return
    for key in THRESHOLD_KEYS:
        if key not in new_block:
            continue
        sent, kept = new_block[key], held.get(key)
        # Loose equality so an echoed `6.0` matches a stored `6`, but never a
        # bool for a number.
        if isinstance(sent, bool) != isinstance(kept, bool) or sent != kept:
            raise _owned_refusal(key)
    incoming[BLOCK] = {
        **{k: v for k, v in new_block.items() if k not in THRESHOLD_KEYS},
        **held,
    }


@router.get("/billing-drift-thresholds", response_model=BillingDriftThresholdsOut)
async def get_billing_drift_thresholds(
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
):
    """The stored overrides (`null` = the default applies). Defaults and ranges
    are `GET …/billing-drift-thresholds/defaults`."""
    return BillingDriftThresholdsOut(**_stored(org.settings))


@router.patch("/billing-drift-thresholds", response_model=BillingDriftThresholdsOut)
async def patch_billing_drift_thresholds(
    body: BillingDriftThresholdsBody,
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    db: AsyncSession = Depends(get_control_db),
):
    """Set the thresholds the body names; the others are left as stored. Admin
    only, like the defaults route (§502: every `/organization` writer is
    admin-only); audited
    (`organization.billing_drift_thresholds_updated`, the changed keys with old
    and new values). The rest of `settings.enrichment` is left as stored.
    Takes effect on each invoice's next warning refresh."""
    new = _validated(body)
    org = await _write(db, org, user, new)
    return BillingDriftThresholdsOut(**_stored(org.settings))
