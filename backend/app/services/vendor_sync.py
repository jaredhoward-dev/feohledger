"""Vendor ERP sync service — pull vendors from ERP and sync to local database.

Every vendor row this creates or changes writes an append-only audit row
(``vendor.synced_from_erp``), the same way ``services/qms_sync`` audits each
inspection it upserts. A vendor is a PAYEE: a bulk ERP pull that silently
materialised new payee rows was the one vendor-mutating path with no record of
where the row came from or who ran the pull. Rows the sync leaves byte-identical
(``unchanged``) write nothing — an audit row for a state change that did not
happen is unbounded growth describing nothing.

**A link counts only in the ERP company it was made in** (docs/decisions.md
§284, ``services/erp_link_realm``). QuickBooks numbers vendors per company, so a
tenant reconnected from its sandbox to its production company would otherwise
match production vendor "57" to the local vendor linked to sandbox "57" and
overwrite its name. A link from another realm — or from before realms were
recorded — is kept only when the pulled record with that id is recognisably the
same supplier (same name, or the same tax id); otherwise it is dropped, audited
(``change: "unlinked"``), and the record is matched afresh like any other.

**A link that leaves the row is kept for its own company** (docs/decisions.md
§356, ``services/vendor_erp_links``). Moved or dropped, a link made under a
named company is filed in ``vendor_erp_links`` under that realm, and the next
sync under that realm restores it before anything else runs (``change:
"restored"``), keeping the link it displaces in turn. So a tenant that switches
ERP, or QuickBooks sandbox to production, and back gets the links it had rather
than whatever the name rule can re-derive. A NULL-realm link names no company
and is never kept.
Between two NAMED companies that name or tax id must also be unique in the
pull: one another record shares is not evidence that this colliding id is the
same supplier (a pre-0115 link, overwhelmingly into the same company, keeps
the looser rule).

**Absence is evidence only in a whole listing.** That pass reads "no record
with this id" as "not this company's vendor", and the name rule counts a name
across the pull. So the adapter returns every vendor or raises
(``ErpListingIncomplete``, answered 502), and an EMPTY pull changes nothing. A
streamed listing's earlier pages arrive with ``page_only`` and touch only
vendors already linked by id; this whole pass runs once the walk has read its
last page (docs/decisions.md §610).

**A pull with no realm speaks for no company** (the ``mock`` adapter, or an
OAuth ERP with no consent): it leaves every vendor linked under a NAMED realm
exactly as it is — never re-judged, unlinked, matched by its id or updated —
and works only on unlinked vendors and the links such a pull made, which it
stamps ``erp_link_realm.UNNAMED_REALM`` (docs/decisions.md §496). A pre-0115
(NULL-realm) link is left alone too: it may name a real company, so a pulled
record whose id one holds is reported ``unverified_link`` rather than matched
or created again; the next sync under a named realm re-judges it by evidence.
Under a named realm an ``UNNAMED_REALM`` link is another company's, judged by
the between-companies evidence and never kept for a return.

**Every vendor a run will touch is locked before it changes any, in id order**
(docs/decisions.md §987, ``services/vendor_row_locks``), a page of a streamed
listing included. The ERP lists vendors in its own order; locking them one by
one in that order deadlocked with a vendor merge, and a merge that committed
between this run's read and its write had its retired duplicate updated in
place of the vendor the link had moved to.

**This module never calls the sanctions provider** (docs/decisions.md §1012). A
vendor whose name or tax id the ERP changed is marked due in the same
transaction (:func:`_owe_rescreen`), and the caller screens it after the commit,
when no vendor is locked (``vendor_rescreen.ChangedVendorScreens``).
"""

import logging
import uuid
from collections import Counter
from collections.abc import Collection
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.vendor import Vendor, VendorErpLink
from app.services.audit_dispatch import dispatch_audit
from app.services.erp_field_origin import VENDOR_FIELDS, record_created, record_write
from app.services.erp_link_realm import link_stamp
from app.services.erp_record_names import fit_name
from app.services.merged_vendor_screen import hold_canonical_if_undecided
from app.services.sanctions_adjudication import uncover_for_material_edit
from app.services.vendor_email_change import (
    ERP_EMAIL_ALREADY_PENDING,
    ERP_EMAIL_STAGED,
    stage_erp_email_change,
)
from app.services.vendor_erp_links import keep_link
from app.services.vendor_erp_manual_link import link_lock
from app.services.vendor_rescreen import RESCREEN_DUE_KEY
from app.services.vendor_row_locks import lock_vendors_in_id_order, with_merge_survivors
from app.services.vendor_tax_id import rekey_tax_id

logger = logging.getLogger(__name__)

#: Optional fields an ERP record supplies, each bounded by its column. A value
#: longer than the column is not written: it would abort the flush — and with
#: it the whole sync — and a truncated code or tax id would identify the wrong
#: thing. The vendor still syncs (only its ERP id, ``name`` and these fields are
#: written, and none of these is how the vendor is linked), the field keeps
#: whatever value it had, and the run reports it (``values_too_long``).
_BOUNDED_FIELDS = ("code", "email", "phone", "address", "tax_id", "payment_terms")

#: The fields a pull writes onto an existing vendor (``tax_id`` goes through
#: ``rekey_tax_id``, and an email is staged, §643).
_WRITTEN_FIELDS = ("name", "code", "phone", "address", "payment_terms")

