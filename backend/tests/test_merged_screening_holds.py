"""The list of retired vendors that took an unresolved sanctions hit into a merge
(decisions §979; `services/merged_screening_holds`, and the operator script
`scripts/list_merged_unresolved_screens.py` that prints it).

Before decisions §946 a merge let through a duplicate whose screen was a `review`
or a hand-unblocked `match`, and its invoices left that hold. The list is how
those vendors are found afterwards.

The first half needs the dev Postgres (``pnpm db:up``); the rendering and exit
code tests at the bottom need nothing.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError

from app.models.entity import Entity
from app.models.sanctions_adjudication import SanctionsAdjudication
from app.models.sanctions_check import SanctionsCheck
from app.models.vendor import Vendor
from app.services.merged_screening_holds import (
    UNRESOLVED_SCREENING_STATUSES,
    MergedUnresolvedScreen,
    merged_unresolved_screens,
)
from app.services.sanctions_adjudication import ADJUDICABLE_SCREENING_STATUSES
from scripts import list_merged_unresolved_screens as script

TENANT = "a"
MERGED_AT = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)
SCREENED_BEFORE = MERGED_AT - timedelta(days=30)


async def _vendor(
    realdb,
    *,
    status: str = "clear",
    merged_into: uuid.UUID | None = None,
    merged_at: datetime | None = MERGED_AT,
    screened_at: datetime | None = SCREENED_BEFORE,
) -> uuid.UUID:
    """A vendor row in the state a merge leaves (or, unmerged, an ordinary one)."""
    info = realdb.info(TENANT)
    async with realdb.sessionmaker(TENANT)() as s:
        entity_id = (await s.execute(select(Entity.id).where(Entity.is_default))).scalar_one()
        vendor = Vendor(
            organization_id=info.org_id,
            entity_id=entity_id,
            name=f"Vendor {uuid.uuid4().hex[:6]}",
            code=uuid.uuid4().hex[:8],
            status="inactive" if merged_into else "active",
            screening_status=status,
            last_screened_at=screened_at,
            merged_into_vendor_id=merged_into,
            merged_at=merged_at if merged_into else None,
        )
        s.add(vendor)
        await s.commit()
        return vendor.id


async def _adjudicate(realdb, vendor_id: uuid.UUID) -> None:
    """An active adjudication covering the vendor's stored screen, as
    `sanctions_adjudication.adjudicate` leaves it: the row and the pointer."""
    info = realdb.info(TENANT)
    async with realdb.sessionmaker(TENANT)() as s:
        check = SanctionsCheck(
            vendor_id=vendor_id,
            organization_id=info.org_id,
            provider="mock",
            check_type="manual",
            result="review_required",
        )
        s.add(check)
        await s.flush()
        adjudication = SanctionsAdjudication(
            organization_id=info.org_id,
            vendor_id=vendor_id,
            sanctions_check_id=check.id,
            provider="mock",
            result="review_required",
            fingerprint=uuid.uuid4().hex * 2,
            reason="Different entity: registration number does not match.",
            adjudicated_by_user_id=uuid.uuid4(),
        )
        s.add(adjudication)
        await s.flush()
        vendor = await s.get(Vendor, vendor_id)
        vendor.screening_adjudication_id = adjudication.id
        await s.commit()


async def _listed(realdb) -> dict[uuid.UUID, MergedUnresolvedScreen]:
    async with realdb.sessionmaker(TENANT)() as s:
        return {row.vendor_id: row for row in await merged_unresolved_screens(s)}


async def test_a_merged_vendor_with_an_undecided_review_is_listed_with_its_canonical(realdb):
    canonical = await _vendor(realdb)
    retired = await _vendor(realdb, status="review", merged_into=canonical)

    row = (await _listed(realdb))[retired]

    assert row.screening_status == "review"
    assert row.merged_into_vendor_id == canonical
    assert row.canonical_vendor_id == canonical
    assert row.merged_at == MERGED_AT
    assert row.last_screened_at == SCREENED_BEFORE
    assert row.screened_after_merge is False


async def test_a_merged_vendor_with_a_match_unblocked_by_hand_is_listed(realdb):
    canonical = await _vendor(realdb)
    retired = await _vendor(realdb, status="match", merged_into=canonical)

    assert (await _listed(realdb))[retired].screening_status == "match"


async def test_an_adjudicated_merged_vendor_is_not_listed(realdb):
    canonical = await _vendor(realdb)
    retired = await _vendor(realdb, status="review", merged_into=canonical)
    await _adjudicate(realdb, retired)

    assert retired not in await _listed(realdb)


@pytest.mark.parametrize("status", ["clear", "unscreened"])
async def test_a_merged_vendor_with_no_hit_is_not_listed(realdb, status):
    canonical = await _vendor(realdb)
    retired = await _vendor(realdb, status=status, merged_into=canonical)

    assert retired not in await _listed(realdb)


async def test_an_unmerged_vendor_with_a_review_is_not_listed(realdb):
    """Its hold still reads its own invoices; the review queue already has it."""
    flagged = await _vendor(realdb, status="review")

    assert flagged not in await _listed(realdb)


async def test_a_merge_chain_reports_the_final_canonical(realdb):
    final = await _vendor(realdb)
    middle = await _vendor(realdb, merged_into=final)
    retired = await _vendor(realdb, status="review", merged_into=middle)

    listed = await _listed(realdb)

    assert listed[retired].merged_into_vendor_id == middle
    assert listed[retired].canonical_vendor_id == final
    assert middle not in listed, "the middle vendor's own screen is clear"


async def test_a_chain_that_cannot_be_followed_is_listed_without_a_canonical(realdb):
    """The vendor it names is gone: still listed, never dropped."""
    retired = await _vendor(realdb, status="review", merged_into=uuid.uuid4())

    assert (await _listed(realdb))[retired].canonical_vendor_id is None


async def test_a_hit_recorded_after_the_merge_is_marked(realdb):
    canonical = await _vendor(realdb)
    retired = await _vendor(
        realdb,
        status="review",
        merged_into=canonical,
        screened_at=MERGED_AT + timedelta(days=2),
    )

    assert (await _listed(realdb))[retired].screened_after_merge is True


async def test_the_script_reads_a_tenant_in_a_read_only_transaction(realdb, monkeypatch):
    canonical = await _vendor(realdb)
    retired = await _vendor(realdb, status="review", merged_into=canonical)
    db_name = realdb.info(TENANT).db_name

    assert retired in {row.vendor_id for row in await script.read_tenant(db_name)}

    async def writes(db):
        vendor = await db.get(Vendor, retired)
        vendor.screening_status = "clear"
        await db.flush()
        return []

    monkeypatch.setattr(script, "merged_unresolved_screens", writes)
    with pytest.raises(DBAPIError, match="read-only transaction"):
        await script.read_tenant(db_name)
    assert retired in await _listed(realdb)


# ── No database below ───────────────────────────────────────────────────────


def test_the_statuses_are_the_ones_the_merge_refuses():
    assert UNRESOLVED_SCREENING_STATUSES == ADJUDICABLE_SCREENING_STATUSES


def _row(**overrides) -> MergedUnresolvedScreen:
    values = {
        "vendor_id": uuid.UUID(int=1),
        "screening_status": "review",
        "last_screened_at": SCREENED_BEFORE,
        "merged_at": MERGED_AT,
        "merged_into_vendor_id": uuid.UUID(int=2),
        "canonical_vendor_id": uuid.UUID(int=3),
        "screened_after_merge": False,
    }
    return MergedUnresolvedScreen(**{**values, **overrides})


def test_a_row_carries_ids_a_status_and_dates_and_nothing_else():
    """The whole payload, pinned: a name, tax id, address or bank field added
    to the row fails here."""
    assert _row().as_dict() == {
        "vendor_id": str(uuid.UUID(int=1)),
        "screening_status": "review",
        "last_screened_at": SCREENED_BEFORE.isoformat(),
        "merged_at": MERGED_AT.isoformat(),
        "merged_into_vendor_id": str(uuid.UUID(int=2)),
        "canonical_vendor_id": str(uuid.UUID(int=3)),
        "screened_after_merge": False,
    }


def test_the_text_report_names_the_tenant_both_vendors_and_the_canonical():
    report = script.Report(tenants_read=2, rows=[("acme", _row())])

    first, summary, pointer = script.render_text(report).splitlines()

    assert first == (
        f"tenant=acme retired_vendor={uuid.UUID(int=1)} status=review "
        f"last_screened={SCREENED_BEFORE.isoformat()} merged_at={MERGED_AT.isoformat()} "
        f"merged_into={uuid.UUID(int=2)} canonical={uuid.UUID(int=3)} "
        "screened_after_merge=no"
    )
    assert summary.startswith("1 retired vendor(s)")
    assert "vendor-management.md" in pointer


def test_an_unfollowable_chain_and_missing_dates_print_as_such():
    report = script.Report(
        tenants_read=1,
        rows=[("acme", _row(canonical_vendor_id=None, merged_at=None, last_screened_at=None))],
    )

    line = script.render_text(report).splitlines()[0]

    assert "canonical=unresolved" in line
    assert "merged_at=- " in line
    assert "last_screened=- " in line


def test_the_json_report_is_one_document():
    report = script.Report(tenants_read=1, rows=[("acme", _row())], unreadable=["globex"])

    doc = json.loads(script.render_json(report))

    assert doc["count"] == 1
    assert doc["tenants_read"] == 1
    assert doc["unreadable_tenants"] == ["globex"]
    assert doc["rows"] == [{"tenant": "acme", **_row().as_dict()}]


def test_exit_codes_gate_a_release_check():
    """Clean is 0, a finding is 1, and a tenant that could not be read is never
    clean, with or without findings."""
    assert script.Report(tenants_read=3).exit_code == 0
    assert script.Report(tenants_read=3, rows=[("acme", _row())]).exit_code == 1
    assert script.Report(tenants_read=2, unreadable=["globex"]).exit_code == 3
    assert script.Report(rows=[("acme", _row())], unreadable=["globex"]).exit_code == 3


async def test_a_tenant_that_fails_in_an_unexpected_way_is_unreadable_not_listed(
    monkeypatch, capsys
):
    """A traceback exits 1, which means "vendors listed". An RDS IAM token that
    cannot be minted raises neither a driver nor an SQLAlchemy error."""

    class TokenError(Exception):
        pass

    async def one(_slug):
        return [("acme", "feoh_acme")]

    async def refuse(_db_name):
        raise TokenError("host=secret")

    monkeypatch.setattr(script, "tenants", one)
    monkeypatch.setattr(script, "read_tenant", refuse)
    assert await script.run(None, as_json=False) == 3
    monkeypatch.setattr(script, "tenants", refuse)
    assert await script.run(None, as_json=False) == 3
    err = capsys.readouterr().err
    assert "TokenError" in err
    assert "secret" not in err


def test_the_parser_reads_every_tenant_by_default():
    args = script.build_parser().parse_args([])
    assert args.tenant is None
    assert args.json is False
    assert script.build_parser().parse_args(["--tenant", "acme", "--json"]).json is True
