"""Notification dispatch — fan an invoice lifecycle event out to recipients.

Three effects per recipient, each gated by that recipient's preference IN THE
WORKSPACE THE EVENT HAPPENED IN (``memberships.notification_prefs``, #614
Phase 5, decisions §724): someone who muted approvals in workspace A still
gets them in B.

1. **in-app** — insert a `Notification` row into the *tenant* DB (the same
   session that owns the status transition, so it commits atomically with it).
2. **email** — build an `EmailMessage` and hand it to the configured email
   adapter (`console` by default — safe, no network, no secrets). This leg, and
   the chat post below it, run **after the caller commits** (see below).
3. **mobile push** — when the in-app row is on and the user has registered a
   phone FOR THEIR MEMBERSHIP IN THAT WORKSPACE (``memberships.device_tokens``,
   decisions §725), one short push per device through the configured push
   adapter (``mock`` by default). Post-commit, like email. A phone signed in
   to another workspace is not registered here and gets nothing, and a
   registration whose registering session has ended (expired, revoked,
   signed out) is dropped instead of sent to (decisions §807).

**The outbound legs run POST-COMMIT.** Everything that talks to a third party —
every email, and the single Slack/Teams post — is queued onto the caller's
session via `services/post_commit.enqueue_post_commit` and fired from
SQLAlchemy's `after_commit`. Before this, `transition_invoice` awaited the whole
fan-out *inside* the caller's still-open transaction: `payment_erp_sync` holds
`SELECT … FOR UPDATE` on the invoice and `review.approve_invoice` on the
`WorkflowInstance` until after the transition returns, so a hung chat webhook
held a row lock on a live invoice for its full 10-second timeout and N
recipients multiplied the email leg linearly. Nothing else about the contract
moved: the in-app `Notification` rows are still added to the caller's session
and still ride its commit, because those are DB writes and *should*. A
transaction that rolls back sends nothing, which is the correct semantics — we
no longer email people about a status change that never happened.

Both are **best-effort**. A failure here must never roll back or abort the
caller's status transition / audit write, so the whole dispatch is wrapped in a
guard and logs without PII (event type + notification id only, never the
recipient's email address or any invoice banking field).

**The two OUTBOUND send guards log the exception's class name, not
``logger.exception``.** `.exception()` / `exc_info=True` append the traceback —
and with it the exception's own text — no matter what the format string says,
and both transports raise errors that carry exactly what this module promises
not to log: httpx's ``HTTPStatusError`` embeds the request URL, which for a
Slack/Teams incoming webhook IS the credential, and ``SMTPRecipientsRefused``
embeds the addresses it refused. The remaining ``logger.exception`` calls here
wrap DB reads and template renders, whose exceptions carry row ids and SQL
rather than a credential or an address — there the traceback is the diagnostic
value, so it stays.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.notification import NOTIFICATION_EVENT_TYPES, Notification
from app.services.notification_templates import (
    InvoiceContext,
    RenderedNotification,
    render,
    render_open_invoice_link,
    render_open_run_link,
)
from app.services.post_commit import enqueue_post_commit
from app.utils.tenant_urls import invoice_url, payment_run_url

logger = logging.getLogger(__name__)

# Default channel state when a user hasn't set an explicit preference.
_DEFAULT_CHANNELS = {"email": True, "in_app": True}


def resolve_prefs(notification_prefs: dict | None, event_type: str) -> dict:
    """Resolve the effective {email, in_app} channels for an event type.

    Missing event or missing channel key falls back to "on" — opt-out, not
    opt-in, so a brand-new user gets notifications by default.
    """
    prefs = notification_prefs or {}
    event_prefs = prefs.get(event_type) or {}
    return {
        "email": bool(event_prefs.get("email", _DEFAULT_CHANNELS["email"])),
        "in_app": bool(event_prefs.get("in_app", _DEFAULT_CHANNELS["in_app"])),
    }


def membership_settings(user) -> tuple[uuid.UUID | None, dict, dict]:
    """``(membership id, notification_prefs, device_tokens)`` of the
    membership ``user`` is bound to: the settings of the workspace the event
    happened in.

    ``_load_recipients`` binds every user it returns to their membership in
    the event's workspace and refuses to load without one (decisions §807),
    so a recipient with no membership bound does not reach the dispatcher.
    Should one ever be passed here anyway, no workspace's settings apply:
    default channels and no push at all. Falling back to "some membership of
    the account" would send one workspace's notice to a phone signed in to
    another.
    """
    membership = getattr(user, "membership", None)
    if membership is None:
        return None, {}, {}
    return (
        getattr(membership, "id", None),
        getattr(membership, "notification_prefs", None) or {},
        getattr(membership, "device_tokens", None) or {},
    )


async def _load_recipients(
    recipient_user_ids: list[uuid.UUID],
    organization_id: uuid.UUID,
) -> dict[uuid.UUID, object]:
    """Load control-plane User rows for the given ids, keyed by id.

    Uses its own control-plane session (the caller's `db` is tenant-scoped),
    mirroring `approval_chain.resolve_assignee`.

    **Scoped to ``organization_id``** — `users` is control-plane, so an
    unscoped ``WHERE id IN (…)`` resolves accounts in EVERY tenant. The
    recipient loop below already documents that a wrong-org recipient must be
    skipped; that only holds if the query never returns one. Any id that
    reaches here from a caller that failed to scope its own lookup (the
    invoice-assign route did) is simply not found, so the notification — an
    email carrying this tenant's invoice number, vendor and amount — is never
    addressed outside the tenant it belongs to.

    **The workspace is required; ``None`` raises ``ValueError``** (decisions
    §807). There used to be an unscoped branch for "callers with no org in
    hand": it loaded accounts by id alone, in every workspace, bound to no
    membership, so each got the default channels whatever they had muted
    (§724). No production caller used it (every one goes through
    ``notify_event``, whose fourteen call sites each pass a NOT NULL
    ``organization_id`` column or a workspace id they were handed), so it
    was a door with nobody behind it, and the next caller to forget the
    workspace would have walked through it silently.

    "In the org" means an ACTIVE MEMBER of it (#614 Phase 2, decisions §698),
    each returned bound to that membership: an account whose home is
    elsewhere but who is a member here is found, and one this workspace has
    removed is not (the loop below skips an inactive recipient anyway).
    """
    from app.database import control_session_factory
    from app.models.user import User
    from app.services.memberships import bound_members, members_query

    if organization_id is None:
        raise ValueError("notification recipients are loaded for one workspace; none was given")
    unique_ids = list({uid for uid in recipient_user_ids if uid is not None})
    if not unique_ids:
        return {}

    async with control_session_factory() as ctrl_db:
        users = await bound_members(
            ctrl_db, members_query(organization_id).where(User.id.in_(unique_ids))
        )
    return {u.id: u for u in users}


async def _resolve_org_brand(organization_id: uuid.UUID):
    """Load an org's resolved white-label brand context (control plane).

    Returns the platform-default brand on any miss so the caller can always
    brand the email (the platform brand is a sensible default). Best-effort —
    never raises.
    """
    from app.database import control_session_factory
    from app.models.organization import Organization
    from app.services.branding import get_brand_context

    try:
        async with control_session_factory() as ctrl_db:
            result = await ctrl_db.execute(
                select(Organization.settings).where(Organization.id == organization_id)
            )
            org_settings = result.scalar_one_or_none()
    except Exception:  # noqa: BLE001 — brand is cosmetic; never break dispatch.
        return get_brand_context(None)
    return get_brand_context(org_settings)


async def _resolve_org_link_context(organization_id: uuid.UUID) -> tuple[str | None, dict]:
    """An org's tenant slug and settings blob (control plane), for the links an
    invoice email carries: the per-recipient Approve / Reject tokens bind the
    slug, and the "Open invoice" link needs the settings too, since a
    white-label tenant overrides its base URL under ``settings.brand``.
    ``(None, {})`` when the org is missing, so the caller omits the links."""
    from app.database import control_session_factory
    from app.models.organization import Organization

    async with control_session_factory() as ctrl_db:
        result = await ctrl_db.execute(
            select(Organization.slug, Organization.settings).where(
                Organization.id == organization_id
            )
        )
        row = result.first()
    if row is None:
        return None, {}
    slug, org_settings = row
    return slug, org_settings if isinstance(org_settings, dict) else {}


async def _resolve_org_chat_config(
    organization_id: uuid.UUID,
) -> tuple[dict, str | None, dict]:
    """Load an org's `settings.chat_notifications` config, its slug + its settings.

    Returns ``({}, None, {})`` on any miss so the caller can degrade to "no chat
    notification" without raising. The slug and the full settings blob together
    build the (PII-free) deep link into the tenant app — the blob because the
    tenant may override its own base URL under `settings.brand`, which is what
    keeps a white-label tenant's Slack/Teams approval link on its vanity host.
    """
    from app.database import control_session_factory
    from app.models.organization import Organization

    async with control_session_factory() as ctrl_db:
        result = await ctrl_db.execute(
            select(Organization.slug, Organization.settings).where(
                Organization.id == organization_id
            )
        )
        row = result.first()
    if row is None:
        return {}, None, {}
    slug, org_settings = row
    org_settings = org_settings if isinstance(org_settings, dict) else {}
    chat_config = org_settings.get("chat_notifications") or {}
    if not isinstance(chat_config, dict):
        return {}, slug, org_settings
    return chat_config, slug, org_settings


async def resolve_role_user_ids(organization_id: uuid.UUID, role_name: str) -> list[uuid.UUID]:
    """Return the ids of active members of an org holding a given role THERE.

    Used to fan a `paid` notification out to every AP manager. Runs against the
    control plane (where Users + Roles live). The grant is the `user_roles`
    junction, which is keyed by MEMBERSHIP (#614 Phase 2, decisions §698), so
    the role is read off the membership in THIS workspace only: an account that
    is ap_manager in another workspace and a clerk here is not an AP manager
    here. System roles have `organization_id IS NULL`, so we match the role by
    name and scope the *membership* by org instead. A money role HELD until
    the client confirms the person (`memberships.roles_held_at`, decisions
    §703) is not in force, so its holder is not asked to act on it: every
    money role (`api/permissions.money_role`), a custom one conferring a
    money permission included, by the same rule `roles_in_force` reads.
    """
    from app.api.permissions import money_role
    from app.database import control_session_factory
    from app.models.membership import Membership
    from app.models.user import Role, User, UserRole

    stmt = (
        select(User.id, Membership.roles_held_at, Role)
        .join(Membership, Membership.user_id == User.id)
        .join(UserRole, UserRole.membership_id == Membership.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(
            Membership.organization_id == organization_id,
            Membership.is_active.is_(True),
            User.is_active.is_(True),
            Role.name == role_name,
        )
    )
    async with control_session_factory() as ctrl_db:
        rows = (await ctrl_db.execute(stmt)).all()
    out: list[uuid.UUID] = []
    for user_id, held_at, role in rows:
        if held_at is not None and money_role(role):
            continue
        if user_id not in out:
            out.append(user_id)
    return out


async def resolve_permission_user_ids(
    organization_id: uuid.UUID, permission: str
) -> list[uuid.UUID]:
    """Return the ids of active users in an org whose EFFECTIVE permissions
    (``api/permissions.effective_permissions``: system roles by the static map,
    custom roles by their stored grant) include ``permission``.

    For a notice that tells its reader to do something a permission gates, so
    it reaches exactly the people the endpoint would let act — including a
    custom role granted it, and not a system role whose default lacks it
    (decisions §542). Runs against the control plane, like
    :func:`resolve_role_user_ids`. Effective permissions come from each
    person's membership roles in THIS workspace (#614 Phase 2).
    """
    from app.api.permissions import effective_permissions
    from app.database import control_session_factory
    from app.services.memberships import list_members

    async with control_session_factory() as ctrl_db:
        members = await list_members(ctrl_db, organization_id)
    return [user.id for user in members if permission in effective_permissions(user.roles)]


async def notify_event(
    db: AsyncSession,
    *,
    correlation_id: uuid.UUID,
    organization_id: uuid.UUID,
    event_type: str,
    entity_id: uuid.UUID | None,
    recipient_user_ids: list[uuid.UUID],
    invoice_ctx: InvoiceContext | None = None,
    rendered: RenderedNotification | None = None,
    actor_id: uuid.UUID | None = None,
    entity_type: str = "invoice",
    action_facts: str | None = None,
    localized: Callable[[str | None], RenderedNotification] | None = None,
) -> int:
    """Notify each recipient of `event_type`, gated by their preferences.

    ``action_facts`` is ``email_action_token.digest_of_invoice`` of the invoice
    an ``invoice_assigned`` message announces, computed by the caller from the
    row it holds. The approval email's Approve / Reject links bind it, so they
    act only on the version the message describes; without it no link is
    offered (decisions §263).

    Pass either ``invoice_ctx`` (the dispatcher renders the invoice template)
    or a pre-``rendered`` notification (for non-invoice events like contract
    renewals, which carry a different context). Exactly one is required.

    ``localized`` is optional, for a non-invoice event whose copy lives in the
    email catalogue: called with a recipient's locale, it returns that
    recipient's email copy (the payment-run notices). Without it a
    pre-``rendered`` event emails its English copy to everyone. The in-app row
    is always ``rendered``, the default-locale copy, as for invoice events.

    Never raises — all failures are swallowed and logged (without PII) so the
    caller's transaction is unaffected. The in-app rows are *added* to `db`
    (the caller's tenant session) but not committed here; the caller's existing
    commit flushes them alongside the status change + audit row. The email and
    chat legs are queued to run AFTER that commit (see the module docstring), so
    no third party's latency is charged to an open transaction holding row
    locks.

    **Returns the number of recipients something was actioned for** — an in-app
    row added, or an email queued. Most callers ignore it: for a status
    transition, "nobody had this event turned on" is a normal outcome. It exists
    for the callers that write a **suppress-forever marker** afterwards
    (``cash_flow_alerts``'s alerted-period marker, ``contract_renewal``'s
    ``renewal_alert_sent_at``). Both already skip the marker when they resolve
    zero recipients, but that only covers one of the ways this can silently
    reach nobody: the master switch being off, an unknown event type, a template
    render that raised, the recipient load failing, or every resolved recipient
    being inactive / opted out. Each of those returned ``None`` indistinguishably
    from success, so the caller stamped its marker and the finance leaders were
    never told about that period's projected cash shortfall — or that contract's
    renewal — for the rest of its life, with nothing counted as a failure. A
    number the caller can test is the only honest signal.
    """
    if not settings.notifications_enabled:
        return 0

    if organization_id is None:
        # Every channel is the workspace's: its preferences, its devices, its
        # brand. Without one there is nobody it is right to address (§807).
        logger.error("notify_event: no workspace given for event_type=%s — skipping", event_type)
        return 0

    if event_type not in NOTIFICATION_EVENT_TYPES:
        logger.warning("notify_event: unknown event_type=%s — skipping", event_type)
        return 0

    if rendered is None:
        if invoice_ctx is None:
            logger.warning("notify_event: no invoice_ctx or rendered for %s — skipping", event_type)
            return 0
        try:
            rendered = render(event_type, invoice_ctx)
        except Exception:  # noqa: BLE001 — never let a template bug break a transition
            logger.exception("notify_event: template render failed for event_type=%s", event_type)
            return 0

    try:
        users_by_id = await _load_recipients(recipient_user_ids, organization_id)
    except Exception:  # noqa: BLE001
        logger.exception("notify_event: failed loading recipients for event_type=%s", event_type)
        return 0

    from app.models.notification import EVENT_INVOICE_ASSIGNED

    # Split point. Everything from here to the end of the recipient loop is
    # IN-TRANSACTION work (the in-app `Notification` rows, which must ride the
    # caller's commit); the outbound sends are collected and handed to
    # `post_commit` instead of awaited here.
    email_targets: list[tuple[uuid.UUID, str, str | None]] = []
    #: (membership id, platform, device token, locale, account id, registering
    #: session's JTI) — one per device registered for the recipient's
    #: membership in THIS workspace.
    push_targets: list[tuple[uuid.UUID, str, str, str | None, uuid.UUID, str | None]] = []
    #: Recipients something was actioned for — see this function's docstring.
    notified = 0

    # De-dup recipients so a user who is both uploader and AP-manager gets one.
    for recipient_id in {uid for uid in recipient_user_ids if uid is not None}:
        user = users_by_id.get(recipient_id)
        if user is None:
            # Recipient no longer exists / wrong org — skip silently.
            continue
        if not getattr(user, "is_active", True):
            continue

        # This workspace's membership: its preferences and its devices, never
        # the account's in another workspace (decisions §724, §725).
        membership_id, prefs, devices = membership_settings(user)
        channels = resolve_prefs(prefs, event_type)

        if channels["in_app"]:
            db.add(
                Notification(
                    correlation_id=correlation_id,
                    organization_id=organization_id,
                    recipient_user_id=recipient_id,
                    event_type=event_type,
                    entity_type=entity_type,
                    entity_id=entity_id,
                    title=rendered.title,
                    body=rendered.body_text,
                )
            )

        if channels["email"] and getattr(user, "email", None):
            email_targets.append((recipient_id, user.email, getattr(user, "locale", None)))

        # Push surfaces the in-app notice on the user's phone, so it follows the
        # in-app preference rather than adding a fourth switch per event.
        if channels["in_app"]:
            for platform, registration in devices.items():
                if not isinstance(registration, dict):
                    continue
                token = registration.get("token")
                if token and membership_id is not None:
                    push_targets.append(
                        (
                            membership_id,
                            platform,
                            token,
                            getattr(user, "locale", None),
                            recipient_id,
                            registration.get("jti"),
                        )
                    )

        if channels["in_app"] or (channels["email"] and getattr(user, "email", None)):
            notified += 1

    wants_chat = entity_type == "invoice" and invoice_ctx is not None
    if not email_targets and not push_targets and not wants_chat:
        # In-app rows may still have been added above — `notified` counts them.
        return notified

    final_rendered = rendered

    async def _outbound() -> None:
        """The third-party legs — run after the caller's transaction commits."""
        # Resolve the tenant brand once for every email this dispatch sends (the
        # From display name + HTML header + support footer). Best-effort — falls
        # back to the platform brand on any miss.
        brand = await _resolve_org_brand(organization_id)

        # Every invoice email links to the invoice in the app ("Open invoice"),
        # whether or not it also carries Approve / Reject: a reviewer should be
        # able to look before deciding, and without the action signing key
        # this link is the only one. When an invoice is assigned for review and
        # the feature is configured, the reviewer's email also gets
        # per-recipient Approve/Reject links (the token binds to *that*
        # reviewer). Resolve the tenant once here; the per-recipient token is
        # built inside the loop. Best-effort — any miss just omits the links.
        tenant_slug: str | None = None
        open_url: str | None = None
        if entity_type == "payment_run":
            # A payment-run notice links to the run itself (its dialog over the
            # Runs tab), where it is approved or executed. Best-effort, like the
            # invoice link below.
            try:
                slug, org_settings = await _resolve_org_link_context(organization_id)
            except Exception:  # noqa: BLE001
                logger.exception("notify_event: failed resolving the tenant for run links")
                slug, org_settings = None, {}
            runs_url = payment_run_url(slug, org_settings, entity_id)
        else:
            runs_url = None
        if entity_type == "invoice" and entity_id is not None:
            try:
                slug, org_settings = await _resolve_org_link_context(organization_id)
            except Exception:  # noqa: BLE001
                logger.exception("notify_event: failed resolving the tenant for invoice links")
                slug, org_settings = None, {}
            open_url = invoice_url(slug, org_settings, entity_id)
            if (
                event_type == EVENT_INVOICE_ASSIGNED
                and settings.email_action_signing_key
                and action_facts is not None
            ):
                tenant_slug = slug

        for recipient_id, recipient_email, recipient_locale in email_targets:
            # Localize the email copy to the recipient's account-level locale
            # preference (DB `User.locale`). The in-app row above stays in the
            # default (English) `rendered` — the locale pref drives EMAIL only,
            # never in-app UI. We can only re-render per-locale when we have the
            # PII-free invoice context; a pre-`rendered` event (e.g. contract
            # renewal) keeps its English copy. Deep links / money / numbers are
            # placeholder-interpolated, so they're identical across locales.
            email_rendered = final_rendered
            if invoice_ctx is not None and recipient_locale:
                try:
                    email_rendered = render(event_type, invoice_ctx, locale=recipient_locale)
                except Exception:  # noqa: BLE001 — never let a locale render break the send
                    email_rendered = final_rendered
            elif localized is not None and recipient_locale:
                try:
                    email_rendered = localized(recipient_locale)
                except Exception:  # noqa: BLE001 — never let a locale render break the send
                    email_rendered = final_rendered
            email_subject = email_rendered.mail_subject
            email_text = email_rendered.mail_text
            email_html = email_rendered.body_html
            if open_url is not None:
                text_block, html_block = render_open_invoice_link(
                    open_url, brand, locale=recipient_locale
                )
                email_text = f"{email_text}\n\n{text_block}"
                email_html = f"{email_html or ''}{html_block}"
            if runs_url is not None:
                text_block, html_block = render_open_run_link(
                    runs_url, brand, locale=recipient_locale
                )
                email_text = f"{email_text}\n\n{text_block}"
                email_html = f"{email_html or ''}{html_block}"
            if tenant_slug is not None:
                from app.services.email_action_token import build_email_action_links

                links = build_email_action_links(
                    api_base_url=settings.api_public_url,
                    tenant_slug=tenant_slug,
                    invoice_id=entity_id,
                    actor_id=recipient_id,
                    facts=action_facts,
                    signing_key=settings.email_action_signing_key,
                    ttl_hours=settings.email_action_ttl_hours,
                )
                if links:
                    text_block, html_block = links
                    email_text = f"{email_text}\n\n{text_block}"
                    email_html = f"{email_html or ''}{html_block}"
            await _send_email_best_effort(
                recipient_email,
                email_subject,
                email_text,
                email_html,
                event_type=event_type,
                brand=brand,
            )

        # Chat fan-out (Slack / Teams) — a single channel post per event, not
        # per-recipient. Approval-lifecycle events only; entirely best-effort
        # and self-guarded so a chat-send failure never breaks anything.
        if wants_chat:
            # `entity_id` is generic on `notify_event` (it keys whatever
            # `entity_type` names); inside this branch it is provably the
            # invoice PK, so it crosses the boundary under that name.
            await _send_chat_best_effort(
                organization_id=organization_id,
                event_type=event_type,
                invoice_ctx=invoice_ctx,
                invoice_id=entity_id,
            )

        # Mobile push — one short notice per registered device. Title only
        # (the bell's line), plus opaque ids for the tap to open the screen.
        # Last, so a slow push service delays neither the emails nor the chat
        # post queued in this same job.
        push_policy = await _resolve_device_policy(organization_id) if push_targets else None
        for (
            push_membership_id,
            platform,
            token,
            recipient_locale,
            recipient_id,
            session_jti,
        ) in push_targets:
            # Only to a phone whose registering session is still live
            # (decisions §807): an ended one is dropped, not sent to.
            if push_policy is None:
                continue
            state = await _push_session_state(recipient_id, session_jti, push_policy)
            if state != "live":
                if state == "ended":
                    await drop_ended_session_device(
                        push_membership_id, platform, token, session_jti
                    )
                continue
            push_title = final_rendered.title
            if invoice_ctx is not None and recipient_locale:
                try:
                    push_title = render(event_type, invoice_ctx, locale=recipient_locale).title
                except Exception:  # noqa: BLE001 — never let a locale render break the send
                    push_title = final_rendered.title
            await _send_push_best_effort(
                membership_id=push_membership_id,
                organization_id=organization_id,
                platform=platform,
                token=token,
                title=push_title,
                event_type=event_type,
                entity_type=entity_type,
                entity_id=entity_id,
            )

    enqueue_post_commit(db, _outbound, name=f"notify-{event_type}")
    return notified


async def _send_email_best_effort(
    to: str,
    subject: str,
    body_text: str,
    body_html: str | None,
    *,
    event_type: str,
    brand=None,
) -> None:
    """Send one email, swallowing + logging (PII-free) any failure."""
    from app.services.email_adapters import EmailMessage, get_email_adapter

    try:
        adapter = get_email_adapter()
        await adapter.send(
            EmailMessage(
                to=to,
                subject=subject,
                body_text=body_text,
                body_html=body_html,
                brand=brand,
            )
        )
    except Exception as exc:  # noqa: BLE001
        # Event type + exception CLASS only, for the same reason as the chat
        # send below: `logger.exception` attaches the traceback whatever the
        # format string says, and an SMTP failure carries the addresses it
        # refused — `smtplib.SMTPRecipientsRefused` stringifies as
        # `{'someone@customer.com': (550, b'…')}`. That is exactly the recipient
        # address this call site has always promised not to log.
        logger.warning(
            "notify_event: email send failed for event_type=%s err=%s",
            event_type,
            type(exc).__name__,
        )


def push_data(
    organization_id: uuid.UUID,
    entity_type: str,
    entity_id: uuid.UUID | None,
    event_type: str,
) -> dict[str, str]:
    """The ``data`` map a push carries: opaque ids only, never content.

    The mobile app's tap handler (``PushService.openFromNotification``) opens
    the screen ``entity_type`` / ``event_type`` / ``entity_id`` name, as the
    in-app row does (decisions §1001). ``invoice_id`` repeats the id for app
    builds that read only that key.

    ``workspace_id`` is the organization's id, the one ``GET /api/auth/me``
    answers as ``organization_id``. A push outlives its session in the phone's
    tray, so the app opens the record only when the two match (decisions
    §1029). The id, never the workspace's name or slug: the push service
    reads this map.
    """
    data = {
        "event_type": event_type,
        "entity_type": entity_type,
        "workspace_id": str(organization_id),
    }
    if entity_id is not None:
        data["entity_id"] = str(entity_id)
        if entity_type == "invoice":
            data["invoice_id"] = str(entity_id)
    return data


async def _send_push_best_effort(
    *,
    membership_id: uuid.UUID,
    organization_id: uuid.UUID,
    platform: str,
    token: str,
    title: str,
    event_type: str,
    entity_type: str,
    entity_id: uuid.UUID | None,
) -> None:
    """Send one push, swallowing + logging (PII-free) any failure.

    A provider that reports the device unregistered gets its stored id
    removed from the membership it was sent for, so a phone that uninstalled
    the app is not retried forever.
    """
    from app.services.push_adapters import PushMessage, get_push_adapter

    try:
        adapter = get_push_adapter()
        result = await adapter.send(
            PushMessage(
                device_token=token,
                platform=platform,
                event_type=event_type,
                title=title,
                data=push_data(organization_id, entity_type, entity_id, event_type),
            )
        )
    except Exception as exc:  # noqa: BLE001
        # Class name only: a transport error can carry the request, and the
        # device id must not reach the log.
        logger.warning(
            "notify_event: push send failed for event_type=%s err=%s",
            event_type,
            type(exc).__name__,
        )
        return
    if result.stale:
        await drop_stale_device_token(membership_id, platform, token)


async def _resolve_device_policy(organization_id: uuid.UUID):
    """The workspace's device-session policy (decisions §818); off for a
    workspace that no longer exists. ``None`` when its settings cannot be
    read: the caller then sends nothing and drops nothing this time, as for a
    session store it cannot read, so a transient error neither pushes past
    the policy nor loses the device."""
    from app.database import control_session_factory
    from app.models.organization import Organization
    from app.services.device_session_policy import device_session_policy, policy_off

    try:
        async with control_session_factory() as ctrl_db:
            row = (
                await ctrl_db.execute(
                    select(Organization.settings).where(Organization.id == organization_id)
                )
            ).first()
    except Exception as exc:  # noqa: BLE001 — never break dispatch on the settings read
        logger.warning("notify_event: device policy read failed err=%s", type(exc).__name__)
        return None
    if row is None:
        return policy_off()
    return device_session_policy(row[0] or {})


async def _push_session_state(
    user_id: uuid.UUID, jti: str | None, device_policy: object | None = None
) -> str:
    """``"live"``, ``"ended"`` or ``"unknown"``: the state of the session that
    registered a push device (decisions §807).

    An entry with no session recorded (registered before §807) is
    ``"ended"``: push was never switched on in production before the stamp
    existed, so only development and test rows lack one, and the app
    registers again at its next sign-in or launch. A session store that
    cannot be read is ``"unknown"``: nothing is sent this time and nothing is
    dropped, so the device is not lost to a transient error.

    ``device_policy`` is the workspace's device-session policy (decisions
    §818): a phone whose device session it has ended (turned off, or a
    shorter limit passed) is ``"ended"`` even if it never came back to be
    refused.
    """
    from app.services.session_management import session_is_live

    if not jti:
        return "ended"
    try:
        return "live" if await session_is_live(user_id, jti, device_policy) else "ended"
    except Exception as exc:  # noqa: BLE001 — never break dispatch on the session store
        logger.warning("notify_event: push session check failed err=%s", type(exc).__name__)
        return "unknown"


async def drop_ended_session_device(
    membership_id: uuid.UUID, platform: str, token: str, jti: str | None
) -> None:
    """Remove ``platform``'s device from ONE membership if it is still
    ``token`` registered by session ``jti`` (``None``: registered with no
    session recorded).

    Compare-and-swap on both: a phone that registered again since, under a
    new session or with a new id, keeps that registration. Best-effort.
    """
    from app.database import control_session_factory
    from app.models.membership import Membership

    try:
        async with control_session_factory() as ctrl_db:
            membership = (
                await ctrl_db.execute(
                    select(Membership).where(Membership.id == membership_id).with_for_update()
                )
            ).scalar_one_or_none()
            if membership is None:
                return
            tokens = dict(membership.device_tokens or {})
            current = tokens.get(platform)
            if (
                not isinstance(current, dict)
                or current.get("token") != token
                or current.get("jti") != jti
            ):
                return
            tokens.pop(platform)
            membership.device_tokens = tokens
            await ctrl_db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "notify_event: dropping an ended session's push device failed err=%s",
            type(exc).__name__,
        )


async def drop_stale_device_token(membership_id: uuid.UUID, platform: str, token: str) -> None:
    """Remove ``platform``'s stored device id from ONE membership if it is
    still ``token``.

    Compare-and-swap on the value: a phone that re-registered a new id since
    this send keeps it. Only the membership the push was sent for is touched:
    a device is registered to one membership at a time (the registration
    route removes it from every other), so there is no second copy to find.
    Best-effort; a failure only means one more dead send.
    """
    from app.database import control_session_factory
    from app.models.membership import Membership

    try:
        async with control_session_factory() as ctrl_db:
            membership = (
                await ctrl_db.execute(
                    select(Membership).where(Membership.id == membership_id).with_for_update()
                )
            ).scalar_one_or_none()
            if membership is None:
                return
            tokens = dict(membership.device_tokens or {})
            current = tokens.get(platform)
            if not isinstance(current, dict) or current.get("token") != token:
                return
            tokens.pop(platform)
            membership.device_tokens = tokens
            await ctrl_db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "notify_event: dropping a stale push device failed err=%s", type(exc).__name__
        )


def _chat_event_enabled(chat_config: dict, event_type: str) -> bool:
    """Whether the org wants chat notifications for this event.

    Master gate is `chat_config["enabled"]` (default off — chat is opt-in per
    org, unlike email/in-app which default on). The per-event `events` map is
    opt-out within that: a missing event key defaults to on once enabled.
    """
    if not chat_config.get("enabled"):
        return False
    events = chat_config.get("events")
    if not isinstance(events, dict):
        return True
    return bool(events.get(event_type, True))


async def _send_chat_best_effort(
    *,
    organization_id: uuid.UUID,
    event_type: str,
    invoice_ctx,
    invoice_id: uuid.UUID | None,
) -> None:
    """Post one approval event to the org's chat channel (Slack/Teams).

    ``invoice_id`` is the invoice PK, deliberately NOT named ``entity_id``:
    everywhere else in this codebase ``entity_id`` is the multi-entity
    subsidiary FK, so the old name read as a tenant-scoping bug on every review
    of this file. The caller narrows its generic ``entity_id`` to an invoice id
    before calling (the chat fan-out only fires for ``entity_type=="invoice"``).

    Best-effort + fully self-guarded: any failure (config load, adapter build,
    transport) is swallowed and logged PII-free so the caller's transaction is
    never affected. No-ops when the org hasn't enabled chat, the event isn't a
    chat-notifiable approval event, or the provider can't be resolved.

    The post is read-only: an "Open invoice" link, never Approve / Reject
    actions. A channel post is seen by everyone in the channel and no click on
    it can be tied to a signed-in reviewer, so decisions are made in the app or
    from the reviewer's own email links (decisions §668).
    """
    from app.services.chat_notification_adapters import (
        get_chat_notification_adapter,
        render_chat_message,
    )

    try:
        chat_config, slug, org_settings = await _resolve_org_chat_config(organization_id)
    except Exception:  # noqa: BLE001
        logger.exception("notify_event: failed loading chat config for event_type=%s", event_type)
        return

    if not _chat_event_enabled(chat_config, event_type):
        return

    # Deep link into the tenant app (no secrets / PII). Best-effort — omitted
    # when the slug or entity is missing.
    link: str | None = None
    if slug and invoice_id is not None:
        link = invoice_url(slug, org_settings, invoice_id)

    message = render_chat_message(
        event_type,
        invoice_number=getattr(invoice_ctx, "invoice_number", "") or "",
        vendor_name=getattr(invoice_ctx, "vendor_name", "") or "",
        amount=getattr(invoice_ctx, "amount", None),
        currency=getattr(invoice_ctx, "currency", None) or None,
        link=link,
    )
    if message is None:
        # Not a chat-notifiable event (e.g. chat_message / contract_renewal).
        return

    try:
        adapter = get_chat_notification_adapter(chat_config)
        await adapter.send(message)
    except Exception as exc:  # noqa: BLE001
        # Event type + exception CLASS only — deliberately not `logger.exception`
        # / `exc_info`, which append the traceback (and the exception's own text)
        # regardless of the format string. The adapters end in
        # `response.raise_for_status()`, and httpx's `HTTPStatusError` message
        # embeds the request URL verbatim — which here IS the credential:
        # "Client error '404 Not Found' for url 'https://hooks.slack.com/services/…/<token>'".
        # So the first 4xx from a dead or rotated webhook used to write the org's
        # chat credential into the application log. Same shape as
        # `webhooks/delivery.process_delivery`, which already logs
        # `err=type(exc).__name__`. The provider key is left out too: it is
        # admin-supplied free text on a legacy row, so it is not ours to log.
        logger.warning(
            "notify_event: chat send failed for event_type=%s err=%s",
            event_type,
            type(exc).__name__,
        )