#: ``vendors.name``'s length. A longer ERP name is stored shortened and marked
#: (``services/erp_record_names``), never refused and never written unchecked.
_NAME_LENGTH = Vendor.__table__.c.name.type.length


async def sync_vendors_from_erp(
    db: AsyncSession,
    organization_id: uuid.UUID,
    erp_vendors: list[dict],
    entity_id: uuid.UUID | None = None,
    actor_id: uuid.UUID | None = None,
    org_settings: dict | None = None,
    realm: str | None = None,
    page_only: bool = False,
    org_name: str | None = None,
    rescreen_due: set[uuid.UUID] | None = None,
) -> dict:
    """Sync a list of vendor records from an ERP into the local database.

    ``page_only`` (decisions §610): ``erp_vendors`` is one page of a streamed
    listing that has NOT been read to its end, so nothing absence-based may
    run. Only the records a vendor already holds by id in this company are
    applied (fields, ``inactive``, the legacy code); no link is restored,
    re-judged, dropped, made by name, and no vendor is created — all of which
    the run over the whole listing does once the walk completes. A record two
    vendors hold, or a pre-0115 link holds, is left for that run to report.

    ``entity_id`` (multi-entity Phase 2) is the entity newly-created vendors
    land under — the selected entity or the tenant default, resolved at the
    endpoint. Vendors matched/updated keep their existing entity.

    ``actor_id`` is the AP user who triggered the pull; it lands on every audit
    row this writes. ``None`` means the sync had no human behind it (a future
    background caller), which the trail records as a system action rather than
    attributing it to nobody in particular.

    **The email of a vendor that existed before this run is never written**
    (decisions §643): a different ERP value is staged as the §639 ``email``
    change request a second ``vendor.bank_change.approve`` holder approves
    (``services/vendor_email_change.stage_erp_email_change``), since that
    address receives the one-time card reveal link and an ERP edit would
    otherwise re-point it alone. Every other field still applies. A vendor this
    run creates gets the ERP email directly, as ``POST /api/vendors`` does.
    ``org_name`` names the customer in the notice the current address gets;
    without it no notice is sent.

    ``rescreen_due``, when given, collects the existing vendors whose identity
    the ERP changed (``name`` or ``tax_id``, the fields the adapters screen on).
    Each is already marked due in this transaction, so the caller commits, then
    screens them (``vendor_rescreen.ChangedVendorScreens``); if it never gets
    there, the next sync and the sweep do.
    Newly-created rows are left to the periodic sweep (they start with a NULL
    ``last_screened_at``, so they are due on its first tick) and to the
    pre-payment screen.

    Each erp_vendor dict should have:
        - erp_vendor_id: str (required — the vendor ID in the ERP)
        - name: str
        - code: str | None
        - email: str | None
        - phone: str | None
        - address: str | None
        - tax_id: str | None
        - payment_terms: str | None

    **A name only ever links a vendor when it is unambiguous on both sides.**
    A record whose ``erp_vendor_id`` no local vendor holds may adopt a
    manually-created, still-unlinked vendor of the same name — but only when
    exactly one record in this pull has that name AND exactly one unlinked local
    vendor does. Otherwise the record is neither linked nor created and is
    reported in ``conflicts``: linking the wrong "Acme" posts its bills to
    another supplier's ERP record, and creating a fresh row beside the
    unlinked one(s) would only add another candidate for the same name
    (docs/decisions.md §284). Linking stays by hand.

    ``realm`` is the connection the pull came from
    (``erp_link_realm.connection_realm``); every link this writes is stamped
    with it (``UNNAMED_REALM`` when None, §496), and links from any other realm
    are re-judged first (module docstring).

    **Inactive records** (``active`` False) are never created or linked as a
    payee; a vendor linked to one keeps its link and, if ``active``, becomes
    ``inactive`` — never the reverse, which is a person's call.

    **``code`` the pre-§284 QuickBooks mapping wrote** (the record's
    ``AcctNum``, the company's account number AT the vendor, sent here as
    ``legacy_code``) is cleared from vendors the sync itself created
    (``source == "erp_sync"``): CSV import resolves vendors by ``code``, and
    that value was never our identifier for the vendor.

    Returns summary: {created, updated, unchanged: int, conflicts: list of
    {"name", "reason", "erp_vendor_ids"} (``reason`` ``ambiguous_name``: the
    name matched more than one way, so nothing was linked; ``duplicate_link``:
    two local vendors already hold that record in this company, so neither was
    updated — only on a tenant not yet at migration 0141; ``unverified_link``:
    a pull that names no company found the record's id held by a pre-0115
    link, so it neither adopted that vendor nor created one, §496), unlinked:
    names whose link this run dropped, deactivated / codes_cleared / realm_adopted / restored: int,
    values_too_long: {"name", "erp_vendor_id", "fields"} per record with a
    field too long to store (:data:`_BOUNDED_FIELDS`; field NAMES only),
    names_shortened: {"name", "erp_vendor_id"} per record whose name did not
    fit ``vendors.name`` and is stored shortened (``name`` is the stored form),
    email_changes_staged: int (new requests awaiting approval),
    email_changes_held: {"name", "erp_vendor_id", "reason"} per vendor whose
    ERP email was neither written nor staged (``other_request_pending``: a
    different change already waits; ``invalid_email``: no email shape; never
    the address), realm} — the name is the vendor's business name, which the per-vendor audit
    row already records.

    **Names are compared case and spacing aside** (:func:`_norm_name`) — the
    ambiguous-name counts, the name link and the realm evidence alike — and
    always in the form the column can hold, so a name the ERP sends too long
    for ``vendors.name`` is matched as it is stored.
    """
    now = datetime.now(UTC)
    created = 0
    updated = 0
    unchanged = 0
    # (vendor, change, erp_vendor_id) for every row this pull actually touched.
    # Audited after the loop's single flush rather than inline: `Vendor.id` is a
    # column default SQLAlchemy evaluates at INSERT time, so a newly-created
    # vendor audited before the flush would produce a row whose `entity_id` is
    # NULL — evidence pointing at nothing.
    audited: list[tuple[Vendor, str, str, dict]] = []
    # Existing vendors whose screened identity this pull changed.
    rescreen: list[Vendor] = []
    # normalised name -> (the first spelling seen, the ERP ids refused under it)
    conflicts: dict[str, tuple[str, set[str]]] = {}
    # One entry per pulled record two local vendors already hold (see the
    # lookup by id below).
    duplicate_links: list[dict] = []
    duplicate_ids: set[str] = set()
    unlinked: list[str] = []
    too_long: list[dict] = []
    deactivated = 0
    codes_cleared = 0
    realm_adopted = 0
    # What every link this pull makes is stamped with (never NULL, §496).
    stamp = link_stamp(realm)
    # Pulled ids a pre-0115 link holds, under a pull that names no company.
    unverified: list[dict] = []
    unverified_ids: set[str] = set()
    # Every name from here on is the form ``vendors.name`` can hold: what a
    # local row can carry, so what every comparison below compares against.
    erp_vendors, shortened = _fit_names(erp_vendors)
    email_changes = _EmailChanges(
        db,
        organization_id=organization_id,
        actor_id=actor_id,
        org_name=org_name,
        org_settings=org_settings,
        realm=realm,
    )

    # -- links made under another connection --------------------------------
    by_id: dict[str, dict] = {}
    for erp_v in erp_vendors:
        if erp_v.get("erp_vendor_id"):
            by_id.setdefault(str(erp_v["erp_vendor_id"]), erp_v)
    # How often each identity appears in the pull: evidence another record
    # shares does not single out the record at a colliding id.
    evidence_counts = Counter(
        key for record in by_id.values() for key in _identity_keys(record) if key
    )
    if not by_id:
        # An empty pull proves nothing (module docstring): the pass below would
        # read every link's absence from it as "another company's vendor".
        return _summary(realm=realm)
    if page_only:
        return await _apply_linked_page(
            db,
            organization_id,
            erp_vendors,
            shortened=shortened,
            stamp=stamp,
            actor_id=actor_id,
            org_settings=org_settings,
            realm=realm,
            email_changes=email_changes,
            rescreen_due=rescreen_due,
        )
    # -- links kept from an earlier connection to this company --------------
    restored = 0
    # The lock a hand-made link takes (decisions §415): a person linking a
    # record while this pull adopts it by name cannot both win. Taken with no
    # realm too (§489): two no-realm pulls would otherwise both create a vendor
    # for one new record, and the second would fail `uq_vendors_erp_link`.
    await link_lock(db, organization_id, realm)
    # Then every vendor row below, before any is written (§987). A vendor that
    # starts to match after this is left alone, as if it came after the run.
    pulled_name_keys = {
        key
        for v in erp_vendors
        if v.get("erp_vendor_id") and v.get("active", True) and (key := _norm_name(v.get("name")))
    }
    locked = await lock_vendors_in_id_order(
        db,
        lambda: _vendors_to_touch(
            db,
            organization_id,
            realm=realm,
            stamp=stamp,
            pulled_ids=by_id.keys(),
            pulled_names=pulled_name_keys,
        ),
    )
    if realm is not None:
        restored = await _restore_kept_links(db, organization_id, realm, audited, unlinked, locked)

    linked = (
        (
            await db.execute(
                select(Vendor).where(
                    Vendor.organization_id == organization_id,
                    Vendor.erp_vendor_id.is_not(None),
                )
            )
        )
        .scalars()
        .all()
    )
    # The ids vendors already hold in this company: a link judged in from
    # another company may not make a second vendor claim one of them.
    held = {v.erp_vendor_id for v in linked if realm is not None and v.erp_link_realm == realm}
    for vendor in linked:
        if vendor.erp_link_realm == stamp or realm is None:
            # Same company, or a pull that names none and so cannot judge a
            # link made under one (module docstring).
            continue
        if vendor.id not in locked:
            continue  # linked by another company's sync since the locks
        record = by_id.get(vendor.erp_vendor_id)
        unique_only = vendor.erp_link_realm is not None
        if (
            record is not None
            and vendor.erp_vendor_id not in held
            and _same_vendor(vendor, record, evidence_counts if unique_only else None)
        ):
            if vendor.erp_link_realm is None:
                realm_adopted += 1
            else:
                # Kept under the old company too, so a return there restores it
                # (a no-realm pull's link names none, and is not kept).
                kept = await keep_link(db, vendor)
                audited.append(
                    (
                        vendor,
                        "realm_changed",
                        vendor.erp_vendor_id,
                        {
                            "from_realm": vendor.erp_link_realm,
                            "to_realm": realm,
                            **({"kept": True} if kept else {}),
                        },
                    )
                )
            vendor.erp_link_realm = realm
            held.add(vendor.erp_vendor_id)
            continue
        # Another company's id, or one this pull cannot vouch for: never
        # matched by it, never posted to (the push already refuses it). A link
        # from a named company is kept for when that company is connected again.
        kept = await keep_link(db, vendor)
        audited.append(
            (
                vendor,
                "unlinked",
                vendor.erp_vendor_id,
                {"from_realm": vendor.erp_link_realm, **({"kept": True} if kept else {})},
            )
        )
        unlinked.append(vendor.name)
        vendor.erp_vendor_id = None
        vendor.erp_link_realm = None
    # Flushed so the name counts below see the dropped links as unlinked.
    await db.flush()

    # How many records in this pull, and how many unlinked local vendors, carry
    # each name — the two counts a name link must find to be exactly 1. Both
    # are keyed by the normalised name the realm evidence uses
    # (`_identity_keys`): "Acme" and "ACME" are one supplier's name to that
    # rule, so they are one name to this one too.
    pulled_names = Counter(
        _norm_name(v.get("name"))
        for v in erp_vendors
        if v.get("erp_vendor_id") and _norm_name(v.get("name")) and v.get("active", True)
    )
    unlinked_by_name: dict[str, list[uuid.UUID]] = {}
    for vendor_id, vendor_name in (
        await db.execute(
            select(Vendor.id, Vendor.name).where(
                Vendor.organization_id == organization_id,
                Vendor.erp_vendor_id.is_(None),
            )
        )
    ).all():
        if vendor_id in locked:
            unlinked_by_name.setdefault(_norm_name(vendor_name), []).append(vendor_id)

    for erp_v in erp_vendors:
        erp_id = erp_v.get("erp_vendor_id")
        if not erp_id:
            continue

        overlong = _overlong_fields(erp_v)
        dropped: dict = {"name_shortened": True} if str(erp_id) in shortened else {}
        if overlong:
            erp_v = {**erp_v, **dict.fromkeys(overlong)}
            dropped = {**dropped, "values_too_long": overlong}
            too_long.append(
                {"name": erp_v.get("name"), "erp_vendor_id": str(erp_id), "fields": overlong}
            )

        active = erp_v.get("active", True) is not False

        # Check if vendor already exists by ERP ID — in this realm only. Under
        # a named realm the pass above left no link from another one; under
        # none, a vendor linked to a named company's "57" is not this "57".
        holders = (
            (
                await db.execute(
                    select(Vendor).where(
                        Vendor.erp_vendor_id == erp_id,
                        Vendor.organization_id == organization_id,
                        Vendor.erp_link_realm == stamp,
                    )
                )
            )
            .scalars()
            .all()
        )
        if not holders and realm is None:
            # A pre-0115 link holding this id may be this record or a real
            # company's: a pull that names no company can say neither, so it
            # neither adopts that vendor nor makes a second one (§496).
            legacy_holder = (
                await db.execute(
                    select(Vendor.id).where(
                        Vendor.erp_vendor_id == erp_id,
                        Vendor.organization_id == organization_id,
                        Vendor.erp_link_realm.is_(None),
                    )
                )
            ).first()
            if legacy_holder is not None:
                if str(erp_id) in unverified_ids:
                    continue  # the pull listed this record twice
                unverified_ids.add(str(erp_id))
                unverified.append(
                    {
                        "name": erp_v.get("name") or "",
                        "reason": "unverified_link",
                        "erp_vendor_ids": [str(erp_id)],
                    }
                )
                continue
        if len(holders) > 1:
            if str(erp_id) in duplicate_ids:
                # The pull listed this record twice: one record, one report.
                continue
            duplicate_ids.add(str(erp_id))
            # Two vendors holding one record in one company: which one is the
            # supplier is a person's call (merge, or unlink the stale one), so
            # neither is touched and the run goes on. `uq_vendors_erp_link`
            # (migration 0141) makes this unreachable on a migrated tenant;
            # 0141 refuses to build it over such a pair (decisions §486).
            duplicate_links.append(
                {
                    "name": erp_v.get("name") or "",
                    "reason": "duplicate_link",
                    "erp_vendor_ids": [str(erp_id)],
                }
            )
            continue
        existing = holders[0] if holders else None

        if existing:
            changed, extra, identity_changed = _update_linked(existing, erp_v, dropped, now, realm)
            await email_changes.stage(existing, erp_v, erp_id)
            if identity_changed:
                rescreen.append(existing)
                extra[RESCREEN_DUE_KEY] = True
            codes_cleared += bool(extra.get("code_cleared"))
            deactivated += bool(extra.get("deactivated"))
            if changed:
                updated += 1
                audited.append((existing, "updated", erp_id, extra))
            else:
                unchanged += 1
        elif not active:
            # An inactive ERP vendor is not a payee we start paying.
            continue
        else:
            # Also check if there's a name match (might be manually created before ERP sync)
            name = erp_v.get("name") or ""
            key = _norm_name(name)
            candidates = unlinked_by_name.get(key, []) if key else []
            if candidates and (pulled_names[key] > 1 or len(candidates) > 1):
                # Ambiguous: which ERP record is which local vendor is a guess.
                conflicts.setdefault(key, (name, set()))[1].add(str(erp_id))
                continue
            if candidates:
                name_match = await db.get(Vendor, candidates[0])
                if name_match is not None and name_match.erp_vendor_id is None:
                    # Link existing vendor to ERP
                    name_match.erp_vendor_id = erp_id
                    name_match.erp_link_realm = stamp
                    name_match.erp_synced_at = now
                    filled = [f for f in _WRITTEN_FIELDS if f != "name"]
                    record_write(name_match, realm, {f: erp_v.get(f) for f in (*filled, "tax_id")})
                    for field in filled:
                        new_val = erp_v.get(field)
                        if new_val is not None:
                            setattr(name_match, field, new_val)
                    # Not written: an existing vendor's email is staged (§643).
                    await email_changes.stage(name_match, erp_v, erp_id)
                    detail = dict(dropped)
                    if erp_v.get("tax_id") is not None and rekey_tax_id(
                        name_match, erp_v["tax_id"]
                    ):
                        rescreen.append(name_match)
                        detail[RESCREEN_DUE_KEY] = True
                    if name_match.status == "unverified":
                        name_match.status = "active"
                        name_match.source = "erp_sync"
                    updated += 1
                    audited.append((name_match, "linked", erp_id, detail))
                    continue

            # Create new vendor
            vendor = Vendor(
                name=name or f"ERP Vendor {erp_id}",
                code=erp_v.get("code"),
                email=erp_v.get("email"),
                phone=erp_v.get("phone"),
                address=erp_v.get("address"),
                tax_id=erp_v.get("tax_id"),
                payment_terms=erp_v.get("payment_terms"),
                erp_vendor_id=erp_id,
                erp_link_realm=stamp,
                erp_synced_at=now,
                status="active",
                source="erp_sync",
                organization_id=organization_id,
                entity_id=entity_id,
            )
            record_created(vendor, realm, VENDOR_FIELDS)
            db.add(vendor)
            created += 1
            audited.append((vendor, "created", erp_id, dropped))

    if audited:
        await db.flush()
        for vendor, change, erp_id, extra in audited:
            await _audit_synced(
                db,
                vendor=vendor,
                organization_id=organization_id,
                actor_id=actor_id,
                erp_vendor_id=erp_id,
                change=change,
                extra=extra,
            )

    for vendor in rescreen:
        await _owe_rescreen(
            db,
            vendor=vendor,
            organization_id=organization_id,
            org_settings=org_settings,
            actor_id=actor_id,
        )
        if rescreen_due is not None:
            rescreen_due.add(vendor.id)

    return _summary(
        realm=realm,
        created=created,
        updated=updated,
        unchanged=unchanged,
        # One entry per normalised name, under the first spelling the pull used.
        conflicts=sorted(
            [
                *(
                    {"name": name, "reason": "ambiguous_name", "erp_vendor_ids": sorted(ids)}
                    for name, ids in conflicts.values()
                ),
                *duplicate_links,
                *unverified,
            ],
            key=lambda c: (c["name"], c["erp_vendor_ids"]),
        ),
        unlinked=sorted(unlinked),
        deactivated=deactivated,
        codes_cleared=codes_cleared,
        realm_adopted=realm_adopted,
        restored=restored,
        values_too_long=too_long,
        names_shortened=[
            {"name": erp_v["name"], "erp_vendor_id": erp_id}
            for erp_v in erp_vendors
            if (erp_id := str(erp_v.get("erp_vendor_id") or "")) in shortened
        ],
        email_changes_staged=email_changes.staged,
        email_changes_held=email_changes.held,
    )


