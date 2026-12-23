"""Vendor-portal notification preferences + email fan-out.

Mirrors `services/notification_dispatch.py` (which serves control-plane
`User`s) but for `VendorUser`s — the suppliers who own a given invoice. A
vendor controls, per portal user, whether they get **emailed** when one of
their own invoices is paid or rejected. Vendors have no in-app notification
center, so only the `email` channel exists here.

Two public surfaces:

- `prefs_to_response` / `apply_pref_update` — pure mapping between the stored
  `VendorUser.notification_prefs` JSONB blob (keyed by the same event_type
  strings the rest of the system uses, e.g. `invoice_paid`) and the
  vendor-friendly API shape (`email_on_payment` / `email_on_rejection`).
- `notify_vendor_of_invoice_event` — best-effort: load the invoice's vendor's
  active portal users, and email each one whose pref allows it. Never raises;
  a failure must never break the invoice status transition that triggered it.

PII rule: emails reuse the shared PII-free invoice templates
(`notification_templates.render`), and failures log the event type only —
never a recipient address or any banking field.
"""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.notification import EVENT_INVOICE_PAID, EVENT_INVOICE_REJECTED
from app.models.vendor_user import VendorUser
from app.services.notification_dispatch import resolve_prefs
from app.services.notification_templates import InvoiceContext, render
from app.services.post_commit import enqueue_post_commit
from app.utils.emails import email_matches

logger = logging.getLogger(__name__)

# The invoice lifecycle events a vendor portal user can opt out of, paired with
# the vendor-friendly API field name. Only these two events fan out to vendors.
_EVENT_TO_FIELD = {
    EVENT_INVOICE_PAID: "email_on_payment",
    EVENT_INVOICE_REJECTED: "email_on_rejection",
}


def prefs_to_response(notification_prefs: dict | None) -> dict[str, bool]:
    """Resolve the stored JSONB blob into the vendor-friendly response shape.

    Opt-out, not opt-in: a missing event / channel defaults to **on**, exactly
    like `resolve_prefs` does for control-plane users.
    """
    return {
        field: resolve_prefs(notification_prefs, event)["email"]
        for event, field in _EVENT_TO_FIELD.items()
    }


def apply_pref_update(notification_prefs: dict | None, update: dict[str, bool]) -> dict:
    """Return a new prefs blob with the given friendly-field updates applied.

    `update` carries only the fields the caller actually set (others left
    unchanged). Stores under the canonical event_type keys so the dispatch path
    and the control-plane `resolve_prefs` helper read the same shape.
    """
    prefs = dict(notification_prefs or {})
    field_to_event = {field: event for event, field in _EVENT_TO_FIELD.items()}
    for field, value in update.items():
        event = field_to_event.get(field)
        if event is None:
            continue
        event_prefs = dict(prefs.get(event) or {})
        event_prefs["email"] = bool(value)
        prefs[event] = event_prefs
    return prefs


