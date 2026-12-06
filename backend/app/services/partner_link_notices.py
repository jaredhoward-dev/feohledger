"""Tell a workspace's admins that a partner now manages it (decisions §679).

Since partner access is self-service, the consenting workspace's own link code
is the only gate on adoption. If that code reached the wrong partner, or a
workspace was provisioned under a partner its admins did not expect, the
workspace's admins must hear of it: every ``partner.parent_linked`` (attach and
provision) is followed by an in-app notice and an email (preference-gated, the
existing ``notify_event`` path) to the CHILD workspace's admins, naming the
partner.

Best-effort and after the link has committed: a notice never undoes a link,
and the link is already in both audit trails. Runs on its own session against
the child's tenant database, so nothing the caller holds is touched.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy.ext.asyncio import async_sessionmaker

from app.database import get_tenant_engine

logger = logging.getLogger(__name__)


async def notify_partner_linked(
    *,
    child_org_id: uuid.UUID,
    child_db_name: str,
    child_name: str,
    partner_name: str,
) -> int:
    """Notify the child's admins; how many were notified (0 on any failure).
    Never raises."""
    try:
        from app.api.deps import ROLE_ADMIN
        from app.models.notification import EVENT_PARTNER_LINKED
        from app.services.notification_dispatch import notify_event, resolve_role_user_ids
        from app.services.notification_templates import render_partner_linked

        recipients = await resolve_role_user_ids(child_org_id, ROLE_ADMIN)
        if not recipients:
            return 0

        def _render(locale: str | None = None):
            return render_partner_linked(
                partner_name=partner_name, workspace_name=child_name, locale=locale
            )

        factory = async_sessionmaker(get_tenant_engine(child_db_name), expire_on_commit=False)
        async with factory() as db:
            notified = await notify_event(
                db,
                correlation_id=uuid.uuid4(),
                organization_id=child_org_id,
                event_type=EVENT_PARTNER_LINKED,
                entity_id=None,
                entity_type="organization",
                recipient_user_ids=recipients,
                rendered=_render(),
                localized=_render,
            )
            await db.commit()
        return notified or 0
    except Exception:  # noqa: BLE001 — a notice must never fail the link it announces
        logger.exception("partner-linked notice failed for child_org=%s", child_org_id)
        return 0
