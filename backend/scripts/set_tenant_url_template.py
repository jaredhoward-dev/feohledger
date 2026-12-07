"""Operator: set (or clear) the URL a workspace's mailed links are built on.

``brand.tenant_url_template`` is operator-set only (decisions §703): no API
writes it, and the link resolver ignores a value without the operator marker
this script stores beside it. Run it only once the host is confirmed to be
the customer's (DNS and TLS live, per the custom-domain runbook).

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
from sqlalchemy.orm.attributes import flag_modified  # noqa: E402

from app.database import control_session_factory  # noqa: E402
from app.models.organization import Organization  # noqa: E402
from app.schemas.organization import looks_like_http_url  # noqa: E402
from app.services.brand_template import MARKER, TEMPLATE_KEY  # noqa: E402


async def _run(slug: str, url: str | None) -> int:
    async with control_session_factory() as s:
        org = (
            await s.execute(select(Organization).where(Organization.slug == slug))
        ).scalar_one_or_none()
        if org is None:
            print(f"No workspace {slug!r}.", file=sys.stderr)
            return 1
        settings = dict(org.settings or {})
        brand = dict(settings.get("brand") or {})
        if url is None:
            brand.pop(TEMPLATE_KEY, None)
            brand.pop(MARKER, None)
        else:
            if not looks_like_http_url(url):
                print("Not an http(s) URL.", file=sys.stderr)
                return 2
            brand[TEMPLATE_KEY] = url
            brand[MARKER] = True
        settings["brand"] = brand
        org.settings = settings
        flag_modified(org, "settings")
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
