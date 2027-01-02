"""Vendor sanctions screening — the shared screening primitive.

`screen_vendor_record` is the single choke point that screens one vendor
against the configured sanctions / PEP provider and records the result. It
is called from four places:

  * vendor create / update (`api/vendors.py`) — `check_type="initial"`,
  * the periodic re-screen sweep (`services/vendor_rescreen.py`) —
    `check_type="periodic"`,
  * an ERP vendor sync, after its commit (the sweep's per-vendor function,
    `vendor_rescreen.screen_one_due_vendor`) — `check_type="initial"`,
  * a manual re-screen (`POST /api/vendors/{id}/screen`) —
    `check_type="manual"`.

(The orchestrator's own pre-payment screen stays in
`services/compliance.check_payment_compliance` with `check_type="pre_payment"`
— it has a different verdict contract, so it is deliberately not routed
through here.)

Every call:

  1. runs the adapter (`call_sanctions_provider`, which touches no session),
  2. appends a `sanctions_checks` row (the immutable screening trail —
     roadmap item "log all checks and results"),
  3. denormalises the outcome onto the `vendors` row
     (`screening_status` / `last_screened_at`), and
  4. on a `match`, sets the hard payment block (`payments_blocked`) so
     `check_payment_compliance` refuses any payment to the vendor before
     it reaches a payment adapter (roadmap item "flag and block payments
     to sanctioned entities"),
  5. writes a PII-free `vendor.screened` audit row, and
  6. when the vendor was merged into another meanwhile, puts an undecided hit's
     hold on that vendor, which has the invoices now
     (`services/merged_vendor_screen`, decisions §988).

It mutates the session (adds the trail row, updates the vendor, writes the
audit row) but does NOT commit — the caller owns the transaction boundary,
mirroring `check_payment_compliance`.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import Row, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.sanctions_check import SanctionsCheck
from app.models.vendor import Vendor
from app.services.audit_dispatch import dispatch_audit
from app.services.merged_vendor_screen import (
    hold_canonical,
    hold_canonical_if_undecided,
    lock_merge_chain,
)
from app.services.provider_credentials import adapter_config, block_settings
from app.services.sanctions_adapters import (
    SanctionsAdapter,
    ScreeningResult,
    UnknownSanctionsProviderError,
    get_sanctions_adapter,
)
from app.services.sanctions_adjudication import (
    SCREENED_INPUTS_KEY,
    check_fingerprint,
    covering_adjudication,
    screened_inputs_hash,
    uncover_for_material_edit,
)
from app.services.sanctions_categories import (
    has_adverse_media,
    merge_categories_into_raw_response,
)
from app.services.screened_vendor import (
    SUPERSEDED_HOLDS,
    SUPERSEDED_IGNORED,
    SUPERSEDED_KEY,
)
from app.services.vendor_card_revocation import VendorCardRevocation, revoke_vendor_cards

logger = logging.getLogger(__name__)

# Adapter `result` → denormalised `vendors.screening_status`.
_STATUS_MAP = {"clear": "clear", "review_required": "review", "match": "match"}


class ScreenNotRecordedError(HTTPException):
    """The provider answered and its answer could not be stored. Never treated
    like a provider that is down: the answer may be a hit, so the request fails
    and nothing it wrote is kept (decisions §988)."""

    def __init__(
        self,
        detail: str = "The sanctions screening result could not be saved, so this was not "
        "completed. Try again.",
    ) -> None:
        super().__init__(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=detail)


@dataclass
class ScreenOutcome:
    """What a single screen produced. `blocked` is True iff this screen
    *newly* set (or kept) the vendor's payment block."""

    result: str  # 'clear' | 'review_required' | 'match'
    screening_status: str  # 'clear' | 'review' | 'match'
    risk_score: Decimal | None
    matched_list: str | None
    provider: str
    blocked: bool
    sanctions_check: SanctionsCheck
    # PII-free taxonomy of WHAT was hit (sanctions / pep / adverse_media /
    # high_risk_country). Defaulted so existing constructions keep working.
    categories: tuple[str, ...] = ()
    # What a `match` did to the vendor's live virtual cards
    # (`vendor_card_revocation.revoke_vendor_cards`). `None` when the screen
    # did not block the vendor.
    card_revocation: VendorCardRevocation | None = None
    # The active false-positive adjudication covering this exact result
    # (decisions §477), or None. A covered result holds nothing.
    adjudication_id: uuid.UUID | None = None
    # The vendor's name, tax id, bank country or owners changed while the
    # provider was called: the result is on the trail, but only a hit was
    # applied, and the vendor is as due as it was (decisions §1012).
    inputs_changed: bool = False

    @property
    def adverse_media(self) -> bool:
        """True when this screen included a negative-news hit."""
        return has_adverse_media(self.categories)


