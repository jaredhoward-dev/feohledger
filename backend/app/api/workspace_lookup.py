"""Self-service "email me my workspace address" (decisions §518).

``POST /api/workspace-lookup {email}`` — public by design: the caller is, by
definition, someone who cannot find the page they sign in on. It answers every
address the same way ("if that address has an account, we've emailed it"), and
the ONLY party it ever tells which workspace an address belongs to is the
mailbox itself, by email.

**Every workspace the account may act in is listed** (#614 Phase 4, decisions
§719): one account can belong to several, and the mailbox is the one
channel that may say which before anyone has signed in. Each link is built on
the platform host (decisions §703). The HTTP answer stays the same for an
address with none, one or many.

**No existence oracle.** The route never reads the ``users`` table. It applies
the abuse controls every address shares — the per-IP budget, the address-shape
check, the captcha, the per-address budget — then hands the address to a
detached task (`utils/detached_tasks.spawn_detached`, the shape
`/auth/forgot-password` uses) and returns. The lookup, the org read, the send
and the audit row all happen in that task, after the response is on its way,
so neither the body, the status nor the response time depends on whether the
address has an account.

**Abuse controls are signup's, not a copy of them.** The same
``check_rate_limit`` (per IP, then per address — the address keyed through
``auth_identity_key`` so it never becomes part of a Redis key) and the same
``verify_captcha`` as `/signup/start`, on their own budgets
(``FEOH_WORKSPACE_LOOKUP_RATE_LIMIT_PER_HOUR`` /
``FEOH_WORKSPACE_LOOKUP_EMAIL_RATE_LIMIT_PER_HOUR``) so one flow cannot spend
the other's.

**Only a solved captcha spends an address's budget** (decisions §553). The
per-IP budget comes first (cheap, stops a flood from one source), then the
captcha, then the per-address budget. With the address budget first, anyone
could exhaust a stranger's hourly lookups with unsolved requests from rotating
IPs and lock that person out of the flow.

Not behind ``FEOH_SIGNUP_ENABLED``: closing signup on an invite-only deployment
does not stop its existing users forgetting their workspace. So the captcha is
required on every deployed environment, signup open or not
(``config.py::_require_captcha_in_deployed_envs``, §553).

The address is never logged: failures are logged by user id and exception class.
"""

from __future__ import annotations

import logging
import uuid
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select

from app.api.openapi_refusals import refusal_responses
from app.api.refusals import coded_refusal
from app.api.signup import SIGNUP_EMAIL_INVALID
from app.config import settings
from app.database import control_session_factory
from app.models.organization import Organization
from app.models.user import User
from app.schemas.workspace_lookup import WorkspaceLookupRequest, WorkspaceLookupResponse
from app.services.audit_dispatch import dispatch_auth_audit
from app.services.branding import get_brand_context
from app.services.email_adapters import (
    EmailMessage,
    get_email_adapter,
    normalize_locale,
    translate,
)
from app.services.email_adapters.layout import (
    email_button,
    email_fallback_link,
    email_note,
    email_paragraph,
)
from app.services.email_text import name_for_email
from app.services.memberships import active_memberships
from app.services.rate_limit import auth_identity_key, check_rate_limit, resolve_client_ip
from app.utils.detached_tasks import spawn_detached
from app.utils.emails import email_matches, exact_email_first, looks_like_email
from app.utils.hcaptcha import CaptchaError, verify_captcha
from app.utils.tenant_urls import sign_in_url

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/workspace-lookup", tags=["signup"])

#: The audit action written to the trail of EACH workspace whose address was
#: emailed to its member — who asked (the IP) is the only detail, so a row
#: says nothing about any other workspace the same mail listed.
AUDIT_ACTION = "auth.workspace_lookup.emailed"

#: The most workspaces one mail lists (oldest membership first). Far above
#: what a bookkeeper at an accounting firm holds; it only bounds the mail.
MAX_WORKSPACES_LISTED = 50


@router.post(
    "",
    response_model=WorkspaceLookupResponse,
    responses=refusal_responses({400: "The email address cannot be used."}),
)
async def workspace_lookup(body: WorkspaceLookupRequest, request: Request):
    # 1. Per-IP budget before anything else, like `/signup/start`.
    await check_rate_limit(
        "workspace_lookup",
        request,
        limit=settings.workspace_lookup_rate_limit_per_hour,
        window_seconds=3600,
    )

    # 2. Shape only. Says nothing about accounts: it is the same answer for
    #    every string that is not an address. Padding is dropped first, as
    #    sign-in drops it (a pasted address often carries a space).
    address = body.email.strip()
    if not looks_like_email(address):
        raise HTTPException(
            status_code=422,
            detail=coded_refusal(
                SIGNUP_EMAIL_INVALID, "Enter a valid email address.", field="email"
            ),
        )

    # 3. Captcha (skipped only when no secret is configured — local dev; a
    #    deployed environment refuses to boot without one, §553). Before the
    #    per-address budget, so an unsolved request cannot spend it.
    client_ip = resolve_client_ip(request)
    try:
        await verify_captcha(body.captcha_token, client_ip)
    except CaptchaError as exc:
        raise HTTPException(status_code=400, detail=coded_refusal(exc.code, str(exc))) from exc

    # 4. Per-ADDRESS budget, so an attacker rotating IPs cannot fill one
    #    person's inbox. Checked before any lookup, so a known and an unknown
    #    address spend and exhaust it identically.
    await check_rate_limit(
        "workspace_lookup_email",
        subject=auth_identity_key(address),
        limit=settings.workspace_lookup_email_rate_limit_per_hour,
        window_seconds=3600,
    )

    # 5. Everything that depends on whether the address has an account runs
    #    after the response. Spawned for EVERY address that got this far.
    spawn_detached(
        _email_workspace_address(address, body.locale, client_ip),
        name="workspace_lookup",
    )
    return WorkspaceLookupResponse()