async def notify_vendor_of_invoice_event(
    db: AsyncSession,
    *,
    event_type: str,
    invoice,
    reason: str | None = None,
) -> None:
    """Email the invoice's vendor's portal users of `event_type`, pref-gated.

    Best-effort and self-contained: swallows + logs (PII-free) every failure so
    the caller's status transition / audit write is never affected. Only fires
    for the two vendor-facing events; anything else is a silent no-op.
    """
    if not settings.notifications_enabled:
        return
    if event_type not in _EVENT_TO_FIELD:
        return

    vendor_id = getattr(invoice, "vendor_id", None)
    if vendor_id is None:
        return

    try:
        result = await db.execute(
            select(
                VendorUser.id,
                VendorUser.email,
                VendorUser.notification_prefs,
                VendorUser.locale,
            )
            .where(VendorUser.vendor_id == vendor_id)
            .where(VendorUser.is_active.is_(True))
        )
        recipients = result.all()
    except Exception:  # noqa: BLE001 — recipient lookup must not break the transition
        logger.exception(
            "notify_vendor_of_invoice_event: failed loading portal users for event_type=%s",
            event_type,
        )
        return

    if not recipients:
        return

    org_id = getattr(invoice, "organization_id", None)

    from app.services.payment_runs import (
        payable_currency_code as _payable_currency_code,
    )

    ctx = InvoiceContext(
        invoice_number=getattr(invoice, "invoice_number", "") or "",
        vendor_name=getattr(invoice, "vendor_name", "") or "",
        amount=getattr(invoice, "amount", None),
        currency=_payable_currency_code(getattr(invoice, "currency", None)),
        reason=reason,
    )

    # Everything above reads the caller's tenant session and must stay inside
    # the transaction. The SENDS must not: `transition_invoice` is called with
    # the invoice row locked `FOR UPDATE` and the caller commits afterwards, so
    # awaiting N supplier emails here charged an SMTP round trip per portal
    # user to an open transaction holding a lock on a live invoice. Queued to
    # run after the caller's commit (see `services/post_commit`); a transaction
    # that rolls back sends nothing, which is correct — the supplier should not
    # be told an invoice was paid when it was not.
    async def _send_all() -> None:
        # Resolve the tenant brand and portal link once (best-effort).
        brand, link = await _org_brand_and_portal_link(org_id, _EVENT_PORTAL_PATH[event_type])

        for _vu_id, email, prefs, locale in recipients:
            if not email:
                continue
            channels = resolve_prefs(prefs, event_type)
            if not channels["email"]:
                continue
            # Localize each supplier-user's email to their own account-level
            # locale preference (DB `VendorUser.locale`); NULL → English. Render
            # per recipient so two portal users of the same vendor can each get
            # their chosen language. A template bug must never break the send.
            try:
                rendered = render(event_type, ctx, locale=locale)
            except Exception:  # noqa: BLE001
                logger.exception(
                    "notify_vendor_of_invoice_event: template render failed for event_type=%s",
                    event_type,
                )
                continue
            body_text, body_html = rendered.mail_text, rendered.body_html
            if link:
                # The shared template has no portal link; the supplier's page
                # for this event is appended here, in the recipient's language.
                body_text = f"{body_text}\n\n{portal_string('open_portal', locale)}: {link}"
                body_html = (body_html or "") + _portal_link_html(link, locale, brand)
            await _send_vendor_email_best_effort(
                email,
                rendered.mail_subject,
                body_text,
                body_html,
                event_type=event_type,
                brand=brand,
            )

    enqueue_post_commit(db, _send_all, name=f"vendor-notify-{event_type}")


#: The portal page each invoice email links to.
_EVENT_PORTAL_PATH = {
    EVENT_INVOICE_PAID: "/portal/payments",
    EVENT_INVOICE_REJECTED: "/portal/invoices",
}


async def _org_brand_and_portal_link(org_id, path: str):
    """The org's brand context and the absolute portal URL for ``path``
    (``None`` when no tenant URL is configured). Best-effort: any failure
    reading the org gives the platform brand and no link."""
    from app.database import control_session_factory
    from app.models.organization import Organization
    from app.services.branding import get_brand_context
    from app.utils.tenant_urls import tenant_base_url

    if org_id is None:
        return None, None
    try:
        async with control_session_factory() as ctrl_db:
            row = (
                await ctrl_db.execute(
                    select(Organization.slug, Organization.settings).where(
                        Organization.id == org_id
                    )
                )
            ).one_or_none()
    except Exception:  # noqa: BLE001 — brand and link are cosmetic; never break the send
        return get_brand_context(None), None
    if row is None:
        return get_brand_context(None), None
    slug, org_settings = row
    base = tenant_base_url(slug, org_settings)
    return get_brand_context(org_settings), (f"{base}{path}" if base else None)