class _EmailChanges:
    """Stages the ERP email of each vendor this run did not create (decisions
    §643) and tallies what it did, for the run's summary."""

    def __init__(
        self,
        db: AsyncSession,
        *,
        organization_id: uuid.UUID,
        actor_id: uuid.UUID | None,
        org_name: str | None,
        org_settings: dict | None,
        realm: str | None,
    ) -> None:
        self._db = db
        self._realm = realm
        self._organization_id = organization_id
        self._actor_id = actor_id
        self._org_name = org_name
        self._org_settings = org_settings
        self.staged = 0
        self.held: list[dict] = []

    async def stage(self, vendor: Vendor, erp_v: dict, erp_id: object) -> None:
        # None: the record says nothing about the email (or it was too long to
        # store), so it is left as it is, exactly as before.
        erp_email = erp_v.get("email")
        if erp_email is None:
            return
        outcome = await stage_erp_email_change(
            self._db,
            vendor=vendor,
            erp_email=erp_email,
            organization_id=self._organization_id,
            actor_id=self._actor_id,
            org_name=self._org_name,
            org_settings=self._org_settings,
            erp_vendor_id=str(erp_id),
            realm=self._realm,
        )
        if outcome == ERP_EMAIL_STAGED:
            self.staged += 1
        elif outcome is not None and outcome != ERP_EMAIL_ALREADY_PENDING:
            # The vendor's business name and the ERP id, never the address.
            self.held.append({"name": vendor.name, "erp_vendor_id": str(erp_id), "reason": outcome})