async def _email_workspace_address(address: str, locale: str | None, ip: str | None) -> None:
    """Find the address's account and email it the sign-in page of every
    workspace it may act in.

    Detached: its own control-plane session (the request's is gone), and
    nothing it does reaches the response. No account, a deactivated one, one
    every workspace has removed, or no sign-in URL configured all end silently.
    """
    async with control_session_factory() as db:
        user = (
            await db.execute(
                select(User)
                .where(email_matches(User.email, address))
                .order_by(exact_email_first(User.email, address).desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if user is None or not user.is_active:
            return
        # Every workspace whose membership is in force, oldest first: a member
        # a workspace removed is told nothing about it, as a deactivated
        # account is told nothing at all.
        memberships = (await active_memberships(db, user.id))[:MAX_WORKSPACES_LISTED]
        if not memberships:
            return
        orgs = {
            org.id: org
            for org in (
                await db.execute(
                    select(Organization).where(
                        Organization.id.in_([m.organization_id for m in memberships])
                    )
                )
            ).scalars()
        }
        user_id: uuid.UUID = user.id
        to = user.email
        full_name = user.full_name
        email_locale = normalize_locale(user.locale or locale)
        workspaces: list[tuple[uuid.UUID, str, str]] = []
        unlinked: list[uuid.UUID] = []
        for membership in memberships:
            org = orgs.get(membership.organization_id)
            if org is None:
                continue
            # A mailed link is built on the platform host or the operator-set
            # template, never on a registered custom domain an admin entered
            # (decisions §703); the on-screen wrong-workspace link still
            # prefers the custom domain (§288).
            url = sign_in_url(org.slug, org.settings, email=to)
            if url is None:
                unlinked.append(org.id)
            else:
                workspaces.append((org.id, org.name, url))

    for org_id in unlinked:
        logger.warning(
            "Workspace lookup matched an account but no sign-in URL is configured "
            "(org=%s) — not listed",
            org_id,
        )
    if not workspaces:
        return
    try:
        await get_email_adapter().send(
            workspace_address_message(
                to=to,
                full_name=full_name,
                workspaces=[(name, url) for _, name, url in workspaces],
                locale=email_locale,
            )
        )
    except Exception as exc:  # noqa: BLE001
        # The class only: an SMTP refusal's message can quote the recipient.
        logger.error("Workspace lookup email failed (user=%s): %s", user_id, type(exc).__name__)
        return
    for org_id, _, _ in workspaces:
        await dispatch_auth_audit(
            organization_id=org_id,
            actor_id=None,
            action=AUDIT_ACTION,
            entity_id=user_id,
            details={"ip": ip},
        )


def workspace_address_message(
    *, to: str, full_name: str, workspaces: list[tuple[str, str]], locale: str
) -> EmailMessage:
    """The email: whose workspace(s), each one's sign-in link, and an "ignore
    if not you". ``workspaces`` is ``(name, sign-in URL)`` per workspace, at
    least one. One workspace reads as it always has; several get, each, its
    name on a line of its own and the same button under it, and the
    plain-text part a name and link per line pair.

    The person's name and the workspace names are text their owners typed,
    in a mail sent from the platform's own address. Each goes through
    ``name_for_email`` (one line, no control or direction characters, no
    link, a bounded length), as in the invitation and set-password mails, and a
    workspace's name is only ever a label: the words on a button are the
    platform's own, the same for every workspace.
    """
    full_name = name_for_email(full_name)
    workspaces = [
        (name_for_email(name, fallback=urlsplit(url).hostname or ""), url)
        for name, url in workspaces
    ]
    greeting = translate("workspace_lookup.greeting", locale, name=full_name)
    note = translate("workspace_lookup.ignore", locale)
    brand = get_brand_context(None)
    cta = translate("workspace_lookup.cta", locale)
    if len(workspaces) == 1:
        ((workspace, url),) = workspaces
        lead = translate("workspace_lookup.body", locale, workspace=workspace)
        links_html = email_button(url, cta, brand) + email_note(note)
        links_html += email_fallback_link(translate("email.layout.fallback_link", locale), url)
        links_text = url
    else:
        lead = translate("workspace_lookup.body_many", locale)
        links_html = "".join(
            email_paragraph(workspace) + email_button(url, cta, brand)
            for workspace, url in workspaces
        ) + email_note(note)
        links_html += "".join(email_fallback_link(workspace, url) for workspace, url in workspaces)
        links_text = "\n\n".join(f"{workspace}\n{url}" for workspace, url in workspaces)
    return EmailMessage(
        to=to,
        subject=translate("workspace_lookup.subject", locale),
        body_text=f"{greeting}\n\n{lead}\n\n{links_text}\n\n{note}\n",
        body_html=email_paragraph(greeting) + email_paragraph(lead) + links_html,
        locale=locale,
        preheader=lead,
    )
