"""Operator: set (or clear) the URL a workspace's mailed links are built on.

``brand.tenant_url_template`` is operator-set only (decisions §703): no API
writes it, and the link resolver ignores a value without the operator marker
this script stores beside it. Run it only once the host is confirmed to be
the customer's (DNS and TLS live, per the custom-domain runbook). It takes
https only, refuses a host under the platform's own domain, and records the
change in the workspace's audit trail first.

    python scripts/set_tenant_url_template.py --slug acme --url https://ap.acme.example
    python scripts/set_tenant_url_template.py --slug acme --clear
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
from app.services.brand_template import (  # noqa: E402
    OperatorTemplateRefused,
    set_operator_template,
)


async def _run(slug: str, url: str | None) -> int:
    async with control_session_factory() as s:
        org = (
            await s.execute(select(Organization).where(Organization.slug == slug))
        ).scalar_one_or_none()
        if org is None:
            print(f"No workspace {slug!r}.", file=sys.stderr)
            return 1
        try:
            await set_operator_template(s, org, url)
        except OperatorTemplateRefused as exc:
            print(str(exc), file=sys.stderr)
            return 2
        await s.commit()
    print("Cleared." if url is None else "Set.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--slug", required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--url")
    group.add_argument("--clear", action="store_true")
    args = parser.parse_args()
    return asyncio.run(_run(args.slug, None if args.clear else args.url))


if __name__ == "__main__":
    raise SystemExit(main())