def _update_linked(
    existing: Vendor, erp_v: dict, dropped: dict, now: datetime, realm: str | None
) -> tuple[bool, dict, bool]:
    """Apply a pulled record to the vendor that holds its id in this company.

    Returns ``(changed, extra, identity_changed)``: ``extra`` is the audit
    row's detail (``dropped`` plus ``code_cleared`` / ``deactivated``), and
    ``identity_changed`` says a re-screen is owed. Depends on nothing but the
    record itself, so a page of a streamed listing applies it too (§610).
    """
    active = erp_v.get("active", True) is not False
    changed = False
    identity_changed = False
    # `email` is not here: the caller stages it (`_EmailChanges`, decisions §643).
    record_write(existing, realm, {f: erp_v.get(f) for f in (*_WRITTEN_FIELDS, "tax_id")})
    for field in _WRITTEN_FIELDS:
        new_val = erp_v.get(field)
        if new_val is not None and getattr(existing, field) != new_val:
            setattr(existing, field, new_val)
            changed = True
            identity_changed = identity_changed or field == "name"
    # Through the shared writer: an ERP-side TIN change voids the old
    # IRS-match stamp rather than inheriting it.
    new_tax_id = erp_v.get("tax_id")
    if new_tax_id is not None and rekey_tax_id(existing, new_tax_id):
        changed = True
        identity_changed = True
    extra: dict = dict(dropped)
    legacy_code = erp_v.get("legacy_code")
    if existing.source == "erp_sync" and legacy_code and existing.code == legacy_code:
        # The old QuickBooks mapping's AcctNum; never our code.
        existing.code = None
        extra["code_cleared"] = True
        changed = True
    if not active and existing.status == "active":
        existing.status = "inactive"
        extra["deactivated"] = True
        changed = True
    existing.erp_synced_at = now
    return changed, extra, identity_changed


