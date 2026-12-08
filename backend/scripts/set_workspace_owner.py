"""Operator: set a workspace's owner (decisions §703, Owner model).

Ownership otherwise changes only by the owner's own transfer or a partner
handover; this is the operator's way to set one when neither can (a workspace
with no owner, an owner who has lost access, a client whose invitation
expired), once the person has been verified out of band. The address must be
an ACTIVE member of the workspace. Any pending partner handover ends. The
change is recorded in the workspace's audit trail first, with the reason.

A member whose access came through a partner, or whose admin role a partner's
people gave them, is refused (as owner nothing on the client's side could
remove them) unless ``--force-dependent`` says why they are the right person
anyway; that reason is recorded too.

    python scripts/set_workspace_owner.py --slug acme --email owner@acme.example \
        --reason "Ticket 1234: owner verified by phone"
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

# Anchor THIS checkout's `backend/` on sys.path before `app` is imported (the
# prologue `scripts/seed.py` explains; guarded by test_script_checkout_anchor).
if str(Path(__file__).resolve().parent.parent) not in sys.path:
    sys.path.insert(1, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from app.database import control_session_factory  # noqa: E402
from app.models.organization import Organization  # noqa: E402
from app.services.workspace_owner import (  # noqa: E402
    OperatorOwnerRefused,
    set_owner_by_operator,
)


async def _run(slug: str, email: str, reason: str, force_dependent: str | None = None) -> int:
    async with control_session_factory() as s:
        org = (
            await s.execute(select(Organization).where(Organization.slug == slug))
        ).scalar_one_or_none()
        if org is None:
            print(f"No workspace {slug!r}.", file=sys.stderr)
            return 1
        try:
            await set_owner_by_operator(s, org, email, reason, force_dependent=force_dependent)
        except OperatorOwnerRefused as exc:
            print(str(exc), file=sys.stderr)
            return 2
        await s.commit()
    print("Set.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--slug", required=True)
    parser.add_argument("--email", required=True)
    parser.add_argument("--reason", required=True)
    parser.add_argument(
        "--force-dependent",
        metavar="REASON",
        default=None,
        help="set a partner-path or partner-granted admin as owner anyway, and why",
    )
    args = parser.parse_args()
    return asyncio.run(_run(args.slug, args.email, args.reason, args.force_dependent))


if __name__ == "__main__":
    raise SystemExit(main())