async def _adapter_for(organization_id: uuid.UUID, org_settings: dict | None) -> SanctionsAdapter:
    # The provider's key is sealed (`provider_credentials`, block `sanctions`,
    # decisions §659); the stored block holds configuration only.
    cfg = await adapter_config(
        organization_id, "sanctions", block_settings(org_settings, "sanctions")
    )
    return get_sanctions_adapter(cfg or {})


def set_sanctions_match_block(
    vendor: Vendor, *, matched_list: str | None, provider: str, now: datetime
) -> bool:
    """Set the sticky payment block an uncovered sanctions ``match`` owes.
    True when the vendor was not already blocked."""
    newly_blocked = not vendor.payments_blocked
    vendor.payments_blocked = True
    # No PII: the list NAME only, never match details.
    vendor.payments_blocked_reason = (
        f"sanctions match ({matched_list or 'unspecified list'}) via {provider}"
    )
    vendor.payments_blocked_at = now
    return newly_blocked


async def apply_sanctions_match(
    db: AsyncSession,
    *,
    vendor: Vendor,
    organization_id: uuid.UUID,
    org_settings: dict | None,
    actor_id: uuid.UUID | None,
    matched_list: str | None,
    provider: str,
    trigger: str = "vendor.sanctions_match",
) -> VendorCardRevocation | None:
    """Everything an uncovered ``match`` does to the vendor: the sticky block,
    then the closing of its live cards. Revoking a ``match`` adjudication
    (``sanctions_adjudication.revoke``) calls this, so the end of a clearance
    re-applies exactly what the screen would have."""
    set_sanctions_match_block(
        vendor, matched_list=matched_list, provider=provider, now=datetime.now(UTC)
    )
    return await revoke_vendor_cards(
        db,
        vendor=vendor,
        organization_id=organization_id,
        org_settings=org_settings,
        actor_id=actor_id,
        trigger=trigger,
    )


def _beneficial_owners(vendor: Vendor) -> list[dict] | None:
    blob = vendor.beneficial_owner_data or {}
    owners = blob.get("owners") if isinstance(blob, dict) else None
    return owners if isinstance(owners, list) else None


@dataclass(frozen=True)
class ScreenRequest:
    """What a screen sends the provider, read off the vendor row. Captured as
    plain values so the provider can be called with no session or row lock
    held (the re-screen sweep's two-phase shape)."""

    vendor_name: str
    vendor_country: str | None
    vendor_tax_id: str | None
    beneficial_owners: list[dict] | None


def screen_request(vendor: Vendor | Row) -> ScreenRequest:
    country = (vendor.bank_details or {}).get("country") if vendor.bank_details else None
    return ScreenRequest(
        vendor_name=vendor.name,
        vendor_country=country,
        vendor_tax_id=vendor.tax_id,
        beneficial_owners=_beneficial_owners(vendor),
    )


async def _screened_inputs_changed(
    db: AsyncSession, vendor: Vendor, sent: ScreenRequest | None
) -> bool:
    """Whether the committed vendor (or this transaction's own edit of it) no
    longer has what was sent: ``sent``, or by default what ``vendor``, as loaded
    before the provider was called, says.
    Columns, not the instance, so the session's stale copy is not read back."""
    current = (
        await db.execute(
            select(
                Vendor.name, Vendor.tax_id, Vendor.bank_details, Vendor.beneficial_owner_data
            ).where(Vendor.id == vendor.id)
        )
    ).one()
    return screen_request(current) != (sent or screen_request(vendor))


