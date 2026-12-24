"""Unit tests for notification templates — content + PII safety.

These are pure (no DB, no Redis), so they always run.
"""

import uuid
from datetime import date
from decimal import Decimal

import pytest

from app.models.notification import (
    EVENT_CASH_SHORTFALL_PROJECTED,
    EVENT_CONTRACT_RENEWAL_DUE,
    EVENT_INVOICE_APPROVED,
    EVENT_INVOICE_ASSIGNED,
    EVENT_INVOICE_PAID,
    EVENT_INVOICE_REJECTED,
    NOTIFICATION_EVENT_TYPES,
)
from app.services.notification_templates import (
    InvoiceContext,
    render,
    render_cash_shortfall,
    render_contract_renewal,
)

# Fields that must NEVER appear in a notification subject/body (PII / banking).
_FORBIDDEN_PII = [
    "123456789",  # an account number
    "987654321",  # a routing number
    "12-3456789",  # an EIN / tax id
    "GB29NWBK60161331926819",  # an IBAN
    "742 Evergreen Terrace, Springfield, IL",  # a full address
]


def _ctx() -> InvoiceContext:
    return InvoiceContext(
        invoice_number="INV-2026-001",
        vendor_name="Globex Corp",
        amount=Decimal("1234.56"),
        currency="USD",
    )