async def _apply_linked_page(
    db: AsyncSession,
    organization_id: uuid.UUID,
    erp_vendors: list[dict],
    *,
    shortened: set[str],
    stamp: str,
    actor_id: uuid.UUID | None,
    org_settings: dict | None,
    realm: str | None,
    email_changes: "_EmailChanges",
    rescreen_due: set[uuid.UUID] | None,
) -> dict:
    """``sync_vendors_from_erp(page_only=True)``: apply one page of an
    unfinished streamed listing to the vendors that hold its ids in this
    company, and nothing else (decisions §610)."""
    now = datetime.now(UTC)
    updated = unchanged = deactivated = codes_cleared = 0
    audited: list[tuple[Vendor, str, str, dict]] = []
    rescreen: list[Vendor] = []
    too_long: list[dict] = []
    done: set[str] = set()
    pulled_ids = {str(v["erp_vendor_id"]) for v in erp_vendors if v.get("erp_vendor_id")}

    async def holders_of_the_page() -> set[uuid.UUID]:
        holders = await db.execute(
            select(Vendor.id).where(
                Vendor.organization_id == organization_id,
                Vendor.erp_link_realm == stamp,
                Vendor.erp_vendor_id.in_(pulled_ids),
            )
        )
        return await with_merge_survivors(db, organization_id, holders.scalars())

    locked = await lock_vendors_in_id_order(db, holders_of_the_page)
    for erp_v in erp_vendors:
        erp_id = erp_v.get("erp_vendor_id")
        if not erp_id or str(erp_id) in done:
            continue
        done.add(str(erp_id))
        holders = (
            (
                await db.execute(
                    select(Vendor).where(
                        Vendor.erp_vendor_id == erp_id,
                        Vendor.organization_id == organization_id,
                        Vendor.erp_link_realm == stamp,
                    )
                )
            )
            .scalars()
            .all()
        )
        if len(holders) != 1 or holders[0].id not in locked:
            # None: a create or a name link, both of which need the whole
            # listing. Two: the whole run reports `duplicate_link`. Not
            # locked: linked by hand since, and the whole run updates it.
            continue
        overlong = _overlong_fields(erp_v)
        dropped: dict = {"name_shortened": True} if str(erp_id) in shortened else {}
        if overlong:
            erp_v = {**erp_v, **dict.fromkeys(overlong)}
            dropped = {**dropped, "values_too_long": overlong}
            too_long.append(
                {"name": erp_v.get("name"), "erp_vendor_id": str(erp_id), "fields": overlong}
            )
        changed, extra, identity_changed = _update_linked(holders[0], erp_v, dropped, now, realm)
        await email_changes.stage(holders[0], erp_v, erp_id)
        if identity_changed:
            rescreen.append(holders[0])
            extra[RESCREEN_DUE_KEY] = True
        codes_cleared += bool(extra.get("code_cleared"))
        deactivated += bool(extra.get("deactivated"))
        if changed:
            updated += 1
            audited.append((holders[0], "updated", erp_id, extra))
        else:
            unchanged += 1
    if audited:
        await db.flush()
        for vendor, change, erp_id, extra in audited:
            await _audit_synced(
                db,
                vendor=vendor,
                organization_id=organization_id,
                actor_id=actor_id,
                erp_vendor_id=erp_id,
                change=change,
                extra=extra,
            )
    for vendor in rescreen:
        await _owe_rescreen(
            db,
            vendor=vendor,
            organization_id=organization_id,
            org_settings=org_settings,
            actor_id=actor_id,
        )
        if rescreen_due is not None:
            rescreen_due.add(vendor.id)
    return _summary(
        realm=realm,
        updated=updated,
        unchanged=unchanged,
        deactivated=deactivated,
        codes_cleared=codes_cleared,
        values_too_long=too_long,
        email_changes_staged=email_changes.staged,
        email_changes_held=email_changes.held,
    )