async def call_sanctions_provider(
    request: ScreenRequest,
    *,
    organization_id: uuid.UUID,
    org_settings: dict | None,
    sanctions_adapter: SanctionsAdapter | None = None,
) -> ScreeningResult:
    """Run the configured provider for ``request``. Touches no session: a
    caller holding a row lock should call this before taking it."""
    adapter: SanctionsAdapter | None = sanctions_adapter
    unknown_provider: str | None = None
    if adapter is None:
        try:
            adapter = await _adapter_for(organization_id, org_settings)
        except UnknownSanctionsProviderError as exc:
            # The org named a provider this deployment has no adapter for. The
            # dispatcher used to substitute `mock`, which clears every name
            # outside its fixture list — so a typo'd provider recorded a
            # `clear` screen for the whole vendor book. Record the screen as
            # `review_required` instead: the vendor lands on the screening
            # review queue (`GET /api/vendors/screening/review-queue`) and its
            # denormalised `screening_status` reads `review`, never `clear`.
            adapter = None
            unknown_provider = exc.provider

    if adapter is None:
        return ScreeningResult(
            # PII-free: the configured provider name is org config, and the
            # error type already length-bounds it. `SanctionsCheck.provider` is
            # String(50), so the sentinel carries the name in `raw_response`
            # rather than in the column.
            provider="unconfigured",
            result="review_required",
            matched_list="provider_not_configured",
            risk_score=None,
            raw_response={"error": "unknown_sanctions_provider", "provider": unknown_provider},
        )
    return await adapter.screen_vendor(
        vendor_name=request.vendor_name,
        vendor_country=request.vendor_country,
        vendor_tax_id=request.vendor_tax_id,
        beneficial_owners=request.beneficial_owners,
    )


async def screen_vendor_record(
    db: AsyncSession,
    *,
    vendor: Vendor,
    organization_id: uuid.UUID,
    org_settings: dict | None,
    check_type: str,
    actor_id: uuid.UUID | None = None,
    correlation_id: uuid.UUID | None = None,
    sanctions_adapter: SanctionsAdapter | None = None,
) -> ScreenOutcome:
    """Screen `vendor`, append a trail row, denormalise + (un)block.

    `sanctions_adapter` is injectable so tests don't monkey-patch the
    dispatcher; production callers leave it None and it is resolved from
    `org_settings.compliance.sanctions`.
    """
    screening = await call_sanctions_provider(
        screen_request(vendor),
        organization_id=organization_id,
        org_settings=org_settings,
        sanctions_adapter=sanctions_adapter,
    )
    return await record_screen(
        db,
        vendor=vendor,
        screening=screening,
        organization_id=organization_id,
        org_settings=org_settings,
        check_type=check_type,
        actor_id=actor_id,
        correlation_id=correlation_id,
    )


async def record_screen(
    db: AsyncSession,
    *,
    vendor: Vendor,
    screening: ScreeningResult,
    organization_id: uuid.UUID,
    org_settings: dict | None,
    check_type: str,
    actor_id: uuid.UUID | None = None,
    correlation_id: uuid.UUID | None = None,
    sent: ScreenRequest | None = None,
    sent_inputs_hash: str | None = None,
) -> ScreenOutcome:
    """Record a provider result for `vendor` (steps 2-6 of the module
    docstring). `vendor` must be the instance as it was when `screening` was
    requested. If its screened inputs were changed since by someone else, the
    trail row is written but the vendor keeps its status and stays as due as it
    was; only an uncovered hit is still applied (decisions §1012). A caller
    that re-read `vendor` after the call says what was sent in `sent` and
    `sent_inputs_hash`. Raises :class:`ScreenNotRecordedError` when it cannot,
    and the caller must not commit."""
    try:
        return await _record_screen(
            db,
            vendor=vendor,
            screening=screening,
            organization_id=organization_id,
            org_settings=org_settings,
            check_type=check_type,
            actor_id=actor_id,
            correlation_id=correlation_id,
            sent=sent,
            sent_inputs_hash=sent_inputs_hash,
        )
    except Exception as exc:
        # Class only: a database error quotes the row, provider payload included.
        logger.error(
            "[vendor-screening] a %s result could not be recorded: %s",
            check_type,
            exc.__class__.__name__,
        )
        raise ScreenNotRecordedError() from None