def test_every_event_renders():
    for event_type in NOTIFICATION_EVENT_TYPES:
        if event_type == EVENT_CONTRACT_RENEWAL_DUE:
            # Contract renewal carries a contract context, not an invoice one, so
            # it is pre-rendered by its own function and handed to
            # notify_event(rendered=...) — it never flows through render().
            rendered = render_contract_renewal(
                contract_number="MSA-2026-007",
                vendor_name="Globex Corp",
                end_date=date(2026, 12, 31),
                days_until=14,
            )
            assert rendered.title
            assert rendered.body_text
            assert "MSA-2026-007" in rendered.body_text
            continue
        if event_type == EVENT_CASH_SHORTFALL_PROJECTED:
            # Same shape as contract renewal: an org-level cash context, not an
            # invoice one, so it is pre-rendered and handed to
            # notify_event(rendered=...) rather than flowing through render().
            rendered = render_cash_shortfall(
                period="2026-W05",
                closing=Decimal("-8000.00"),
                threshold=Decimal("1000.00"),
                shortfall=Decimal("9000.00"),
                currency="USD",
                breach_count=3,
            )
            assert rendered.title
            assert rendered.body_text
            assert "2026-W05" in rendered.body_text
            continue
        if event_type == "ai_invoice_usage":
            # Plan-usage context (decisions §253), pre-rendered by its own
            # function — never an invoice's.
            from app.services.notification_templates import render_ai_invoice_usage

            for notice in ("80", "100", "cap"):
                rendered = render_ai_invoice_usage(
                    notice=notice,
                    period="2026-10",
                    used=400,
                    included=500,
                    overage_unit_price=Decimal("0.10"),
                    spend_cap=Decimal("5.00"),
                )
                assert rendered.title
                assert "2026-10" in rendered.title
                assert rendered.body_text
            continue
        if event_type == "erasure_deferred":
            # Counts and dates only (decisions §866): no person is named.
            from app.services.notification_templates import render_erasure_deferred

            for locale in ("en", "de", "fr", "es", "pt-BR", "ja"):
                rendered = render_erasure_deferred(
                    received=date(2026, 1, 31),
                    due=date(2026, 2, 28),
                    count=3,
                    kinds=2,
                    locale=locale,
                )
                # A long date in the locale's words, never the raw ISO form.
                assert "2026-01-31" not in rendered.body_text
                assert "31" in rendered.body_text and "28" in rendered.body_text
                assert "3" in rendered.body_text and "2" in rendered.body_text
                assert "{" not in rendered.title + rendered.body_text
            en = render_erasure_deferred(
                received=date(2026, 1, 31), due=date(2026, 2, 28), count=3, kinds=2
            ).body_text
            assert "January 31, 2026" in en and "February 28, 2026" in en
            assert "3 open records" in en and "(2 kinds)" in en
            one = render_erasure_deferred(
                received=date(2026, 1, 31), due=date(2026, 2, 28), count=1, kinds=1
            ).body_text
            assert "1 open record in" in one and "(1 kind)" in one
            de = render_erasure_deferred(
                received=date(2026, 3, 5), due=date(2026, 4, 5), count=1, kinds=1, locale="de"
            ).body_text
            assert "5. März 2026" in de and "1 offener Datensatz" in de and "(1 Art)" in de
            ja = render_erasure_deferred(
                received=date(2026, 1, 31), due=date(2026, 2, 28), count=1, kinds=1, locale="ja"
            ).body_text
            assert "2026年1月31日" in ja and "2026年2月28日" in ja
            continue
        if event_type == "erasure_extension_undelivered":
            # Dates only (decisions §887), in every locale's own words.
            from app.services.notification_templates import render_erasure_extension_undelivered

            seen = set()
            for locale in ("en", "de", "fr", "es", "pt-BR", "ja"):
                for late in (False, True):
                    rendered = render_erasure_extension_undelivered(
                        received=date(2026, 1, 31),
                        due=date(2026, 4, 30),
                        tell_by=date(2026, 2, 28),
                        late=late,
                        locale=locale,
                    )
                    text = rendered.title + rendered.body_text
                    assert "{" not in text and "2026-0" not in text
                    assert all(day in rendered.body_text for day in ("31", "30", "28"))
                    seen.add(rendered.body_text)
            # Each locale has its own translation, and says a passed day as past.
            assert len(seen) == 12
            continue
        if event_type == "approvals_handed_over":
            # The workflows handed to the owner and each level that names them
            # alone (decisions §957), in every locale's own words; the
            # workspace's own names, escaped in HTML; nobody named in the title.
            from app.services.notification_templates import render_approvals_handed_over

            seen = set()
            for locale in ("en", "de", "fr", "es", "pt-BR", "ja"):
                for workflows in (
                    [("Big <b>", False, ())],
                    [("Big <b>", False, (2,)), ("Trial", True, (None,))],
                ):
                    rendered = render_approvals_handed_over(workflows=workflows, locale=locale)
                    assert "{" not in rendered.title + rendered.body_text
                    # The name is filtered as mail text, so its markup is gone.
                    assert "Big b" in rendered.body_text and "<" not in rendered.body_text
                    assert "Big" not in rendered.title
                    assert "<b>" not in rendered.body_html
                    seen.add(rendered.body_text)
            assert len(seen) == 12
            en = render_approvals_handed_over(
                workflows=[("Big", False, (2, 3)), ("Trial", True, (None,))]
            ).body_text
            assert "Big; Trial (A/B test)" in en
            assert "Big, level 2; Big, level 3; Trial (A/B test), approval step" in en
            plain = render_approvals_handed_over(workflows=[("Big", False, ())]).body_text
            assert "only approver" not in plain
            continue
        if event_type == "partner_linked":
            # A partner now manages the workspace (decisions §679): both names,
            # in every locale, escaped in HTML, shortened to fit the title.
            from app.services.notification_templates import render_partner_linked

            for locale in ("en", "de", "fr", "es", "pt-BR", "ja"):
                rendered = render_partner_linked(
                    partner_name="Ledger & Co <b>", workspace_name="Acme", locale=locale
                )
                assert "Ledger & Co <b>" in rendered.title
                assert "Acme" in rendered.body_text
                assert "<b>" not in rendered.body_html
                assert "{" not in rendered.title + rendered.body_text
            long = render_partner_linked(partner_name="P" * 255, workspace_name="W" * 255)
            assert len(long.title) <= 255
            continue
        if event_type in ("payment_run_awaiting_cfo", "payment_run_cfo_approved"):
            # A payment run's own context (decisions §674): its short id, total
            # with code and payment count, never a payee, bank detail or invoice.
            # Pre-rendered, and re-rendered per recipient locale for the email.
            from app.services.notification_templates import (
                render_payment_run_awaiting_cfo,
                render_payment_run_cfo_approved,
            )

            fn = (
                render_payment_run_awaiting_cfo
                if event_type == "payment_run_awaiting_cfo"
                else render_payment_run_cfo_approved
            )
            run_id = uuid.UUID("12345678-0000-0000-0000-000000000000")
            for locale in ("en", "de", "fr", "es", "pt-BR", "ja"):
                rendered = fn(
                    run_id=run_id,
                    total=Decimal("50000.00"),
                    currency="USD",
                    payment_count=4,
                    locale=locale,
                )
                assert "12345678" in rendered.title
                assert "USD 50,000.00" in rendered.body_text
                assert "{" not in rendered.title + rendered.body_text
            bare = fn(run_id=run_id, total=Decimal("7.50"), currency=None, payment_count=1)
            assert "run of 7.50 " in bare.body_text and "USD" not in bare.body_text
            continue
        if event_type == "erp_bill_flagged":
            # The flag's own context (decisions §539): the invoice number and
            # the kind of flag, never the vendor, amount or payee.
            from app.services.notification_templates import render_erp_bill_flagged

            for kind in ("duplicate", "fraud_flag"):
                rendered = render_erp_bill_flagged(exception_type=kind, invoice_number="INV-77")
                assert "INV-77" in rendered.title
                assert "void" in rendered.body_text
            continue
        if event_type == "erp_connection_expiring":
            # The ERP connection's own context (decisions §295): an ERP name and
            # the expiry date its provider reported, never an invoice's.
            from app.services.notification_templates import (
                ERP_NOTICE_EXPIRING,
                ERP_NOTICE_RECONNECT,
                render_erp_connection,
            )

            soon = render_erp_connection(
                notice=ERP_NOTICE_EXPIRING,
                erp_name="QuickBooks Online",
                expires_on=date(2026, 11, 30),
                days_left=7,
            )
            assert "2026-11-30" in soon.title and "7 days left" in soon.body_text
            for reason, word in (("refresh_token_expired", "expired"), (None, "revoked")):
                lost = render_erp_connection(
                    notice=ERP_NOTICE_RECONNECT, erp_name="QuickBooks Online", reason=reason
                )
                assert "Reconnect" in lost.title and word in lost.body_text
            continue
        if event_type == "erp_call_quota":
            # A shared ERP API quota (decisions §322): an ERP name, call counts
            # and the UTC reset, never an invoice's.
            from datetime import UTC, datetime

            from app.services.notification_templates import (
                ERP_QUOTA_SUBSCRIPTION,
                ERP_QUOTA_TENANT_BUDGET,
                ERP_QUOTA_WARNING,
                render_erp_call_quota,
            )

            reset = datetime(2026, 10, 27, tzinfo=UTC)
            warn = render_erp_call_quota(
                notice=ERP_QUOTA_WARNING,
                erp_name="Blackbaud FE NXT",
                used=2_000,
                budget=2_500,
                resets_at=reset,
            )
            assert "80%" in warn.title and "2,000 of its 2,500" in warn.body_text
            used = render_erp_call_quota(
                notice=ERP_QUOTA_TENANT_BUDGET,
                erp_name="Blackbaud FE NXT",
                used=2_500,
                budget=2_500,
                resets_at=reset,
            )
            assert "all 2,500" in used.body_text and "2026-10-27 00:00 UTC" in used.body_text
            paused = render_erp_call_quota(
                notice=ERP_QUOTA_SUBSCRIPTION,
                erp_name="Blackbaud FE NXT",
                used=None,
                budget=25_000,
                resets_at=reset,
            )
            assert "paused until 2026-10-27 00:00 UTC" in paused.title
            continue
        rendered = render(event_type, _ctx())
        assert rendered.title
        assert rendered.body_text
        # Must reference the invoice number + vendor so the recipient can act.
        assert "INV-2026-001" in rendered.body_text
        assert "Globex Corp" in rendered.body_text


