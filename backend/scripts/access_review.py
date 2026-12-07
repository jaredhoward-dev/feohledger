"""Quarterly access-review export — every user × role × organization.

Output is a CSV the security officer hands to the auditor (or attaches to
the compliance vendor's evidence locker). Each row is one user-role pair in one
workspace (roles are held per membership, #614 Phase 2);
users without roles get one row with an empty role column so the report is
still complete.

Run from `backend/`:

    python scripts/access_review.py                       # writes to stdout
    python scripts/access_review.py --out review.csv      # writes to file
    python scripts/access_review.py --include-inactive    # includes deactivated users

This is part of the SOC 2 prerequisite checklist
(`docs/soc2-readiness.md` § Identity, access, and authentication).
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import sys
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import selectinload

# Anchor THIS checkout's `backend/` on sys.path before `app` is imported below.
# Run as a script, sys.path[0] is `scripts/`, so `app` is not on sys.path at
# all — and a worktree reusing the primary checkout's `backend/.venv` resolves
# it through the editable install's baked-in `__editable___backend_0_1_0_finder`,
# acting on the WRONG tree with nothing on screen to say so. Inserted at 1 so
# the script's own directory keeps priority; idempotent, and a no-op in the
# checkout the venv was installed from.
#
# Deliberately NOT hoisted into a variable: ruff's E402 exempts `sys.path`
# manipulation before imports but not an assignment beside it, so naming the
# path here turns every import below into a lint error.
# See `frontend/tests-e2e/README.md` § Running from a worktree.
if str(Path(__file__).resolve().parent.parent) not in sys.path:
    sys.path.insert(1, str(Path(__file__).resolve().parent.parent))

from app.database import control_engine, control_session_factory
from app.models.membership import Membership
from app.models.organization import Organization
from app.models.user import User


async def collect_rows(*, include_inactive: bool) -> list[dict]:
    """One row per membership-role pair (#614 Phase 2): a person's roles are
    held per workspace, so an account in two workspaces reviews as two sets of
    rows, each under the workspace that granted them. Joins org for the report.
    """
    async with control_session_factory() as session:
        query = (
            select(Membership, User, Organization)
            .join(User, User.id == Membership.user_id)
            .join(Organization, Organization.id == Membership.organization_id)
            .options(selectinload(Membership.roles))
        )
        if not include_inactive:
            query = query.where(Membership.is_active.is_(True), User.is_active.is_(True))
        query = query.order_by(User.email, Organization.slug)

        result = await session.execute(query)
        members = result.all()

    rows: list[dict] = []
    for membership, user, org in members:
        sso = "yes" if user.sso_provider else "no"
        mfa = "yes" if user.mfa_enabled else "no"
        active = user.is_active and membership.is_active
        common = {
            "user_id": str(user.id),
            "email": user.email,
            "full_name": user.full_name,
            "is_active": "yes" if active else "no",
            "must_change_password": "yes" if user.must_change_password else "no",
            "mfa_enabled": mfa,
            "sso_provider": user.sso_provider or "",
            "organization_id": str(membership.organization_id),
            "organization_name": org.name,
            "organization_slug": org.slug,
            "uses_sso": sso,
            "created_at": user.created_at.isoformat() if user.created_at else "",
        }
        if not membership.roles:
            rows.append({**common, "role": ""})
            continue
        for role in membership.roles:
            rows.append({**common, "role": role.name})

    return rows


def write_csv(rows: list[dict], out) -> None:
    fieldnames = [
        "user_id",
        "email",
        "full_name",
        "role",
        "organization_id",
        "organization_name",
        "organization_slug",
        "is_active",
        "must_change_password",
        "mfa_enabled",
        "uses_sso",
        "sso_provider",
        "created_at",
    ]
    writer = csv.DictWriter(out, fieldnames=fieldnames)
    writer.writeheader()
    writer.writerows(rows)


async def main(args: argparse.Namespace) -> None:
    rows = await collect_rows(include_inactive=args.include_inactive)
    if args.out:
        with open(args.out, "w", newline="") as f:
            write_csv(rows, f)
        print(
            f"Wrote {len(rows)} row(s) to {args.out} "
            f"(generated at {datetime.now(UTC).isoformat()})",
            file=sys.stderr,
        )
    else:
        write_csv(rows, sys.stdout)
    await control_engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", help="CSV output path; default stdout")
    parser.add_argument(
        "--include-inactive",
        action="store_true",
        help="Include deactivated users (default: active only)",
    )
    asyncio.run(main(parser.parse_args()))