async def _send_vendor_email_best_effort(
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
        # Event type + exception CLASS only — deliberately NOT `logger.exception`
        # / `exc_info`, which append the traceback (and with it the exception's
        # own text) regardless of what the format string names. An SMTP failure
        # carries the addresses it refused: `smtplib.SMTPRecipientsRefused`
        # stringifies as `{'supplier@customer.com': (550, b'…')}`, so this call
        # site used to write a supplier's email address into the log sink — the
        # one thing this module's docstring promises never to log. Same posture
        # as `notification_dispatch._send_email_best_effort`, which fixed the
        # identical exposure on the control-plane side.
        logger.warning(
            "notify_vendor_of_invoice_event: email send failed for event_type=%s err=%s",
            event_type,
            type(exc).__name__,
        )


def notify_old_vendor_email_of_change_request(
    db: AsyncSession,
    *,
    old_email: str | None,
    org_name: str,
    org_settings: dict | None,
    locale: str | None,
    requested_by_staff: bool = False,
    base_url: str | None = None,
) -> None:
    """Tell the vendor's CURRENT contact address that a change to it was asked
    for: by a supplier-portal login (decisions §639) or, with
    ``requested_by_staff``, by an employee of the customer through
    ``PATCH /api/vendors/{id}``, which stages the same request.

    That address receives the one-time virtual-card reveal link, so a
    compromised portal login quietly re-pointing it is the same risk class as a
    bank redirect. The request itself waits for a second person at the
    customer; this notice gives the address's real owner the chance to say "not
    me" before anyone approves it. It never names the proposed address: an
    attacker who controls it should learn nothing from the mail, and a
    legitimate owner needs only to know a change was asked for.

    Queued after the caller's commit (`services/post_commit`), so a request that
    rolls back mails nobody; best-effort like every vendor email here. Not gated
    on ``notifications_enabled``: it is a security notice, not an opt-in
    notification, and it goes to an address that is not a portal user's login.
    """
    if not old_email:
        return

    from app.services.branding import get_brand_context
    from app.services.email_adapters.email_catalogue import translate
    from app.services.email_adapters.layout import email_note, email_paragraph
    from app.services.email_text import as_email_name, workspace_label_for_email

    # The customer's name, through the shared filter whoever the caller was,
    # with the workspace's address beside it when the caller knows it: the
    # address's owner is outside that workspace (decisions §809).
    org_name = workspace_label_for_email(
        as_email_name(org_name, fallback="your customer"), base_url
    )
    subject = translate("vendor_email_change.subject", locale, org=org_name)
    # The portal wording says someone signed in to the supplier's account,
    # which is untrue of a change an employee keyed; each requester gets its own.
    suffix = "_staff" if requested_by_staff else ""
    body = translate(f"vendor_email_change.body{suffix}", locale, org=org_name)
    not_you = translate(f"vendor_email_change.not_you{suffix}", locale, org=org_name)
    brand = get_brand_context(org_settings)

    async def _send() -> None:
        await _send_vendor_email_best_effort(
            old_email,
            subject,
            f"{body}\n\n{not_you}",
            email_paragraph(body) + email_note(not_you),
            event_type="vendor_email_change_requested",
            brand=brand,
        )

    enqueue_post_commit(db, _send, name="vendor-email-change-notice")


async def vendor_notice_locale(
    db: AsyncSession,
    vendor_id,
    address: str | None,
    *,
    exclude_vendor_user_id=None,
) -> str | None:
    """The language of a change notice to ``address``: the locale of this
    vendor's portal user AT that address, else ``None`` (English; the
    organization carries no locale of its own to fall back on).

    ``exclude_vendor_user_id`` is the requesting portal login, when there is
    one. That login may be the compromised one, and its locale is theirs to set
    (`PATCH /portal/me`), so taking it would let an attacker send the real
    owner a notice in a language they cannot read.
    """
    if not address:
        return None
    query = select(VendorUser.locale).where(
        VendorUser.vendor_id == vendor_id,
        email_matches(VendorUser.email, address),
    )
    if exclude_vendor_user_id is not None:
        query = query.where(VendorUser.id != exclude_vendor_user_id)
    return (await db.execute(query.limit(1))).scalar_one_or_none()


# ---------------------------------------------------------------------------
# Portal strings for the supplier emails this module composes itself
# ---------------------------------------------------------------------------
#
# Kept beside the senders rather than in `email_adapters/email_catalogue.py`:
# they are read only here, and every key exists in all six email locales
# (`tests/test_vendor_change_request_approval.py` pins the parity).
# `{change}` is one of the `change.*` labels, already localized.

_PORTAL_STRINGS: dict[str, dict[str, str]] = {
    "en": {
        "change.bank_details": "bank details",
        "change.tax_id": "tax ID",
        "change.email": "contact email",
        "approved.subject": "{org}: your {change} change was approved",
        "approved.body": (
            "{org} approved the change to your {change} that you requested in the "
            "supplier portal. It is now in effect."
        ),
        "rejected.subject": "{org}: your {change} change was not approved",
        "rejected.body": (
            "{org} did not approve the change to your {change} that you requested in "
            "the supplier portal. Nothing was changed. If your details are still wrong, "
            "submit a corrected request from the portal."
        ),
        "note": "Note from {org}: {note}",
        "open_portal": "Open the supplier portal",
        "link_intro": "Or paste this link into your browser:",
    },
    "de": {
        "change.bank_details": "Bankverbindung",
        "change.tax_id": "Steuernummer",
        "change.email": "Kontakt-E-Mail",
        "approved.subject": "{org}: Ihre Änderung ({change}) wurde genehmigt",
        "approved.body": (
            "{org} hat die im Lieferantenportal beantragte Änderung Ihrer Angaben "
            "({change}) genehmigt. Sie ist jetzt wirksam."
        ),
        "rejected.subject": "{org}: Ihre Änderung ({change}) wurde nicht genehmigt",
        "rejected.body": (
            "{org} hat die im Lieferantenportal beantragte Änderung Ihrer Angaben "
            "({change}) nicht genehmigt. Es wurde nichts geändert. Wenn Ihre Angaben "
            "weiterhin falsch sind, stellen Sie im Portal einen korrigierten Antrag."
        ),
        "note": "Hinweis von {org}: {note}",
        "open_portal": "Lieferantenportal öffnen",
        "link_intro": "Oder fügen Sie diesen Link in Ihren Browser ein:",
    },
    "es": {
        "change.bank_details": "datos bancarios",
        "change.tax_id": "identificación fiscal",
        "change.email": "correo de contacto",
        "approved.subject": "{org}: se aprobó el cambio de sus {change}",
        "approved.body": (
            "{org} aprobó el cambio de sus {change} que solicitó en el portal de "
            "proveedores. Ya está en vigor."
        ),
        "rejected.subject": "{org}: no se aprobó el cambio de sus {change}",
        "rejected.body": (
            "{org} no aprobó el cambio de sus {change} que solicitó en el portal de "
            "proveedores. No se modificó nada. Si sus datos siguen siendo incorrectos, "
            "envíe una solicitud corregida desde el portal."
        ),
        "note": "Nota de {org}: {note}",
        "open_portal": "Abrir el portal de proveedores",
        "link_intro": "O pegue este enlace en su navegador:",
    },
    "fr": {
        "change.bank_details": "coordonnées bancaires",
        "change.tax_id": "identifiant fiscal",
        "change.email": "e-mail de contact",
        "approved.subject": "{org} : la modification ({change}) a été approuvée",
        "approved.body": (
            "{org} a approuvé la modification ({change}) que vous avez demandée sur le "
            "portail fournisseur. Elle est désormais en vigueur."
        ),
        "rejected.subject": "{org} : la modification ({change}) n’a pas été approuvée",
        "rejected.body": (
            "{org} n’a pas approuvé la modification ({change}) que vous avez demandée "
            "sur le portail fournisseur. Rien n’a été modifié. Si vos informations sont "
            "toujours inexactes, envoyez une demande corrigée depuis le portail."
        ),
        "note": "Remarque de {org} : {note}",
        "open_portal": "Ouvrir le portail fournisseur",
        "link_intro": "Ou collez ce lien dans votre navigateur :",
    },
    "pt-BR": {
        "change.bank_details": "dados bancários",
        "change.tax_id": "identificação fiscal",
        "change.email": "e-mail de contato",
        "approved.subject": "{org}: a alteração de {change} foi aprovada",
        "approved.body": (
            "{org} aprovou a alteração de {change} que você solicitou no portal do "
            "fornecedor. Ela já está em vigor."
        ),
        "rejected.subject": "{org}: a alteração de {change} não foi aprovada",
        "rejected.body": (
            "{org} não aprovou a alteração de {change} que você solicitou no portal do "
            "fornecedor. Nada foi alterado. Se seus dados ainda estiverem incorretos, "
            "envie uma solicitação corrigida pelo portal."
        ),
        "note": "Observação de {org}: {note}",
        "open_portal": "Abrir o portal do fornecedor",
        "link_intro": "Ou cole este link no navegador:",
    },
    "ja": {
        "change.bank_details": "銀行口座情報",
        "change.tax_id": "納税者番号",
        "change.email": "連絡先メールアドレス",
        "approved.subject": "{org}：{change}の変更が承認されました",
        "approved.body": (
            "サプライヤーポータルで申請された{change}の変更を{org}が承認しました。"
            "変更はすでに有効です。"
        ),
        "rejected.subject": "{org}：{change}の変更は承認されませんでした",
        "rejected.body": (
            "サプライヤーポータルで申請された{change}の変更を{org}は承認しませんでした。"
            "何も変更されていません。情報がまだ正しくない場合は、ポータルから修正した申請を"
            "送信してください。"
        ),
        "note": "{org}からのメモ：{note}",
        "open_portal": "サプライヤーポータルを開く",
        "link_intro": "または、このリンクをブラウザに貼り付けてください：",
    },
}


def portal_string(key: str, locale: str | None, /, **params: object) -> str:
    """One of `_PORTAL_STRINGS` in ``locale`` (English fallback), filled with
    ``str.replace`` so a brace inside an org name or a note never raises."""
    from app.services.email_adapters.email_catalogue import normalize_locale

    table = _PORTAL_STRINGS.get(normalize_locale(locale)) or _PORTAL_STRINGS["en"]
    text = table.get(key) or _PORTAL_STRINGS["en"][key]
    for name, value in params.items():
        text = text.replace("{" + name + "}", str(value))
    return text


def _portal_link_html(url: str, locale: str | None, brand) -> str:
    from app.services.email_adapters.layout import email_button, email_fallback_link

    try:
        return email_button(url, portal_string("open_portal", locale), brand) + (
            email_fallback_link(portal_string("link_intro", locale), url)
        )
    except ValueError:
        # Not an absolute http(s) URL: the text part still carries it.
        return ""


#: The change types a supplier stages from the portal, and so is told the
#: outcome of.
_OUTCOME_CHANGE_TYPES = ("bank_details", "tax_id", "email")


async def notify_vendor_of_change_request_outcome(
    db: AsyncSession,
    *,
    org,
    req,
) -> None:
    """Email the vendor's active portal users that a change THEY requested in
    the portal was approved or rejected, with the reviewer's supplier message.

    Without it a rejected bank change was invisible: the "pending" banner just
    disappeared, and the supplier waited for a payment that could not be sent.

    Only a portal-submitted request (``requested_by_vendor_user_id``) is
    announced: "your request" would be untrue of one an employee staged.
    Never names the reviewer and never carries a value, only the change type
    and the ``supplier_message`` the reviewer wrote for the supplier, never the
    internal ``review_note`` (decisions §671). Queued after the
    caller's commit, best-effort like every vendor email here. Not gated on
    notification preferences: it answers a request the supplier made, like a
    password-reset mail, rather than announcing an invoice event.
    """
    if req.change_type not in _OUTCOME_CHANGE_TYPES or req.status not in ("approved", "rejected"):
        return
    if getattr(req, "requested_by_vendor_user_id", None) is None:
        return

    from app.services.branding import get_brand_context
    from app.services.email_adapters.layout import email_note, email_paragraph
    from app.services.email_text import (
        MAX_REASON_LENGTH,
        free_text_for_email,
        org_name_for_email,
        workspace_label_for_email,
    )
    from app.utils.tenant_urls import tenant_base_url

    vendor_id = req.vendor_id
    outcome = req.status
    change_type = req.change_type
    # The supplier message only: `review_note` is the reviewer's internal
    # control note and never leaves the AP app. Typed text from our address to
    # someone outside the workspace, so no link in it reaches the mail as one
    # (decisions §882); the portal shows it as typed.
    note = free_text_for_email(getattr(req, "supplier_message", None), max_length=MAX_REASON_LENGTH)
    org_settings = org.settings or {}
    brand = get_brand_context(org_settings)
    base = tenant_base_url(org.slug, org_settings)
    # Filtered, with the workspace's address beside it: the supplier is
    # outside that workspace (decisions §809).
    org_name = workspace_label_for_email(org_name_for_email(org), base)
    link = f"{base}/portal/company" if base else None

    # Read inside the caller's transaction; only the sends wait for its commit.
    recipients = (
        await db.execute(
            select(VendorUser.email, VendorUser.locale)
            .where(VendorUser.vendor_id == vendor_id)
            .where(VendorUser.is_active.is_(True))
        )
    ).all()
    if not recipients:
        return

    async def _send() -> None:
        for email, locale in recipients:
            if not email:
                continue
            change = portal_string(f"change.{change_type}", locale)
            subject = portal_string(f"{outcome}.subject", locale, org=org_name, change=change)
            body = portal_string(f"{outcome}.body", locale, org=org_name, change=change)
            text_parts = [body]
            html = email_paragraph(body)
            if note:
                note_line = portal_string("note", locale, org=org_name, note=note)
                text_parts.append(note_line)
                html += email_note(note_line)
            if link:
                text_parts.append(f"{portal_string('open_portal', locale)}: {link}")
                html += _portal_link_html(link, locale, brand)
            await _send_vendor_email_best_effort(
                email,
                subject,
                "\n\n".join(text_parts),
                html,
                event_type=f"vendor_change_{outcome}",
                brand=brand,
            )

    enqueue_post_commit(db, _send, name=f"vendor-change-{outcome}")