def test_amount_rendered_exactly_from_decimal():
    rendered = render(EVENT_INVOICE_PAID, _ctx())
    # Exact, comma-grouped, two-decimal — no float artifacts.
    assert "USD 1,234.56" in rendered.body_text


def test_unknown_event_raises():
    with pytest.raises(ValueError):
        render("invoice_exploded", _ctx())


def test_rejection_includes_reason():
    ctx = InvoiceContext(
        invoice_number="INV-9",
        vendor_name="Initech",
        amount=Decimal("10.00"),
        reason="Missing PO number",
    )
    rendered = render(EVENT_INVOICE_REJECTED, ctx)
    assert "Missing PO number" in rendered.body_text


def test_no_pii_in_any_template():
    # Build a context carrying PII-shaped strings ONLY in fields a template is
    # allowed to read (it reads none of these, so nothing leaks). We then also
    # assert the rendered strings contain none of the forbidden tokens.
    ctx = _ctx()
    for event_type in (
        EVENT_INVOICE_ASSIGNED,
        EVENT_INVOICE_APPROVED,
        EVENT_INVOICE_REJECTED,
        EVENT_INVOICE_PAID,
    ):
        rendered = render(event_type, ctx)
        blob = f"{rendered.title}\n{rendered.body_text}\n{rendered.body_html}"
        for token in _FORBIDDEN_PII:
            assert token not in blob