async def _vendors_to_touch(
    db: AsyncSession,
    organization_id: uuid.UUID,
    *,
    realm: str | None,
    stamp: str,
    pulled_ids: Collection[str],
    pulled_names: Collection[str],
) -> set[uuid.UUID]:
    """Every vendor a whole-listing run may write, read without locking: the
    holders of the pulled ids, the unlinked vendors a pulled name could adopt,
    and, under a named realm, every vendor linked under another company (each
    is re-judged) or with a link kept for this one (each is restored). Plus the
    vendors any of them was merged into, which :func:`_owe_rescreen` may hold."""
    touched: set[uuid.UUID] = set()
    rows = await db.execute(
        select(Vendor.id, Vendor.name, Vendor.erp_vendor_id, Vendor.erp_link_realm).where(
            Vendor.organization_id == organization_id
        )
    )
    for vendor_id, name, erp_vendor_id, link_realm in rows:
        if erp_vendor_id is None:
            touches = _norm_name(name) in pulled_names
        elif link_realm == stamp:
            touches = erp_vendor_id in pulled_ids
        else:
            touches = realm is not None
        if touches:
            touched.add(vendor_id)
    if realm is not None:
        kept = await db.execute(
            select(VendorErpLink.vendor_id).where(
                VendorErpLink.organization_id == organization_id,
                VendorErpLink.realm == realm,
            )
        )
        touched.update(kept.scalars())
    return await with_merge_survivors(db, organization_id, touched)


