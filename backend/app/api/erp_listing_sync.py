"""The streamed walk both ERP sync endpoints run (decisions §610, §615).

``POST /api/vendors/sync-erp`` and ``POST /api/gl-accounts/sync-erp`` read
their collection the same way: :func:`base.read_listing_pages` over the
adapter's ``list_*_page``, each page before the last applied by the caller's
absence-free hook and committed at once (so a later page's failure keeps it),
and any failure answered as the coded refusal :func:`refusals.erp_pull_failure`
builds — which names ``pages_applied`` when a page was committed. Only the
hook differs, so it is the one thing each endpoint supplies.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable

from sqlalchemy.ext.asyncio import AsyncSession

from app.api.refusals import erp_pull_failure
from app.services.erp_adapters.base import ListingPage, read_listing_pages

logger = logging.getLogger(__name__)


async def read_listing_committing_pages[Row](
    db: AsyncSession,
    fetch_page: Callable[[str | None], Awaitable[ListingPage[Row]]],
    *,
    provider: str,
    collection: str,
    org_id: uuid.UUID,
    apply_page: Callable[[list[Row]], Awaitable[None]],
) -> list[Row]:
    """Every row of the listing once its walk reached the last page, or raise
    the sync's ``HTTPException`` (502 ``erp_listing_incomplete`` with
    ``pages_applied``, 429, 409, …). ``apply_page`` must do only what holds
    whatever the unread pages contain (update a record already linked by its id
    in this company); it runs on every page but the last, and is committed here.
    """

    async def commit_page(rows: list[Row]) -> None:
        await apply_page(rows)
        await db.commit()

    try:
        return await read_listing_pages(
            fetch_page,
            provider=provider,
            collection=collection,
            on_partial_page=commit_page,
        )
    except Exception as exc:
        logger.exception("ERP %s listing failed for org %s", collection, org_id)
        raise erp_pull_failure(exc) from exc
