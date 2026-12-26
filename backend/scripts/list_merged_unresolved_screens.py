"""List retired vendors that took an unresolved sanctions hit into a merge — read-only.

Thin wrapper around ``app.services.merged_screening_holds.merged_unresolved_screens``
(``docs/decisions.md`` §979). Before decisions §946 a vendor merge refused only a
duplicate whose payments were blocked, so a duplicate with a ``review`` screen,
or a ``match`` unblocked by hand, was merged and its invoices left that hold.
This prints each such retired vendor with the vendor its invoices are on now, so
a reviewer can look at that vendor. What to do with a row is
``backend/docs/vendor-management.md`` § Vendors merged with an unresolved screen.

It writes nothing: every tenant session is opened ``READ ONLY``. It prints
vendor ids, the screening status and two dates. Never a name, a tax id, an
address or bank details.

Usage (from ``backend/``, against the deployment's control-plane database):

    python scripts/list_merged_unresolved_screens.py                 # every tenant
    python scripts/list_merged_unresolved_screens.py --tenant acme   # one tenant
    python scripts/list_merged_unresolved_screens.py --json          # one JSON document

Exit codes: 0 nothing found, 1 at least one vendor listed, 2 bad arguments or no
tenant with that slug, 3 the control plane or a tenant database could not be
read (the list is incomplete; never read it as clean).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

# Anchor THIS checkout's `backend/` on sys.path before `app` is imported below.
# See the identical preamble in create_tenant.py for why.
if str(Path(__file__).resolve().parent.parent) not in sys.path:
    sys.path.insert(1, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.database import _make_tenant_url, control_engine, control_session_factory
from app.db_engine import create_async_engine
from app.models.organization import Organization
from app.services.merged_screening_holds import MergedUnresolvedScreen, merged_unresolved_screens

EXIT_CLEAN = 0
EXIT_FOUND = 1
EXIT_USAGE = 2
EXIT_UNREADABLE = 3


@dataclass
class Report:
    """What one run found. ``unreadable`` holds the slugs whose database could
    not be read, so an incomplete list never exits as a clean one."""

    tenants_read: int = 0
    rows: list[tuple[str, MergedUnresolvedScreen]] = field(default_factory=list)
    unreadable: list[str] = field(default_factory=list)

    @property
    def exit_code(self) -> int:
        if self.unreadable:
            return EXIT_UNREADABLE
        return EXIT_FOUND if self.rows else EXIT_CLEAN


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="List vendors merged into another while their sanctions screen was an "
        "undecided match or review. Read-only; prints ids, never names."
    )
    parser.add_argument("--tenant", default=None, help="Tenant slug, e.g. 'acme'. Default: all.")
    parser.add_argument("--json", action="store_true", help="One JSON document on stdout.")
    return parser


async def tenants(slug: str | None) -> list[tuple[str, str]]:
    """``(slug, database name)`` of the tenants to read, from the control plane."""
    query = select(Organization.slug, Organization.db_name).order_by(Organization.slug)
    if slug is not None:
        query = query.where(Organization.slug == slug)
    async with control_session_factory() as ctrl:
        return [(row.slug, row.db_name) for row in (await ctrl.execute(query)).all()]


async def read_tenant(db_name: str) -> list[MergedUnresolvedScreen]:
    engine = create_async_engine(_make_tenant_url(db_name), pool_size=1, max_overflow=0)
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as db:
            # The first statement of the transaction: the database itself
            # refuses a write from here on.
            await db.execute(text("SET TRANSACTION READ ONLY"))
            try:
                return await merged_unresolved_screens(db)
            finally:
                await db.rollback()
    finally:
        await engine.dispose()


async def collect(slug: str | None) -> Report:
    report = Report()
    for tenant_slug, db_name in await tenants(slug):
        try:
            found = await read_tenant(db_name)
        except Exception as exc:  # noqa: BLE001
            # Whatever it was, this tenant was not read: a traceback would exit
            # 1, which means "vendors listed". No connection, a tenant behind on
            # migrations, an RDS IAM token that could not be minted. The
            # exception's class only: a driver message can quote a DSN.
            print(f"{tenant_slug}: could not be read ({type(exc).__name__}).", file=sys.stderr)
            report.unreadable.append(tenant_slug)
            continue
        report.tenants_read += 1
        report.rows.extend((tenant_slug, row) for row in found)
    return report


def render_text(report: Report) -> str:
    lines = []
    for tenant_slug, row in report.rows:
        lines.append(
            f"tenant={tenant_slug} retired_vendor={row.vendor_id} "
            f"status={row.screening_status} "
            f"last_screened={_or_dash(row.last_screened_at)} "
            f"merged_at={_or_dash(row.merged_at)} "
            f"merged_into={row.merged_into_vendor_id} "
            f"canonical={row.canonical_vendor_id or 'unresolved'} "
            f"screened_after_merge={'yes' if row.screened_after_merge else 'no'}"
        )
    lines.append(
        f"{len(report.rows)} retired vendor(s) with an undecided match or review, "
        f"in {report.tenants_read} tenant(s) read."
    )
    if report.rows:
        lines.append(
            "Have each canonical vendor reviewed: backend/docs/vendor-management.md "
            "§ Vendors merged with an unresolved screen."
        )
    return "\n".join(lines)


def render_json(report: Report) -> str:
    return json.dumps(
        {
            "tenants_read": report.tenants_read,
            "unreadable_tenants": report.unreadable,
            "count": len(report.rows),
            "rows": [{"tenant": slug, **row.as_dict()} for slug, row in report.rows],
        },
        sort_keys=True,
    )


def _or_dash(value) -> str:
    return value.isoformat() if value is not None else "-"


async def run(slug: str | None, *, as_json: bool) -> int:
    try:
        report = await collect(slug)
    except Exception as exc:  # noqa: BLE001
        print(f"The control plane could not be read ({type(exc).__name__}).", file=sys.stderr)
        return EXIT_UNREADABLE
    if slug is not None and not report.tenants_read and not report.unreadable:
        print(f"No organization with slug {slug!r}.", file=sys.stderr)
        return EXIT_USAGE
    print(render_json(report) if as_json else render_text(report))
    if report.unreadable:
        print(
            f"INCOMPLETE: {len(report.unreadable)} tenant(s) could not be read: "
            f"{', '.join(report.unreadable)}.",
            file=sys.stderr,
        )
    return report.exit_code


async def _main() -> int:
    args = build_parser().parse_args()
    try:
        return await run(args.tenant, as_json=args.json)
    finally:
        await control_engine.dispose()


if __name__ == "__main__":
    sys.exit(asyncio.run(_main()))