async def _record_screen(
    db: AsyncSession,
    *,
    vendor: Vendor,
    screening: ScreeningResult,
    organization_id: uuid.UUID,
    org_settings: dict | None,
    check_type: str,
    actor_id: uuid.UUID | None,
    correlation_id: uuid.UUID | None,
    sent: ScreenRequest | None,
    sent_inputs_hash: str | None,
) -> ScreenOutcome:
    corr = correlation_id or uuid.uuid4()

    # A merge may have committed while the provider was called, and one may be
    # waiting to. From here to the commit neither can miss the other (§988).
    chain = await lock_merge_chain(db, vendor.id)
    # What this function writes, as committed: an attribute set to the value a
    # stale instance already holds would not be written at all. Not the screened
    # inputs, which must stay as they were sent.
    await db.refresh(
        vendor,
        attribute_names=[
            "status",
            "screening_status",
            "last_screened_at",
            "screening_adjudication_id",
            "payments_blocked",
            "payments_blocked_reason",
            "payments_blocked_at",
        ],
    )

    # An edit or an ERP sync may have committed another name meanwhile. The
    # result is about the old one, so a clear must not stand for the new one,
    # nor end the screen it is due (decisions §1012).
    inputs_changed = await _screened_inputs_changed(db, vendor, sent)

    row = SanctionsCheck(
        # On the vendor a merge would have moved it to; it screened this one.
        vendor_id=chain.canonical_id or vendor.id,
        screened_vendor_id=vendor.id,
        organization_id=organization_id,
        provider=screening.provider,
        check_type=check_type,
        result=screening.result,
        risk_score=screening.risk_score,
        matched_list=screening.matched_list,
        # The PII-free category taxonomy rides the row: `vendor_risk_scoring`
        # is compute-on-read off the latest `sanctions_checks` row and never
        # calls an adapter, so this is the only way an adverse-media hit can
        # reach the vendor's `risk_factors`.
        raw_response={
            **(
                merge_categories_into_raw_response(screening.raw_response, screening.categories)
                or {}
            ),
            # What was screened (decisions §477): an adjudication covers this
            # result only for these inputs.
            SCREENED_INPUTS_KEY: sent_inputs_hash or await screened_inputs_hash(db, vendor),
        },
        # Now, under the vendor's lock. The column's default is when the
        # transaction began, which may be before the provider was called, and
        # the newest check must be the one stored last.
        checked_at=func.clock_timestamp(),
        correlation_id=corr,
    )
    db.add(row)
    await db.flush()

    now = datetime.now(UTC)

    # An adjudicated false positive (decisions §477) covers this screen only
    # when it is the SAME result: same provider, verdict, list and entry. A new
    # or different hit finds nothing and the vendor holds again.
    covering = await covering_adjudication(
        db,
        vendor_id=vendor.id,
        provider=row.provider,
        result=row.result,
        fingerprint=check_fingerprint(row),
    )
    adjudicated = covering is not None
    # An uncovered hit holds the vendor whichever inputs it was for.
    applied = not inputs_changed or (screening.result != "clear" and not adjudicated)
    if inputs_changed:
        # Kept out of the vendor's own newest screen: nobody may judge it, or
        # judge an older one while this one's hit holds (`screened_vendor`).
        row.raw_response = {
            **row.raw_response,
            SUPERSEDED_KEY: SUPERSEDED_HOLDS if applied else SUPERSEDED_IGNORED,
        }
    if applied:
        if not (inputs_changed and vendor.screening_status == "match"):
            # A hit on the old inputs never softens a match on the current ones.
            vendor.screening_status = _STATUS_MAP.get(screening.result, "review")
        vendor.screening_adjudication_id = covering.id if covering is not None else None
    if not inputs_changed:
        vendor.last_screened_at = now

    newly_blocked = False
    if screening.result == "match" and not adjudicated:
        newly_blocked = set_sanctions_match_block(
            vendor, matched_list=screening.matched_list, provider=screening.provider, now=now
        )

    # PII-free audit row: result + list NAME + provider only. Raw match
    # details live solely in the sanctions_checks JSONB (invariant #7).
    await dispatch_audit(
        db,
        correlation_id=corr,
        organization_id=organization_id,
        actor_id=actor_id,
        action="vendor.screened",
        entity_type="vendor",
        entity_id=vendor.id,
        details={
            "result": screening.result,
            "provider": screening.provider,
            "matched_list": screening.matched_list,
            # Fixed-vocabulary labels only (sanctions / pep / adverse_media /
            # high_risk_country) — no provider free text, so the trail can say
            # WHAT was hit without carrying a name or a date of birth.
            "categories": list(screening.categories),
            "check_type": check_type,
            "newly_blocked": newly_blocked,
            "adjudication_id": str(covering.id) if covering is not None else None,
            **({"inputs_changed": True} if inputs_changed else {}),
        },
    )

    # A sanctioned vendor must not keep spending on a card minted before the
    # match: the payment block only stops the NEXT card. Runs on every match,
    # not only a new block, so a re-screen of an already-blocked vendor also
    # retries any card a previous attempt could not close.
    card_revocation: VendorCardRevocation | None = None
    if screening.result == "match" and not adjudicated:
        card_revocation = await revoke_vendor_cards(
            db,
            vendor=vendor,
            organization_id=organization_id,
            org_settings=org_settings,
            actor_id=actor_id,
            trigger="vendor.sanctions_match",
        )

    # The vendor's invoices and cards went with the merge, and the hold is read
    # from the invoice's vendor: an undecided hit holds that one.
    if chain.merged and applied and vendor.screening_status != "clear" and not adjudicated:
        card_revocation = await hold_canonical(
            db,
            vendor=vendor,
            chain=chain,
            organization_id=organization_id,
            org_settings=org_settings,
            actor_id=actor_id,
            correlation_id=corr,
            matched_list=screening.matched_list,
            provider=screening.provider,
        )

    if screening.result in ("match", "review_required"):
        logger.info(
            "[vendor-screening] vendor=%s result=%s provider=%s check_type=%s",
            vendor.id,
            screening.result,
            screening.provider,
            check_type,
        )

    return ScreenOutcome(
        result=screening.result,
        screening_status=vendor.screening_status,
        risk_score=screening.risk_score,
        matched_list=screening.matched_list,
        provider=screening.provider,
        blocked=vendor.payments_blocked,
        sanctions_check=row,
        categories=screening.categories,
        card_revocation=card_revocation,
        adjudication_id=covering.id if covering is not None else None,
        inputs_changed=inputs_changed,
    )


