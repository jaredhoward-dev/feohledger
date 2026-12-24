"""Notification templates — pure event -> (subject, in-app title/body, email).

Every template renders from a small, deliberately PII-free context: invoice
number, vendor name, amount, currency, and status. **Never** bank details, tax
IDs, full vendor addresses, or payment-method numbers — these strings land in
emails and log-adjacent in-app rows.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from decimal import Decimal

from app.models.notification import (
    EVENT_CHAT_MESSAGE,
    EVENT_INVOICE_APPROVED,
    EVENT_INVOICE_ASSIGNED,
    EVENT_INVOICE_PAID,
    EVENT_INVOICE_REJECTED,
)


def _html(body: str) -> str:
    """The email body as an escaped layout paragraph.

    Escaped because the vendor name and a rejection reason are free text.
    Imported lazily for the same reason as ``translate`` in :func:`render`.
    """
    from app.services.email_adapters.layout import email_paragraph

    return email_paragraph(body)


@dataclass(frozen=True)
class InvoiceContext:
    """The minimal, PII-free invoice fields a template may reference."""

    invoice_number: str
    vendor_name: str
    amount: Decimal | None = None
    # The invoice's own code (``payment_runs.payable_currency_code``), or None
    # when it records none: the figure is then stated bare, never as dollars
    # (decisions §160 / §196 / §466).
    currency: str | None = None
    reason: str | None = None  # e.g. rejection reason — free text, no PII expected
    # Short, PII-free chat snippet (e.g. an author label like "from supplier").
    # NEVER the raw message body — see EVENT_CHAT_MESSAGE render branch.
    note: str | None = None


@dataclass(frozen=True)
class RenderedNotification:
    title: str  # in-app title (and the push line)
    body_text: str  # in-app body
    body_html: str | None = None  # the email's HTML part
    # The email's own subject and plaintext, set when the copy carries text
    # someone typed: the app shows it as typed, the mail filters it
    # (``services/email_text``, decisions §882). Send :attr:`mail_subject` and
    # :attr:`mail_text`, never ``title`` / ``body_text``.
    email_subject: str | None = None
    email_text: str | None = None

    @property
    def mail_subject(self) -> str:
        return self.title if self.email_subject is None else self.email_subject

    @property
    def mail_text(self) -> str:
        return self.body_text if self.email_text is None else self.email_text


def _money(ctx: InvoiceContext, locale: str | None) -> str:
    """The " for <CUR> <amount>" fragment in ``locale``'s words, or "".

    Only the words are localized; the figure is :func:`_run_amount`'s, the same
    in every locale (the catalogue's "only copy is localized" contract)."""
    if ctx.amount is None:
        return ""
    from app.services.email_adapters.email_catalogue import translate

    return translate("notif.invoice.money", locale, amount=_run_amount(ctx.amount, ctx.currency))


# Map the canonical event_type strings to the catalogue key prefix. The
# catalogue (app/services/email_adapters/email_catalogue.py) owns the per-locale
# copy; this module stays the thin event → (title, body) renderer.
_EVENT_TO_KEY = {
    EVENT_INVOICE_ASSIGNED: "invoice_assigned",
    EVENT_INVOICE_APPROVED: "invoice_approved",
    EVENT_INVOICE_REJECTED: "invoice_rejected",
    EVENT_INVOICE_PAID: "invoice_paid",
    EVENT_CHAT_MESSAGE: "chat_message",
}


def render(
    event_type: str, ctx: InvoiceContext, *, locale: str | None = None
) -> RenderedNotification:
    """Render the notification for `event_type`. Raises on unknown events.

    ``locale`` selects the email-copy language (account-level DB ``locale``
    preference of the recipient). Defaults to ``None`` → English, which is what
    the in-app notification center always uses (the in-app row is NOT localized
    by the recipient's email locale — see ``docs/notifications.md``). The deep
    links, money amount, invoice number, and vendor name are interpolated as
    placeholders, so they stay identical across locales — only the copy changes.

    The number, the vendor's name and a rejection reason are typed text, the
    first two often by a supplier: the in-app copy shows them as typed, the
    email's (``mail_subject`` / ``mail_text`` / ``body_html``) through
    ``services/email_text`` (decisions §882).
    """
    # Imported lazily to keep this pure module free of the adapter package at
    # import time (avoids a cycle: adapters never import templates).
    from app.services.email_adapters.email_catalogue import translate
    from app.services.email_text import (
        MAX_REASON_LENGTH,
        free_text_for_email,
        reference_for_email,
        vendor_name_for_email,
    )

    key = _EVENT_TO_KEY.get(event_type)
    if key is None:
        raise ValueError(f"No notification template for event type '{event_type}'")

    money = _money(ctx, locale)

    def _copy(typed: InvoiceContext) -> tuple[str, str]:
        ref = translate(
            "notif.invoice.ref", locale, number=typed.invoice_number, vendor=typed.vendor_name
        )
        title = translate(f"notif.{key}.title", locale, ref=ref)
        body = translate(f"notif.{key}.body", locale, ref=ref, money=money)
        if event_type == EVENT_INVOICE_REJECTED and typed.reason:
            body += translate("notif.invoice_rejected.reason", locale, reason=typed.reason)
        elif event_type == EVENT_CHAT_MESSAGE and typed.note:
            # NEVER put the raw message body into title/body. The note may carry at
            # most a short author label (e.g. "from supplier") — no message text.
            body += translate("notif.chat_message.note", locale, note=typed.note)
        return title, body

    filtered = replace(
        ctx,
        invoice_number=reference_for_email(ctx.invoice_number),
        vendor_name=vendor_name_for_email(ctx.vendor_name),
        reason=free_text_for_email(ctx.reason, max_length=MAX_REASON_LENGTH),
        note=free_text_for_email(ctx.note, max_length=MAX_REASON_LENGTH),
    )
    return _with_filtered_mail(_copy(ctx), _copy(filtered))


def render_open_invoice_link(url: str, brand, *, locale: str | None = None) -> tuple[str, str]:
    """The (plaintext, html) "Open invoice" block an invoice email ends with.

    ``url`` is :func:`app.utils.tenant_urls.invoice_url`'s; the label is the
    recipient's locale. Kept out of :func:`render` because that body is also
    the in-app notification row, which links through the bell instead.
    """
    from app.services.email_adapters.email_catalogue import translate
    from app.services.email_adapters.layout import email_button

    label = translate("notif.open_invoice.label", locale)
    text = translate("notif.open_invoice.text", locale, url=url)
    return text, email_button(url, label, brand)


def render_contract_renewal(
    *,
    contract_number: str,
    vendor_name: str | None,
    end_date: date,
    days_until: int,
) -> RenderedNotification:
    """Render the contract-renewal-due notification (PII-free).

    Built separately from `render` because it carries a contract context, not
    an invoice one — the dispatcher passes the result through as a pre-rendered
    notification. The email's copy filters the number and the vendor's name.
    """
    from app.services.email_text import reference_for_email, vendor_name_for_email

    when = "today" if days_until <= 0 else f"in {days_until} day{'s' if days_until != 1 else ''}"

    def _copy(number: str, vendor: str | None) -> tuple[str, str]:
        with_vendor = f" with {vendor}" if vendor else ""
        return (
            f"Contract {number} expires {when}",
            f"Contract {number}{with_vendor} expires on {end_date.isoformat()} ({when}). "
            "Review it for renewal.",
        )

    return _with_filtered_mail(
        _copy(contract_number, vendor_name),
        _copy(reference_for_email(contract_number), vendor_name_for_email(vendor_name)),
    )


def _with_filtered_mail(in_app: tuple[str, str], mail: tuple[str, str]) -> RenderedNotification:
    """The (title, body) the app shows as typed, and the one the email sends."""
    return RenderedNotification(
        title=in_app[0],
        body_text=in_app[1],
        body_html=_html(mail[1]),
        email_subject=mail[0],
        email_text=mail[1],
    )


def render_cash_shortfall(
    *,
    period: str,
    closing: Decimal,
    threshold: Decimal,
    shortfall: Decimal,
    currency: str,
    breach_count: int,
    unconverted_count: int = 0,
) -> RenderedNotification:
    """Render the projected-cash-shortfall notification (PII-free).

    Like `render_contract_renewal`, this carries its own context rather than an
    invoice one, so the dispatcher passes it through pre-rendered. Every figure
    formats straight off the `Decimal` — money never round-trips through float
    on its way into an email.

    The numbers are org-level aggregates (a projected closing balance, the
    configured minimum), never per-vendor or per-invoice detail, so nothing
    PII-bearing reaches the message.
    """
    more = (
        ""
        if breach_count <= 1
        else f" {breach_count} periods in the forecast close below the minimum."
    )
    # A projected shortfall built partly on figures we could not convert into
    # the reporting currency is not a number to act on without knowing that.
    # One unconverted ¥10,000,000 invoice on a USD curve manufactures a
    # shortfall outright, and this email is what sends finance leaders after
    # it. Count only — PII-free, like every other figure here.
    caveat = (
        ""
        if unconverted_count <= 0
        else (
            f" Note: {unconverted_count} commitment(s) could not be converted to "
            f"{currency} and were included at face value — confirm before acting."
        )
    )
    title = f"Projected cash shortfall in {period}"
    body = (
        f"Your projected cash balance closes at {currency} {closing:,.2f} in {period} — "
        f"{currency} {shortfall:,.2f} below your {currency} {threshold:,.2f} minimum."
        f"{more}{caveat} Review the cash-flow forecast before scheduling more payments."
    )
    return RenderedNotification(title=title, body_text=body, body_html=_html(body))


#: The AI-read-invoice usage notices (decisions §253), mildest first.
AI_NOTICE_80 = "80"
AI_NOTICE_100 = "100"
AI_NOTICE_CAP = "cap"


def render_ai_invoice_usage(
    *,
    notice: str,
    period: str,
    used: int,
    included: int,
    overage_unit_price: Decimal | None,
    spend_cap: Decimal | None,
    currency: str = "USD",
) -> RenderedNotification:
    """Render an AI-read-invoice usage notice (80% / 100% / spending cap).

    Org-level counts and the plan's own prices only — no invoice, vendor or
    person is named, so nothing PII-bearing reaches the email. Money formats
    straight off the ``Decimal``. ``overage_unit_price is None`` is the Free
    tier, where the limit pauses AI reading instead of billing.
    """
    pauses = overage_unit_price is None
    if notice == AI_NOTICE_CAP:
        cap_text = f"{currency} {spend_cap:,.2f}" if spend_cap is not None else "your cap"
        title = f"AI spending cap reached for {period}"
        body = (
            f"This month's AI-read invoice overage has reached your spending cap of {cap_text}. "
            "AI reading is paused until next month: new invoices are still created and wait "
            "for manual entry, and approvals and payments are unaffected. Raise the cap "
            "under Settings → Subscription to resume AI reading now."
        )
    elif notice == AI_NOTICE_100:
        title = f"All {included:,} AI-read invoices for {period} are used"
        if pauses:
            tail = (
                "AI reading is now paused until next month: new invoices are still created "
                "and wait for manual entry, and approvals and payments are unaffected. "
                "Upgrade your plan under Settings → Subscription to keep AI reading on."
            )
        else:
            tail = (
                f"Each further AI-read invoice this month is billed at {currency} "
                f"{overage_unit_price}. Set or review a monthly spending cap under "
                "Settings → Subscription."
            )
        body = (
            f"Your organization has used all {included:,} AI-read invoices included "
            f"this month. {tail}"
        )
    else:
        title = f"80% of this month's AI-read invoices are used ({period})"
        if pauses:
            tail = (
                "When the allowance is used, AI reading pauses until next month and new "
                "invoices wait for manual entry. Upgrade your plan under "
                "Settings → Subscription to avoid it."
            )
        else:
            tail = (
                f"Past the allowance, each AI-read invoice is billed at {currency} "
                f"{overage_unit_price}."
            )
        body = (
            f"Your organization has used {used:,} of the {included:,} AI-read invoices "
            f"included this month. {tail}"
        )
    return RenderedNotification(title=title, body_text=body, body_html=_html(body))


#: The ERP connection notices (decisions §295).
ERP_NOTICE_EXPIRING = "expiring"
ERP_NOTICE_RECONNECT = "reconnect_required"


def render_erp_connection(
    *,
    notice: str,
    erp_name: str,
    expires_on: date | None = None,
    days_left: int | None = None,
    reason: str | None = None,
) -> RenderedNotification:
    """Render an ERP-connection notice: the consent expires soon, or the
    connection is gone and needs an admin's consent again.

    Names only the ERP (a fixed display name) and a date; nothing PII-bearing.
    """
    where = "Organization → ERP integration"
    if notice == ERP_NOTICE_RECONNECT:
        title = f"Reconnect {erp_name}: the connection has stopped working"
        cause = (
            "its authorization expired"
            if reason == "refresh_token_expired"
            else "it was disconnected or revoked in " + erp_name
        )
        body = (
            f"FeohLedger can no longer reach {erp_name}: {cause}. Until an administrator "
            f"reconnects it ({where} → Reconnect), invoices are not posted to {erp_name}, "
            f"and bills paid there are not reflected here."
        )
    else:
        when = expires_on.isoformat() if expires_on else "soon"
        left = f" ({days_left} day{'s' if days_left != 1 else ''} left)" if days_left else ""
        title = f"Your {erp_name} connection expires on {when}"
        body = (
            f"The authorization that lets FeohLedger reach {erp_name} expires on "
            f"{when}{left}. Reconnect it before then ({where} → Reconnect) so posting "
            f"bills and syncing payments keep working."
        )
    return RenderedNotification(title=title, body_text=body, body_html=_html(body))


#: The ERP call-quota notices (``services/erp_call_budget``, decisions §322).
ERP_QUOTA_WARNING = "warning"
ERP_QUOTA_TENANT_BUDGET = "tenant_budget"
ERP_QUOTA_SUBSCRIPTION = "subscription_quota"


def render_erp_call_quota(
    *,
    notice: str,
    erp_name: str,
    used: int | None,
    budget: int | None,
    resets_at: datetime,
) -> RenderedNotification:
    """Render an ERP call-quota notice: this workspace is near or past its daily
    share of the provider's API calls, or the provider says the subscription's
    quota is used. Names only the ERP (a fixed display name), call counts and a
    UTC time; nothing PII-bearing.
    """
    when = resets_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
    held = (
        f"Until then FeohLedger makes no further calls: invoices sent to {erp_name} are "
        f"refused with a reason and can be retried after the reset, and syncs are refused "
        f"the same way."
    )
    if notice == ERP_QUOTA_SUBSCRIPTION:
        title = f"{erp_name} API calls are paused until {when}"
        body = (
            f"{erp_name} reports that the API subscription FeohLedger uses for your "
            f"workspace has used its daily call quota. It resets at {when}. {held}"
        )
    elif notice == ERP_QUOTA_TENANT_BUDGET:
        share = f"all {budget:,}" if budget else "all"
        title = f"Your workspace has used today's {erp_name} API calls"
        body = (
            f"Your workspace has used {share} of the {erp_name} API calls it may make "
            f"today. The allowance resets at {when}. {held}"
        )
    else:
        counts = f"{used:,} of its {budget:,}" if used is not None and budget else "most of its"
        title = f"Your workspace has used 80% of today's {erp_name} API calls"
        body = (
            f"Your workspace has made {counts} {erp_name} API calls for today. When the "
            f"allowance is used, sends and syncs to {erp_name} are refused until it "
            f"resets at {when}."
        )
    return RenderedNotification(title=title, body_text=body, body_html=_html(body))


def render_erp_bill_flagged(
    *, exception_type: str, invoice_number: str | None
) -> RenderedNotification:
    """Render the notice that a duplicate or fraud flag opened on an invoice
    whose bill is already in the ERP (decisions §539). Names the invoice number
    and the kind of flag; nothing PII-bearing, no amount or payee. The email's
    copy filters the number, which a supplier may have chosen."""
    from app.services.email_text import reference_for_email

    what = "possible duplicate" if exception_type == "duplicate" else "possible fraud"

    def _copy(number: str) -> tuple[str, str]:
        return (
            f"Flagged as a {what}: invoice {number} is already in your accounting system",
            f"Invoice {number} was flagged as a {what} after its bill was posted to your "
            "accounting system. "
            "FeohLedger will not pay it while the flag is open, but the accounting system can "
            "still pay the bill. Review the flag in Exceptions: if it is real, void the bill in "
            "the accounting system from there; if not, dismiss it.",
        )

    nameless = "an invoice"
    return _with_filtered_mail(
        _copy(invoice_number or nameless),
        _copy(reference_for_email(invoice_number, fallback=nameless)),
    )


def _run_amount(total: Decimal | None, currency: str | None) -> str:
    """An amount with its code, or the bare figure when the currency cannot be
    proven (decisions §79/§82, §466). Formatted straight off the Decimal — never
    through float — and the same in every email locale."""
    if total is None:
        return "—"
    figure = f"{total:,.2f}"
    return f"{currency} {figure}" if currency else figure


def render_payment_run_awaiting_cfo(
    *,
    run_id: object,
    total: Decimal | None,
    currency: str | None,
    payment_count: int,
    locale: str | None = None,
) -> RenderedNotification:
    """Render the notice that a payment run above the CFO sign-off threshold
    is waiting on a CFO. Names the run's short id, its total and its payment
    count; never a payee, bank detail or invoice. ``locale`` selects the email
    copy; the in-app row is rendered with ``None`` (English)."""
    return _render_run_notice(
        "payment_run_awaiting_cfo", run_id, total, currency, payment_count, locale
    )


def render_payment_run_cfo_approved(
    *,
    run_id: object,
    total: Decimal | None,
    currency: str | None,
    payment_count: int,
    locale: str | None = None,
) -> RenderedNotification:
    """Render the notice to a run's creator that a CFO signed it off and it can
    now be executed. Same PII-free facts as the awaiting notice."""
    return _render_run_notice(
        "payment_run_cfo_approved", run_id, total, currency, payment_count, locale
    )


def _render_run_notice(
    key: str,
    run_id: object,
    total: Decimal | None,
    currency: str | None,
    payment_count: int,
    locale: str | None,
) -> RenderedNotification:
    from app.services.email_adapters.email_catalogue import translate

    params = {
        "run": str(run_id)[:8],
        "amount": _run_amount(total, currency),
        "count": payment_count,
    }
    title = translate(f"notif.{key}.title", locale, **params)
    body = translate(f"notif.{key}.body", locale, **params)
    return RenderedNotification(title=title, body_text=body, body_html=_html(body))


def render_open_run_link(url: str, brand, *, locale: str | None = None) -> tuple[str, str]:
    """The (plaintext, html) "Open payment run" block a payment-run email ends
    with — the run counterpart of :func:`render_open_invoice_link`. ``url``
    opens the one run (its dialog over the Runs tab, decisions §691), so the
    wording is singular in every locale."""
    from app.services.email_adapters.email_catalogue import translate
    from app.services.email_adapters.layout import email_button

    label = translate("notif.open_run.label", locale)
    text = translate("notif.open_run.text", locale, url=url)
    return text, email_button(url, label, brand)


def render_partner_linked(
    *, partner_name: str, workspace_name: str, locale: str | None = None
) -> RenderedNotification:
    """Tell a workspace's admins that a partner now manages it (decisions §679).

    Names the partner workspace and this one, both free text a workspace admin
    typed, so the HTML goes through the escaping layout paragraph. Says what the
    partner can and cannot do, and the way out, so an unexpected link is caught.
    ``locale`` selects the email copy; the in-app row is rendered with ``None``.
    """
    from app.services.email_adapters.email_catalogue import translate

    # Names are up to 255 characters each and the in-app title column is 255:
    # shorten them so the notice always fits rather than failing to save.
    params = {"partner": _shorten(partner_name), "workspace": _shorten(workspace_name)}
    title = translate("notif.partner_linked.title", locale, **params)
    body = translate("notif.partner_linked.body", locale, **params)
    return RenderedNotification(title=title, body_text=body, body_html=_html(body))


#: Locales whose CLDR "one" category covers 0 as well as 1 (French and
#: Brazilian Portuguese); every other catalogue locale is "one" for 1 only.
_ONE_INCLUDES_ZERO = frozenset({"fr", "pt-BR"})


def plural_key(base: str, count: int, locale: str | None) -> str:
    """``base.one`` or ``base.other`` for ``count`` in ``locale``: the two
    plural categories the email catalogue's locales need (Japanese has one
    form, so its ``.one`` and ``.other`` read the same)."""
    from app.services.email_adapters.email_catalogue import normalize_locale

    loc = normalize_locale(locale)
    one = count in (0, 1) if loc in _ONE_INCLUDES_ZERO else count == 1
    return f"{base}.{'one' if one else 'other'}"


def long_date(day: date, locale: str | None) -> str:
    """``day`` written out in ``locale`` ("January 31, 2026", "31. Januar
    2026", "2026年1月31日"), from the catalogue's month names and pattern."""
    from app.services.email_adapters.email_catalogue import translate

    return translate(
        "notif.date",
        locale,
        day=day.day,
        month=translate(f"notif.month.{day.month}", locale),
        year=day.year,
    )


def render_erasure_deferred(
    *, received: date, due: date, count: int, kinds: int, locale: str | None = None
) -> RenderedNotification:
    """Tell a workspace's admins that a person's own erasure request is
    deferred by open records here, and when an answer is due (decisions §866).

    Counts and dates only: no name or address of the person, who is shown
    on the Privacy page by id as every request is. Counts take the locale's
    plural form and dates its long form.
    """
    from app.services.email_adapters.email_catalogue import translate

    params = {
        "received": long_date(received, locale),
        "due": long_date(due, locale),
        "records": translate(
            plural_key("notif.erasure_deferred.records", count, locale), locale, count=count
        ),
        "kinds": translate(
            plural_key("notif.erasure_deferred.kinds", kinds, locale), locale, count=kinds
        ),
    }
    title = translate("notif.erasure_deferred.title", locale, **params)
    body = translate("notif.erasure_deferred.body", locale, **params)
    return RenderedNotification(title=title, body_text=body, body_html=_html(body))


def render_erasure_extension_undelivered(
    *, received: date, due: date, tell_by: date, late: bool, locale: str | None = None
) -> RenderedNotification:
    """Tell a workspace's admins that the email about an extension may not have
    reached the person, so they have to tell them (decisions §887).

    ``late`` is whether ``tell_by`` has passed: the last day to tell them is
    then stated as past, not as time left. Dates only: no name or address, and
    not the reason either, which Privacy shows beside the request.
    """
    from app.services.email_adapters.email_catalogue import translate

    key = "notif.erasure_extension_undelivered"
    title = translate(f"{key}.title", locale)
    body = translate(
        f"{key}.body_late" if late else f"{key}.body",
        locale,
        received=long_date(received, locale),
        due=long_date(due, locale),
        tell_by=long_date(tell_by, locale),
    )
    return RenderedNotification(title=title, body_text=body, body_html=_html(body))


def render_approvals_handed_over(
    *,
    workflows: Sequence[tuple[str, bool, Sequence[int | None]]],
    locale: str | None = None,
) -> RenderedNotification:
    """Tell a workspace's admins that a member's place in these workflows went
    to the workspace's owner (decisions §868), and each level that now names
    the owner alone (decisions §957).

    ``workflows`` is ``(name, is an experiment, levels)`` per workflow moved,
    a level by its number from 1 or ``None`` for a single approval step. The
    names are the workspace's own, shown to its own admins, filtered as mail
    text and escaped in the HTML; the title names nothing, and neither the person nor the owner is
    named: the Workflows page shows who each level names now.
    """
    from app.services.email_adapters.email_catalogue import translate
    from app.services.email_text import as_email_name

    key = "notif.approvals_handed_over"
    sep = translate(f"{key}.separator", locale)

    def label(name: str, experiment: bool) -> str:
        # A workflow's name is text an admin typed: filtered like every other
        # name a mail prints, whoever reads it.
        name = as_email_name(name)
        return translate(f"{key}.experiment", locale, workflow=name) if experiment else name

    names = sep.join(label(name, experiment) for name, experiment, _ in workflows)
    alone = sep.join(
        translate(f"{key}.step", locale, workflow=label(name, experiment))
        if number is None
        else translate(f"{key}.level", locale, workflow=label(name, experiment), level=number)
        for name, experiment, levels in workflows
        for number in levels
    )
    title = translate(f"{key}.title", locale)
    body = (
        translate(f"{key}.body_alone", locale, workflows=names, levels=alone)
        if alone
        else translate(f"{key}.body", locale, workflows=names)
    )
    return RenderedNotification(title=title, body_text=body, body_html=_html(body))


def render_erasure_extended(
    *, org, base_url: str | None, received: date, due: date, reason: str, locale: str | None
) -> tuple[str, str, str, object]:
    """The (subject, plaintext, html, brand) of the email telling a person that
    a workspace extended the time to answer the erasure they asked for
    (decisions §874): which workspace, the new date, the reason its admin gave,
    and their right to complain, in the words of their profile card.

    The workspace's name and the reason are free text an admin typed, sent from
    our address to someone who may be outside the workspace by now: both are
    filtered (``services/email_text``) and escaped, and the name comes with the
    workspace's address.
    """
    from app.schemas.privacy import EXTENSION_REASON_MAX
    from app.services.branding import get_brand_context
    from app.services.email_adapters.email_catalogue import translate
    from app.services.email_adapters.layout import email_note
    from app.services.email_text import (
        free_text_for_email,
        org_name_for_email,
        workspace_label_for_email,
    )

    name = org_name_for_email(org, fallback=org.slug)
    label = workspace_label_for_email(name, base_url)
    subject = translate("erasure_extended.subject", locale, workspace=name)
    body = translate(
        "erasure_extended.body",
        locale,
        workspace=label,
        received=long_date(received, locale),
        due=long_date(due, locale),
    )
    # Defanging lengthens the text, and the person is owed all of it.
    why = translate(
        "erasure_extended.reason",
        locale,
        reason=free_text_for_email(reason, max_length=EXTENSION_REASON_MAX * 4),
    )
    rights = translate("erasure_extended.rights", locale)
    return (
        subject,
        f"{body}\n\n{why}\n\n{rights}",
        _html(body) + _html(why) + email_note(rights),
        get_brand_context(org.settings),
    )


def _shorten(name: str, limit: int = 100) -> str:
    """``name`` cut to ``limit`` characters with an ellipsis when longer."""
    return name if len(name) <= limit else name[: limit - 1].rstrip() + "…"