async def _owe_rescreen(
    db: AsyncSession,
    *,
    vendor: Vendor,
    organization_id: uuid.UUID,
    org_settings: dict | None,
    actor_id: uuid.UUID | None,
) -> None:
    """Mark a vendor whose name or tax id the ERP changed as due a sanctions
    screen, in the transaction that changes it (decisions §1012). Until the
    screen is stored:

    * a stored ``clear`` was about the old identity, so it reads ``unscreened``;
    * a stored hit stays and holds, without the adjudication made for the old
      identity. On a vendor merged into another it would hold nothing, so it
      holds that vendor (§988), which this run has locked already;
    * the sticky block is not touched.
    """
    uncovered = await uncover_for_material_edit(
        db, vendor=vendor, organization_id=organization_id, actor_id=actor_id
    )
    vendor.last_screened_at = None
    if vendor.screening_status == "clear":
        vendor.screening_status = "unscreened"
    if uncovered:
        await hold_canonical_if_undecided(
            db,
            vendor=vendor,
            organization_id=organization_id,
            org_settings=org_settings,
            actor_id=actor_id,
        )


async def _restore_kept_links(
    db: AsyncSession,
    organization_id: uuid.UUID,
    realm: str,
    audited: list,
    unlinked: list[str],
    locked: Collection[uuid.UUID],
) -> int:
    """Put back every link kept for ``realm`` (``services/vendor_erp_links``)
    onto its vendor's row, keeping whatever link the row held under its own
    company in turn. Returns how many were restored; after this no link for
    ``realm`` remains kept, bar one another company's sync filed since the run
    took its locks (``locked``), which waits for the next run.

    A kept link was made in this company and left the row only because a sync
    ran under another one, so it is exactly as good as a link that never left:
    it is restored without re-judging, as a same-company link is never
    re-judged. Two exceptions, each dropped and reported ``unlinked``: an id
    another vendor already holds here, or one two kept links claim — either
    would make two payees one ERP supplier. A link the row holds that names no
    company (a pre-0115 NULL one, or a no-realm pull's ``UNNAMED_REALM`` one,
    §496) is dropped for the restored one and audited ``unlinked``: there is no
    company to keep it for.
    """
    kept = (
        (
            await db.execute(
                select(VendorErpLink)
                .where(
                    VendorErpLink.organization_id == organization_id,
                    VendorErpLink.realm == realm,
                )
                .order_by(VendorErpLink.id)
            )
        )
        .scalars()
        .all()
    )
    kept = [link for link in kept if link.vendor_id in locked]
    if not kept:
        return 0
    held = set(
        (
            await db.execute(
                select(Vendor.erp_vendor_id).where(
                    Vendor.organization_id == organization_id,
                    Vendor.erp_link_realm == realm,
                    Vendor.erp_vendor_id.is_not(None),
                )
            )
        ).scalars()
    )
    claims = Counter(link.erp_vendor_id for link in kept)
    # By subquery, not an id list: the kept set grows with the vendor master,
    # and a bind list past the driver's parameter limit would abort the sync.
    vendors = {
        v.id: v
        for v in (
            await db.execute(
                select(Vendor).where(
                    Vendor.id.in_(
                        select(VendorErpLink.vendor_id).where(
                            VendorErpLink.organization_id == organization_id,
                            VendorErpLink.realm == realm,
                        )
                    )
                )
            )
        ).scalars()
    }
    restored = 0
    for link in kept:
        vendor = vendors[link.vendor_id]
        erp_id = link.erp_vendor_id
        await db.delete(link)
        if vendor.erp_link_realm == realm:
            # The row already holds this company's link; it wins.
            continue
        if erp_id in held or claims[erp_id] > 1:
            audited.append(
                (
                    vendor,
                    "unlinked",
                    erp_id,
                    {"from_realm": realm, "kept": False, "reason": "erp_id_taken"},
                )
            )
            if not vendor.erp_vendor_id:
                # Listed only when the vendor is left with no link at all.
                unlinked.append(vendor.name)
            continue
        previous = vendor.erp_link_realm
        if vendor.erp_vendor_id:
            if not await keep_link(db, vendor):
                audited.append((vendor, "unlinked", vendor.erp_vendor_id, {"from_realm": previous}))
        audited.append(
            (
                vendor,
                "restored",
                erp_id,
                {"from_realm": previous, "to_realm": realm},
            )
        )
        vendor.erp_vendor_id = erp_id
        vendor.erp_link_realm = realm
        held.add(erp_id)
        restored += 1
    await db.flush()
    return restored