async def screen_best_effort(
    db: AsyncSession,
    *,
    vendor: Vendor,
    org_settings: dict | None,
    org_id: uuid.UUID,
    check_type: str,
    actor_id: uuid.UUID | None,
) -> None:
    """Run a sanctions screen for ``vendor`` without ever jeopardising the
    surrounding vendor write.

    Best effort covers the PROVIDER: if it is down or raises, the vendor
    create/update must still succeed. An answer that cannot be stored is not
    covered: it may be a hit, so :class:`ScreenNotRecordedError` propagates and
    the caller's request fails (decisions §988). The screen runs
    inside a SAVEPOINT (``begin_nested``) so a mid-screen failure rolls back
    only the screen's partial mutations, leaving the vendor row intact, and the
    exception is logged + swallowed.

    It is also the material-edit door: it first clears the vendor's
    false-positive adjudication pointer
    (``sanctions_adjudication.uncover_for_material_edit``), so every caller
    must be a write that changed a screened input. One that edits an existing
    vendor locks it first with ``merged_vendor_screen.lock_vendor_for_edit``,
    so the locks taken here are already held. The ERP sync does not come here:
    it commits first and screens after (``vendor_rescreen.ChangedVendorScreens``).

    Lives here rather than in ``api/vendors.py`` because it has two callers:
    the vendor router's create/update/bank-change paths, and the enrichment
    apply path (``POST /api/enrichment/vendors/{id}/apply``), which writes
    ``Vendor.name`` — an identity field — and so owes the same re-screen. A
    private copy in one router is how the enrichment path came to skip it.
    """
    from app.config import settings

    # Every caller runs this because a write changed a screened input. The old
    # adjudication stops covering first, outside the savepoint, so a screen
    # that fails below leaves the vendor held rather than cleared by a stamp
    # made on other inputs (decisions §477).
    uncovered = await uncover_for_material_edit(
        db, vendor=vendor, organization_id=org_id, actor_id=actor_id
    )

    async def _hold_uncovered() -> None:
        # No fresh result stands in for the stamp just cleared. Where the vendor
        # was merged away, that hit has to hold the vendor paid now (§988).
        if uncovered:
            await hold_canonical_if_undecided(
                db,
                vendor=vendor,
                organization_id=org_id,
                org_settings=org_settings,
                actor_id=actor_id,
            )

    if not settings.vendor_screening_enabled:
        await _hold_uncovered()
        return
    vendor_id = vendor.id
    try:
        async with db.begin_nested():
            await screen_vendor_record(
                db,
                vendor=vendor,
                organization_id=org_id,
                org_settings=org_settings,
                check_type=check_type,
                actor_id=actor_id,
            )
    except ScreenNotRecordedError:
        raise
    except Exception as exc:  # noqa: BLE001
        # Log the exception type, never the message/traceback. A sanctions
        # adapter's error string could embed a vendor identifier; interpolating
        # `exc` (or exc_info=True) would push that into the log sink
        # (invariant #7).
        logger.warning(
            "Sanctions screen failed for vendor=%s (check_type=%s) — vendor write preserved: %s",
            vendor_id,
            check_type,
            exc.__class__.__name__,
        )
        # The savepoint's rollback expires what the screen had written.
        await db.refresh(vendor)
        # Nobody has screened the new inputs, so the vendor is due: the sweep
        # takes it, and the old name's hit cannot be marked a false positive
        # until it has been (decisions §1012).
        vendor.last_screened_at = None
        await _hold_uncovered()
