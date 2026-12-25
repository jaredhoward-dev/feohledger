"""Sub-processor change notices: what is owed, and sending it now.

The sweep behind ``FEOH_SUBPROCESSOR_NOTICES_ENABLED`` sends these on its own
(`services/subprocessor_notices.py`, `docs/decisions.md` §321). This is the
operator's view of the same ledger, and a way to send without waiting a tick:

    python scripts/subprocessor_notices.py list    # owed organisations + open partial deliveries
    python scripts/subprocessor_notices.py send    # send everything owed, now
    python scripts/subprocessor_notices.py record ENTRY_ID ORG_ID \
        --channel missed-administrators|privacy-contact|contract-contact \
        --by NAME [--sent-on YYYY-MM-DD]

``send`` is the sweep's own tick — idempotent, so running it beside the sweep
cannot notify an organisation twice. Exit 1 when any organisation failed.

``record`` is the last step of the by-hand procedure
(`docs/founder-runbooks/subprocessor-notice-delivery.md`, decisions §594): after
you have emailed a notice the sweep could not deliver, it writes the tenant's
audit row (and, for an organisation with no administrator, the ledger row), which
is what clears the alert. Exit 2 when the record is refused.
"""

import argparse
import asyncio
import sys
import uuid
from datetime import UTC, date, datetime
from pathlib import Path

# Anchor THIS checkout's `backend/` on sys.path before `app` is imported below.
# See the identical preamble in create_tenant.py for why (a worktree reusing the
# primary checkout's venv otherwise resolves `app` to the WRONG tree, silently).
if str(Path(__file__).resolve().parent.parent) not in sys.path:
    sys.path.insert(1, str(Path(__file__).resolve().parent.parent))

from app.database import control_session_factory  # noqa: E402
from app.services.subprocessor_changelog import long_date  # noqa: E402
from app.services.subprocessor_notices import (  # noqa: E402
    MANUAL_CHANNELS,
    ManualDeliveryRefused,
    owed_notices,
    record_manual_delivery,
    run_notices_once,
    unresolved_partial_deliveries,
    without_administrator,
)


async def _list() -> int:
    async with control_session_factory() as db:
        owed = await owed_notices(db, now=datetime.now(UTC))
        without_admin = await without_administrator(
            db, [org_id for item in owed for org_id in item.organization_ids]
        )
        partial = await unresolved_partial_deliveries(db)
    if not owed:
        print("No published change-log entry needs notice.")
    for item in owed:
        effective = long_date(item.entry.effective_on) if item.entry.effective_on else "?"
        print(
            f"{item.entry.id}  effective {effective}  "
            f"{len(item.organization_ids)} organisation(s) not yet notified"
        )
        # Nobody the sweep can email: only the by-hand procedure reaches these.
        for org_id in item.organization_ids:
            if org_id in without_admin:
                print(f"{item.entry.id}  organisation {org_id}  no active administrator")
    # A notice that went out is never re-sent, so a recipient the provider
    # refused is only ever reachable by hand: list them for the operator (ids
    # and counts — the ledger holds no address) until a resend is recorded.
    for row in partial:
        print(
            f"{row.entry_id}  organisation {row.organization_id}  sent "
            f"{row.sent_at:%Y-%m-%d} to {row.recipients}, "
            f"{row.failed_recipients} recipient(s) not reached"
            f"{' (privacy contact not reached)' if row.privacy_contact_not_reached else ''}"
        )
    return 0


async def _record(args: argparse.Namespace) -> int:
    try:
        org_id = uuid.UUID(args.org_id)
        sent_on = date.fromisoformat(args.sent_on) if args.sent_on else datetime.now(UTC).date()
    except ValueError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    async with control_session_factory() as db:
        try:
            notice_id = await record_manual_delivery(
                db,
                args.entry_id,
                org_id,
                channel=args.channel,
                recorded_by=args.by,
                sent_on=sent_on,
            )
        except ManualDeliveryRefused as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 2
    print(f"recorded by-hand delivery of {args.entry_id} to organisation {org_id} ({notice_id})")
    return 0


async def _send() -> int:
    async with control_session_factory() as db:
        result = await run_notices_once(db)
    print(
        f"notified {result.organizations_notified} organisation(s) "
        f"({result.emails_sent} email(s)); late={result.late_notices}; "
        f"recipients not reached={result.failed_recipients}; "
        f"without an administrator={result.organizations_without_admin}; "
        f"failed={result.failures}"
    )
    return 1 if result.failures else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="show entries and organisations still owed a notice")
    sub.add_parser("send", help="send every owed notice now")
    record = sub.add_parser("record", help="record a notice you delivered by hand")
    record.add_argument("entry_id")
    record.add_argument("org_id")
    record.add_argument("--channel", required=True, choices=MANUAL_CHANNELS)
    record.add_argument("--by", required=True, help="your name: who sent it")
    record.add_argument("--sent-on", help="YYYY-MM-DD you sent it (default today, UTC)")
    args = parser.parse_args(argv)
    if args.command == "record":
        return asyncio.run(_record(args))
    return asyncio.run(_list() if args.command == "list" else _send())


if __name__ == "__main__":
    raise SystemExit(main())
