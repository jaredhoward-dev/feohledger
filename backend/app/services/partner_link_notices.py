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
        from app.services.email_text import name_for_email
        from app.services.notification_dispatch import notify_event, resolve_role_user_ids
        from app.services.notification_templates import render_partner_linked

        recipients = await resolve_role_user_ids(child_org_id, ROLE_ADMIN)
        if not recipients:
            return 0

        # Both names are typed by whoever created the workspaces, and the
        # notice is mailed from our address: one line each, no markup, no
        # link (decisions §703).
        partner_shown = name_for_email(partner_name, fallback="A partner")
        workspace_shown = name_for_email(child_name, fallback="your workspace")

        def _render(locale: str | None = None):
            return render_partner_linked(
                partner_name=partner_shown, workspace_name=workspace_shown, locale=locale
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


def owner_named_partner_email(
    *,
    to: str,
    full_name: str,
    actor_name: str,
    actor_email: str,
    child_name: str,
    owner_email: str,
):
    """To a partner's other admins: a colleague named a client workspace's
    owner (decisions §703). Whoever is named owner controls that workspace,
    so the firm's other admins hear of every naming."""
    from app.services.email_adapters.base import EmailMessage
    from app.services.email_text import address_for_email, name_for_email

    full_name = name_for_email(full_name, fallback="there")
    actor_name = name_for_email(actor_name, fallback="An admin of your firm")
    actor_email = address_for_email(actor_email)
    child_name = name_for_email(child_name, fallback="a client workspace")
    owner_email = address_for_email(owner_email)
    return EmailMessage(
        to=to,
        subject=f"An owner was named for {child_name}",
        body_text=(
            f"Hi {full_name},\n\n"
            f"{actor_name} ({actor_email}) named {owner_email} as the owner of "
            f"{child_name}, a client workspace your firm manages. The owner controls "
            "that workspace once they join.\n\n"
            "You are told because you are an admin of the firm. If that address is not "
            "the client's, check Client workspaces and your audit log.\n"
        ),
    )


async def notify_partner_admins_owner_named(
    *,
    partner_org_id: uuid.UUID,
    actor_user_id: uuid.UUID,
    child_name: str,
    owner_email: str,
) -> int:
    """After a partner names a client's owner (at provisioning, or later):
    email the partner's OTHER admins. Best-effort, on its own session; how
    many were sent (0 on any failure). Never raises."""
    sent = 0
    try:
        from app.database import control_session_factory
        from app.models.user import User
        from app.services.email_adapters import get_email_adapter
        from app.services.partner_staff import _holds_admin, _user_managers

        async with control_session_factory() as db:
            actor = await db.get(User, actor_user_id)
            if actor is None:
                return 0
            recipients = [
                u
                for u in await _user_managers(db, partner_org_id)
                if u.id != actor_user_id and await _holds_admin(db, u.id, partner_org_id)
            ]
            messages = [
                owner_named_partner_email(
                    to=u.email,
                    full_name=u.full_name,
                    actor_name=actor.full_name,
                    actor_email=actor.email,
                    child_name=child_name,
                    owner_email=owner_email,
                )
                for u in recipients
            ]
        for message in messages:
            try:
                await get_email_adapter().send(message)
                sent += 1
            except Exception as exc:  # noqa: BLE001 — the others still go
                logger.error("owner-named partner notice failed: %s", type(exc).__name__)
    except Exception:  # noqa: BLE001 — a notice never fails the naming it announces
        logger.exception("owner-named partner notices failed for partner_org=%s", partner_org_id)
    return sent