def _fit_names(erp_vendors: list[dict]) -> tuple[list[dict], set[str]]:
    """The pull with every name in the form ``vendors.name`` holds
    (``erp_record_names.fit_name``), and the ERP ids of the records whose name
    had to be shortened. The caller's dicts are not mutated."""
    fitted: list[dict] = []
    shortened: set[str] = set()
    for record in erp_vendors:
        name = record.get("name")
        if isinstance(name, str):
            stored, cut = fit_name(name, _NAME_LENGTH)
            if cut:
                record = {**record, "name": stored}
                if record.get("erp_vendor_id"):
                    shortened.add(str(record["erp_vendor_id"]))
        fitted.append(record)
    return fitted, shortened


def _overlong_fields(record: dict) -> list[str]:
    """The :data:`_BOUNDED_FIELDS` whose value in ``record`` exceeds its column."""
    columns = Vendor.__table__.c
    return [
        f
        for f in _BOUNDED_FIELDS
        if isinstance(record.get(f), str) and len(record[f]) > columns[f].type.length
    ]


def _summary(
    *,
    realm: str | None,
    created: int = 0,
    updated: int = 0,
    unchanged: int = 0,
    conflicts: list[dict] | None = None,
    unlinked: list[str] | None = None,
    deactivated: int = 0,
    codes_cleared: int = 0,
    realm_adopted: int = 0,
    restored: int = 0,
    values_too_long: list[dict] | None = None,
    names_shortened: list[dict] | None = None,
    email_changes_staged: int = 0,
    email_changes_held: list[dict] | None = None,
) -> dict:
    return {
        "created": created,
        "updated": updated,
        "unchanged": unchanged,
        "conflicts": conflicts or [],
        "unlinked": unlinked or [],
        "deactivated": deactivated,
        "codes_cleared": codes_cleared,
        "realm_adopted": realm_adopted,
        "restored": restored,
        "values_too_long": values_too_long or [],
        "names_shortened": names_shortened or [],
        "email_changes_staged": email_changes_staged,
        "email_changes_held": email_changes_held or [],
        "realm": realm,
    }


def _norm_name(value: object) -> str:
    return " ".join(str(value or "").split()).casefold()


def _identity_keys(record: dict) -> tuple[tuple[str, str], tuple[str, str]]:
    """The two identities a record can be recognised by: its normalised name
    and its tax id (either blank when absent)."""
    return (
        ("name", _norm_name(record.get("name"))),
        ("tax_id", (record.get("tax_id") or "").strip()),
    )


def _same_vendor(vendor: Vendor, record: dict, unique_in: Counter | None = None) -> bool:
    """Is the pulled ``record`` recognisably the supplier ``vendor`` was linked
    to? The evidence a link from another realm must show to be kept: the same
    name (case and spacing aside), or the same non-blank tax id. With
    ``unique_in`` (the pull's identity counts) that name or tax id must also
    belong to no other record in the pull."""
    name_key, tax_key = _identity_keys(record)

    def holds(key: tuple[str, str]) -> bool:
        return unique_in is None or unique_in[key] == 1

    if name_key[1] and name_key[1] == _norm_name(vendor.name) and holds(name_key):
        return True
    return bool(tax_key[1]) and tax_key[1] == (vendor.tax_id or "").strip() and holds(tax_key)


async def _audit_synced(
    db: AsyncSession,
    *,
    vendor: Vendor,
    organization_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    erp_vendor_id: str,
    change: str,
    extra: dict | None = None,
) -> None:
    """One append-only row per vendor the sync actually changed.

    ``change`` distinguishes what this sync does: ``created`` (a new payee
    row), ``updated`` (fields refreshed on a row already linked to the ERP —
    ``extra`` says when that cleared a legacy ``code`` or deactivated it),
    ``linked`` (a manually-created vendor adopted by the ERP id, which can also
    promote it out of ``unverified``), ``unlinked`` (a link from another ERP
    company dropped; ``erp_vendor_id`` is the id it held, and ``kept`` says it
    was filed in ``vendor_erp_links`` for that company), ``realm_changed`` (the
    same supplier found under the same id in the new company) and ``restored``
    (a link kept from an earlier connection to this company put back). ``extra``
    carries the realms involved, which name ERP companies, not people.

    PII-free: the vendor's name and code — the same two fields the
    ``vendor.created`` row already records — plus the ERP's own identifier.
    Never ``tax_id``, ``address``, ``email`` or ``phone``, all of which the ERP
    payload carries and this sync writes onto the row (the email only on a row
    it creates; on any other it is staged, and that request's own
    ``vendor.email_change_requested`` row records the domains, §643).
    """
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=organization_id,
        actor_id=actor_id,
        action="vendor.synced_from_erp",
        entity_type="vendor",
        entity_id=vendor.id,
        details={
            "change": change,
            "erp_vendor_id": erp_vendor_id,
            "name": vendor.name,
            "code": vendor.code,
            **(extra or {}),
        },
    )
