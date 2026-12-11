"""Rule-based duplicate detection normalizes case + whitespace.

The always-on first-gate duplicate check (services/invoice_warnings) used
strict byte-equality on vendor_name + invoice_number, so a re-submission that
differed only in casing or a trailing space sailed through as unique. These
realdb tests prove the normalized (lower + trim) match catches it, and that a
genuinely different invoice number is NOT a false positive.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select, update

from app.models.invoice import Invoice, InvoiceStatus
from app.services.invoice_warnings import refresh_warnings

TENANT = "a"


async def _default_entity_id(s):
    from app.models.entity import Entity

    return (await s.execute(select(Entity.id).where(Entity.is_default))).scalar_one()


async def _add_invoice(mk, org_id, *, vendor, number, amount="123.45", invoice_date=None):
    """Adds the invoice and returns its id."""
    async with mk() as s:
        ent = await _default_entity_id(s)
        inv = Invoice(
            organization_id=org_id,
            entity_id=ent,
            vendor_name=vendor,
            invoice_number=number,
            amount=Decimal(amount),
            currency="USD",
            invoice_date=invoice_date,
            status=InvoiceStatus.new,
        )
        s.add(inv)
        await s.commit()
        return inv.id


@pytest.mark.asyncio
async def test_duplicate_detection_normalizes_case_and_whitespace(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    # First invoice, canonical casing/spacing.
    await _add_invoice(mk, org_id, vendor="ZZ Normalize Co", number="ZZ-DUP-1")

    # Second invoice differs ONLY by case + a trailing space — a duplicate that
    # strict equality missed.
    async with mk() as s:
        ent = await _default_entity_id(s)
        dup = Invoice(
            organization_id=org_id,
            entity_id=ent,
            vendor_name="zz normalize co",
            invoice_number="ZZ-DUP-1 ",
            amount=Decimal("123.45"),
            currency="USD",
            status=InvoiceStatus.new,
        )
        s.add(dup)
        await s.flush()
        warnings = await refresh_warnings(s, dup)
        await s.commit()

    assert any(w["type"] == "duplicate" for w in warnings), warnings


@pytest.mark.asyncio
async def test_distinct_invoice_number_is_not_flagged_duplicate(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    await _add_invoice(mk, org_id, vendor="ZZ Distinct Co", number="ZZ-UNIQUE-A")

    async with mk() as s:
        ent = await _default_entity_id(s)
        other = Invoice(
            organization_id=org_id,
            entity_id=ent,
            vendor_name="ZZ Distinct Co",
            invoice_number="ZZ-UNIQUE-B",  # genuinely different number
            amount=Decimal("123.45"),
            currency="USD",
            status=InvoiceStatus.new,
        )
        s.add(other)
        await s.flush()
        warnings = await refresh_warnings(s, other)
        await s.commit()

    assert not any(w["type"] == "duplicate" for w in warnings), warnings


@pytest.mark.asyncio
async def test_duplicate_matched_by_vendor_id_across_name_spellings(realdb):
    """A vendor with two name spellings (same STABLE vendor_id) resending the
    same invoice number must be flagged — the vendor_id leg catches what the
    free-text vendor_name match misses."""
    from app.models.vendor import Vendor

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)

    async with mk() as s:
        ent = await _default_entity_id(s)
        vendor = Vendor(
            organization_id=org_id,
            entity_id=ent,
            name="ZZ Acme Corp",
            status="active",
        )
        s.add(vendor)
        await s.flush()
        vendor_id = vendor.id
        first = Invoice(
            organization_id=org_id,
            entity_id=ent,
            vendor_id=vendor_id,
            vendor_name="ZZ Acme Corp",
            invoice_number="ZZ-VID-1",
            amount=Decimal("123.45"),
            currency="USD",
            status=InvoiceStatus.new,
        )
        s.add(first)
        await s.commit()

    async with mk() as s:
        ent = await _default_entity_id(s)
        # Same vendor_id, a DIFFERENT name spelling, same invoice number.
        dup = Invoice(
            organization_id=org_id,
            entity_id=ent,
            vendor_id=vendor_id,
            vendor_name="ZZ Acme Corporation",  # differs from "ZZ Acme Corp"
            invoice_number="ZZ-VID-1",
            amount=Decimal("123.45"),
            currency="USD",
            status=InvoiceStatus.new,
        )
        s.add(dup)
        await s.flush()
        warnings = await refresh_warnings(s, dup)
        await s.commit()

    assert any(w["type"] == "duplicate" for w in warnings), warnings


# ---------- Pure normalization rule (no DB) -------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("INV-001", "inv-1"),
        ("inv-1", "inv-1"),
        ("INV-001 ", "inv-1"),
        ("INV 001", "inv-1"),
        ("INV_001", "inv-1"),
        ("INV--001", "inv-1"),
        ("INV.001", "inv-1"),
        ("#001", "1"),
        ("001", "1"),
        ("000", "0"),  # a digit run never collapses to nothing
        ("INV-0", "inv-0"),
        ("INV-100", "inv-100"),  # only LEADING zeros go
        ("2026-0007", "2026-7"),
        ("INV-1-2", "inv-1-2"),  # separator runs collapse, they don't vanish
        ("INV-12", "inv-12"),
        (None, None),
        ("", None),
        ("   ", None),
        ("---", None),
    ],
)
def test_normalize_invoice_number(raw, expected):
    from app.services.invoice_warnings import normalize_invoice_number

    assert normalize_invoice_number(raw) == expected


def test_normalize_keeps_genuinely_different_numbers_apart():
    """The line between 'normalize' and 'guess'.

    Non-digit characters are never stripped, so a shared numeric tail is not
    enough to collide two numbers.
    """
    from app.services.invoice_warnings import normalize_invoice_number as n

    assert n("INV-1") != n("PO-1")
    assert n("INV-1") != n("INV-2")
    assert n("INV-1-2") != n("INV-12")
    assert n("INV-100") != n("INV-1")


def test_letter_skeleton_is_a_superset_invariant():
    """Anything that normalizes equal must share the SQL prefilter's skeleton,
    or the prefilter would drop real matches."""
    from app.services.invoice_warnings import (
        invoice_number_letter_skeleton,
        normalize_invoice_number,
    )

    pairs = [("INV-001", "inv-1"), ("2026-0007", "2026/7"), ("#001", "1")]
    for a, b in pairs:
        assert normalize_invoice_number(a) == normalize_invoice_number(b), (a, b)
        assert invoice_number_letter_skeleton(a) == invoice_number_letter_skeleton(b), (a, b)


# ---------- Leading-zero duplicates against a real tenant DB --------------


@pytest.mark.asyncio
async def test_leading_zero_variant_is_flagged_duplicate(realdb):
    """`INV-001` then `INV-1` from the same vendor is one payable, not two."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    await _add_invoice(mk, org_id, vendor="ZZ Leading Zero Co", number="ZZLZ-001")

    async with mk() as s:
        ent = await _default_entity_id(s)
        dup = Invoice(
            organization_id=org_id,
            entity_id=ent,
            vendor_name="ZZ Leading Zero Co",
            invoice_number="ZZLZ-1",
            amount=Decimal("123.45"),
            currency="USD",
            status=InvoiceStatus.new,
        )
        s.add(dup)
        await s.flush()
        warnings = await refresh_warnings(s, dup)
        await s.commit()

    assert any(w["type"] == "duplicate" for w in warnings), warnings