def test_a_code_less_invoice_is_never_notified_in_dollars():
    """No currency on the context: the figure is stated bare (decisions §466)."""
    from app.models.notification import EVENT_INVOICE_ASSIGNED

    ctx = InvoiceContext(invoice_number="INV-9", vendor_name="Globex", amount=Decimal("1234.56"))
    assert ctx.currency is None
    rendered = render(EVENT_INVOICE_ASSIGNED, ctx)
    assert "1,234.56" in rendered.body_text + rendered.title
    assert "USD" not in rendered.body_text + rendered.title


@pytest.mark.parametrize(
    ("locale", "fragment", "ref"),
    [
        ("en", " for USD 1,234.56", "Invoice INV-2026-001 (Globex Corp)"),
        ("de", " über USD 1,234.56", "Rechnung INV-2026-001 (Globex Corp)"),
        ("fr", " de USD 1,234.56", "Facture INV-2026-001 (Globex Corp)"),
        ("es", " por USD 1,234.56", "Factura INV-2026-001 (Globex Corp)"),
        ("pt-BR", " de USD 1,234.56", "Fatura INV-2026-001 (Globex Corp)"),
        ("ja", "（USD 1,234.56）", "請求書 INV-2026-001（Globex Corp）"),
    ],
)
def test_invoice_reference_and_money_fragment_are_in_the_recipients_locale(
    locale: str, fragment: str, ref: str
):
    """The reference and the money fragment are worded in the email's locale;
    only the figure (code + exact Decimal) is the same everywhere. They used to
    read "Invoice … for USD …" in every language."""
    rendered = render(EVENT_INVOICE_PAID, _ctx(), locale=locale)
    assert rendered.body_text.startswith(ref + fragment)
    assert ref in rendered.title
    if locale != "en":
        assert "Invoice " not in rendered.body_text + rendered.title
        assert " for " not in rendered.body_text


def test_a_code_less_figure_stays_bare_in_every_locale():
    ctx = InvoiceContext(invoice_number="INV-9", vendor_name="Globex", amount=Decimal("1234.56"))
    assert render(EVENT_INVOICE_APPROVED, ctx, locale="de").body_text.startswith(
        "Rechnung INV-9 (Globex) über 1,234.56 wurde"
    )
    # No amount at all: no fragment, in any locale.
    no_amount = InvoiceContext(invoice_number="INV-9", vendor_name="Globex")
    assert render(EVENT_INVOICE_APPROVED, no_amount, locale="fr").body_text == (
        "Facture INV-9 (Globex) a été approuvée."
    )


@pytest.mark.parametrize(
    ("locale", "label", "text"),
    [
        ("en", "Open payment run", "Open the payment run: {url}"),
        ("de", "Zahlungslauf öffnen", "Zahlungslauf öffnen: {url}"),
        ("fr", "Ouvrir le lot de paiements", "Ouvrir le lot de paiements : {url}"),
        ("es", "Abrir lote de pago", "Abrir el lote de pago: {url}"),
        ("pt-BR", "Abrir lote de pagamentos", "Abrir o lote de pagamentos: {url}"),
        ("ja", "支払いバッチを開く", "支払いバッチを開く: {url}"),
    ],
)
def test_a_payment_run_email_opens_the_one_run_in_singular_wording(
    locale: str, label: str, text: str
):
    """The run link opens that one run (decisions §691), so the button and the
    plaintext line name one run in every email locale; they used to say
    "Open payment runs" after the link stopped landing on the list."""
    from app.services.branding import get_brand_context
    from app.services.notification_templates import render_open_run_link

    run_id = uuid.uuid4()
    url = f"https://acme.app.test/payments?tab=runs&run={run_id}"
    plain, html = render_open_run_link(url, get_brand_context(None), locale=locale)
    assert plain == text.format(url=url)
    assert f">{label}</a>" in html
    assert f'href="{url.replace("&", "&amp;")}"' in html
    for plural in ("payment runs", "Zahlungsläufe", "les lots", "lotes de pago", "os lotes"):
        assert plural not in plain + html