@pytest.mark.asyncio
async def test_leading_zero_variant_raises_one_deduped_exception(realdb):
    """The widened match reuses `_ensure_exception`, so a recompute must not
    pile up a second `duplicate` row."""
    from app.models.exception import Exception as APException

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    await _add_invoice(mk, org_id, vendor="ZZ Dedupe Co", number="ZZDD-0042")

    async with mk() as s:
        ent = await _default_entity_id(s)
        dup = Invoice(
            organization_id=org_id,
            entity_id=ent,
            vendor_name="ZZ Dedupe Co",
            invoice_number="ZZDD-42",
            amount=Decimal("123.45"),
            currency="USD",
            status=InvoiceStatus.new,
        )
        s.add(dup)
        await s.flush()
        await refresh_warnings(s, dup)
        await refresh_warnings(s, dup)  # recompute — must not duplicate the row
        await s.commit()
        dup_id = dup.id

    async with mk() as s:
        rows = (
            (
                await s.execute(
                    select(APException).where(
                        APException.invoice_id == dup_id,
                        APException.exception_type == "duplicate",
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(rows) == 1, rows


@pytest.mark.asyncio
async def test_leading_zero_variant_from_another_vendor_is_not_flagged(realdb):
    """Normalization widens the match, so the vendor scope is what keeps it
    safe — a different supplier's `INV-1` is not our `INV-001`."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    await _add_invoice(mk, org_id, vendor="ZZ Vendor One", number="ZZXV-0007")

    async with mk() as s:
        ent = await _default_entity_id(s)
        other = Invoice(
            organization_id=org_id,
            entity_id=ent,
            vendor_name="ZZ Vendor Two",  # different supplier entirely
            invoice_number="ZZXV-7",
            amount=Decimal("123.45"),
            currency="USD",
            status=InvoiceStatus.new,
        )
        s.add(other)
        await s.flush()
        warnings = await refresh_warnings(s, other)
        await s.commit()

    assert not any(w["type"] == "duplicate" for w in warnings), warnings


@pytest.mark.asyncio
async def test_trailing_zero_number_is_not_flagged_duplicate(realdb):
    """`ZZTZ-100` must not collide with `ZZTZ-1` — only leading zeros go."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    await _add_invoice(mk, org_id, vendor="ZZ Trailing Co", number="ZZTZ-1")

    async with mk() as s:
        ent = await _default_entity_id(s)
        other = Invoice(
            organization_id=org_id,
            entity_id=ent,
            vendor_name="ZZ Trailing Co",
            invoice_number="ZZTZ-100",
            amount=Decimal("123.45"),
            currency="USD",
            status=InvoiceStatus.new,
        )
        s.add(other)
        await s.flush()
        warnings = await refresh_warnings(s, other)
        await s.commit()

    assert not any(w["type"] == "duplicate" for w in warnings), warnings


# ---------- Possible duplicates: below the gate, advisory -------------------
#
# A rebill that drops a separator (`INV001`) or grows a letter suffix
# (`INV-001A`) is not the same string once normalized, and must not be: §77
# keeps separators so `INV-1-2` and `INV-12` stay apart at the gate. Those
# near-matches, and a same vendor + amount + date under a new number, get an
# `info` warning of type `duplicate_possible` instead, with no exception.


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ("INV001", "INV-001", True),
        ("INV-001A", "INV-001", True),
        ("INV-001", "INV-001-rev", True),
        ("inv 1", "INV-001", True),
        ("INV-1-2", "INV-12", True),
        ("INV-12", "INV-123", False),  # a digit suffix is another number
        ("INV-1", "PO-1", False),
        ("INV-100", "INV-1", False),
        ("INV-1ABCD", "INV-1", False),  # suffix longer than three letters
        ("ABC", "ABCD", False),  # no digits: nothing to anchor a rebill on
    ],
)
def test_invoice_numbers_nearly_match(a, b, expected):
    from app.services.invoice_warnings import invoice_numbers_nearly_match

    assert invoice_numbers_nearly_match(a, b) is expected
    assert invoice_numbers_nearly_match(b, a) is expected


def test_digit_skeleton_is_a_superset_invariant_of_a_near_match():
    """The SQL prefilter must keep every near-match, or it drops real ones."""
    from app.services.invoice_warnings import (
        invoice_number_digit_skeleton,
        invoice_numbers_nearly_match,
    )

    for a, b in [("INV001", "INV-001"), ("INV-001A", "INV-001"), ("INV-1-02", "INV-12")]:
        assert invoice_numbers_nearly_match(a, b), (a, b)
        assert invoice_number_digit_skeleton(a) == invoice_number_digit_skeleton(b), (a, b)


async def _refresh_new(mk, org_id, *, vendor, number, amount="123.45", invoice_date=None):
    async with mk() as s:
        ent = await _default_entity_id(s)
        inv = Invoice(
            organization_id=org_id,
            entity_id=ent,
            vendor_name=vendor,
            invoice_number=number,
            amount=Decimal(amount),
            currency="USD",
            invoice_date=invoice_date,
            status=InvoiceStatus.new,
        )
        s.add(inv)
        await s.flush()
        warnings = await refresh_warnings(s, inv)
        await s.commit()
        return inv.id, warnings


@pytest.mark.asyncio
@pytest.mark.parametrize("rebill", ["ZZPD-001A", "ZZPD001", "zzpd 001-b"])
async def test_a_rebilled_number_is_a_possible_duplicate_not_a_gate_hit(realdb, rebill):
    """`INV001` / `INV-001A` against a stored `INV-001`: the gate stays silent
    (§77), and the reviewer is told it looks like a rebill."""
    from app.models.exception import Exception as APException

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor = f"ZZ Possible Dup {rebill}"
    await _add_invoice(mk, org_id, vendor=vendor, number="ZZPD-001")

    inv_id, warnings = await _refresh_new(mk, org_id, vendor=vendor, number=rebill, amount="99.10")

    assert not any(w["type"] == "duplicate" for w in warnings), warnings
    possible = [w for w in warnings if w["type"] == "duplicate_possible"]
    assert [(w["code"], w["severity"]) for w in possible] == [
        ("possible_duplicate_invoice_number", "info")
    ], warnings
    async with mk() as s:
        rows = (
            (await s.execute(select(APException).where(APException.invoice_id == inv_id)))
            .scalars()
            .all()
        )
    assert not any(r.exception_type == "duplicate" for r in rows)


@pytest.mark.asyncio
async def test_same_vendor_amount_and_date_is_a_possible_duplicate(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor = "ZZ Same Terms Co"
    day = date(2026, 3, 14)
    await _add_invoice(
        mk, org_id, vendor=vendor, number="ZZST-77", amount="4210.33", invoice_date=day
    )

    _, warnings = await _refresh_new(
        mk, org_id, vendor=vendor, number="ZZST-9001", amount="4210.33", invoice_date=day
    )

    codes = [w["code"] for w in warnings if w["type"] == "duplicate_possible"]
    assert codes == ["possible_duplicate_same_amount_and_date"], warnings


@pytest.mark.asyncio
async def test_a_different_number_amount_or_date_is_not_a_possible_duplicate(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor = "ZZ Not Possible Co"
    await _add_invoice(
        mk, org_id, vendor=vendor, number="ZZNP-12", amount="10.01", invoice_date=date(2026, 3, 1)
    )

    _, warnings = await _refresh_new(
        mk, org_id, vendor=vendor, number="ZZNP-123", amount="10.01", invoice_date=date(2026, 3, 2)
    )

    assert not any(w["type"] in {"duplicate", "duplicate_possible"} for w in warnings), warnings


@pytest.mark.parametrize(
    ("warning_type", "flagged"),
    [
        # The exact finding is judged by its exception, never its warning:
        # the warning is re-derived on every refresh and outlives a resolve.
        ("duplicate", False),
        ("duplicate_possible", True),
        ("duplicate_similar", True),
        ("po_overbilled", False),
        ("missing_field", False),
    ],
)
def test_advisory_duplicate_strengths_are_judged_by_their_warning(warning_type, flagged):
    """Decisions §630: the near-match and semantic findings raise no exception,
    so their warning is what keeps the invoice from unattended approval."""
    from app.services.invoice_warnings import has_advisory_duplicate_warning

    inv = Invoice(
        currency="USD", warnings=[{"type": warning_type, "code": "x", "severity": "info"}]
    )
    assert has_advisory_duplicate_warning(inv) is flagged
    assert has_advisory_duplicate_warning(Invoice(currency="USD", warnings=[])) is False


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["resolve", "dismiss"])
async def test_an_exact_duplicate_cleared_by_a_person_can_be_approved_unattended(realdb, action):
    """The exact `duplicate` warning is rebuilt from the number on every
    refresh, so gating on it kept a cleared duplicate from unattended approval
    forever. Its open exception refuses; a person's resolve or dismiss lifts
    the refusal even though the warning still stands after the next refresh."""
    from app.models.exception import Exception as APException
    from app.services import invoice_warnings
    from app.services.exception_lifecycle import record_decision

    org_id = realdb.info(TENANT).org_id
    actor_id = realdb.info(TENANT).users["admin"]
    mk = realdb.sessionmaker(TENANT)
    vendor = f"ZZ Exact Dup Cleared {action}"
    await _add_invoice(mk, org_id, vendor=vendor, number="ZZEC-001")

    inv_id, warnings = await _refresh_new(mk, org_id, vendor=vendor, number="ZZEC-001")
    assert any(w["type"] == "duplicate" for w in warnings), warnings

    async with mk() as s:
        inv = await s.get(Invoice, inv_id)
        assert (
            await invoice_warnings.po_match_hold_refusal(
                s, inv, approver_id=None, org_settings=None
            )
            == invoice_warnings.UNATTENDED_APPROVAL_DUPLICATE
        )
        exc = (
            await s.execute(
                select(APException).where(
                    APException.invoice_id == inv_id,
                    APException.exception_type == "duplicate",
                    APException.status == "open",
                )
            )
        ).scalar_one()
        await record_decision(
            s,
            exception=exc,
            action=action,
            resolution="Checked with the supplier: a separate order.",
            actor_id=actor_id,
            actor_name="Admin",
            invoice=inv,
        )
        await s.commit()

    async with mk() as s:
        inv = await s.get(Invoice, inv_id)
        warnings = await refresh_warnings(s, inv)
        await s.commit()
        assert any(w["type"] == "duplicate" for w in warnings), warnings
        assert (
            await invoice_warnings.po_match_hold_refusal(
                s, inv, approver_id=None, org_settings=None
            )
            is None
        )


@pytest.mark.asyncio
async def test_a_possible_duplicate_is_never_approved_unattended(realdb):
    """The near-match raises no payment hold (§623), but the floor and
    extraction's auto-approve both ask `po_match_hold_refusal` before
    stamping, and it refuses while the finding stands (§630)."""
    from app.services import invoice_warnings

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor = "ZZ Possible Dup Unattended"
    await _add_invoice(mk, org_id, vendor=vendor, number="ZZPU-001")

    inv_id, warnings = await _refresh_new(
        mk, org_id, vendor=vendor, number="ZZPU001", amount="99.10"
    )
    assert any(w["type"] == "duplicate_possible" for w in warnings), warnings

    async with mk() as s:
        inv = await s.get(Invoice, inv_id)
        refusal = await invoice_warnings.po_match_hold_refusal(
            s, inv, approver_id=None, org_settings=None
        )
    assert refusal == invoice_warnings.UNATTENDED_APPROVAL_DUPLICATE


# ---------------------------------------------------------------------------
# Document-level duplicate: the same stored bytes on two bills (decisions §772)
#
# The number gate above has nothing to key on until a document is read; the
# digest `storage._put_object` records on `Invoice.file_sha256` does. Same
# entity only; a bill with no digest is never matched.
# ---------------------------------------------------------------------------

_DIGEST_A = "a" * 64
_DIGEST_B = "b" * 64


async def _add_document(mk, org_id, *, digest, number="", entity_id=None, refresh=False):
    """Adds a bill holding ``digest`` (blank fields, as an unread upload has) and
    returns ``(id, warnings)``; ``refresh`` runs the narrow document check on it."""
    from app.services.invoice_warnings import refresh_document_duplicate

    async with mk() as s:
        ent = entity_id if entity_id is not None else await _default_entity_id(s)
        inv = Invoice(
            organization_id=org_id,
            entity_id=ent,
            vendor_name="",
            invoice_number=number,
            amount=Decimal("0"),
            currency=None,
            status=InvoiceStatus.new,
            file_key=f"{org_id}/{uuid.uuid4()}/copy.pdf",
            file_sha256=digest,
        )
        s.add(inv)
        await s.flush()
        flag = await refresh_document_duplicate(s, inv) if refresh else None
        await s.commit()
        return inv.id, (list(inv.warnings or []) if refresh else flag)


async def _open_duplicate_rows(mk, invoice_id):
    from app.models.exception import Exception as APException

    async with mk() as s:
        return (
            (
                await s.execute(
                    select(APException).where(
                        APException.invoice_id == invoice_id,
                        APException.exception_type == "duplicate",
                        APException.status.in_(("open", "escalated")),
                    )
                )
            )
            .scalars()
            .all()
        )


@pytest.mark.asyncio
async def test_the_same_bytes_twice_in_one_entity_is_a_duplicate_document(realdb):
    """Neither bill has been read: no vendor, no number. The second upload is
    still flagged, names and links the first, and opens the payment-blocking
    `duplicate` exception (sandbox journey F05)."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    first_id, _ = await _add_document(mk, org_id, digest=_DIGEST_A)
    second_id, warnings = await _add_document(mk, org_id, digest=_DIGEST_A, refresh=True)

    docs = [w for w in warnings if w["code"] == "duplicate_document_unnumbered"]
    assert len(docs) == 1, warnings
    assert docs[0]["type"] == "duplicate"
    # The earlier bill nobody has read has no number: the sentence names none,
    # the link beside it is the pointer.
    assert docs[0]["related_invoices"] == [
        {
            "invoice_id": str(first_id),
            "invoice_number": "",
            "status": "new",
            "cross_entity": False,
        }
    ]
    rows = await _open_duplicate_rows(mk, second_id)
    assert len(rows) == 1
    assert rows[0].description_code == "duplicate_document_unnumbered"
    assert rows[0].finding_fingerprint not in (None, "stale")
    # The first bill is the original, not a duplicate of anything.
    assert await _open_duplicate_rows(mk, first_id) == []


@pytest.mark.asyncio
async def test_a_detached_document_is_neither_a_duplicate_nor_an_original(realdb):
    """Detaching a bill's file clears its digest and re-derives the finding
    (`DELETE /invoices/{id}/file` does the same three steps): the detached bill
    drops its document flag, and a later copy of the same bytes is flagged
    against the bill that still holds the document, not the empty one."""
    from app.services.invoice_warnings import refresh_document_duplicate

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    first_id, _ = await _add_document(mk, org_id, digest=_DIGEST_A)
    second_id, warnings = await _add_document(mk, org_id, digest=_DIGEST_A, refresh=True)
    assert [w["code"] for w in warnings] == ["duplicate_document_unnumbered"]

    async with mk() as s:
        second = await s.get(Invoice, second_id)
        second.file_key = None
        second.file_url = None
        second.file_sha256 = None
        flag = await refresh_document_duplicate(s, second)
        await s.commit()
        assert flag is None
        assert not [
            w for w in (second.warnings or []) if w.get("code", "").startswith("duplicate_document")
        ]
    # The row raised on the second bill no longer binds to anything it holds.
    assert all(r.finding_fingerprint == "stale" for r in await _open_duplicate_rows(mk, second_id))

    third_id, warnings = await _add_document(mk, org_id, digest=_DIGEST_A, refresh=True)
    docs = [w for w in warnings if w["code"] == "duplicate_document_unnumbered"]
    assert len(docs) == 1, warnings
    assert [r["invoice_id"] for r in docs[0]["related_invoices"]] == [str(first_id)]
    assert await _open_duplicate_rows(mk, first_id) == []
    assert len(await _open_duplicate_rows(mk, third_id)) == 1


@pytest.mark.asyncio
async def test_a_read_original_is_named_by_its_number(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    await _add_document(mk, org_id, digest=_DIGEST_B, number="ZZ-DOC-ORIGINAL")
    _, warnings = await _add_document(mk, org_id, digest=_DIGEST_B, refresh=True)

    docs = [w for w in warnings if w["code"] == "duplicate_document"]
    assert len(docs) == 1, warnings
    assert docs[0]["params"] == {"invoiceNumber": "ZZ-DOC-ORIGINAL"}
    assert "ZZ-DOC-ORIGINAL" in docs[0]["message"]


@pytest.mark.asyncio
async def test_the_full_refresh_derives_the_document_duplicate_too(realdb):
    """`refresh_warnings` rebuilds its categories from scratch; the document
    finding is one of them, so the read's own refresh keeps it."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    digest = "c" * 64
    await _add_document(mk, org_id, digest=digest)
    async with mk() as s:
        ent = await _default_entity_id(s)
        inv = Invoice(
            organization_id=org_id,
            entity_id=ent,
            vendor_name="ZZ Doc Vendor",
            invoice_number="ZZ-DOC-FULL",
            amount=Decimal("10.00"),
            currency="USD",
            status=InvoiceStatus.ready_for_review,
            file_key=f"{org_id}/{uuid.uuid4()}/copy.pdf",
            file_sha256=digest,
        )
        s.add(inv)
        await s.flush()
        warnings = await refresh_warnings(s, inv)
        await s.commit()
    assert any(w["code"] == "duplicate_document_unnumbered" for w in warnings), warnings


@pytest.mark.asyncio
async def test_the_same_bytes_in_another_entity_is_not_a_duplicate_document(realdb):
    """Another entity's identical document is that entity's own payable
    (decisions §40): no finding, no exception."""
    from app.models.entity import Entity

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    async with mk() as s:
        other = Entity(
            organization_id=org_id,
            name=f"ZZ Doc Entity {uuid.uuid4().hex[:6]}",
            slug=f"zd{uuid.uuid4().hex[:6]}",
            is_default=False,
        )
        s.add(other)
        await s.commit()
        other_id = other.id
    digest = "d" * 64
    await _add_document(mk, org_id, digest=digest, entity_id=other_id)
    second_id, warnings = await _add_document(mk, org_id, digest=digest, refresh=True)

    assert not any(w["type"] == "duplicate" for w in warnings), warnings
    assert await _open_duplicate_rows(mk, second_id) == []


@pytest.mark.asyncio
async def test_a_bill_with_no_digest_is_never_matched(realdb):
    """NULL on either side: a bill stored before migration 0179, or one with no
    document, accuses nothing and is accused of nothing."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    await _add_document(mk, org_id, digest=None)
    second_id, warnings = await _add_document(mk, org_id, digest=None, refresh=True)

    assert not any(w["type"] == "duplicate" for w in warnings), warnings
    assert await _open_duplicate_rows(mk, second_id) == []


@pytest.mark.asyncio
async def test_both_gates_share_one_duplicate_row(realdb):
    """A bill the number gate AND the document gate flag carries two warnings
    and ONE open `duplicate` exception, and the second gate does not retire the
    first's row (its facts still hold)."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    digest = "e" * 64
    await _add_document(mk, org_id, digest=digest, number="ZZ-DOC-BOTH")
    async with mk() as s:
        ent = await _default_entity_id(s)
        inv = Invoice(
            organization_id=org_id,
            entity_id=ent,
            vendor_name="",
            invoice_number="ZZ-DOC-BOTH",
            amount=Decimal("0"),
            currency=None,
            status=InvoiceStatus.new,
            file_key=f"{org_id}/{uuid.uuid4()}/copy.pdf",
            file_sha256=digest,
        )
        s.add(inv)
        await s.flush()
        # Blank vendor: the number gate needs one, so key it as a read would.
        inv.vendor_name = "ZZ Doc Both Vendor"
        async with mk() as s2:
            await s2.execute(
                update(Invoice)
                .where(Invoice.file_sha256 == digest, Invoice.id != inv.id)
                .values(vendor_name="ZZ Doc Both Vendor")
            )
            await s2.commit()
        warnings = await refresh_warnings(s, inv)
        await s.commit()
        inv_id = inv.id

    codes = {w["code"] for w in warnings if w["type"] == "duplicate"}
    assert codes == {"duplicate_invoice_number", "duplicate_document"}, warnings
    rows = await _open_duplicate_rows(mk, inv_id)
    assert len(rows) == 1
    assert rows[0].description_code == "duplicate_invoice_number"


@pytest.mark.asyncio
async def test_one_verdict_covers_both_duplicate_gates(realdb):
    """Both gates flag a bill and share one row. A person dismisses that row;
    the next refresh must not open a second `duplicate` row from the document
    gate's own stamp (the re-raise after clearance §366 stops)."""
    from app.models.exception import Exception as APException
    from app.services.exception_lifecycle import record_decision

    org_id = realdb.info(TENANT).org_id
    actor_id = realdb.info(TENANT).users["admin"]
    mk = realdb.sessionmaker(TENANT)
    digest = "f" * 64
    await _add_document(mk, org_id, digest=digest, number="ZZ-DOC-VERDICT")
    async with mk() as s:
        ent = await _default_entity_id(s)
        inv = Invoice(
            organization_id=org_id,
            entity_id=ent,
            vendor_name="ZZ Doc Verdict Vendor",
            invoice_number="ZZ-DOC-VERDICT",
            amount=Decimal("0"),
            currency=None,
            status=InvoiceStatus.new,
            file_key=f"{org_id}/{uuid.uuid4()}/copy.pdf",
            file_sha256=digest,
        )
        s.add(inv)
        await s.flush()
        async with mk() as s2:
            await s2.execute(
                update(Invoice)
                .where(Invoice.file_sha256 == digest, Invoice.id != inv.id)
                .values(vendor_name="ZZ Doc Verdict Vendor")
            )
            await s2.commit()
        warnings = await refresh_warnings(s, inv)
        await s.commit()
        inv_id = inv.id
    assert {w["code"] for w in warnings if w["type"] == "duplicate"} == {
        "duplicate_invoice_number",
        "duplicate_document",
    }
    rows = await _open_duplicate_rows(mk, inv_id)
    assert len(rows) == 1

    async with mk() as s:
        inv = await s.get(Invoice, inv_id)
        exc = await s.get(APException, rows[0].id)
        await record_decision(
            s,
            exception=exc,
            action="dismiss",
            resolution="One order, one bill; the copy was re-sent.",
            actor_id=actor_id,
            actor_name="Admin",
            invoice=inv,
        )
        await s.commit()

    async with mk() as s:
        inv = await s.get(Invoice, inv_id)
        warnings = await refresh_warnings(s, inv)
        await s.commit()
    # Both sentences still stand on the bill (the facts have not moved)...
    assert {w["code"] for w in warnings if w["type"] == "duplicate"} == {
        "duplicate_invoice_number",
        "duplicate_document",
    }
    # ...and nothing re-blocks it: the person judged these two bills once.
    assert await _open_duplicate_rows(mk, inv_id) == []


@pytest.mark.asyncio
async def test_two_concurrent_stores_of_one_document_do_not_both_miss(realdb):
    """Two bills store the same bytes at the same moment. Without the advisory
    lock each look-up ran before the other's commit and neither was flagged;
    with it the second waits on the first and sees it."""
    import asyncio

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    digest = "0" * 63 + "1"

    async def _store(hold: asyncio.Event | None, go: asyncio.Event | None):
        async with mk() as s:
            ent = await _default_entity_id(s)
            inv = Invoice(
                organization_id=org_id,
                entity_id=ent,
                vendor_name="",
                invoice_number="",
                amount=Decimal("0"),
                currency=None,
                status=InvoiceStatus.new,
                file_key=f"{org_id}/{uuid.uuid4()}/copy.pdf",
                file_sha256=digest,
            )
            s.add(inv)
            await s.flush()
            from app.services.invoice_warnings import refresh_document_duplicate

            flag = await refresh_document_duplicate(s, inv)
            if hold is not None:
                hold.set()  # looked, and holding the lock uncommitted
                await go.wait()
            await s.commit()
            return inv.id, flag

    first_looked = asyncio.Event()
    release_first = asyncio.Event()
    first = asyncio.create_task(_store(first_looked, release_first))
    await first_looked.wait()
    # The second store must block on the lock, not run its look-up past the
    # uncommitted first; `pg_stat_activity` is the signal, never a sleep.
    second = asyncio.create_task(_store(None, None))
    from tests.test_portal_resubmit import _wait_for_lock_waiter_or_done

    assert await _wait_for_lock_waiter_or_done(mk, second), "second store did not wait"
    release_first.set()
    first_id, first_flag = await first
    second_id, second_flag = await second

    assert first_flag is None
    assert second_flag is not None and second_flag["code"] == "duplicate_document_unnumbered"
    assert [r["invoice_id"] for r in second_flag["related_invoices"]] == [str(first_id)]
    assert len(await _open_duplicate_rows(mk, second_id)) == 1


def test_the_document_fingerprint_follows_the_file_and_no_other_stamp_moves():
    """DB-free. The document codes hash `file_sha256` (a replaced file is a new
    finding); `duplicate_invoice_number`'s payload is unchanged, so no stamp
    written before §772 is judged stale by it. The two document codes share
    ONE stamp: which of them is used depends on the other bill (read yet or
    not), so a verdict given while the original was unread holds once its
    number is keyed in."""
    from app.services.invoice_warnings import finding_fingerprint

    shared = Invoice(invoice_number="", vendor_name="", currency=None, file_sha256="c" * 64)
    assert finding_fingerprint(shared, "duplicate_document_unnumbered") == finding_fingerprint(
        shared, "duplicate_document"
    )

    inv = Invoice(
        invoice_number="X-1",
        vendor_name="V",
        amount=Decimal("1.00"),
        currency="USD",
        status=InvoiceStatus.new,
        file_sha256=_DIGEST_A,
    )
    doc_a = finding_fingerprint(inv, "duplicate_document", {"invoiceNumber": "X-0"})
    number_a = finding_fingerprint(inv, "duplicate_invoice_number")
    inv.file_sha256 = _DIGEST_B
    assert finding_fingerprint(inv, "duplicate_document", {"invoiceNumber": "X-0"}) != doc_a
    assert finding_fingerprint(inv, "duplicate_invoice_number") == number_a
    # The displayed number is not a fact of the finding (an edit to the
    # original's number must not re-raise it): only the file is.
    assert finding_fingerprint(inv, "duplicate_document", {"invoiceNumber": "X-9"}) == (
        finding_fingerprint(inv, "duplicate_document", {"invoiceNumber": "X-0"})
    )
